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
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

from trac.perm import PermissionSystem
from trac.search.web_ui import SearchModule, _EXCERPTS_ARG, _SEARCH_FORM_ARG
from trac.web.auth import SEARCH_EXCERPTS_COOKIE, SEARCH_FILTERS_COOKIE
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.ticket.model import Ticket
from trac.ticket.test import insert_ticket
from trac.ticket.web_ui import TicketModule
from trac.util import resource_filename
from trac.util.datefmt import datetime_now, utc
from trac.wiki.admin import WikiAdmin
from trac.wiki.web_ui import WikiModule
from trac.web.api import RequestDone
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
        self.assertIn('hidden="hidden"', rendered)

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
        self.assertIn('class="result-excerpt searchable"', rendered)
        self.assertNotIn('hidden="hidden"', rendered)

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
        self.assertNotIn('hidden="hidden"',
                         self._render_template(req, template, data))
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


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(SearchModuleTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
