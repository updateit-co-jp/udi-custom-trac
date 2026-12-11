# -*- coding: utf-8 -*-
#
# Copyright (C) 2015-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import os
import shutil
import unittest
from tempfile import mkdtemp
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

from trac.attachment import Attachment
from trac.config import ConfigurationError
from trac.perm import PermissionSystem
from trac.search.api import AnonymousSearchPolicy
from trac.search.web_ui import SearchModule, _EXCERPTS_ARG, _SEARCH_FORM_ARG
from trac.web.auth import SEARCH_EXCERPTS_COOKIE, SEARCH_FILTERS_COOKIE
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.ticket.model import Ticket
from trac.ticket.test import insert_ticket
from trac.ticket.web_ui import TicketModule
from trac.util import resource_filename
from trac.util.datefmt import datetime_now, utc
from trac.wiki.admin import WikiAdmin
from trac.wiki.model import WikiPage
from trac.wiki.web_ui import WikiModule
from trac.web.api import HTTPBadRequest, RequestDone
from trac.web.chrome import Chrome


class SearchModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.search_module = SearchModule(self.env)
        self.chrome = Chrome(self.env)
        pages_dir = resource_filename('trac.wiki', 'default-pages')
        for page_name in ('WikiStart', 'TracModWSGI'):
            page = os.path.join(pages_dir, page_name)
            WikiAdmin(self.env).import_page(page, page_name)

    def tearDown(self):
        self.env.reset_db()

    def _insert_ticket(self, **kw):
        """Helper for inserting a ticket into the database"""
        return insert_ticket(self.env, **kw)

    def _process_request(self, req):
        self.assertEqual(True, self.search_module.match_request(req))
        return self.search_module.process_request(req)

    def _render_template(self, req, template, data):
        rendered = self.chrome.render_template(req, template, data,
                                               {'iterable': False,
                                                'fragment': False})
        return rendered.decode('utf-8')

    def test_process_request_page_in_range(self):
        for _ in range(21):
            self._insert_ticket(summary="Trac")
        req = MockRequest(self.env, path_info='/search',
                          args={'page': '3', 'q': 'Trac', 'ticket': 'on'})

        data = self._process_request(req)[1]

        self.assertEqual([], req.chrome['warnings'])
        self.assertEqual(2, data['results'].page)

    def test_process_request_page_out_of_range(self):
        """Out of range value for page defaults to page 1."""
        for _ in range(20):
            self._insert_ticket(summary="Trac")
        req = MockRequest(self.env, path_info='/search',
                          args={'page': '3', 'q': 'Trac', 'ticket': 'on'})

        data = self._process_request(req)[1]

        self.assertIn("Page 3 is out of range.", req.chrome['warnings'])
        self.assertEqual(0, data['results'].page)

    def test_results(self):
        for _ in range(21):
            self._insert_ticket(summary="Trac")
        req = MockRequest(self.env, path_info='/search',
                          args={'page': '2', 'q': 'Trac', 'ticket': 'on'})

        data = self._process_request(req)[1]
        results = data['results']

        self.assertIn({'href': '/trac.cgi/search?q=Trac&noquickjump=1&'
                               'ticket=on&page=2',
                       'class': None, 'string': '2', 'title': 'Page 2'},
                      results.shown_pages)
        self.assertEqual(3, len(results.shown_pages))

        self.assertTrue(results.has_next_page)
        self.assertIn({'href': '/trac.cgi/search?q=Trac&noquickjump=1&'
                               'ticket=on&page=3',
                       'title': 'Next Page', 'type': None, 'class': None},
                      req.chrome['links']['next'])
        self.assertTrue(results.has_previous_page)
        self.assertIn({'href': '/trac.cgi/search?q=Trac&noquickjump=1&'
                               'ticket=on&page=1',
                       'title': 'Previous Page', 'type': None, 'class': None},
                      req.chrome['links']['prev'])

    def test_preferences_belong_to_the_active_login(self):
        permissions = PermissionSystem(self.env)
        for action in ('SEARCH_VIEW', 'TICKET_VIEW', 'WIKI_VIEW'):
            permissions.grant_permission('anonymous', action)

        def request(cookie, authname='user', **args):
            return MockRequest(self.env, path_info='/search',
                               authname=authname, cookie=cookie, args=args)

        def selected(data):
            return {f['name'] for f in data['filters'] if f['active']}

        self._insert_ticket(summary='Sample ticket',
                            description='Searchable sample text')
        req = request('trac_auth=first', q='sample', noquickjump=1, ticket='on')
        template, data = self._process_request(req)
        self.assertEqual({'ticket'}, selected(data))
        self.assertFalse(data['show_excerpts'])
        rendered = self._render_template(req, template, data)
        self.assertRegex(rendered, r'<div class="result-excerpt searchable"'
                                   r'\s+hidden="hidden">')

        filters = req.outcookie[SEARCH_FILTERS_COOKIE]
        self.assertEqual('/trac.cgi/search', filters['path'])
        self.assertTrue(filters['httponly'])
        preferences = '%s=%s; %s=%s' % (SEARCH_FILTERS_COOKIE, filters.value,
                                        SEARCH_EXCERPTS_COOKIE, data['preference_id'])

        req = request('trac_auth=first; ' + preferences, q='sample')
        template, data = self._process_request(req)
        self.assertEqual({'ticket'}, selected(data))
        self.assertTrue(data['show_excerpts'])
        rendered = self._render_template(req, template, data)
        self.assertRegex(rendered, r'<div class="result-excerpt searchable"'
                                   r'\s*>')

        req = request('trac_auth=first; ' + preferences, q='sample', page=2,
                      wiki='on', noquickjump=1)
        self.assertEqual({'wiki'}, selected(self._process_request(req)[1]))
        self.assertNotIn(SEARCH_FILTERS_COOKIE, req.outcookie)

        for authname, cookie in [('user', 'trac_auth=second; ' + preferences),
                                 ('anonymous', preferences)]:
            with self.subTest(authname=authname):
                data = self._process_request(request(cookie, authname))[1]
                self.assertIn('wiki', selected(data))
                self.assertFalse(data['show_excerpts'])

    def test_excerpts_argument_without_javascript(self):
        permissions = PermissionSystem(self.env)
        for action in ('SEARCH_VIEW', 'TICKET_VIEW'):
            permissions.grant_permission('anonymous', action)
        self._insert_ticket(summary='Sample ticket',
                            description='Searchable sample text')
        args = {'q': 'sample', 'noquickjump': 1, 'ticket': 'on',
                _EXCERPTS_ARG: 'on', _SEARCH_FORM_ARG: '1'}
        req = MockRequest(self.env, path_info='/search', args=args)
        self.assertRaises(RequestDone, self._process_request, req)
        args = parse_qsl(urlsplit(req.headers_sent['Location']).query)
        self.assertNotIn((_SEARCH_FORM_ARG, '1'), args)
        req = MockRequest(self.env, path_info='/search', arg_list=args)
        template, data = self._process_request(req)
        self.assertTrue(data['show_excerpts'])
        rendered = self._render_template(req, template, data)
        self.assertRegex(rendered, r'<div class="result-excerpt searchable"'
                                   r'\s*>')
        self.assertIn(_EXCERPTS_ARG + '=on', data['page_href'])

    def test_signed_in_excerpt_form_saves_both_on_and_off(self):
        for action in ('SEARCH_VIEW', 'TICKET_VIEW'):
            PermissionSystem(self.env).grant_permission('anonymous', action)
        for _ in range(12):
            self._insert_ticket(summary='Sample ticket', description='sample')

        def request(args, cookie='trac_auth=first'):
            return MockRequest(self.env, path_info='/search', authname='user',
                               arg_list=args, cookie=cookie)

        search_args = [('q', 'sample'), ('noquickjump', '1'), ('ticket', 'on')]
        form_args = search_args + [(_SEARCH_FORM_ARG, '1')]
        cookie = 'trac_auth=first'
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                args = form_args + ([(_EXCERPTS_ARG, 'on')] if enabled else [])
                req = request(args, cookie)
                self.assertRaises(RequestDone, self._process_request, req)
                redirected_url = req.headers_sent['Location']
                redirected = parse_qsl(urlsplit(redirected_url).query)
                self.assertEqual(search_args, redirected)
                excerpt_cookie = req.outcookie[SEARCH_EXCERPTS_COOKIE]
                self.assertEqual(enabled, bool(excerpt_cookie.value))
                self.assertEqual('' if enabled else 0, excerpt_cookie['max-age'])
                cookie = (f'trac_auth=first; {SEARCH_EXCERPTS_COOKIE}='
                          f'{excerpt_cookie.value}')
                req = request(redirected, cookie)
                self.assertEqual(enabled,
                                 self._process_request(req)[1]['show_excerpts'])
                next_url = req.chrome['links']['next'][0]['href']
                paging = parse_qsl(urlsplit(next_url).query)
                self.assertNotIn(_EXCERPTS_ARG, dict(paging))
                data = self._process_request(request(paging))[1]
                self.assertFalse(data['show_excerpts'])

    def test_plugin_filter_named_excerpts_keeps_its_own_argument(self):
        source = Mock()
        source.get_search_filters.return_value = [('excerpts', 'Plugin excerpts')]
        now = datetime_now(utc)
        source.get_search_results.return_value = [
            ('/result/%d' % i, 'Sample', now, '', 'Excerpt')
            for i in range(12)]
        args = {'q': 'sample', 'excerpts': 'on', _EXCERPTS_ARG: 'on'}
        with patch.object(SearchModule, 'search_sources', [source]):
            req = MockRequest(self.env, path_info='/search', args=args)
            data = self._process_request(req)[1]
            self.assertTrue(data['filters'][0]['active'])
            self.assertTrue(data['show_excerpts'])
            next_url = req.chrome['links']['next'][0]['href']
            paging = parse_qsl(urlsplit(next_url).query)
            self.assertEqual(1, paging.count(('excerpts', 'on')))
            self.assertIn((_EXCERPTS_ARG, 'on'), paging)
            req = MockRequest(self.env, path_info='/search', arg_list=paging)
            self.assertTrue(self._process_request(req)[1]['show_excerpts'])

    def test_filters_saved_in_session_without_login_cookie(self):
        # Authenticated by an external mechanism: no trac_auth cookie
        for action in ('SEARCH_VIEW', 'TICKET_VIEW'):
            PermissionSystem(self.env).grant_permission('anonymous', action)
        req = MockRequest(self.env, path_info='/search', authname='user',
                          args={'q': 'sample', 'noquickjump': 1,
                                'ticket': 'on'})
        self._process_request(req)
        self.assertEqual('ticket', req.session['search.filters'])
        req = MockRequest(self.env, path_info='/search', authname='user',
                          args={'q': 'sample'})
        req.session['search.filters'] = 'ticket'
        data = self._process_request(req)[1]
        self.assertEqual({'ticket'}, {f['name'] for f in data['filters']
                                      if f['active']})

    def test_stale_filter_preferences_fall_back_to_defaults(self):
        available = [('wiki', 'Wiki'), ('ticket', 'Tickets'),
                     ('extra', 'Extra', False)]
        self.env.config.set('search', 'default_disabled_filters', 'ticket')
        for with_cookie in (False, True):
            for saved, expected in (('removed', ['wiki']),
                                    ('removed,ticket', ['ticket'])):
                with self.subTest(with_cookie=with_cookie, saved=saved):
                    req = MockRequest(self.env, path_info='/search',
                                      authname='user')
                    if with_cookie:
                        req.incookie['trac_auth'] = 'login'
                    preference_id = self.search_module._preference_id(req)
                    if with_cookie:
                        req.incookie[SEARCH_FILTERS_COOKIE] = (
                            preference_id + ':' + saved)
                    else:
                        req.session['search.filters'] = saved
                    selected = self.search_module._get_selected_filters(
                        req, available, preference_id)
                    self.assertEqual(expected, selected)

    def test_camelcase_quickjump(self):
        """CamelCase word does quick-jump."""
        req = MockRequest(self.env, path_info='/search',
                          args={'q': 'WikiStart'})

        self.assertRaises(RequestDone,
                          self._process_request, req)

        self.assertEqual('http://example.org/trac.cgi/wiki/WikiStart',
                         req.headers_sent['Location'])
        self.assertIn("You arrived here through", req.chrome['notices'][0])
        self.assertIn('<a href="/trac.cgi/search?'
                      'q=WikiStart&amp;noquickjump=1">here</a>',
                      req.chrome['notices'][0])

    def test_non_camelcase_no_quickjump(self):
        """Non-CamelCase word does not quick-jump."""
        req = MockRequest(self.env, path_info='/search',
                          args={'q': 'TracModWSGI'})

        data = self._process_request(req)[1]

        results = list(data['results'])
        self.assertIsNone(data['quickjump'])
        self.assertEqual('TracModWSGI', data['query'])
        self.assertEqual(1, len(results))
        self.assertEqual('/trac.cgi/wiki/TracModWSGI', results[0]['href'])
        self.assertEqual([], req.chrome['notices'])

    def test_rendering_noquickjump_unicode_error(self):
        """Test for regression of https://trac.edgewall.org/ticket/13212
        """
        def do_render(query):
            req = MockRequest(self.env, path_info='/search',
                              args={'q': query, 'noquickjump': '1'})
            template, data = self._process_request(req)
            return self._render_template(req, template, data)

        self.assertIn('<a href="/trac.cgi/query?id=1-2">Quickjump to <em>'
                      'ticket:1,\u200b2</em></a>', do_render('ticket:1,2'))
        self.assertIn('<a href="mailto:blah@example.org">Quickjump to <em>'
                      '<span class="icon">\u200b</span>blah@example.org'
                      '</em></a>', do_render('blah@example.org'))

    def test_quickjump_location_not_escape(self):
        req = MockRequest(self.env, path_info='/search',
                          args={'q': 'wiki:WikiStart@1?action=diff'})

        self.assertRaises(RequestDone,
                          self._process_request, req)

        self.assertEqual(
            'http://example.org/trac.cgi/wiki/WikiStart?version=1&action=diff',
            req.headers_sent['Location'])
        self.assertIn('<a href="/trac.cgi/search?q='
                      'wiki%3AWikiStart%401%3Faction%3Ddiff'
                      '&amp;noquickjump=1">here</a>',
                      req.chrome['notices'][0])


class AnonymousSearchTestCase(unittest.TestCase):
    """Tests for `[search] anonymous_search_mode = public`."""

    def setUp(self):
        self.env = EnvironmentStub(enable=['trac.*'])
        self.env.path = mkdtemp(dir=os.environ.get('TMPDIR'))
        self.env.config.set('ticket-custom', 'cf', 'text')
        self.env.config.set('search', 'anonymous_search_mode', 'public')
        self.env.config.set('search', 'anonymous_search_filters',
                            'wiki, ticket')
        self.search_module = SearchModule(self.env)
        for action in ('SEARCH_VIEW', 'TICKET_VIEW', 'WIKI_VIEW',
                       'MILESTONE_VIEW',
                       'CHANGESET_VIEW'):
            PermissionSystem(self.env).grant_permission('anonymous', action)
        wp = WikiPage(self.env, 'PublicPage')
        wp.text = 'zebra in wiki'
        wp.save('author', 'comment')

    def tearDown(self):
        self.env.reset_db()
        shutil.rmtree(self.env.path, ignore_errors=True)

    def _ticket(self, **kw):
        kw.setdefault('summary', 'zebra summary')
        status = kw.pop('status', None)
        resolution = kw.pop('resolution', None)
        t = insert_ticket(self.env, **kw)
        if status:
            t['status'] = status
            t['resolution'] = resolution
            t.save_changes('author', None)
        return t

    def _search(self, q='zebra', authname='anonymous', filters=('ticket',),
                **args):
        args = dict(args, q=q, noquickjump='1')
        args.update((f, 'on') for f in filters)
        req = MockRequest(self.env, path_info='/search', authname=authname,
                          args=args)
        data = self.search_module.process_request(req)[1]
        return req, data, [r['href'] for r in data['results']]

    def _tid_href(self, t):
        return '/trac.cgi/ticket/%d' % t.id

    def test_legacy_is_unrestricted(self):
        self.env.config.set('search', 'anonymous_search_mode', 'legacy')
        self.env.config.set('search', 'anonymous_ticket_excluded_statuses',
                            'closed')
        t = self._ticket(status='closed', resolution='fixed')
        self.assertIn(self._tid_href(t), self._search()[2])
        req, data, _ = self._search('ab', filters=('wiki',))  # 1 term, <3
        self.assertEqual([], data['results'])

    def test_default_mode_is_legacy(self):
        self.env.config.remove('search', 'anonymous_search_mode')
        req = MockRequest(self.env, path_info='/search')
        self.assertFalse(AnonymousSearchPolicy(self.env).is_restricted(req))

    def test_excluded_statuses_and_resolutions(self):
        open_t = self._ticket()
        closed = self._ticket(status='closed', resolution='fixed')
        dup = self._ticket(status='closed', resolution='duplicate')
        wontfix = self._ticket(status='closed', resolution='wontfix')
        custom = self._ticket(status='testing')
        cases = [
            ('', '', {open_t, closed, dup, wontfix, custom}),
            ('closed', '', {open_t, custom}),
            ('', 'duplicate', {open_t, closed, wontfix, custom}),
            ('closed', 'duplicate', {open_t, custom}),
            ('testing', 'duplicate', {open_t, closed, wontfix}),
        ]
        for statuses, resolutions, expected in cases:
            with self.subTest(statuses=statuses, resolutions=resolutions):
                self.env.config.set('search',
                                    'anonymous_ticket_excluded_statuses',
                                    statuses)
                self.env.config.set('search',
                                    'anonymous_ticket_excluded_resolutions',
                                    resolutions)
                _, data, hrefs = self._search()
                self.assertEqual({self._tid_href(t) for t in expected},
                                 set(hrefs))
                self.assertEqual(len(expected), data['results'].num_items)

    def test_empty_resolution_is_kept(self):
        self.env.config.set('search', 'anonymous_ticket_excluded_resolutions',
                            'duplicate')
        t = self._ticket()
        with self.env.db_transaction as db:
            db("UPDATE ticket SET resolution=NULL WHERE id=%s", (t.id,))
        self.assertIn(self._tid_href(t), self._search()[2])
        with self.env.db_transaction as db:
            db("UPDATE ticket SET resolution='' WHERE id=%s", (t.id,))
        self.assertIn(self._tid_href(t), self._search()[2])

    def test_exclusion_applies_to_every_matching_field(self):
        self.env.config.set('search', 'anonymous_ticket_excluded_statuses',
                            'closed')
        by_comment = self._ticket(summary='x1', status='closed',
                                  resolution='fixed')
        by_comment.save_changes('author', 'a zebra comment')
        by_custom = self._ticket(summary='x2', cf='zebra', status='closed',
                                 resolution='fixed')
        by_desc = self._ticket(summary='x3', description='zebra',
                               status='closed', resolution='fixed')
        visible = self._ticket(summary='x4', description='zebra')
        _, data, hrefs = self._search()
        self.assertEqual([self._tid_href(visible)], hrefs)
        self.assertEqual(1, data['results'].num_items)

    def test_exclusion_applies_to_attachments(self):
        self.env.config.set('search', 'anonymous_ticket_excluded_statuses',
                            'closed')
        closed = self._ticket(summary='c', status='closed',
                              resolution='fixed')
        opened = self._ticket(summary='o')
        for t in (closed, opened):
            att = Attachment(self.env, 'ticket', t.id)
            att.description = 'zebra'
            att.insert('zebra.txt', BytesIO(b'x'), 1)
        _, _, hrefs = self._search(filters=('ticket',))
        self.assertEqual(['/trac.cgi/attachment/ticket/%d/zebra.txt'
                          % opened.id], hrefs)
        # Logged in users still find both
        _, _, hrefs = self._search(authname='user', filters=('ticket',))
        self.assertEqual(2, len(hrefs))

    def test_logged_in_users_are_not_restricted(self):
        self.env.config.set('search', 'anonymous_ticket_excluded_statuses',
                            'closed')
        t = self._ticket(status='closed', resolution='fixed')
        self.assertNotIn(self._tid_href(t), self._search()[2])
        self.assertIn(self._tid_href(t),
                      self._search(authname='user')[2])
        _, data, _ = self._search(authname='user', filters=('milestone',))
        self.assertIn('milestone',
                      {f['name'] for f in data['filters']})

    def test_filters_are_limited_to_the_allowed_list(self):
        _, data, _ = self._search()
        self.assertEqual({'wiki', 'ticket'},
                         {f['name'] for f in data['filters']})
        # URL filter outside of the list is ignored
        _, data, hrefs = self._search(filters=('milestone', 'changeset'))
        self.assertEqual({'wiki', 'ticket'},
                         {f['name'] for f in data['filters'] if f['active']})
        self.assertEqual(['/trac.cgi/wiki/PublicPage'], hrefs)

    def test_public_calls_only_selected_builtin_sources(self):
        wiki = WikiModule(self.env)
        ticket = TicketModule(self.env)
        plugin = Mock()
        plugin.get_search_filters.return_value = [('wiki', 'Plugin Wiki')]
        plugin.get_search_results.return_value = []
        with (
            patch.object(SearchModule, 'search_sources', [wiki, ticket, plugin]),
            patch.object(ticket, 'get_search_results',
                         wraps=ticket.get_search_results) as ticket_results,
        ):
            _, data, hrefs = self._search(filters=('wiki',))
            self.assertEqual(['/trac.cgi/wiki/PublicPage'], hrefs)
            self.assertNotIn('Plugin Wiki', {f['label'] for f in data['filters']})
            ticket_results.assert_not_called()
            plugin.get_search_filters.assert_not_called()
            plugin.get_search_results.assert_not_called()

            self._search(authname='user', filters=('wiki',))
            plugin.get_search_filters.assert_called_once()
            plugin.get_search_results.assert_called_once()

            plugin.reset_mock()
            self.env.config.set('search', 'anonymous_search_mode', 'legacy')
            self._search(filters=('wiki',))
            plugin.get_search_filters.assert_called_once()
            plugin.get_search_results.assert_called_once()

    def test_individual_permission_is_kept(self):
        PermissionSystem(self.env).revoke_permission('anonymous',
                                                     'TICKET_VIEW')
        self._ticket()
        _, data, hrefs = self._search(filters=('ticket', 'wiki'))
        self.assertEqual({'wiki'}, {f['name'] for f in data['filters']})
        self.assertEqual(['/trac.cgi/wiki/PublicPage'], hrefs)

    def test_empty_allowed_list_does_not_search(self):
        self.env.config.set('search', 'anonymous_search_filters', '')
        self._ticket()
        req, data, hrefs = self._search()
        self.assertEqual([], hrefs)
        self.assertEqual(1, len(req.chrome['warnings']))

    def test_unknown_allowed_filter_is_a_configuration_error(self):
        self.env.config.set('search', 'anonymous_search_filters',
                            'wiki, unknown')
        self.assertRaises(ConfigurationError, self._search)

    def test_invalid_mode_is_a_configuration_error(self):
        self.env.config.set('search', 'anonymous_search_mode', 'open')
        self.assertRaises(ConfigurationError, self._search)

    def test_quickjump_is_disabled(self):
        req = MockRequest(self.env, path_info='/search',
                          args={'q': 'PublicPage'})
        data = self.search_module.process_request(req)[1]
        self.assertIsNone(data['quickjump'])
        self.assertEqual(['/trac.cgi/wiki/PublicPage'],
                         [r['href'] for r in data['results']])

    def test_filters_are_not_saved_in_session(self):
        req, _, _ = self._search()
        self.assertNotIn('search.filters', req.session)
        req = MockRequest(self.env, path_info='/search', args={'q': 'zebra'})
        req.session['search.filters'] = 'ticket'
        data = self.search_module.process_request(req)[1]
        self.assertEqual({'wiki', 'ticket'},
                         {f['name'] for f in data['filters'] if f['active']})

    def test_query_limits(self):
        ok = ('a' * 256)
        self._search(ok)
        with self.assertRaises(HTTPBadRequest):
            self._search(ok + 'a')
        self._search(' '.join(['abc'] * 8))
        with self.assertRaises(HTTPBadRequest):
            self._search(' '.join(['abc'] * 9))
        # empty quoted terms are not counted
        self._search(' '.join(['abc'] * 8) + ' ""')

    def test_short_or_empty_terms_warn(self):
        for q in ('ab', '"" ""', 'ab cd'):
            with self.subTest(q=q):
                req, data, hrefs = self._search(q)
                self.assertEqual([], hrefs)
                self.assertEqual(1, len(req.chrome['warnings']))

    def test_empty_quoted_term_is_ignored(self):
        _, _, hrefs = self._search('zebra ""', filters=('wiki',))
        self.assertEqual(['/trac.cgi/wiki/PublicPage'], hrefs)

    def test_repeated_q_argument(self):
        req = MockRequest(self.env, path_info='/search',
                          args={'q': ['zebra', 'zzzz'], 'wiki': 'on'})
        data = self.search_module.process_request(req)[1]
        self.assertEqual('zebra', data['query'])

    def test_page_limit_and_result_cap(self):
        for i in range(105):
            self._ticket(summary='zebra %d' % i)
        _, data, hrefs = self._search(page='10')
        self.assertEqual(10, len(hrefs))
        self.assertEqual(100, data['results'].num_items)
        self.assertFalse(data['results'].has_next_page)
        self._search(page='1')
        with self.assertRaises(HTTPBadRequest):
            self._search(page='11')
        # not limited for logged in users
        _, data, _ = self._search(authname='user', page='11')
        self.assertEqual(105, data['results'].num_items)

    def test_opensearch_is_available(self):
        req = MockRequest(self.env, path_info='/search/opensearch')
        self.assertEqual('opensearch.xml',
                         self.search_module.process_request(req)[0])


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(SearchModuleTestCase))
    suite.addTest(makeSuite(AnonymousSearchTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
