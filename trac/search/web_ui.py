# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software
# Copyright (C) 2003-2004 Jonas Borgström <jonas@edgewall.com>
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

from heapq import nlargest
import hmac
import re
from urllib.parse import quote, unquote

from trac.config import IntOption, ListOption
from trac.core import *
from trac.perm import IPermissionRequestor
from trac.search.api import AnonymousSearchPolicy, ISearchSource
from trac.util import resource_filename
from trac.util.datefmt import format_datetime, user_time
from trac.util.html import Markup, escape, find_element, tag
from trac.util.presentation import Paginator
from trac.util.text import quote_query_string
from trac.util.translation import _
from trac.web.auth import SEARCH_EXCERPTS_COOKIE, SEARCH_FILTERS_COOKIE
from trac.web.api import HTTPBadRequest, IRequestHandler
from trac.web.chrome import (INavigationContributor, ITemplateProvider,
                             accesskey, add_link, add_notice, add_stylesheet,
                             add_warning, web_context)
from trac.wiki.api import IWikiSyntaxProvider
from trac.wiki.formatter import extract_link


_EXCERPTS_ARG = '__trac_search_excerpts'
_SEARCH_FORM_ARG = '__trac_search_form'


class SearchModule(Component):
    """Controller for the search sub-system"""

    implements(INavigationContributor, IPermissionRequestor, IRequestHandler,
               ITemplateProvider, IWikiSyntaxProvider)

    search_sources = ExtensionPoint(ISearchSource)

    RESULTS_PER_PAGE = 10

    min_query_length = IntOption('search', 'min_query_length', 3,
        """Minimum length of query string allowed when performing a search.
        """)

    default_disabled_filters = ListOption('search',
                                          'default_disabled_filters',
        doc="""Specifies which search filters should be disabled by
               default on the search page. This will also restrict the
               filters for the quick search function. The filter names
               defined by default components are: `wiki`, `ticket`,
               `milestone` and `changeset`.  For plugins, look for
               their implementation of the ISearchSource interface, in
               the `get_search_filters()` method, the first member of
               returned tuple. Once disabled, search filters can still
               be manually enabled by the user on the search page.
               """)

    # INavigationContributor methods

    def get_active_navigation_item(self, req):
        return 'search'

    def get_navigation_items(self, req):
        if 'SEARCH_VIEW' in req.perm:
            yield ('mainnav', 'search',
                   tag.a(_('Search'), href=req.href.search(),
                         accesskey=accesskey(req, 4)))

    # IPermissionRequestor methods

    def get_permission_actions(self):
        return ['SEARCH_VIEW']

    # IRequestHandler methods

    def match_request(self, req):
        return re.match(r'/search(?:/opensearch)?$', req.path_info) \
               is not None

    def process_request(self, req):
        req.perm.require('SEARCH_VIEW')

        if req.path_info == '/search/opensearch':
            return ('opensearch.xml', {},
                    {'content_type': 'application/opensearchdescription+xml'})

        policy = AnonymousSearchPolicy(self.env)
        restricted = policy.is_restricted(req)
        if restricted:
            query = req.args.getfirst('q')
            self._check_anonymous_limits(req, policy, query)
            allowed_filters = policy.allowed_filters()
            if not allowed_filters:
                add_warning(req, _("The search is not available without "
                                   "logging in."))
        else:
            query = req.args.get('q')
            allowed_filters = None
        sources = self.search_sources
        if restricted:
            sources = self._get_public_search_sources(sources, allowed_filters)
        available_filters = []
        filters_by_source = []
        for source in sources:
            source_filters = list(source.get_search_filters(req) or ())
            if restricted:
                source_filters = [f for f in source_filters
                                  if f[0] in allowed_filters]
                names = {f[0] for f in source_filters}
                filters_by_source.append((source, names))
            available_filters.extend(source_filters)
        available_filters.sort(key=lambda f: f[1].lower())

        preference_id = self._preference_id(req)
        if req.args.get(_SEARCH_FORM_ARG) == '1':
            form_args = {_SEARCH_FORM_ARG}
            if preference_id:
                show_excerpts = req.args.getbool(_EXCERPTS_ARG, False)
                self._set_preference_cookie(req, SEARCH_EXCERPTS_COOKIE,
                                            preference_id if show_excerpts
                                            else '')
                form_args.add(_EXCERPTS_ARG)
            # A reload or a return from login should never resubmit the form.
            search_args = [(name, value) for name, value in req.arg_list
                           if name not in form_args]
            req.redirect(req.href.search(search_args))

        filters = self._get_selected_filters(req, available_filters,
                                             preference_id,
                                             use_session=not restricted)
        data = self._prepare_data(req, query, available_filters, filters)
        data.update(
            show_excerpts=self._show_excerpts(req, preference_id),
            excerpt_arg=_EXCERPTS_ARG,
            search_form_arg=_SEARCH_FORM_ARG,
            excerpt_cookie=SEARCH_EXCERPTS_COOKIE,
            preference_id=preference_id,
            preference_secure=req.scheme == 'https' or self.env.secure_cookies,
            preference_lifetime=max(0, self.config.getint(
                'trac', 'auth_cookie_lifetime', 0)),
        )
        if query and not (restricted and not allowed_filters):
            noquickjump = req.args.getbool('noquickjump', False)
            if not restricted:
                data['quickjump'] = self._check_quickjump(req, noquickjump,
                                                          query)
            if query.startswith('!'):
                query = query[1:]

            terms = self._parse_query(req, query, restricted)
            if terms:
                if restricted:
                    sources = [source for source, names in filters_by_source
                               if names.intersection(filters)]
                results = self._do_search(req, terms, filters, restricted,
                                          sources)
                if results.num_items:
                    data.update(self._prepare_results(
                        req, filters, results,
                        carry_excerpts=not preference_id and
                                       data['show_excerpts']))
            if noquickjump and filters and not restricted:
                saved_filters = ','.join(filters)
                if preference_id and 'page' not in req.args:
                    self._set_preference_cookie(
                        req, SEARCH_FILTERS_COOKIE,
                        preference_id + ':' + quote(saved_filters, safe=''),
                        httponly=True)
                elif not preference_id:
                    # Anonymous users and authenticated users without a
                    # Trac login cookie (e.g. external authentication).
                    req.session['search.filters'] = saved_filters

        add_stylesheet(req, 'common/css/search.css')
        return 'search.html', data

    # ITemplateProvider methods

    def get_htdocs_dirs(self):
        return []

    def get_templates_dirs(self):
        return [resource_filename('trac.search', 'templates')]

    # IWikiSyntaxProvider methods

    def get_wiki_syntax(self):
        return []

    def get_link_resolvers(self):
        yield ('search', self._format_link)

    def _format_link(self, formatter, ns, target, label):
        path, query, fragment = formatter.split_link(target)
        if path:
            href = formatter.href.search(q=path)
            if query:
                href += '&' + quote_query_string(query[1:])
        else:
            href = formatter.href.search() + quote_query_string(query)
        href += fragment
        return tag.a(label, class_='search', href=href)

    # IRequestHandler helper methods

    def _preference_id(self, req):
        auth_cookie = req.incookie.get('trac_auth')
        if req.is_authenticated and auth_cookie and auth_cookie.value:
            # The browser needs a login-specific identifier for the excerpt
            # preference. Keep it distinct from the authentication token.
            scope = 'trac-search-preferences-v1:' + req.authname
            return hmac.digest(auth_cookie.value.encode('utf-8'),
                               scope.encode('utf-8'), 'sha256').hex()

    def _show_excerpts(self, req, preference_id):
        if preference_id:
            excerpts = req.incookie.get(SEARCH_EXCERPTS_COOKIE)
            return bool(excerpts and excerpts.value == preference_id)
        return req.args.getbool(_EXCERPTS_ARG, False)

    def _set_preference_cookie(self, req, name, value, *, httponly=False):
        req.outcookie[name] = value
        cookie = req.outcookie[name]
        cookie['path'] = req.href.search()
        cookie['samesite'] = 'Lax'
        if httponly:
            cookie['httponly'] = True
        if req.scheme == 'https' or self.env.secure_cookies:
            cookie['secure'] = True
        lifetime = self.config.getint('trac', 'auth_cookie_lifetime', 0)
        if not value:
            cookie['max-age'] = 0
        elif lifetime > 0:
            cookie['max-age'] = lifetime

    def _get_selected_filters(self, req, available_filters, preference_id,
                              use_session=True):
        """Return selected filters or the default filters if none was
        selected.
        """
        filters = [f[0] for f in available_filters if f[0] in req.args]
        if not filters:
            session_filters = None
            if preference_id:
                preference = req.incookie.get(SEARCH_FILTERS_COOKIE)
                if preference:
                    scope, _, saved = preference.value.partition(':')
                    if scope == preference_id:
                        session_filters = unquote(saved)
            elif use_session:
                session_filters = req.session.get('search.filters')
            if session_filters:
                available_filters_dict = dict([f[0:2]
                                               for f in available_filters])
                filters = [f for f in session_filters.split(',')
                           if f in available_filters_dict]
            if not filters:
                filters = [f[0] for f in available_filters
                           if f[0] not in self.default_disabled_filters and
                           (len(f) < 3 or len(f) > 2 and f[2])]
        return filters

    def _prepare_data(self, req, query, available_filters, filters):
        return {'filters': [{'name': f[0], 'label': f[1],
                             'active': f[0] in filters}
                            for f in available_filters],
                'query': query, 'quickjump': None, 'results': []}

    def _check_quickjump(self, req, noquickjump, kwd):
        """Look for search shortcuts"""
        # Source quickjump  FIXME: delegate to ISearchSource.search_quickjump
        quickjump_href = None
        if kwd[0] == '/':
            quickjump_href = req.href.browser(kwd)
            name = kwd
            description = _('Browse repository path %(path)s', path=kwd)
        else:
            context = web_context(req, 'search')
            link = find_element(extract_link(self.env, context, kwd), 'href')
            if link is not None:
                quickjump_href = link.attrib.get('href').unescape()
                name = link.children
                description = link.attrib.get('title', '')
        if quickjump_href:
            # Only automatically redirect to local quickjump links
            if not quickjump_href.startswith(req.base_path or '/'):
                noquickjump = True
            if noquickjump:
                return {'href': quickjump_href, 'name': tag.em(name),
                        'description': description}
            else:
                help_url = req.href.wiki('TracSearch') + '#Quicksearches'
                search_url = req.href.search([('q', kwd), ('noquickjump', 1)])
                # FIXME: use tag_
                add_notice(req, Markup(_(
                    'You arrived here through the <a href="%(help_url)s">'
                    'quick-jump</a> search feature. To instead search for the '
                    'term <strong>%(term)s</strong>, click <a '
                    'href="%(search_url)s">here</a>.',
                    help_url=escape(help_url), term=escape(kwd),
                    search_url=escape(search_url))))
                req.redirect(quickjump_href)

    def _get_search_terms(self, query):
        """Break apart a search query into its various search terms.

        Terms are grouped implicitly by word boundary, or explicitly by (single
        or double) quotes.
        """
        terms = []
        for term in re.split(r'''(".*?")|('.*?')|(\s+)''', query):
            if term is not None and term.strip():
                if term[0] == term[-1] and term[0] in "'\"":
                    term = term[1:-1]
                terms.append(term)
        return terms

    def _check_anonymous_limits(self, req, policy, query):
        """Refuse oversized requests of the public anonymous search with
        HTTP 400 before any search is performed.
        """
        if query and len(query) > policy.MAX_QUERY_LENGTH:
            raise HTTPBadRequest(_(
                "The search query is too long. It must be at most "
                "%(num)s characters.", num=policy.MAX_QUERY_LENGTH))
        if query and len([t for t in self._get_search_terms(query) if t]) \
                > policy.MAX_TERMS:
            raise HTTPBadRequest(_(
                "The search query has too many terms. It must have at most "
                "%(num)s terms.", num=policy.MAX_TERMS))
        if req.args.getint('page', 1, min=1) > policy.MAX_PAGE:
            raise HTTPBadRequest(_(
                "Only the first %(num)s pages of the results are available.",
                num=policy.MAX_PAGE))

    def _parse_query(self, req, query, restricted=False):
        """Parse query and refuse those which would result in a huge result set
        """
        terms = self._get_search_terms(query)
        if restricted:
            # Empty quoted terms match everything and are ignored.
            terms = [t for t in terms if t]
            if any(len(t) >= self.min_query_length for t in terms):
                return terms
        elif terms and (len(terms) > 1 or
                        len(terms[0]) >= self.min_query_length):
            return terms

        add_warning(req, _('Search query too short. '
                           'Query must be at least %(num)s characters long.',
                           num=self.min_query_length))

    @staticmethod
    def _get_public_search_sources(sources, allowed_filters):
        # Resolve the built-in classes here to avoid importing feature modules
        # while the search package is being initialized. Names on their own
        # do not identify the provider: a plugin can advertise the same name.
        from trac.ticket.roadmap import MilestoneModule
        from trac.ticket.web_ui import TicketModule
        from trac.versioncontrol.web_ui.changeset import ChangesetModule
        from trac.wiki.web_ui import WikiModule

        source_types = {'wiki': WikiModule, 'ticket': TicketModule,
                        'milestone': MilestoneModule,
                        'changeset': ChangesetModule}
        allowed_types = {source_types[name] for name in allowed_filters}
        return [source for source in sources if type(source) in allowed_types]

    def _do_search(self, req, terms, filters, restricted, sources):
        count = 0

        def iter_results():
            nonlocal count
            for source in sources:
                for result in source.get_search_results(req, terms, filters) \
                        or ():
                    count += 1
                    yield result

        size = self.RESULTS_PER_PAGE
        page = req.args.getint('page', 1, min=1)
        results = nlargest(page * size, iter_results(), key=lambda r: r[2])
        if restricted:
            count = min(count, AnonymousSearchPolicy.MAX_PAGE * size)
        if count and (page - 1) * size >= count:
            add_warning(req, _("Page %(page)s is out of range.", page=page))
            page = 1
        start = (page - 1) * size
        return Paginator(results[start:start + size], page - 1, size, count)

    def _prepare_results(self, req, filters, results, carry_excerpts):
        page = results.page + 1

        for idx, result in enumerate(results):
            results[idx] = {'href': result[0], 'title': result[1],
                            'date': user_time(req, format_datetime, result[2]),
                            'author': result[3], 'excerpt': result[4]}

        search_args = [('q', req.args.get('q')), ('noquickjump', '1')]
        search_args.extend((filter_, 'on') for filter_ in filters)
        if carry_excerpts:
            search_args.append((_EXCERPTS_ARG, 'on'))

        pagedata = []
        shown_pages = results.get_shown_pages(21)
        for shown_page in shown_pages:
            page_href = req.href.search(search_args, page=shown_page)
            pagedata.append([page_href, None, str(shown_page),
                             _("Page %(num)d", num=shown_page)])

        fields = ['href', 'class', 'string', 'title']
        results.shown_pages = [dict(zip(fields, p)) for p in pagedata]

        results.current_page = {'href': None, 'class': 'current',
                                'string': str(results.page + 1),
                                'title': None}

        if results.has_next_page:
            next_href = req.href.search(search_args, page=page + 1)
            add_link(req, 'next', next_href, _('Next Page'))

        if results.has_previous_page:
            prev_href = req.href.search(search_args, page=page - 1)
            add_link(req, 'prev', prev_href, _('Previous Page'))

        page_href = req.href.search(search_args)
        return {'results': results, 'page_href': page_href}
