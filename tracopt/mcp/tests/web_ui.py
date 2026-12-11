# Copyright (c) 2006-2026 update it, Inc.
# All rights reserved.
# This software is licensed as described in the file COPYING.

from datetime import datetime, timedelta
import io
import json
import unittest
from unittest.mock import patch

from trac.core import Component, implements
from trac.perm import IPermissionPolicy, PermissionSystem
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.ticket.test import insert_ticket
from trac.util.datefmt import utc
from trac.web.api import RequestDone
from trac.wiki.model import WikiPage
from trac.wiki.web_ui import WikiModule

from tracopt.mcp.service import ToolService
from tracopt.mcp.web_ui import TracMCPModule


class PrivateRows(Component):

    implements(IPermissionPolicy)

    def check_permission(self, action, username, resource, perm):
        if username != 'reader' or resource is None:
            return None
        if action == 'TICKET_VIEW':
            if resource.realm == 'ticket' and (resource.id == 2 or resource.version == 2):
                return False
            if resource.realm == 'comment' and resource.id == 3:
                return False
        if action == 'WIKI_VIEW' and resource.realm == 'wiki':
            if resource.id == 'PrivateWiki' or (
                    resource.id == 'PrivateRevision' and resource.version == 2):
                return False
        return None


class TracMCPTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True, enable=[PrivateRows,
                                                               TracMCPModule,
                                                               WikiModule,
                                                               'trac.*'])
        self.env.config.set('trac', 'base_url', 'https://trac.example.invalid/projects/a')
        self.env.config.set('trac', 'permission_policies',
                            'PrivateRows, DefaultPermissionPolicy')
        permissions = PermissionSystem(self.env)
        for user in ('reader', 'maintainer'):
            permissions.grant_permission(user, 'TICKET_VIEW')
            permissions.grant_permission(user, 'WIKI_VIEW')
        self.module = TracMCPModule(self.env)
        self.clock = datetime(2026, 1, 1, tzinfo=utc)

    def tearDown(self):
        self.env.reset_db()

    def _req(self, message=None, *, raw=None, user='reader',
             remote_user='reader', headers=None, scheme='https', method='POST'):
        raw = raw if raw is not None else json.dumps(
            message, ensure_ascii=False).encode('utf-8')
        req = MockRequest(self.env, authname=user, remote_user=remote_user,
                          method=method, path_info='/mcp')
        req.environ.update({'wsgi.url_scheme': scheme, 'wsgi.input': io.BytesIO(raw),
                            'CONTENT_LENGTH': str(len(raw)),
                            'CONTENT_TYPE': 'application/json',
                            'HTTP_ACCEPT': 'application/json, text/event-stream'})
        req.environ.update(headers or {})
        return req

    def _send(self, message=None, **kw):
        req = self._req(message, **kw)
        with self.assertRaises(RequestDone):
            self.module.process_request(req)
        data = req.response_sent.getvalue()
        return int(req.status_sent[0].split()[0]), json.loads(data) if data else None

    def _call(self, tool, params, **kw):
        code, result = self._send(dict(jsonrpc='2.0', id=1, method='tools/call',
                                       params=dict(name=tool, arguments=params)),
                                  **kw)
        self.assertEqual(200, code)
        return result['result']

    def _ticket(self, text, **fields):
        return insert_ticket(self.env, summary=text, description=text,
                             status='new', **fields)

    def _wiki(self, name, text):
        page = WikiPage(self.env, name)
        page.text = text
        page.save('maintainer', '')
        return page

    def test_default_disabled_and_only_matches_exact_path(self):
        req = self._req()
        self.assertFalse(self.module.match_request(req))
        self.env.config.set('trac-mcp', 'enabled', 'true')
        self.assertTrue(self.module.match_request(req))
        req.environ['PATH_INFO'] = '/wiki/mcp'
        self.assertFalse(self.module.match_request(req))

    def test_handshake_catalog_and_stateless_transport(self):
        message = dict(jsonrpc='2.0', id=1, method='initialize',
                       params=dict(protocolVersion='2025-06-18', capabilities={},
                                   clientInfo={'name': 'test', 'version': '1'}))
        code, response = self._send(message)
        self.assertEqual(200, code)
        self.assertEqual('2025-06-18', response['result']['protocolVersion'])
        self.assertEqual((202, None), self._send(
            dict(jsonrpc='2.0', method='notifications/initialized')))
        _, catalog = self._send(dict(jsonrpc='2.0', id=2, method='tools/list'))
        tools = catalog['result']['tools']
        self.assertEqual({'trac_search', 'trac_get_ticket', 'trac_list_ticket_comments',
                          'trac_get_wiki_page'}, {t['name'] for t in tools})
        self.assertTrue(all(t['annotations']['readOnlyHint'] for t in tools))
        self.assertEqual(405, self._send(method='GET')[0])
        self.assertEqual(405, self._send(method='DELETE')[0])

    def test_authentication_origin_https_and_sql_logging(self):
        request = dict(jsonrpc='2.0', id=1, method='tools/list')
        self.assertEqual(401, self._send(request, remote_user=None)[0])
        self.assertEqual(401, self._send(request, remote_user='maintainer')[0])
        self.assertEqual(401, self._send(request, user='anonymous',
                                         remote_user='anonymous')[0])
        self.assertEqual(403, self._send(request, scheme='http')[0])
        self.assertEqual(403, self._send(request, headers={
            'HTTP_ORIGIN': 'https://cross-origin.example.invalid'})[0])
        self.assertEqual(200, self._send(request, headers={
            'HTTP_ORIGIN': 'https://trac.example.invalid'})[0])
        self.env.config.set('trac', 'base_url',
                            'https://trac.example.invalid:443/projects/a')
        self.assertEqual(200, self._send(request, headers={
            'HTTP_ORIGIN': 'https://trac.example.invalid'})[0])
        self.assertEqual(403, self._send(request, headers={
            'HTTP_ORIGIN': 'https://trac.example.invalid:8443'})[0])
        self.env.config.set('trac', 'base_url',
                            'https://trac.example.invalid/projects/a')
        self.env.config.set('trac', 'debug_sql', 'true')
        self.assertEqual(503, self._send(request)[0])

    def test_invalid_base_url_port_returns_json_503(self):
        request = dict(jsonrpc='2.0', id=1, method='tools/list')
        for port in ('abc', '65536'):
            self.env.config.set('trac', 'base_url',
                                'https://trac.example.invalid:%s/projects/a'
                                % port)
            for headers in ({}, {'HTTP_ORIGIN': 'https://trac.example.invalid'}):
                with self.subTest(port=port, origin=headers):
                    status, response = self._send(request, headers=headers)
                    self.assertEqual(503, status)
                    self.assertEqual('MCP public URL is not configured.',
                                     response['error']['message'])

    def test_strict_input_and_transport_limits(self):
        self.assertEqual(400, self._send(raw=b'{"jsonrpc":"2.0","id":1,"id":2}')[0])
        self.assertEqual(400, self._send(raw=b'{"value":NaN}')[0])
        self.assertEqual(413, self._send(raw=b' ' * 32769)[0])
        self.assertEqual(411, self._send(raw=b'{}', headers={'CONTENT_LENGTH': ''})[0])
        self.assertEqual(415, self._send(raw=b'{}', headers={'CONTENT_TYPE': 'text/plain'})[0])
        self.assertEqual(400, self._send(raw=b'{}', headers={
            'QUERY_STRING': 'env=other'})[0])
        self.assertTrue(self._call('trac_get_ticket', {'ticket_id': True})['isError'])
        self.assertTrue(self._call('trac_get_wiki_page', {
            'name': 'WikiStart', 'env': 'other'})['isError'])
        with patch.object(self.module, '_slots', new=type('Busy', (), {
                'acquire': lambda self, **kw: False})()):
            self.assertEqual(429, self._send(
                dict(jsonrpc='2.0', id=1, method='tools/list'))[0])

    def test_ticket_permissions_indistinguishable_from_missing(self):
        allowed = self._ticket('visible')
        private = self._ticket('only for maintainer')
        denied = self._call('trac_get_ticket', {'ticket_id': private.id})
        self.assertEqual(denied, self._call('trac_get_ticket', {'ticket_id': 9999}))
        for user, ticket in (('reader', allowed), ('maintainer', private)):
            result = self._call('trac_get_ticket', {'ticket_id': ticket.id},
                                user=user, remote_user=user)['structuredContent']
            self.assertEqual(ticket.id, result['id'])
            self.assertIn('/projects/a/ticket/', result['url'])

    def test_wiki_gates_current_revision_and_does_not_render_body(self):
        self._wiki('PrivateWiki', '秘匿 wiki')
        self._wiki('PrivateRevision', 'version one')
        self._wiki('PrivateRevision', 'secret version two')
        self._wiki('PublicWiki', '{{{#!html\n<b>literal</b>\n}}}')
        denied = self._call('trac_get_wiki_page', {'name': 'MissingWiki'})
        for name in ('PrivateWiki', 'PrivateRevision'):
            self.assertEqual(denied, self._call('trac_get_wiki_page', {'name': name}))
        page = self._call('trac_get_wiki_page', {'name': 'PublicWiki'})['structuredContent']
        self.assertIn('#!html', page['body']['text'])
        self.assertIn('version=1', page['url'])

    def test_search_paginates_visible_results_only_including_japanese(self):
        first = self._ticket('検索語 One', component='component1')
        self._ticket('検索語 hidden')
        last = self._ticket('検索語 Three')
        self._wiki('PrivateWiki', '検索語')
        self._wiki('PublicWiki', '検索語 visible')
        args = {'query': '検索語', 'limit': 1}
        page = self._call('trac_search', args)['structuredContent']
        self.assertEqual([first.id], [x['id'] for x in page['items']])
        token = page['next_cursor']
        self.assertTrue(token)
        page = self._call('trac_search', dict(args, cursor=token))['structuredContent']
        self.assertEqual([last.id], [x['id'] for x in page['items']])
        page = self._call('trac_search', dict(args, cursor=page['next_cursor']))['structuredContent']
        self.assertEqual(['PublicWiki'], [x['name'] for x in page['items']])
        self.assertIsNone(page['next_cursor'])
        self.assertTrue(self._call('trac_search', dict(args, query='other',
                                                      cursor=token))['isError'])
        filtered = self._call('trac_search', {'query': '検索語',
                                             'resource_type': 'ticket',
                                             'component': 'component1'})
        self.assertEqual([first.id], [x['id'] for x in filtered['structuredContent']['items']])

    def test_no_cursor_if_only_denied_rows_remain(self):
        self._ticket('同じ名前 visible')
        self._ticket('同じ名前 hidden')
        result = self._call('trac_search', {'query': '同じ名前', 'limit': 1})
        self.assertIsNone(result['structuredContent']['next_cursor'])

    def test_comments_have_real_numbers_and_hide_version_and_comment_acl(self):
        ticket = self._ticket('ticket')
        for i, text in enumerate(('first', 'version-hidden', 'comment-hidden',
                                  None, 'fifth'), 1):
            if text is None:
                ticket['summary'] = 'field-only'
            ticket.save_changes('maintainer', text,
                                when=self.clock + timedelta(seconds=i))
        args = {'ticket_id': ticket.id, 'limit': 1}
        first = self._call('trac_list_ticket_comments', args)['structuredContent']
        self.assertEqual(1, first['items'][0]['number'])
        self.assertTrue(first['items'][0]['url'].endswith('#comment:1'))
        rest = self._call('trac_list_ticket_comments',
                          dict(args, cursor=first['next_cursor']))['structuredContent']
        self.assertEqual(5, rest['items'][0]['number'])
        self.assertIsNone(rest['next_cursor'])
        all_comments = self._call('trac_list_ticket_comments', {'ticket_id': ticket.id},
                                  user='maintainer', remote_user='maintainer')
        self.assertEqual([1, 2, 3, 5], [x['number']
                         for x in all_comments['structuredContent']['items']])

    def test_hidden_comment_does_not_advance_exposed_update_time_or_search(self):
        ticket = self._ticket('visible date')
        t1 = self.clock + timedelta(seconds=1)
        t2 = self.clock + timedelta(seconds=2)
        ticket.save_changes('maintainer', 'visible comment', when=t1)
        ticket.save_changes('maintainer', 'hidden-secret-term', when=t2)
        result = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        self.assertEqual(t1.isoformat(), result['structuredContent']['fields']['changetime'])
        self.assertEqual([], self._call('trac_search', {'query': 'hidden-secret-term'})
                         ['structuredContent']['items'])

    def test_visible_update_after_a_newer_change_is_deleted_between_batches(self):
        ticket = self._ticket('visible date')
        times = [self.clock + timedelta(seconds=n) for n in (1, 2, 3)]
        for when in times:
            ticket.save_changes('maintainer', 'comment', when=when)

        original_rows = ToolService._rows
        first_batch = True

        def rows(service, sql, args=()):
            nonlocal first_batch
            result = original_rows(service, sql, args)
            if first_batch:
                first_batch = False
                ticket.delete_change(cnum=3, when=times[-1] + timedelta(seconds=1))
            return result

        with patch('tracopt.mcp.service._BATCH_SIZE', 2), \
             patch.object(ToolService, '_rows', rows):
            result = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        fields = result['structuredContent']['fields']
        self.assertEqual(times[0].isoformat(), fields['changetime'])

    def test_long_body_and_page_have_bounded_responses(self):
        ticket = self._ticket('日本語' * 7000)
        self.env.config.set('trac-mcp', 'max_response_bytes', '16384')
        first = self._call('trac_get_ticket', {'ticket_id': ticket.id})
        first_body = first['structuredContent']['description']
        self.assertTrue(first_body['truncated'])
        self.assertLess(len(json.dumps(first, ensure_ascii=False).encode()), 16384)
        second = self._call('trac_get_ticket',
                            {'ticket_id': ticket.id, 'offset': first_body['next_offset']})
        self.assertTrue(second['structuredContent']['description']['text'])

    def test_comment_cursor_and_size_bounds_with_many_rows(self):
        ticket = self._ticket('large history')
        self.env.config.set('trac-mcp', 'max_response_bytes', '16384')
        for i in range(75):
            ticket.save_changes('maintainer', '日本語' * 1000,
                                when=self.clock + timedelta(seconds=i+1))
        args = {'ticket_id': ticket.id, 'limit': 100}
        result = self._call('trac_list_ticket_comments', args)
        self.assertLess(len(json.dumps(result, ensure_ascii=False).encode()), 16384)
        body = result['structuredContent']
        self.assertTrue(body['next_cursor'])
        self.assertTrue(body['items'][0]['body']['truncated'])
        following = self._call('trac_list_ticket_comments',
                               dict(args, cursor=body['next_cursor']))
        self.assertGreater(following['structuredContent']['items'][0]['number'],
                           body['items'][-1]['number'])
        self.assertTrue(self._call('trac_list_ticket_comments',
                                   dict(args, cursor=body['next_cursor']),
                                   user='maintainer', remote_user='maintainer')['isError'])

    def test_logs_do_not_contain_payloads(self):
        ticket = self._ticket('SECRET_BODY_123')
        self._call('trac_search', {'query': 'SECRET_KEYWORD_123'})
        self._call('trac_get_ticket', {'ticket_id': ticket.id})
        audit = ' '.join(message for _, message in self.env.log_messages)
        self.assertIn('tool=trac_get_ticket', audit)
        self.assertIn("user='reader'", audit)
        self.assertNotIn('SECRET_BODY_123', audit)
        self.assertNotIn('SECRET_KEYWORD_123', audit)


def test_suite():
    return makeSuite(TracMCPTestCase)
