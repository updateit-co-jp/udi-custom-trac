# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software
# Copyright (C) 2003-2005 Jonas Borgström <jonas@edgewall.com>
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.
#
# Author: Jonas Borgström <jonas@edgewall.com>

from abc import ABCMeta, abstractmethod
from base64 import b64decode
from binascii import Error as Base64Error
from hashlib import md5, sha256
import hmac
import os
import re
import sys
from time import monotonic
import urllib.parse
import urllib.request

from trac.config import BoolOption, IntOption, Option
from trac.core import *
from trac.web.api import HTTPBadRequest, IAuthenticator, IRequestHandler
from trac.web.chrome import Chrome, INavigationContributor
from trac.util import hex_entropy, md5crypt
from trac.util.compat import verify_hash
from trac.util.concurrency import threading
from trac.util.datefmt import time_now
from trac.util.html import tag
from trac.util.text import exception_to_unicode
from trac.util.translation import _, tag_


# Cookies of the search page that are reset when a login starts
SEARCH_FILTERS_COOKIE = 'trac_search_filters'
SEARCH_EXCERPTS_COOKIE = 'trac_search_excerpts'


def _auth_cookie_hash(value):
    return sha256(value.encode('utf-8')).hexdigest()


class LoginModule(Component):
    """User authentication manager.

    This component implements user authentication based on HTTP
    authentication provided by the web-server, combined with cookies
    for communicating the login information across the whole site.

    This mechanism expects that the web-server is setup so that a
    request to the path '/login' requires authentication (such as
    Basic or Digest). The login name is then stored in the database
    and associated with a unique key that gets passed back to the user
    agent using the 'trac_auth' cookie. This cookie is used to
    identify the user in subsequent requests to non-protected
    resources.
    """

    implements(IAuthenticator, INavigationContributor, IRequestHandler)

    is_valid_default_handler = False

    check_ip = BoolOption('trac', 'check_auth_ip', 'false',
         """Whether the IP address of the user should be checked for
         authentication.""")

    ignore_case = BoolOption('trac', 'ignore_auth_case', 'false',
        """Whether login names should be converted to lower case.""")

    auth_cookie_domain = Option('trac', 'auth_cookie_domain', '',
        """Auth cookie domain attribute.

        The auth cookie can be shared among multiple subdomains
        by setting the value to the domain. (//since 1.2//)
        """)

    auth_cookie_lifetime = IntOption('trac', 'auth_cookie_lifetime', 0,
        """Lifetime of the authentication cookie, in seconds.

        A positive value sets both the browser and server-side lifetime,
        measured from login. The value of 0 makes the cookie expire at
        the end of the browsing session.
        """)

    auth_cookie_path = Option('trac', 'auth_cookie_path', '',
        """Path for the authentication cookie. Set this to the common
        base path of several Trac instances if you want them to share
        the cookie.
        """)

    # IAuthenticator methods

    def authenticate(self, req):
        authname = None
        if req.remote_user:
            authname = req.remote_user
        elif 'trac_auth' in req.incookie:
            authname = self._get_name_for_cookie(req,
                                                 req.incookie['trac_auth'])

        if not authname:
            return None

        if self.ignore_case:
            authname = authname.lower()

        return authname

    # INavigationContributor methods

    def get_active_navigation_item(self, req):
        return 'login'

    def get_navigation_items(self, req):
        if req.is_authenticated:
            yield ('metanav', 'login',
                   tag_("logged in as %(user)s",
                        user=Chrome(self.env).authorinfo(req, req.authname)))
            yield ('metanav', 'logout',
                   tag.form(
                       tag.div(
                           tag.button(_("Logout"), name='logout',
                                      type='submit'),
                           tag.input(type='hidden', name='__FORM_TOKEN',
                                     value=req.form_token)
                       ),
                       action=req.href.logout(), method='post',
                       id='logout', class_='trac-logout'))
        else:
            yield ('metanav', 'login',
                   tag.a(_("Login"), href=req.href.login()))

    # IRequestHandler methods

    def match_request(self, req):
        return re.match('/(login|logout)/?$', req.path_info)

    def process_request(self, req):
        if req.path_info.startswith('/login'):
            self._do_login(req)
        elif req.path_info.startswith('/logout'):
            self._do_logout(req)
        self._redirect_back(req)

    # Internal methods

    def _do_login(self, req):
        """Log the remote user in.

        This function expects to be called when the remote user name
        is available. The user name is inserted into the `auth_cookie`
        table and a cookie identifying the user on subsequent requests
        is sent back to the client.

        If the Authenticator was created with `ignore_case` set to
        true, then the authentication name passed from the web server
        in req.remote_user will be converted to lower case before
        being used. This is to avoid problems on installations
        authenticating against Windows which is not case sensitive
        regarding user names and domain names
        """
        if not req.remote_user:
            # TRANSLATOR: ... refer to the 'installation documentation'. (link)
            inst_doc = tag.a(_("installation documentation"),
                             title=_("Configuring Authentication"),
                             href=req.href.wiki('TracInstall') +
                                                "#ConfiguringAuthentication")
            raise TracError(tag_("Authentication information not available. "
                                 "Please refer to the %(inst_doc)s.",
                                 inst_doc=inst_doc))
        remote_user = req.remote_user
        if self.ignore_case:
            remote_user = remote_user.lower()

        if req.authname not in ('anonymous', remote_user):
            raise TracError(_("Already logged in as %(user)s.",
                              user=req.authname))

        now = int(time_now())
        lifetime = self.auth_cookie_lifetime
        with self.env.db_transaction as db:
            # Preserve the 10-day cleanup window for session cookies.
            if lifetime > 0:
                db("DELETE FROM auth_cookie WHERE time <= %s",
                   (now - lifetime,))
            else:
                db("DELETE FROM auth_cookie WHERE time < %s",
                   (now - 86400 * 10,))
            # Insert a new cookie if we haven't already got one
            cookie = None
            trac_auth = req.incookie.get('trac_auth')
            if trac_auth is not None:
                name = self._cookie_to_name(req, trac_auth)
                cookie = trac_auth.value if name == remote_user else None
            if cookie is None:
                cookie = hex_entropy()
                db("""
                    INSERT INTO auth_cookie (cookie, name, ipnr, time)
                         VALUES (%s, %s, %s, %s)
                   """, (_auth_cookie_hash(cookie), remote_user,
                          req.remote_addr, now))
            elif lifetime > 0:
                db("UPDATE auth_cookie SET time=%s WHERE cookie=%s",
                   (now, _auth_cookie_hash(cookie)))
        req.authname = remote_user
        req.outcookie['trac_auth'] = cookie
        if self.auth_cookie_domain:
            req.outcookie['trac_auth']['domain'] = self.auth_cookie_domain
        req.outcookie['trac_auth']['path'] = self.auth_cookie_path \
                                             or req.base_path or '/'
        if req.scheme == 'https' or self.env.secure_cookies:
            req.outcookie['trac_auth']['secure'] = True
        req.outcookie['trac_auth']['httponly'] = True
        req.outcookie['trac_auth']['samesite'] = 'Lax'
        if lifetime > 0:
            req.outcookie['trac_auth']['expires'] = lifetime
        # A successful login can reuse the existing auth cookie.
        for name in (SEARCH_FILTERS_COOKIE, SEARCH_EXCERPTS_COOKIE):
            req.outcookie[name] = ''
            preference = req.outcookie[name]
            preference['path'] = req.href.search()
            preference['max-age'] = 0
            preference['samesite'] = 'Lax'
            if req.scheme == 'https' or self.env.secure_cookies:
                preference['secure'] = True

    def _do_logout(self, req):
        """Log the user out.

        Simply deletes the corresponding record from the auth_cookie
        table.
        """
        if req.method != 'POST' or not req.is_authenticated:
            return

        token = req.args.get('__FORM_TOKEN')
        if not token or token != req.form_token:
            raise HTTPBadRequest(_('Missing or invalid form token.'))

        if 'trac_auth' in req.incookie:
            cookie_hash = _auth_cookie_hash(req.incookie['trac_auth'].value)
            self.env.db_transaction("DELETE FROM auth_cookie WHERE cookie=%s",
                                    (cookie_hash,))
        else:
            self.env.db_transaction("DELETE FROM auth_cookie WHERE name=%s",
                                    (req.authname,))
        self._expire_cookie(req)
        custom_redirect = self.config['metanav'].get('logout.redirect')
        if custom_redirect:
            if not re.match(r'https?:|/', custom_redirect):
                custom_redirect = req.href(custom_redirect)
            req.redirect(custom_redirect)

    def _expire_cookie(self, req):
        """Instruct the user agent to drop the auth cookie by setting
        the "expires" property to a date in the past.
        """
        req.outcookie['trac_auth'] = ''
        if self.auth_cookie_domain:
            req.outcookie['trac_auth']['domain'] = self.auth_cookie_domain
        req.outcookie['trac_auth']['path'] = self.auth_cookie_path \
                                             or req.base_path or '/'
        req.outcookie['trac_auth']['expires'] = -10000
        if req.scheme == 'https' or self.env.secure_cookies:
            req.outcookie['trac_auth']['secure'] = True
        req.outcookie['trac_auth']['httponly'] = True
        req.outcookie['trac_auth']['samesite'] = 'Lax'

    def _cookie_to_name(self, req, cookie):
        # This is separated from _get_name_for_cookie(), because the
        # latter is overridden in AccountManager.
        cookie_hash = _auth_cookie_hash(cookie.value)
        if self.check_ip:
            sql = "SELECT name FROM auth_cookie WHERE cookie=%s AND ipnr=%s"
            args = (cookie_hash, req.remote_addr)
        else:
            sql = "SELECT name FROM auth_cookie WHERE cookie=%s"
            args = (cookie_hash,)
        lifetime = self.auth_cookie_lifetime
        if lifetime > 0:
            sql += " AND time > %s"
            args += (int(time_now()) - lifetime,)
        for name, in self.env.db_query(sql, args):
            return name

    def _get_name_for_cookie(self, req, cookie):
        name = self._cookie_to_name(req, cookie)
        if name is None:
            # The cookie is invalid (or has been purged from the
            # database), so tell the user agent to drop it as it is
            # invalid
            self._expire_cookie(req)
        return name

    def _redirect_back(self, req):
        """Redirect the user back to the URL she came from."""
        referer = self._referer(req)
        if referer:
            if not referer.startswith(('http://', 'https://')):
                # Make URL absolute
                scheme, host = urllib.parse.urlparse(req.base_url)[:2]
                referer = urllib.parse.urlunparse((scheme, host, referer, None,
                                                   None, None))
            pos = req.base_url.find(':')
            base_scheme = req.base_url[:pos]
            base_noscheme = req.base_url[pos:]
            base_noscheme_norm = base_noscheme.rstrip('/')
            referer_noscheme = referer[referer.find(':'):]
            # only redirect to referer if it is from the same site
            if referer_noscheme == base_noscheme or \
                    referer_noscheme.startswith(base_noscheme_norm + '/'):
                # avoid redirect loops
                if referer_noscheme.rstrip('/') != \
                        base_noscheme_norm + req.path_info.rstrip('/'):
                    req.redirect(base_scheme + referer_noscheme)
        req.redirect(req.abs_href())

    def _referer(self, req):
        return req.args.get('referer') or req.get_header('Referer')


class HTTPAuthentication(object, metaclass=ABCMeta):

    @abstractmethod
    def do_auth(self, environ, start_response):
        pass


class PasswordFileAuthentication(HTTPAuthentication):
    def __init__(self, filename):
        self.filename = filename
        self.mtime = os.stat(filename).st_mtime
        self.load(self.filename)
        self._lock = threading.Lock()

    def check_reload(self):
        with self._lock:
            mtime = os.stat(self.filename).st_mtime
            if mtime != self.mtime:
                self.mtime = mtime
                self.load(self.filename)


class BasicAuthentication(PasswordFileAuthentication):

    def __init__(self, htpasswd, realm):
        # FIXME pass a logger
        self.realm = realm
        self.verify = verify_hash
        self.hash = {}
        PasswordFileAuthentication.__init__(self, htpasswd)

    def load(self, filename):
        # FIXME use a logger
        self.hash = {}
        with open(filename, encoding='utf-8') as fd:
            for line in fd:
                line = line.split('#')[0].strip()
                if not line:
                    continue
                try:
                    u, h = line.split(':')[:2]
                except ValueError:
                    print("Warning: invalid password line in %s: %s"
                          % (filename, line), file=sys.stderr)
                    continue
                if h.startswith(('$apr1$', '{SHA}')) or self.verify:
                    self.hash[u] = h
                else:
                    print('Warning: cannot parse password for user "%s" '
                          'without the "crypt" module. Install the passlib '
                          'package from PyPI' % u, file=sys.stderr)

        if any(h.startswith('{SHA}') for h in self.hash.values()):
            print('Warning: %s contains unsupported unsalted SHA-1 password '
                  'hashes. Regenerate those entries with bcrypt.' % filename,
                  file=sys.stderr)

        if self.hash == {}:
            print("Warning: found no users in file:", filename,
                  file=sys.stderr)

    def test(self, user, password):
        self.check_reload()
        the_hash = self.hash.get(user)
        if the_hash is None:
            return False

        # Refuse unsalted SHA-1 even when a verifier is available.
        if the_hash.startswith('{SHA}'):
            return False

        # MD5
        if the_hash.startswith('$apr1$'):
            magic, salt = the_hash[1:].split('$')[:2]
            magic = '$' + magic + '$'
            return hmac.compare_digest(md5crypt(password, salt, magic),
                                       the_hash)

        # crypt compatible
        try:
            return self.verify(password, the_hash)
        except RuntimeError as e:
            print('Warning: cannot verify password for user "%s" (%s)' %
                  (user, exception_to_unicode(e)), file=sys.stderr)
            return False

    def do_auth(self, environ, start_response):
        header = environ.get('HTTP_AUTHORIZATION') or ''
        scheme, _, credentials = header.partition(' ')
        if scheme.lower() == 'basic' and credentials:
            try:
                decoded = b64decode(credentials.strip().encode('ascii'),
                                    validate=True).decode('utf-8')
            except (Base64Error, UnicodeError):
                pass
            else:
                user, separator, password = decoded.partition(':')
                if separator and self.test(user, password):
                    return user

        headers = [('WWW-Authenticate', 'Basic realm="%s"' % self.realm),
                   ('Content-Length', '0')]
        write = start_response('401 Unauthorized', headers)
        write(b'')


class DigestAuthentication(PasswordFileAuthentication):
    """A simple HTTP digest authentication implementation
    (:rfc:`2617`)."""

    NONCE_LIFETIME = 300

    def __init__(self, htdigest, realm):
        # FIXME pass a logger
        self._nonce_key = os.urandom(32)
        self._nonce_lock = threading.Lock()
        self._used_nonces = {}
        self._nonce_cleanup_at = 0
        self.realm = realm
        self.hash = {}
        PasswordFileAuthentication.__init__(self, htdigest)

    def load(self, filename):
        """Load account information from apache style htdigest files,
        only users from the specified realm are used
        """
        # FIXME use a logger
        self.hash = {}
        with open(filename, encoding='utf-8') as fd:
            for line in fd:
                line = line.split('#')[0].strip()
                if not line:
                    continue
                try:
                    u, r, a1 = line.split(':')[:3]
                except ValueError:
                    print("Warning: invalid digest line in %s: %s"
                          % (filename, line), file=sys.stderr)
                    continue
                if r == self.realm:
                    self.hash[u] = a1
        if self.hash == {}:
            print("Warning: found no users in realm:", self.realm,
                  file=sys.stderr)

    def parse_auth_header(self, authorization):
        values = {}
        for value in urllib.request.parse_http_list(authorization):
            n, sep, v = value.partition('=')
            n, v = n.strip(), v.strip()
            if not sep or not n or not v or n in values:
                return {}
            if v[0] == '"' and v[-1] == '"':
                values[n] = v[1:-1]
            else:
                values[n] = v
        return values

    def _new_nonce(self):
        payload = '%016x%s' % (int(monotonic()), hex_entropy())
        signature = hmac.digest(self._nonce_key, payload.encode('ascii'),
                                'sha256').hex()
        return payload + signature

    def _consume_nonce(self, nonce):
        if not re.fullmatch('[0-9a-f]{112}', nonce):
            return False
        payload, signature = nonce[:48], nonce[48:]
        expected = hmac.digest(self._nonce_key, payload.encode('ascii'),
                               'sha256').hex()
        if not hmac.compare_digest(signature, expected):
            return False

        issued = int(payload[:16], 16)
        with self._nonce_lock:
            now = int(monotonic())
            if not 0 <= now - issued < self.NONCE_LIFETIME:
                return False
            # Nonces issued in the same second expire together.
            if now >= self._nonce_cleanup_at:
                cutoff = now - self.NONCE_LIFETIME
                expired = [second for second in self._used_nonces
                           if second <= cutoff]
                for second in expired:
                    del self._used_nonces[second]
                self._nonce_cleanup_at = now + 1
            used = self._used_nonces.setdefault(issued, set())
            if nonce in used:
                return False
            used.add(nonce)
            return True

    def send_auth_request(self, environ, start_response, stale='false'):
        """Send a digest challenge to the browser."""
        nonce = self._new_nonce()
        headers = [('WWW-Authenticate',
                    'Digest realm="%s", nonce="%s", qop="auth", stale="%s"' %
                    (self.realm, nonce, stale)),
                   ('Content-Length', '0')]
        write = start_response('401 Unauthorized', headers)
        write(b'')

    @staticmethod
    def _matches_request_target(uri, environ):
        target = environ.get('trac.request_target')
        public_url = environ.get('trac.digest_public_url')
        try:
            target_url = (urllib.parse.urlsplit(target)
                          if target and not target.startswith('/') else None)
            uri_url = (urllib.parse.urlsplit(uri)
                       if not uri.startswith('/') else None)
        except ValueError:
            return False

        if target_url is not None and (
                target_url.scheme not in ('http', 'https') or
                not target_url.netloc or '#' in target):
            return False

        if uri_url is not None:
            origin = public_url or target_url
            if origin:
                scheme, host = origin.scheme, origin.netloc
            else:
                scheme = environ.get('wsgi.url_scheme')
                host = environ.get('HTTP_HOST')
            if (uri_url.scheme not in ('http', 'https') or
                    uri_url.scheme != scheme or not host or
                    uri_url.netloc.lower() != host.lower() or '#' in uri):
                return False
            path = uri_url.path or '/'
            uri = path + ('?' + uri_url.query if '?' in uri else '')

        prefix = public_url.path.rstrip('/') if public_url else ''
        if target is not None:
            if target_url is not None:
                path = target_url.path or '/'
                target = path + ('?' + target_url.query if '?' in target else '')
            return uri == prefix + target

        # External WSGI gateways may only expose the decoded path.
        path, _, query = uri.partition('?')
        if not path.startswith('/') or \
                (prefix and not path.startswith(prefix + '/')):
            return False
        path = path[len(prefix):]
        request_path = environ.get('SCRIPT_NAME', '') + \
                       environ.get('PATH_INFO', '')
        return (urllib.parse.unquote(path, 'iso-8859-1') == request_path and
                query == environ.get('QUERY_STRING', ''))

    def do_auth(self, environ, start_response):
        header = environ.get('HTTP_AUTHORIZATION')
        if not header or not header.startswith('Digest '):
            self.send_auth_request(environ, start_response)
            return None

        auth = self.parse_auth_header(header[7:])
        required_keys = ['username', 'realm', 'nonce', 'uri', 'response',
                         'nc', 'cnonce']
        if auth.get('qop') != 'auth' or \
                any(key not in auth for key in required_keys):
            self.send_auth_request(environ, start_response)
            return None
        # Unknown user?
        self.check_reload()
        if auth['username'] not in self.hash:
            self.send_auth_request(environ, start_response)
            return None

        if not self._matches_request_target(auth['uri'], environ):
            self.send_auth_request(environ, start_response)
            return None

        kd = lambda x: md5(b':'.join(v.encode('utf-8') for v in x)).hexdigest()
        a1 = self.hash[auth['username']]
        a2 = kd([environ['REQUEST_METHOD'], auth['uri']])
        # Is the response correct?
        correct = kd([a1, auth['nonce'], auth['nc'],
                      auth['cnonce'], auth['qop'], a2])
        response = auth['response']
        if not (response.isascii() and hmac.compare_digest(response, correct)):
            self.send_auth_request(environ, start_response)
            return None
        if not self._consume_nonce(auth['nonce']):
            self.send_auth_request(environ, start_response, stale='true')
            return None
        return auth['username']
