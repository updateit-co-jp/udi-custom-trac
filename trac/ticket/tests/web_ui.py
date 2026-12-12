# -*- coding: utf-8 -*-
#
# Copyright (C) 2014-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

from datetime import datetime, timedelta
import io
import json
from pathlib import Path
from tempfile import mkdtemp
import unittest
from unittest.mock import patch

from trac.attachment import Attachment
from trac.core import Component, TracError, implements
from trac.mimeview.api import get_pygments_renderer
from trac.notification.api import NotificationSystem
from trac.perm import PermissionCache, PermissionError, PermissionSystem
from trac.resource import Resource, ResourceNotFound
from trac.test import EnvironmentStub, Mock, MockRequest, makeSuite
from trac.ticket.api import (ITicketActionController, ITicketManipulator,
                             TicketSystem)
from trac.ticket.default_workflow import ConfigurableTicketWorkflow
from trac.ticket.model import Milestone, Ticket, Version
from trac.ticket.test import insert_ticket
from trac.ticket.web_ui import DefaultTicketPolicy, TicketModule
from trac.util.datefmt import (datetime_now, format_date, format_datetime,
                               timezone, to_utimestamp, user_time, utc)
from trac.util.html import HTMLTransform
from trac.web.api import HTTPBadRequest, RequestDone
from trac.web.chrome import Chrome, web_context
from trac.web.main import RequestDispatcher
from trac.wiki.formatter import format_to_html
from trac.wiki.markdown_convert import markdown_to_wiki, wiki_to_markdown
from trac.wiki.model import WikiPage
from tracopt.perm.config_perm_provider import ExtraPermissionsProvider


class TicketModuleTestCase(unittest.TestCase):

    mock_components = None
    mock_ticket_operation = None
    mock_ticket_manipulator = None

    @classmethod
    def setUpClass(cls):

        class MockTicketOperation(Component):

            implements(ITicketActionController)

            def __init__(self):
                self.side_effect_count = 0

            def get_ticket_actions(self, req, ticket):
                return [(0, 'mock')]

            def get_all_status(self):
                return []

            def render_ticket_action_control(self, req, ticket, action):
                return 'test', '', "This is a mock operation."

            def get_ticket_changes(self, req, ticket, action):
                return {}

            def apply_action_side_effects(self, req, ticket, action):
                if action == 'mock':
                    self.side_effect_count += 1

        class MockTicketManipulator(Component):

            implements(ITicketManipulator)

            def __init__(self):
                self.validate_ticket_called = 0
                self.validate_comment_called = 0

            def prepare_ticket(self, req, ticket, fields, actions):
                pass

            def validate_ticket(self, req, ticket):
                self.validate_ticket_called += 1
                return []

            def validate_comment(self, req, comment):
                self.validate_comment_called += 1
                return []

        cls.mock_ticket_operation = MockTicketOperation
        cls.mock_ticket_manipulator = MockTicketManipulator
        cls.mock_components = (MockTicketOperation, MockTicketManipulator)

    @classmethod
    def tearDownClass(cls):
        from trac.core import ComponentMeta
        for m in cls.mock_components:
            ComponentMeta.deregister(m)

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        self.env.config.set('trac', 'permission_policies',
            'DefaultTicketPolicy, DefaultPermissionPolicy, '
            'LegacyAttachmentPolicy')
        self.ticket_module = TicketModule(self.env)

    def tearDown(self):
        self.env.reset_db()

    def _create_ticket_with_change(self, old_props, new_props,
                                   author='anonymous'):
        """Create a ticket with `old_props` and apply properties
        in `new_props`.
        """
        t = insert_ticket(self.env, **old_props)
        comment = new_props.pop('comment', None)
        t.populate(new_props)
        t.save_changes(author, comment=comment)
        return t

    def _has_auto_preview(self, req):
        return any('/trac.cgi/chrome/common/js/auto_preview.js'
                   in s['attrs']['src']
                   for s in req.chrome['scripts'])

    def _render_fragment(self, req, template, data):
        return Chrome(self.env).render_fragment(req, template, data)

    def _insert_ticket(self, **kw):
        """Helper for inserting a ticket into the database"""
        return insert_ticket(self.env, **kw)

    def _prepare_newticket_post_request(self):
        self.env.config.set('ticket', 'default_component', 'component1')
        self.env.config.set('ticket', 'default_milestone', 'milestone1')
        req = MockRequest(self.env, method='GET', path_info='/newticket',
                          authname='user1')

        mod = TicketModule(self.env)
        self.assertTrue(mod.match_request(req))
        data = mod.process_request(req)[1]

        fields = {'field_%s' % f['name']: f.get('value', '')
                  for f in data['fields']}
        fields['field_summary'] = 'The summary'
        req = MockRequest(
            self.env, method='POST', path_info='/newticket', authname='user1',
            args=dict(action=data['action'], submit='Create ticket', **fields)
        )
        return req

    def _prepare_ticket_post_request(self, tid):
        path_info = '/ticket/%s' % tid
        req = MockRequest(self.env, method='GET', path_info=path_info,
                          authname='user1')

        mod = TicketModule(self.env)
        self.assertTrue(mod.match_request(req))
        data = mod.process_request(req)[1]

        start_time = to_utimestamp(data['start_time'])
        ticket = data['ticket']
        fields = {'field_%s' % f: v for f, v in ticket.values.items()}
        req = MockRequest(
            self.env, method='POST', path_info=path_info, authname='user1',
            args=dict(action=data['action'], submit='Submit changes',
                      comment='', replyto='', start_time=start_time,
                      view_time=start_time, **fields)
        )
        return req

    def _process_ticket_request(self, req):
        mod = TicketModule(self.env)
        self.assertTrue(mod.match_request(req))
        try:
            data = mod.process_request(req)[1]
        except RequestDone:
            return None
        else:
            return data

    def _get_field_by_name(self, data, name):
        for field in data['fields']:
            if field['name'] == name:
                return field

    def test_ticket_module_as_default_handler(self):
        """The New Ticket mainnav entry is active when TicketModule is the
        `default_handler` and navigating to the base url. Test for regression
        of https://trac.edgewall.org/ticket/8791.
        """
        req = MockRequest(self.env)
        chrome = Chrome(self.env).prepare_request(req, self.ticket_module)

        name = None
        for item in chrome['nav']['mainnav']:
            if item['active'] is True:
                name = item['name']
                break
        self.assertEqual('newticket', name)

    def test_reporter_and_owner_full_name_is_displayed(self):
        """Full name of reporter and owner are used in ticket properties."""
        self.env.insert_users([('user1', 'User One', ''),
                               ('user2', 'User Two', '')])
        ticket = self._insert_ticket(reporter='user1', owner='user2')
        PermissionSystem(self.env).grant_permission('user2', 'TICKET_VIEW')
        req = MockRequest(self.env, authname='user2', method='GET',
                          args={'id': ticket.id, 'replyto': '1'})

        data = self.ticket_module.process_request(req)[1]

        self.assertEqual('<a class="trac-author" href="/trac.cgi/query?'
                         'reporter=user1&amp;status=!closed">User One</a>',
                         str(data['reporter_link']))
        self.assertEqual('<a class="trac-author-user" href="/trac.cgi/query?'
                         'owner=user2&amp;status=!closed">User Two</a>',
                         str(data['owner_link']))

    def test_version_release_date_displayed(self):
        """Version release date is shown in ticket properties."""
        v1 = Version(self.env)
        v1.name = 'v1'
        v1.time = datetime_now(utc) - timedelta(weeks=2)
        v1.insert()
        v2 = Version(self.env)
        v2.name = 'v2'
        v2.insert()
        ticket = [self._insert_ticket(summary='ticket 1', version='v1'),
                  self._insert_ticket(summary='ticket 2', version='v2'),
                  self._insert_ticket(summary='ticket 3', version='v3')]

        def version_field(data):
            for field in data['fields']:
                if field['name'] == 'version':
                    return field

        # Version with release data.
        req = MockRequest(self.env, method='GET', args={'id': ticket[0].id})
        data = self.ticket_module.process_request(req)[1]
        self.assertIn('title="Released ',
                      str(version_field(data)['rendered']))

        # Version without release data.
        req = MockRequest(self.env, method='GET', args={'id': ticket[1].id})
        data = self.ticket_module.process_request(req)[1]
        self.assertNotIn('title="Released ',
                         str(version_field(data)['rendered']))

        # Non-existent version.
        req = MockRequest(self.env, method='GET', args={'id': ticket[2].id})
        data = self.ticket_module.process_request(req)[1]
        self.assertNotIn('title="Released ',
                         str(version_field(data)['rendered']))

    def test_comment_save(self):
        req = self._prepare_newticket_post_request()
        self._process_ticket_request(req)

        req = self._prepare_ticket_post_request(1)
        req.args['comment'] = 'The comment'
        data = self._process_ticket_request(req)

        self.assertIsNone(data)
        self.assertEqual([], req.chrome['warnings'])
        self.assertEqual(['303 See Other'], req.status_sent)
        self.assertEqual('http://example.org/trac.cgi/ticket/1#comment:1',
                         req.headers_sent['Location'])
        self.assertEqual(1, len(Ticket(self.env, 1).get_changelog()))

    def test_whitespace_comment_not_saved(self):
        req = self._prepare_newticket_post_request()
        self._process_ticket_request(req)

        req = self._prepare_ticket_post_request(1)
        req.args['comment'] = '\u200b\t\t\n\n\n\n\u200b'
        data = self._process_ticket_request(req)

        self.assertIsNone(data)
        self.assertEqual([], req.chrome['warnings'])
        self.assertEqual(['303 See Other'], req.status_sent)
        self.assertEqual('http://example.org/trac.cgi/ticket/1',
                         req.headers_sent['Location'])
        self.assertEqual(0, len(Ticket(self.env, 1).get_changelog()))

    def test_quoted_reply_author_is_obfuscated(self):
        """Reply-to author is obfuscated in a quoted reply."""
        author = 'author <author@example.net>'
        tkt = self._create_ticket_with_change({}, {'comment': 'the comment'},
                                              author)
        req = MockRequest(self.env, method='GET',
                          args={'id': tkt.id, 'replyto': '1'})

        data = self.ticket_module.process_request(req)[1]

        comment = "Replying to [comment:1 author <author@\u2026>]:\n> " \
                  "the comment\n"
        self.assertEqual(comment, data['comment'])
        self.assertEqual(comment, data['change_preview']['comment'])

    def test_quoted_reply_author_full_name_is_displayed(self):
        """Full name of reply-to author is used in quoted reply."""
        self.env.insert_users([('author', 'The Author',
                                     'author@example.net')])
        tkt = self._create_ticket_with_change({}, {'comment': 'the comment'},
                                              'author')
        req = MockRequest(self.env, method='GET',
                          args={'id': tkt.id, 'replyto': '1'})

        data = self.ticket_module.process_request(req)[1]

        comment = "Replying to [comment:1 The Author]:\n> " \
                  "the comment\n"
        self.assertEqual(comment, data['comment'])
        self.assertEqual(comment, data['change_preview']['comment'])

    def test_history_and_diff_render_only_displayed_property_changes(self):
        ticket = self._create_ticket_with_change(
            {'summary': 'Before', 'description': 'Initial description'},
            {'summary': 'After', 'description': 'Updated description',
             'comment': 'Explanation'})
        module = self.ticket_module

        with patch.object(module, '_render_property_diff',
                          wraps=module._render_property_diff) as render:
            req = MockRequest(self.env, args={'id': ticket.id,
                                              'action': 'history'})
            template, data = module.process_request(req)
            self.assertEqual('history_view.html', template)
            self.assertEqual([1, 0], [row['version'] for row in data['history']])
            self.assertEqual('Explanation', data['history'][0]['comment'])
            render.assert_not_called()

            req = MockRequest(self.env, args={'id': ticket.id, 'action': 'diff',
                                              'version': 1})
            template, data = module.process_request(req)
            self.assertEqual('diff_view.html', template)
            self.assertEqual('Initial description',
                             data['old_ticket']['description'])
            self.assertEqual('Updated description',
                             data['new_ticket']['description'])
            self.assertEqual(['summary'],
                             [call.args[2] for call in render.call_args_list])

        req = MockRequest(self.env, args={'id': ticket.id})
        template, data = module.process_request(req)
        self.assertEqual('ticket.html', template)
        self.assertIn('rendered', data['changes'][0]['fields']['summary'])

    def test_ticket_property_diff_owner_change(self):
        """Property diff message when ticket owner is changed."""
        t = self._create_ticket_with_change({'owner': 'owner1'},
                                            {'owner': 'owner2'})
        PermissionSystem(self.env).grant_permission('owner1', 'TICKET_VIEW')

        req = MockRequest(self.env, authname='owner1', args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['owner']

        self.assertEqual('changed from <span class="trac-author-user">owner1'
                         '</span> to <span class="trac-author">owner2</span>',
                         str(field['rendered']))

    def test_ticket_property_diff_owner_change_from_anonymous(self):
        """Property diff message when ticket owner is changed from anonymous.
        """
        t = self._create_ticket_with_change({'owner': 'anonymous'},
                                            {'owner': 'owner1'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['owner']

        self.assertEqual('changed from <span class="trac-author-anonymous">'
                         'anonymous</span> to <span class="trac-author">'
                         'owner1</span>', str(field['rendered']))

    def test_ticket_property_diff_owner_add(self):
        """Property diff message when ticket owner is added."""
        t = self._create_ticket_with_change({'owner': ''},
                                            {'owner': 'owner2'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['owner']

        self.assertEqual('set to <span class="trac-author">owner2</span>',
                         str(field['rendered']))

    def test_ticket_property_diff_owner_remove(self):
        """Property diff message when ticket owner is removed."""
        t = self._create_ticket_with_change({'owner': 'owner1'},
                                            {'owner': ''})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['owner']

        self.assertEqual('<span class="trac-author">owner1</span> removed',
                         str(field['rendered']))

    def test_ticket_property_diff_reporter_change(self):
        """Property diff message when ticket reporter is changed."""
        t = self._create_ticket_with_change({'reporter': 'reporter1'},
                                            {'reporter': 'reporter2'})
        PermissionSystem(self.env).grant_permission('reporter2', 'TICKET_VIEW')

        req = MockRequest(self.env, authname='reporter2', args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['reporter']

        self.assertEqual('changed from <span class="trac-author">reporter1'
                         '</span> to <span class="trac-author-user">reporter2'
                         '</span>', str(field['rendered']))

    def test_ticket_property_diff_reporter_add(self):
        """Property diff message when ticket reporter is added."""
        t = self._create_ticket_with_change({'reporter': ''},
                                            {'reporter': 'reporter2'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['reporter']

        self.assertEqual('set to <span class="trac-author">reporter2</span>',
                         str(field['rendered']))

    def test_ticket_property_diff_reporter_remove(self):
        """Property diff message when ticket reporter is removed."""
        t = self._create_ticket_with_change({'reporter': 'reporter1'},
                                            {'reporter': ''})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['reporter']

        self.assertEqual('<span class="trac-author">reporter1</span> removed',
                         str(field['rendered']))

    def test_ticket_property_diff_cc_separator_changed(self):
        """No change when CC list separator changed."""
        t = self._create_ticket_with_change({'cc': 'user1@d.org, user2@d.org'},
                                            {'cc': 'user1@d.org; user2@d.org'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]

        self.assertEqual(0, len(data['changes']))

    def test_ticket_property_diff_cc_duplicate_added(self):
        """No change when CC list duplicate added."""
        t = self._create_ticket_with_change({'cc': 'user1@d.org, user2@d.org'},
                                            {'cc': 'user1@d.org, user2@d.org, '
                                                   'user2@d.org'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]

        self.assertEqual(0, len(data['changes']))

    def test_ticket_property_diff_keywords_separator_changed(self):
        t = self._create_ticket_with_change({'keywords': 'kw1 kw2'},
                                            {'keywords': 'kw1, kw2'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['keywords']

        self.assertEqual('kw1 kw2 → kw1, kw2', str(field['rendered']))

    def test_ticket_property_diff_keywords_duplicate_added(self):
        t = self._create_ticket_with_change({'keywords': 'kw1 kw2'},
                                            {'keywords': 'kw1 kw2 kw2'})

        req = MockRequest(self.env, args={'id': t.id})
        data = self.ticket_module.process_request(req)[1]
        field = data['changes'][0]['fields']['keywords']

        self.assertEqual('kw1 kw2 → kw1 kw2 kw2', str(field['rendered']))

    def _test_invalid_cnum_raises(self, action, cnum=None):
        self._insert_ticket()
        req = MockRequest(self.env, args={'action': action, 'id': '1'})
        if cnum is not None:
            req.args.update({'cnum': cnum})

        self.assertRaises(HTTPBadRequest,
                          self.ticket_module.process_request, req)

    def test_comment_history_cnum_missing_raises(self):
        self._test_invalid_cnum_raises('comment-history')

    def test_comment_history_cnum_invalid_type_raises(self):
        self._test_invalid_cnum_raises('comment-history', 'a')

    def test_comment_history_cnum_empty_raises(self):
        self._test_invalid_cnum_raises('comment-history', '')

    def test_comment_history_cnum_out_of_range(self):
        """Out of range cnum returns an empty history."""
        self._insert_ticket()
        req = MockRequest(self.env, args={'action': 'comment-history',
                                          'id': '1', 'cnum': '1'})

        resp = self.ticket_module.process_request(req)
        self.assertEqual([], resp[1]['history'])

    def test_comment_diff_cnum_missing_raises(self):
        self._test_invalid_cnum_raises('comment-diff')

    def test_comment_diff_cnum_invalid_type_raises(self):
        self._test_invalid_cnum_raises('comment-diff', 'a')

    def test_comment_diff_cnum_empty_raises(self):
        self._test_invalid_cnum_raises('comment-diff', '')

    def test_comment_diff_cnum_out_of_range_raises(self):
        self._insert_ticket()
        req = MockRequest(self.env, args={'action': 'comment-diff',
                                          'id': '1', 'cnum': '1'})

        self.assertRaises(ResourceNotFound,
                          self.ticket_module.process_request, req)

    def test_edit_comment_cnum_missing_raises(self):
        ticket = self._insert_ticket()
        req = MockRequest(
            self.env, method='POST', path_info='/ticket/%d' % ticket.id,
            args={'edit_comment': 'Submit changes', 'cnum_edit': '42'})
        self.assertTrue(self.ticket_module.match_request(req))
        with self.assertRaises(TracError) as cm:
            self.ticket_module.process_request(req)
        self.assertEqual('Comment 42 not found', str(cm.exception))

    def test_edit_comment_validate_max_comment_size(self):
        """The [ticket] max_comment_size attribute is validated during
        ticket comment edit.
        """
        perm_sys = PermissionSystem(self.env)
        perm_sys.grant_permission('user1', 'TICKET_VIEW')
        perm_sys.grant_permission('user1', 'TICKET_APPEND')
        self.env.config.set('ticket', 'max_comment_size', 5)
        ticket = self._insert_ticket(summary='the summary')
        ticket.save_changes('user1', '12345')
        req = MockRequest(
            self.env, method='POST', authname='user1',
            path_info='/ticket/%d' % ticket.id,
            args={'id': '1', 'edit_comment': True, 'cnum_edit': '1',
                  'edited_comment': '123456'})

        self.assertTrue(self.ticket_module.match_request(req))
        self.ticket_module.process_request(req)

        self.assertEqual("The ticket comment is invalid: Must be less than or "
                         "equal to 5 characters",
                         str(req.chrome['warnings'][0]))

    def test_preview_comment_validate_max_comment_size(self):
        """The [ticket] max_comment_size attribute is validated during
        ticket comment edit preview.
        """
        perm_sys = PermissionSystem(self.env)
        perm_sys.grant_permission('user1', 'TICKET_VIEW')
        perm_sys.grant_permission('user1', 'TICKET_APPEND')
        self.env.config.set('ticket', 'max_comment_size', 5)
        ticket = self._insert_ticket(summary='the summary')
        ticket.save_changes('user1', '12345')
        req = MockRequest(
            self.env, method='POST', authname='user1',
            path_info='/ticket/%d' % ticket.id,
            args={'id': '1', 'preview_comment': True, 'cnum_edit': '1',
                  'edited_comment': '123456'})

        self.assertTrue(self.ticket_module.match_request(req))
        self.ticket_module.process_request(req)

        self.assertEqual("The ticket comment is invalid: Must be less than or "
                         "equal to 5 characters",
                         str(req.chrome['warnings'][0]))

    def _test_template_data_for_time_field(self, req, value, expected, format):
        self.env.config.set('ticket-custom', 'timefield', 'time')
        if format:
            self.env.config.set('ticket-custom', 'timefield.format', format)
        self._insert_ticket(summary='Time fields', timefield=value)
        self.assertEqual(value, Ticket(self.env, 1)['timefield'])

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]

        for f in data['fields']:
            if f['name'] == 'timefield':
                self.assertEqual(expected, f['edit'])
                break
        else:
            self.fail('Missing timefield field')

    def test_template_data_for_time_field_with_formats(self):
        gmt12 = timezone('GMT +12:00')
        req = MockRequest(self.env, method='GET', path_info='/ticket/1',
                          tz=gmt12)
        value = datetime(2016, 1, 2, 23, 34, 45, tzinfo=utc)
        expected = user_time(req, format_datetime, value)
        self.assertIn('11', expected)  # check 11 in hour part

        self._test_template_data_for_time_field(req, value, expected, None)
        self._test_template_data_for_time_field(req, value, expected,
                                                'datetime')
        self._test_template_data_for_time_field(req, value, expected,
                                                'relative')

    def test_template_data_for_time_field_with_date_format(self):
        value = datetime(2016, 2, 22, 22, 22, 22, tzinfo=utc)
        self.env.config.set('ticket-custom', 'timefield', 'time')
        self.env.config.set('ticket-custom', 'timefield.format', 'date')
        self._insert_ticket(summary='Time fields', timefield=value)
        self.assertEqual(value, Ticket(self.env, 1)['timefield'])

        gmt12 = timezone('GMT +12:00')
        req = MockRequest(self.env, method='GET', path_info='/ticket/1',
                          tz=gmt12)
        expected = user_time(req, format_date, value)
        self.assertIn('23', expected)  # check 23 in day part
        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]

        for f in data['fields']:
            if f['name'] == 'timefield':
                self.assertEqual(expected, f['edit'])
                break
        else:
            self.fail('Missing timefield field')

    def test_template_data_for_invalid_time_field(self):
        self.env.config.set('ticket-custom', 'timefield', 'time')
        self._insert_ticket(summary='Time fields',
                            timefield=datetime_now(utc))
        self.env.db_transaction("UPDATE ticket_custom SET value='invalid' "
                                "WHERE ticket=1 AND name='timefield'")
        self.assertIsNone(Ticket(self.env, 1)['timefield'])

        req = MockRequest(self.env, method='GET', path_info='/ticket/1')
        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        self.assertIsNone(data['ticket']['timefield'])

        for f in data['fields']:
            if f['name'] == 'timefield':
                self.assertEqual('', f['edit'])
                break
        else:
            self.fail('Missing timefield field')

    def test_template_data_for_invalid_time_field_on_newticket(self):
        self.env.config.set('ticket-custom', 'timefield', 'time')
        req = MockRequest(self.env, method='GET', path_info='/newticket')
        req.args['timefield'] = 'invalid'
        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        self.assertEqual('invalid', data['ticket']['timefield'])

        for f in data['fields']:
            if f['name'] == 'timefield':
                self.assertEqual('invalid', f['edit'])
                break
        else:
            self.fail('Missing timefield field')

    def test_template_data_changes_for_time_field(self):
        self.env.config.set('ticket-custom', 'timefield', 'time')
        dt1 = datetime(2015, 7, 8, tzinfo=utc)
        dt2 = datetime(2015, 12, 11, tzinfo=utc)
        with self.env.db_transaction:
            self._insert_ticket(summary='Time fields',
                                timefield=datetime_now(utc))
            self.env.db_transaction("""
                UPDATE ticket_custom SET value='invalid'
                WHERE ticket=1 AND name='timefield'
                """)
            t = Ticket(self.env, 1)
            t['timefield'] = dt1
            t.save_changes('anonymous')
            t = Ticket(self.env, 1)
            t['timefield'] = dt2
            t.save_changes('anonymous')

        req = MockRequest(self.env, method='GET', path_info='/ticket/1')
        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        changes = data['changes']
        dt1_text = user_time(req, format_datetime, dt1)
        dt2_text = user_time(req, format_datetime, dt2)
        self.assertEqual(2, len(changes))
        self.assertEqual('\u2192 <span class="trac-field-new">%s</span>'
                         % dt1_text,
                         str(changes[0]['fields']['timefield']['rendered']))
        self.assertEqual('<span class="trac-field-old">%s</span> \u2192 '
                         '<span class="trac-field-new">%s</span>'
                         % (dt1_text, dt2_text),
                         str(changes[1]['fields']['timefield']['rendered']))

    def test_submit_with_time_field(self):
        self.env.config.set('ticket-custom', 'timefield', 'time')
        self._insert_ticket(summary='Time fields', timefield='')
        ticket = Ticket(self.env, 1)
        args_base = {'submit': '*', 'action': 'leave', 'id': '1',
                     'field_summary': ticket['summary'],
                     'field_reporter': ticket['reporter'],
                     'field_description': ticket['description'],
                     'view_time': str(to_utimestamp(ticket['changetime']))}
        for f in ticket.fields:
            args_base['field_%s' % f['name']] = ticket[f['name']] or ''

        args = args_base.copy()
        args['field_timefield'] = 'invalid datetime'
        req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                          args=args)
        self.assertTrue(self.ticket_module.match_request(req))
        self.ticket_module.process_request(req)
        warnings = req.chrome['warnings']
        self.assertNotEqual([], warnings)
        self.assertEqual(1, len(warnings))
        self.assertIn('is an invalid date, or the date format is not known.',
                      str(warnings[0]))
        ticket = Ticket(self.env, 1)
        self.assertIsNone(ticket['timefield'])

        args = args_base.copy()
        args['field_timefield'] = '2016-01-02T12:34:56Z'
        req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                          args=args)
        self.assertTrue(self.ticket_module.match_request(req))
        self.assertRaises(RequestDone, self.ticket_module.process_request, req)
        ticket = Ticket(self.env, 1)
        self.assertEqual(datetime(2016, 1, 2, 12, 34, 56, tzinfo=utc),
                         ticket['timefield'])

    def _test_render_time_field(self, format, req, value, expected):
        self.env.config.set('ticket-custom', 'timefield', 'time')
        self.env.config.set('ticket-custom', 'timefield.format', format)

        def timefield_text():
            self.assertTrue(self.ticket_module.match_request(req))
            template, data = self.ticket_module.process_request(req)
            content = self._render_fragment(req, template, data)
            # select('//td[@headers="h_timefield"') replacement
            class TimefieldExtractor(HTMLTransform):
                pick_next_text = False
                value = ''
                def handle_starttag(self, tag, attrs):
                    if tag == 'td':
                        for name, value in attrs:
                            if name == 'headers' and value == 'h_timefield':
                                self.pick_next_text = True
                def handle_data(self, data):
                    if self.pick_next_text:
                        self.value += data
                def handle_endtag(self, tag):
                    if self.pick_next_text:
                        self.pick_next_text = False

            extractor = TimefieldExtractor(io.StringIO())
            extractor.feed(content)
            return extractor.value.strip()

        self._insert_ticket(summary='Time fields')
        self.assertEqual('', timefield_text())

        ticket = Ticket(self.env, 1)
        ticket['timefield'] = value
        ticket.save_changes('anonymous')
        self.assertEqual(expected, timefield_text())

    def test_render_time_field_date(self):
        req = MockRequest(self.env, method='GET', path_info='/ticket/1')
        value = datetime(2015, 7, 8, tzinfo=utc)
        expected = user_time(req, format_date, value)
        self._test_render_time_field('date', req, value, expected)

    def test_render_time_field_datetime(self):
        req = MockRequest(self.env, method='GET', path_info='/ticket/1')
        value = datetime(2015, 7, 8, 12, 34, 56, tzinfo=utc)
        expected = user_time(req, format_datetime, value)
        self._test_render_time_field('datetime', req, value, expected)

    def test_render_time_field_relative(self):
        req = MockRequest(self.env, method='GET', path_info='/ticket/1')
        value = datetime_now(utc) - timedelta(days=1)
        self._test_render_time_field('relative', req, value, '24 hours ago')

    def _test_newticket_with_enum_as_custom_field(self, field_name):
        self.env.config.set('ticket-custom', field_name, 'text')
        self.env.config.set('ticket-custom', '%s.label' % field_name,
                            '(%s)' % field_name)
        with self.env.db_transaction as db:
            if field_name in ('milestone', 'component', 'version'):
                db("DELETE FROM %s" % field_name)
            elif field_name == 'type':
                db("DELETE FROM enum WHERE type='ticket_type'")
            else:
                db("DELETE FROM enum WHERE type=%s", (field_name,))
        tktsys = TicketSystem(self.env)
        tktsys.reset_ticket_fields()
        del tktsys.custom_fields

        req = MockRequest(self.env, path_info='/newticket')
        self.assertTrue(self.ticket_module.match_request(req))
        resp = self.ticket_module.process_request(req)
        for field in resp[1]['fields']:
            if field['name'] == field_name:
                self.assertEqual('(%s)' % field_name, field['label'])
                self.assertTrue(field['custom'])
                self.assertFalse(field['options'])
                self.assertFalse(field.get('optgroups'))
                break
        else:
            self.fail('Missing %s in fields' % field_name)

    def test_newticket_with_component_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('component')

    def test_ticket_csv_escapes_spreadsheet_text(self):
        ticket = self._insert_ticket(summary='+heading')
        req = MockRequest(self.env)
        content, _ = TicketModule(self.env).export_csv(req, ticket)
        self.assertIn(b",'+heading,", content)

    def test_newticket_with_milestone_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('milestone')

    def test_newticket_with_priority_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('priority')

    def test_newticket_with_resolution_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('resolution')

    def test_newticket_with_severity_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('severity')

    def test_newticket_with_type_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('type')

    def test_newticket_with_version_as_custom_field(self):
        self._test_newticket_with_enum_as_custom_field('version')

    def test_add_comment_requires_ticket_append(self):
        """Adding a ticket comment requires TICKET_APPEND."""
        ps = PermissionSystem(self.env)
        ps.revoke_permission('authenticated', 'TICKET_MODIFY')
        ps.grant_permission('user1', 'TICKET_APPEND')
        ps.grant_permission('user2', 'TICKET_CHGPROP')
        ticket = self._insert_ticket(summary='the summary')
        comment = 'the comment'

        def make_req(authname):
            change_time = Ticket(self.env, 1)['changetime']
            return MockRequest(
                self.env, authname=authname,
                method='POST', path_info='/ticket/1',
                args={'comment': comment, 'action': 'leave', 'submit': True,
                      'view_time': str(to_utimestamp(change_time))})

        req = make_req('user1')
        self.assertTrue(self.ticket_module.match_request(req))
        self.assertRaises(RequestDone, self.ticket_module.process_request,
                          req)
        self.assertEqual([], req.chrome['warnings'])
        self.assertEqual(comment,
                         ticket.get_change(1)['fields']['comment']['new'])

        req = make_req('user2')
        self.assertTrue(self.ticket_module.match_request(req))
        self.ticket_module.process_request(req)
        self.assertEqual(1, len(req.chrome['warnings']))
        self.assertEqual("No permissions to add a comment.",
                         str(req.chrome['warnings'][0]))

    def test_change_milestone_requires_milestone_view(self):
        """Changing ticket milestone requires MILESTONE_VIEW."""
        perm_sys = PermissionSystem(self.env)
        perm_sys.revoke_permission('anonymous', 'MILESTONE_VIEW')
        perm_sys.grant_permission('user_w_mv', 'MILESTONE_VIEW')
        self._insert_ticket(summary='the summary')

        def make_req(authname):
            return MockRequest(self.env, authname=authname, method='GET',
                               path_info='/ticket/1')

        def get_milestone_field(fields):
            for field in fields:
                if 'milestone' == field['name']:
                    return field

        req = make_req('user')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        milestone_field = get_milestone_field(data['fields'])
        self.assertFalse(milestone_field['editable'])
        self.assertEqual([], milestone_field['optgroups'][0]['options'])
        self.assertEqual([], milestone_field['optgroups'][1]['options'])

        req = make_req('user_w_mv')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        milestone_field = get_milestone_field(data['fields'])
        self.assertTrue(milestone_field['editable'])
        self.assertEqual([], milestone_field['optgroups'][0]['options'])
        self.assertEqual(['milestone1', 'milestone2',
                          'milestone3', 'milestone4'],
                         milestone_field['optgroups'][1]['options'])

    def test_attachment_fragment_checks_ticket_view_and_skips_history(self):
        ticket = insert_ticket(self.env, summary='Attachment fragment')
        perms = PermissionSystem(self.env)
        perms.revoke_permission('anonymous', 'TICKET_VIEW')
        perms.revoke_permission('authenticated', 'TICKET_VIEW')
        perms.grant_permission('reader', 'TICKET_VIEW')
        args = {'id': str(ticket.id), 'action': 'attachment-list'}

        req = MockRequest(self.env, method='GET', args=args, authname='other',
                          path_info='/ticket/%s' % ticket.id)
        with self.assertRaises(PermissionError):
            self.ticket_module.process_request(req)

        req = MockRequest(self.env, method='GET', args=args, authname='reader',
                          path_info='/ticket/%s' % ticket.id)
        with patch.object(TicketModule, '_insert_ticket_data') as full_view:
            template, data = self.ticket_module.process_request(req)
        full_view.assert_not_called()
        self.assertEqual('ticket_attachment_list.html', template)
        self.assertEqual(ticket.resource, data['context'].resource)
        self.assertNotIn('changes', data)

    def test_newticket_has_auto_preview(self):
        """New ticket page has autopreview."""
        req = MockRequest(self.env, method='GET', path_info='/newticket')

        self.assertTrue(self.ticket_module.match_request(req))
        template, data = self.ticket_module.process_request(req)

        self.assertTrue(self._has_auto_preview(req))
        content = self._render_fragment(req, template, data)
        self.assertIn('.autoSubmit(', content)

    def test_newticket_autopreview_disabled_when_no_workflow_actions(self):
        """Newticket autopreview disabled when no workflow actions."""
        config = self.env.config
        config.remove('ticket-workflow', 'create')
        config.remove('ticket-workflow', 'create_and_assign')
        req = MockRequest(self.env, method='GET', path_info='/newticket')

        self.assertTrue(self.ticket_module.match_request(req))
        template, data = self.ticket_module.process_request(req)

        self.assertEqual([], data['action_controls'])
        self.assertFalse(self._has_auto_preview(req))
        self.assertTrue(data['disable_submit'])
        content = self._render_fragment(req, template, data)
        self.assertNotIn('.autoSubmit(', content)

    def test_ticket_autopreview_disabled_when_no_workflow_actions(self):
        """Ticket autopreview disabled when no workflow actions."""
        config = self.env.config
        for option in config.options('ticket-workflow'):
            if not option[0].startswith('leave'):
                config.remove('ticket-workflow', option[0])
        self._insert_ticket(summary='the summary')
        req = MockRequest(self.env, method='GET', path_info='/ticket/1')

        self.assertTrue(self.ticket_module.match_request(req))
        template, data = self.ticket_module.process_request(req)

        self.assertEqual([], data['action_controls'])
        self.assertFalse(self._has_auto_preview(req))
        self.assertTrue(data['disable_submit'])
        content = self._render_fragment(req, template, data)
        self.assertNotIn('.autoSubmit(', content)

    def test_new_ticket_without_ticket_edit_cc(self):
        """User without TICKET_EDIT_CC can only add themselves to CC.
        """
        PermissionSystem(self.env).grant_permission('user', 'TICKET_CREATE')
        req = MockRequest(self.env, authname='user', path_info='/newticket')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        cc_field = self._get_field_by_name(data, 'cc')

        self.assertEqual('Add Cc', cc_field['edit_label'])
        self.assertEqual('user', cc_field['cc_entry'])
        self.assertEqual('add', cc_field['cc_action'])
        self.assertFalse(cc_field['cc_update'])

    def test_new_ticket_with_ticket_edit_cc(self):
        """User with TICKET_EDIT_CC can edit CC field."""
        for p in ('TICKET_CREATE', 'TICKET_EDIT_CC'):
            PermissionSystem(self.env).grant_permission('user', p)
        req = MockRequest(self.env, authname='user', path_info='/newticket')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        cc_field = self._get_field_by_name(data, 'cc')

        for k in ('cc_action', 'cc_entry', 'cc_update', 'edit_label'):
            self.assertNotIn(k, cc_field)

    def test_existing_ticket_no_ticket_edit_cc(self):
        """User without TICKET_EDIT_CC can only add self to CC field."""
        PermissionSystem(self.env).grant_permission('user', 'TICKET_VIEW')
        self._insert_ticket(reporter='reporter')
        req = MockRequest(self.env, authname='user', path_info='/ticket/1')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        cc_field = self._get_field_by_name(data, 'cc')

        self.assertIn('cc_entry', cc_field)
        self.assertEqual('user', cc_field['cc_entry'])
        self.assertIn('cc_action', cc_field)
        self.assertEqual('add', cc_field['cc_action'])

    def test_existing_ticket_ticket_edit_cc(self):
        """User with TICKET_EDIT_CC can modify the CC field."""
        ps = PermissionSystem(self.env)
        for perm in ('TICKET_EDIT_CC', 'TICKET_VIEW'):
            ps.grant_permission('user', perm)
        self._insert_ticket(reporter='reporter')
        req = MockRequest(self.env, authname='user', path_info='/ticket/1')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]
        cc_field = self._get_field_by_name(data, 'cc')

        self.assertNotIn('cc_entry', cc_field)
        self.assertNotIn('cc_action', cc_field)

    def test_action_side_effects_applied(self):
        self.env.config.set('ticket', 'workflow',
                            'ConfigurableTicketWorkflow, '
                            'MockTicketOperation')
        ticket = self._insert_ticket(
            reporter='reporter', summary='the summary', status='new')
        change_time = Ticket(self.env, ticket.id)['changetime']
        view_time = str(to_utimestamp(change_time))
        req = MockRequest(
            self.env, method='POST', path_info='/ticket/1',
            args={'submit': True, 'action': 'mock', 'id': '1',
                  'view_time': view_time})
        operation = self.mock_ticket_operation(self.env)

        self.assertEqual(0, operation.side_effect_count)
        self.assertTrue(self.ticket_module.match_request(req))
        with self.assertRaises(RequestDone):
            self.ticket_module.process_request(req)

        self.assertEqual(1, operation.side_effect_count)
        self.assertIn(('DEBUG', "Side effect for MockTicketOperation"),
                      self.env.log_messages)

    def test_old_values_in_script_data_with_time_field(self):
        when = datetime(2009, 1, 12, 13, 21, 20, 123456, utc)
        when_ts = str(to_utimestamp(when))

        self.env.config.set('ticket-custom', 'due', 'text')
        self._reset_ticket_fields()
        for due in ('', 'invalid', '001234567890123456'):
            ticket = self._insert_ticket(when=when, reporter='joe',
                                         summary='the summary', status='new',
                                         due=due)
        self.env.config.set('ticket-custom', 'due', 'time')
        self._reset_ticket_fields()
        for due in ('', datetime(2010, 3, 14, 22, 30, 29, 234567, utc)):
            self._insert_ticket(when=when, reporter='joe',
                                summary='the summary', status='new', due=due)

        def get_old_values(method, path_info, **kwargs):
            req = MockRequest(self.env, method=method, path_info=path_info,
                              **kwargs)
            self.assertTrue(self.ticket_module.match_request(req))
            rv = self.ticket_module.process_request(req)
            self.assertEqual('ticket.html', rv[0])
            self.assertFalse(req.chrome['warnings'])
            return req.chrome['script_data']['old_values']

        old_values = get_old_values('GET', '/ticket/1')
        self.assertEqual(None, old_values['due'])
        self.assertEqual('2009-01-12T13:21:20Z', old_values['time'])
        self.assertEqual('2009-01-12T13:21:20Z', old_values['changetime'])
        old_values = get_old_values('GET', '/ticket/2')
        self.assertEqual(None, old_values['due'])
        old_values = get_old_values('GET', '/ticket/3')
        self.assertEqual('2009-02-13T23:31:30Z', old_values['due'])
        old_values = get_old_values('GET', '/ticket/4')
        self.assertEqual(None, old_values['due'])
        old_values = get_old_values('GET', '/ticket/5')
        self.assertEqual('2010-03-14T22:30:29Z', old_values['due'])

        old_values = get_old_values('POST', '/ticket/1',
            args={'field_due': 'now', 'preview': '1', 'action': 'leave',
                  'start_time': when_ts, 'view_time': when_ts})
        self.assertEqual(None, old_values['due'])
        self.assertEqual('2009-01-12T13:21:20Z', old_values['time'])
        self.assertEqual('2009-01-12T13:21:20Z', old_values['changetime'])
        old_values = get_old_values('POST', '/ticket/3',
            args={'field_due': '', 'preview': '1', 'action': 'leave',
                  'start_time': when_ts, 'view_time': when_ts})
        self.assertEqual('2009-02-13T23:31:30Z', old_values['due'])

    def test_newticket_ticket_validate_comment_not_called(self):
        req = self._prepare_newticket_post_request()

        self._process_ticket_request(req)

        self.assertEqual([], req.chrome['warnings'])
        self.assertEqual(['303 See Other'], req.status_sent)
        self.assertEqual('http://example.org/trac.cgi/ticket/1',
                         req.headers_sent['Location'])
        tm = self.mock_ticket_manipulator(self.env)
        self.assertEqual(0, tm.validate_comment_called)
        self.assertEqual(1, tm.validate_ticket_called)

    def _test_custom_field_with_ticketlink_query_option(self, ticketlink_query):
        ticket_custom = self.env.config['ticket-custom']
        ticket_custom.set('select1', 'select')
        ticket_custom.set('select1.options', 'one|two')
        if ticketlink_query is not None:
            ticket_custom.set('select1.ticketlink_query', ticketlink_query)
        ticket_custom.set('checkbox1', 'checkbox')
        if ticketlink_query is not None:
            ticket_custom.set('checkbox1.ticketlink_query', ticketlink_query)
        ticket_custom.set('radio1', 'radio')
        ticket_custom.set('radio1.options', '1|2')
        if ticketlink_query is not None:
            ticket_custom.set('radio1.ticketlink_query', ticketlink_query)
        ticket_custom.set('text1', 'text')
        ticket_custom.set('text1.format', 'plain')
        if ticketlink_query is not None:
            ticket_custom.set('text1.ticketlink_query', ticketlink_query)
        ticket_custom.set('text2', 'text')
        ticket_custom.set('text2.format', 'wiki')
        if ticketlink_query is not None:
            ticket_custom.set('text2.ticketlink_query', ticketlink_query)
        ticket_custom.set('text3', 'text')
        ticket_custom.set('text3.format', 'reference')
        if ticketlink_query is not None:
            ticket_custom.set('text3.ticketlink_query', ticketlink_query)
        ticket_custom.set('text4', 'text')
        ticket_custom.set('text4.format', 'list')
        if ticketlink_query is not None:
            ticket_custom.set('text4.ticketlink_query', ticketlink_query)
        ticket_custom.set('textarea1', 'textarea')
        if ticketlink_query is not None:
            ticket_custom.set('textarea1.ticketlink_query', ticketlink_query)
        ticket_custom.set('time1', 'time')
        if ticketlink_query is not None:
            ticket_custom.set('time1.ticketlink_query', ticketlink_query)

        ticket = self._insert_ticket(
            reporter='reporter', summary='the summary', status='new',
            select1='two', checkbox1='1', radio1='2', text1='word1',
            text2='WordTwo', text3='word2', text4='word3 word4',
            textarea1='word5\nword6',
            time1=datetime(2010, 3, 14, 22, 30, 29, 234567, utc))
        req = MockRequest(self.env, method='GET', path_info='/ticket/1')

        self.assertTrue(self.ticket_module.match_request(req))
        data = self.ticket_module.process_request(req)[1]

        base = '<a href="/trac.cgi/query'
        if ticketlink_query is not None:
            query = ticketlink_query.lstrip('?')
        else:
            query = 'status=!closed'
        amp = '&amp;' if query else ''
        field = self._get_field_by_name(data, 'select1')
        self.assertEqual('%s?select1=two%s%s">two</a>' \
                         % (base, amp, query),
                         str(field['rendered']))
        field = self._get_field_by_name(data, 'checkbox1')
        self.assertEqual('%s?checkbox1=1%s%s">yes</a>'
                         % (base, amp, query), str(field['rendered']))
        field = self._get_field_by_name(data, 'radio1')
        self.assertEqual('%s?radio1=2%s%s">2</a>' % (base, amp, query),
                         str(field['rendered']))
        field = self._get_field_by_name(data, 'text1')
        self.assertNotIn('rendered', field)
        field = self._get_field_by_name(data, 'text2')
        self.assertNotIn('rendered', field)
        field = self._get_field_by_name(data, 'text3')
        self.assertEqual('%s?%s%stext3=word2">word2</a>'
                         % (base, query, amp),
                         str(field['rendered']))
        field = self._get_field_by_name(data, 'text4')
        self.assertEqual('%(base)s?%(query)s%(amp)stext4=~word3">word3</a> '
                         '%(base)s?%(query)s%(amp)stext4=~word4">word4</a>'
                         % {'base': base, 'amp': amp, 'query': query},
                         str(field['rendered']))
        field = self._get_field_by_name(data, 'textarea1')
        self.assertNotIn('rendered', field)
        field = self._get_field_by_name(data, 'time1')
        self.assertNotIn('rendered', field)

    def test_custom_field_custom_ticketlink_query_option(self):
        """Custom fields with default ticketlink_query."""
        ticketlink_query = 'status=accepted'
        self._test_custom_field_with_ticketlink_query_option(ticketlink_query)

    def test_custom_field_custom_ticketlink_query_option_none(self):
        """Custom fields with custom ticketlink_query."""
        self._test_custom_field_with_ticketlink_query_option(None)

    def test_custom_field_custom_ticketlink_query_option_empty(self):
        """Custom fields with custom ticketlink_query."""
        self._test_custom_field_with_ticketlink_query_option('')

    def _reset_ticket_fields(self):
        tktsys = TicketSystem(self.env)
        tktsys.reset_ticket_fields()
        del tktsys.custom_fields


class CustomFieldMaxSizeTestCase(unittest.TestCase):
    """Tests for [ticket-custom] max_size attribute."""

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        self.ticket_module = TicketModule(self.env)

    def tearDown(self):
        self.env.reset_db()

    def _setup_env_and_req(self, max_size, field_value):
        self.env.config.set('ticket-custom', 'text1', 'text')
        self.env.config.set('ticket-custom', 'text1.max_size', max_size)
        ticket = insert_ticket(self.env, text1='init')
        change_time = Ticket(self.env, ticket.id)['changetime']
        view_time = str(to_utimestamp(change_time))
        req = MockRequest(
            self.env, method='POST', path_info='/ticket/%d' % ticket.id,
            args={'submit': 'Submit changes', 'field_text1': field_value,
                  'action': 'leave', 'view_time': view_time,
                  'start_time': view_time})
        return req

    def test_ticket_custom_field_greater_than_max_size(self):
        """Validation fails for a ticket custom field with content length
        greater than max_size.
        """
        max_size = 5
        field_value = 'a' * (max_size + 1)
        req = self._setup_env_and_req(max_size, field_value)

        self.assertTrue(self.ticket_module.match_request(req))
        self.ticket_module.process_request(req)

        self.assertTrue(req.args['preview'])
        self.assertEqual(1, len(req.chrome['warnings']))
        self.assertIn("The ticket field <strong>Text1</strong> is invalid: "
                      "Must be less than or equal to 5 characters",
                      str(req.chrome['warnings'][0]))

    def test_ticket_custom_field_less_than_max_size(self):
        """Validation succeeds for a ticket custom field with content length
        less than or equal to max_size.
        """
        max_size = 5
        field_value = 'a' * max_size
        req = self._setup_env_and_req(max_size, field_value)

        self.assertTrue(self.ticket_module.match_request(req))
        with self.assertRaises(RequestDone):
            self.ticket_module.process_request(req)

        self.assertEqual(0, len(req.chrome['warnings']))
        self.assertEqual(field_value, Ticket(self.env, 1)['text1'])

    def test_ticket_custom_field_max_size_is_zero(self):
        """Validation is skipped when max_size attribute is <= 0."""
        max_size = 0
        field_value = 'a' * 100
        req = self._setup_env_and_req(max_size, field_value)

        self.assertTrue(self.ticket_module.match_request(req))
        with self.assertRaises(RequestDone):
            self.ticket_module.process_request(req)

        self.assertEqual(0, len(req.chrome['warnings']))
        self.assertEqual(field_value, Ticket(self.env, 1)['text1'])


class DefaultTicketPolicyTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(
            enable=('trac.ticket.*', 'trac.perm.*', 'tracopt.perm.*'))
        self.env.config.set('trac', 'permission_policies',
                            'DefaultTicketPolicy,DefaultPermissionPolicy')
        self.perm_sys = PermissionSystem(self.env)
        self.policy = DefaultTicketPolicy(self.env)

    def tearDown(self):
        self.env.reset_db()

    def _insert_ticket(self, reporter):
        return insert_ticket(self.env, reporter=reporter,
                             summary='The summary', description='The text.')

    def test_reporter_can_edit_own_ticket_description(self):
        """Authenticated user can modify description of ticket they
        reported. The authenticated user must have TICKET_CHGPROP or
        TICKET_APPEND.
        """
        self.perm_sys.grant_permission('somebody1', 'TICKET_CHGPROP')
        self.perm_sys.grant_permission('somebody2', 'TICKET_APPEND')
        ticket1 = self._insert_ticket('somebody1')
        ticket2 = self._insert_ticket('somebody2')
        ticket3 = self._insert_ticket('somebody3')
        action = 'TICKET_EDIT_DESCRIPTION'

        perm_cache = PermissionCache(self.env, 'somebody1', ticket1.resource)
        self.assertIn(action, perm_cache)
        self.assertTrue(self.policy.check_permission(
            action, perm_cache.username, ticket1.resource, perm_cache))

        perm_cache = PermissionCache(self.env, 'somebody2', ticket2.resource)
        self.assertIn(action, perm_cache)
        self.assertTrue(self.policy.check_permission(
            action, perm_cache.username, ticket2.resource, perm_cache))

        perm_cache = PermissionCache(self.env, 'somebody3', ticket3.resource)
        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, ticket3.resource, perm_cache))

    def test_reporter_cannot_edit_other_ticket_description(self):
        """Authenticated user cannot modify description of ticket they
        didn't report.
        """
        ticket = self._insert_ticket('somebodyelse')
        perm_cache = PermissionCache(self.env, 'somebody', ticket.resource)
        action = 'TICKET_EDIT_DESCRIPTION'

        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, ticket.resource, perm_cache))

    def test_anonymous_cannot_edit_ticket_description(self):
        """Anonymous user cannot modify description of ticket they
        reported.
        """
        ticket = self._insert_ticket('anonymous')
        perm_cache = PermissionCache(self.env, 'anonymous')
        action = 'TICKET_EDIT_DESCRIPTION'

        self.assertNotIn('TICKET_EDIT_DESCRIPTION',
                         perm_cache(ticket.resource))
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, ticket.resource, perm_cache))

    def _test_edit_ticket_comment(self, commenter, editor):
        ticket = self._insert_ticket(commenter)
        ticket.save_changes(commenter, comment='The comment')
        comment_resource = Resource('comment', 1, parent=ticket.resource)
        perm_cache = PermissionCache(self.env, editor, comment_resource)
        return perm_cache, comment_resource

    def test_user_can_edit_own_ticket_comment(self):
        """Authenticated user can modify their own ticket comment.
        """
        self.perm_sys.grant_permission('somebody', 'TICKET_APPEND')
        perm_cache, resource = \
            self._test_edit_ticket_comment('somebody', 'somebody')
        action = 'TICKET_EDIT_COMMENT'

        self.assertIn(action, perm_cache)
        self.assertTrue(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_user_must_have_ticket_append_to_edit(self):
        """Authenticated user must have TICKET_APPEND to edit own ticket
        comment.
        """
        perm_cache, resource = \
            self._test_edit_ticket_comment('somebody', 'somebody')
        action = 'TICKET_EDIT_COMMENT'

        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_user_cannot_edit_other_ticket_comment(self):
        """Authenticated user cannot modify the ticket comment of another
        user.
        """
        self.perm_sys.grant_permission('somebody', 'TICKET_APPEND')
        perm_cache, resource = \
            self._test_edit_ticket_comment('someother', 'somebody')
        action = 'TICKET_EDIT_COMMENT'

        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_anonymous_cannot_edit_ticket_comment(self):
        """Anonymous user cannot modify a ticket comment.
        """
        self.perm_sys.grant_permission('anonymous', 'TICKET_APPEND')
        perm_cache, resource = \
            self._test_edit_ticket_comment('anonymous', 'anonymous')
        action = 'TICKET_EDIT_COMMENT'

        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def _test_change_milestone(self, editor):
        milestone = Milestone(self.env)
        milestone.name = 'milestone1'
        milestone.insert()
        perm_cache = PermissionCache(self.env, editor, milestone.resource)
        return perm_cache, milestone.resource

    def test_user_with_milestone_view_can_change_milestone(self):
        """User with MILESTONE_VIEW can change the ticket milestone.
        """
        action = 'TICKET_CHG_MILESTONE'
        self.perm_sys.grant_permission('user_w_mv', 'MILESTONE_VIEW')
        perm_cache, resource = self._test_change_milestone('user_w_mv')

        self.assertNotIn(action, self.perm_sys.actions)
        self.assertIn(action, perm_cache)
        self.assertTrue(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_user_without_milestone_view_cannot_change_milestone(self):
        """User without MILESTONE_VIEW cannot change the ticket milestone.
        """
        action = 'TICKET_CHG_MILESTONE'
        perm_cache, resource = self._test_change_milestone('user_w_mv')

        self.assertNotIn(action, self.perm_sys.actions)
        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_user_with_ticket_chg_milestone_can_change_milestone(self):
        """User with TICKET_CHG_MILESTONE can change the ticket milestone.
        """
        action = 'TICKET_CHG_MILESTONE'
        self.env.config.set('extra-permissions', '_perms', action)
        self.perm_sys.grant_permission('user1', action)
        perm_cache, resource = self._test_change_milestone('user1')

        self.assertIn(action, self.perm_sys.actions)
        self.assertIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))

    def test_user_without_ticket_chg_milestone_can_change_milestone(self):
        """User without MILESTONE_VIEW cannot change the ticket milestone.
        """
        action = 'TICKET_CHG_MILESTONE'
        self.env.config.set('extra-permissions', '_perms', action)
        perm_cache, resource = self._test_change_milestone('user1')

        self.assertIn(action, self.perm_sys.get_actions())
        self.assertNotIn(action, perm_cache)
        self.assertIsNone(self.policy.check_permission(
            action, perm_cache.username, resource, perm_cache))


class MarkdownInputTestCase(unittest.TestCase):
    """Editing descriptions and comments in Markdown or Trac Wiki."""

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        PermissionSystem(self.env).grant_permission('user1', 'TICKET_ADMIN')
        PermissionSystem(self.env).grant_permission('guest', 'TICKET_VIEW')
        self.module = TicketModule(self.env)

    def tearDown(self):
        self.env.reset_db()

    # Helpers

    def _ticket(self, **kw):
        kw.setdefault('summary', 'the summary')
        return insert_ticket(self.env, **kw)

    def _view_time(self, tid=1):
        return str(to_utimestamp(Ticket(self.env, tid)['changetime']))

    def _post(self, path, authname='user1', **args):
        req = MockRequest(self.env, method='POST', path_info=path,
                          authname=authname, args=args)
        self.assertTrue(self.module.match_request(req))
        try:
            data = self.module.process_request(req)[1]
        except RequestDone:
            data = None
        return req, data

    def _update(self, tid=1, **args):
        args.setdefault('action', 'leave')
        args.setdefault('submit', 'Submit changes')
        args.setdefault('view_time', self._view_time(tid))
        args.setdefault('start_time', args['view_time'])
        args = {k: v for k, v in args.items() if v is not None}
        return self._post('/ticket/%d' % tid, **args)

    def _create(self, **args):
        args.setdefault('action', 'create')
        args.setdefault('submit', 'Create ticket')
        args.setdefault('field_summary', 'new ticket')
        return self._post('/newticket', **args)

    def _count(self):
        return self.env.db_query("SELECT COUNT(*) FROM ticket")[0][0]

    # Creating tickets

    def test_create_with_markdown_description(self):
        req, data = self._create(
            field_description="# Title\n\n**bold** [l](ticket:1)\n",
            field_description_format='markdown')
        self.assertIsNone(data)
        self.assertEqual("= Title =\n\n**bold** [ticket:1 l]\n",
                         Ticket(self.env, 1)['description'])

    def test_format_help_uses_existing_pages(self):
        req = MockRequest(self.env, locale=Mock(language='ja'))
        pages = self.module._get_format_help(req)
        self.assertEqual([], pages)
        for name in ('WikiFormatting', 'WikiFormatting/ja',
                     'MarkdownFormatting'):
            page = WikiPage(self.env, name)
            page.text = name
            page.save('user1', '')
        self.assertEqual([('WikiFormatting/ja', 'WikiFormatting'),
                          ('MarkdownFormatting', 'MarkdownFormatting')],
                         self.module._get_format_help(req))

    def test_export_does_not_look_up_format_help(self):
        req = MockRequest(self.env)
        ticket = self._ticket()
        with patch.object(self.module, '_get_format_help') as help_lookup:
            data = self.module._prepare_data(req, ticket, absurls=True)
            help_lookup.assert_not_called()
        self.assertEqual([], data['ticket_format_help'])

    def test_create_with_wiki_description(self):
        req, data = self._create(field_description="= Title =\n''x''",
                                 field_description_format='wiki')
        self.assertEqual("= Title =\n''x''",
                         Ticket(self.env, 1)['description'])

    def test_create_without_format_is_wiki(self):
        text = "= Title =\n''body''"
        self._create(field_description=text)
        self.assertEqual(text, Ticket(self.env, 1)['description'])

    def test_create_wiki_only_text_without_format(self):
        text = "= Title =\n[[BR]]"
        req, data = self._create(field_description=text)
        self.assertIsNone(data)
        self.assertEqual(text, Ticket(self.env, 1)['description'])

    def test_create_unknown_format_is_rejected(self):
        req, data = self._create(field_description='draft',
                                 field_description_format='unknown')
        self.assertEqual(0, self._count())
        self.assertEqual('Description: Invalid text format',
                         str(req.chrome['warnings'][0]))
        self.assertEqual({'format': 'wiki', 'text': 'draft',
                          'conversion_failed': True},
                         data['text_inputs']['description'])

    def test_create_unsupported_markdown_is_rejected(self):
        text = "text\n\n```\n```\n"
        req, data = self._create(field_description=text,
                                 field_description_format='markdown')
        self.assertEqual(0, self._count())
        self.assertEqual(
            ["Description: Empty code blocks are not supported."],
            [str(w) for w in req.chrome['warnings']])
        self.assertEqual({'format': 'markdown', 'text': text,
                          'conversion_failed': True},
                         data['text_inputs']['description'])

    def test_create_wiki_only_description(self):
        text = "text\n----\n{{{#!python lineno\nprint(1)\n}}}"
        req, data = self._create(field_description=text,
                                 field_description_format='wiki')
        self.assertIsNone(data)
        self.assertEqual(text, Ticket(self.env, 1)['description'])

    def test_create_rejected_by_other_validation_keeps_draft(self):
        text = "**draft**"
        req, data = self._create(field_summary='',
                                 field_description=text,
                                 field_description_format='markdown')
        self.assertEqual(0, self._count())
        self.assertEqual({'format': 'markdown', 'text': text},
                         data['text_inputs']['description'])
        # the preview is rendered from the converted Trac Wiki text
        self.assertEqual("**draft**\n", data['ticket']['description'])

    def test_create_preview_and_save_use_the_same_conversion(self):
        text = "| a | b |\n| - | - |\n| 1 | ![i](https://e.com/i.png) |"
        req, data = self._create(field_description=text, preview='1',
                                 field_description_format='markdown')
        previewed = data['ticket']['description']
        self.assertEqual(0, self._count())
        self._create(field_description=text,
                     field_description_format='markdown')
        self.assertEqual(previewed, Ticket(self.env, 1)['description'])
        self.assertIn("[[Image(https://e.com/i.png, nolink, alt=i)]]", previewed)

    # Updating tickets

    def test_update_description_with_markdown(self):
        self._ticket(description="old")
        self._update(field_description="## Heading\n\n*emph* text\n",
                     field_description_format='markdown')
        ticket = Ticket(self.env, 1)
        self.assertEqual("== Heading ==\n\n''emph'' text\n",
                         ticket['description'])
        self.assertEqual(('old', ticket['description']),
                         tuple(ticket.get_change(1)['fields']['description']
                               [k] for k in ('old', 'new')))

    def test_add_comment_with_markdown(self):
        self._ticket()
        text = "see [#1](ticket:1)\n\n- a\n- b"
        self._update(comment=text, comment_format='markdown')
        self.assertEqual("see [ticket:1 #1]\n\n * a\n * b\n",
                         Ticket(self.env, 1).get_change(1)['fields']
                         ['comment']['new'])

    def test_preview_and_save_long_markdown_comment_with_html(self):
        ticket = self._ticket()
        line = 'word ' * 1500 + 'end'
        text = '<div><strong>Title</strong></div>\n\n' + line
        req, data = self._update(comment=text, comment_format='markdown',
                                 submit=None, preview='1')
        expected = '**Title**\n\n' + line + '\n'
        self.assertEqual(expected, data['change_preview']['comment'])
        self._update(comment=text, comment_format='markdown')
        self.assertEqual(expected, self.module._comment_text(
            ticket.get_change(1)))

    def test_add_comment_in_wiki_with_links_without_label(self):
        self._ticket()
        text = "see [comment:1:ticket:1] and [ticket:1] and [http://e.com/]"
        req, data = self._update(comment=text, comment_format='wiki')
        self.assertIsNone(data)
        self.assertEqual(text, Ticket(self.env, 1).get_change(1)['fields']
                               ['comment']['new'])

    def test_add_comment_without_format_is_wiki(self):
        self._ticket()
        self._update(comment="''text''")
        self.assertEqual("''text''",
                         Ticket(self.env, 1).get_change(1)['fields']
                         ['comment']['new'])

    def test_changed_wiki_only_fields_without_format(self):
        original = self._ticket(description="old description")
        original.save_changes('user1', 'old comment')
        self._update(field_description='[[BR]]', comment='[[BR]]')
        text = '{{{#!python lineno\nprint(1)\n}}}'
        req, data = self._post('/ticket/1', edit_comment='1', cnum_edit='1',
                               edited_comment=text,
                               view_time=self._view_time())
        self.assertIsNone(data)
        ticket = Ticket(self.env, 1)
        self.assertEqual('[[BR]]', ticket['description'])
        self.assertEqual(text, self.module._comment_text(ticket.get_change(1)))
        self.assertEqual('[[BR]]',
                         self.module._comment_text(ticket.get_change(2)))

    def test_add_comment_with_unsupported_markdown_is_rejected(self):
        self._ticket()
        text = "```\n```"
        req, data = self._update(comment=text, comment_format='markdown')
        self.assertIsNotNone(data)
        self.assertIsNone(Ticket(self.env, 1).get_change(1))
        self.assertEqual(['Comment: Empty code blocks are not supported.'],
                         [str(w) for w in req.chrome['warnings']])
        self.assertEqual({'format': 'markdown', 'text': text},
                         data['text_inputs']['comment'])
        # nothing of the comment is previewed
        self.assertFalse(data['change_preview']['comment'])

    def test_add_wiki_reply_with_processor(self):
        ticket = self._ticket()
        ticket.save_changes('user1', '{{{#!python lineno\nprint(1)\n}}}')
        text = ("Replying to [comment:1 user1]:\n"
                "> {{{#!python lineno\n> print(1)\n> }}}\n\nThanks.")
        req, data = self._update(comment=text, comment_format='wiki',
                                 replyto='1', submit=None, preview='1')
        self.assertEqual(text, data['change_preview']['comment'])
        self._update(comment=text, comment_format='wiki', replyto='1')
        self.assertEqual(text, self.module._comment_text(ticket.get_change(2)))

    def test_comment_preview_equals_saved_comment(self):
        self._ticket()
        text = "# Head\n\n> quoted\n\n`code` and ![a](p.png \"t\")"
        req, data = self._update(comment=text, comment_format='markdown',
                                 submit=None, preview='1')
        previewed = data['change_preview']['comment']
        self.assertIsNone(Ticket(self.env, 1).get_change(1))
        self._update(comment=text, comment_format='markdown')
        self.assertEqual(previewed, Ticket(self.env, 1).get_change(1)
                                    ['fields']['comment']['new'])

    def test_edit_comment_with_markdown(self):
        ticket = self._ticket()
        ticket.save_changes('user1', "''old''")
        req, data = self._post('/ticket/1', edit_comment='1', cnum_edit='1',
                               edited_comment="**new**\n",
                               edited_comment_format='markdown',
                               view_time=self._view_time())
        self.assertIsNone(data)
        self.assertEqual("**new**\n", Ticket(self.env, 1).get_change(1)
                                      ['fields']['comment']['new'])

    def test_edit_comment_with_unsupported_markdown_is_rejected(self):
        ticket = self._ticket()
        ticket.save_changes('user1', "''old''")
        req, data = self._post('/ticket/1', edit_comment='1', cnum_edit='1',
                               edited_comment="a\n\n```\n```",
                               edited_comment_format='markdown',
                               view_time=self._view_time())
        self.assertEqual("''old''", Ticket(self.env, 1).get_change(1)
                                    ['fields']['comment']['new'])
        self.assertEqual(1, len(req.chrome['warnings']))
        self.assertEqual({'format': 'markdown', 'text': "a\n\n```\n```"},
                         data['text_inputs']['edited_comment'])
        self.assertEqual('', data['edited_comment'])

    def test_invalid_markdown_comment_preview_keeps_draft_without_preview(self):
        ticket = self._ticket()
        ticket.save_changes('user1', 'saved comment')
        args = {'preview_comment': '1', 'cnum_edit': '1',
                'edited_comment_format': 'markdown',
                'edited_comment': '```\n```'}
        req, data = self._post('/ticket/1', **args)
        self.assertEqual({'format': 'markdown', 'text': '```\n```'},
                         data['text_inputs']['edited_comment'])
        self.assertEqual('', data['edited_comment'])
        self.assertIn('Empty code blocks', str(req.chrome['warnings'][0]))

        req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                          authname='user1', args=args)
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        self.assertTrue(self.module.match_request(req))
        with self.assertRaises(RequestDone):
            self.module.process_request(req)
        response = req.response_sent.getvalue()
        self.assertIn(b'Empty code blocks', response)
        self.assertNotIn(b'saved comment', response)

    def test_xhr_comment_preview_rejects_invalid_arguments(self):
        self._ticket()
        for text_format in ('unknown', 'markdown'):
            req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                              authname='user1',
                              args={'preview_comment': '1',
                                    'edited_comment_format': text_format,
                                    'edited_comment': 'text'})
            req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
            self.assertTrue(self.module.match_request(req))
            with self.subTest(text_format=text_format), \
                    self.assertRaises(HTTPBadRequest):
                self.module.process_request(req)

    def test_missing_markdown_dependency_keeps_wiki_available(self):
        ticket = self._ticket()
        with patch('trac.wiki.markdown_convert._md_parser', None), \
                patch.dict('sys.modules', {'markdown_it': None}):
            req, data = self._update(comment='[[BR]]', comment_format='wiki')
            self.assertIsNone(data)
            reply = self._convert(convert_field='comment',
                                  convert_format='markdown', convert_text='')
            self.assertFalse(reply['ok'])
            self.assertIn('markdown-it-py', reply['errors'][0])
        self.assertEqual('[[BR]]',
                         self.module._comment_text(ticket.get_change(1)))

    def test_preview_comment_edit_with_markdown(self):
        ticket = self._ticket()
        ticket.save_changes('user1', "''old''")
        req, data = self._post('/ticket/1', preview_comment='1',
                               cnum_edit='1', edited_comment="*md*",
                               edited_comment_format='markdown')
        self.assertEqual("''md''\n", data['edited_comment'])
        self.assertEqual("*md*", data['text_inputs']['edited_comment']['text'])
        self.assertEqual("''old''", Ticket(self.env, 1).get_change(1)
                                    ['fields']['comment']['new'])

    def test_preview_comment_requires_cnum_and_permission_for_markdown(self):
        ticket = self._ticket()
        ticket.save_changes('user1', "old")
        # a malformed cnum_edit is ignored for Trac Wiki
        req, data = self._post('/ticket/1', preview_comment='1',
                               cnum_edit='abc', edited_comment="text")
        self.assertEqual('text', data['edited_comment'])
        with self.assertRaises(HTTPBadRequest):
            self._post('/ticket/1', preview_comment='1',
                       edited_comment="*md*",
                       edited_comment_format='markdown')
        PermissionSystem(self.env).revoke_permission('anonymous',
                                                     'TICKET_EDIT_COMMENT')
        PermissionSystem(self.env).grant_permission('viewer', 'TICKET_VIEW')
        req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                          authname='viewer',
                          args={'preview_comment': '1', 'cnum_edit': '1',
                                'edited_comment': "*md*",
                                'edited_comment_format': 'markdown'})
        self.assertTrue(self.module.match_request(req))
        with self.assertRaises(PermissionError):
            self.module.process_request(req)

    def test_format_switch_keeps_hint_without_markdown_it(self):
        from trac.web.chrome import Chrome, web_context
        ticket = self._ticket()
        req, data = self._post('/ticket/1', preview_comment='1',
                               edited_comment='text')
        template = Chrome(self.env).load_template('ticket.html')
        render = lambda: Chrome(self.env).render_template(
            req, 'ticket.html', dict(data), {'iterable': False})
        self.assertIn('trac-format-switch', str(render()))
        data['markdown_available'] = False
        html = str(render())
        self.assertNotIn('trac-format-switch', html)
        self.assertIn('trac-format-hint', html)
        self.assertIn('WikiFormatting', html)

    def test_convert_comment_requires_cnum(self):
        ticket = self._ticket()
        ticket.save_changes('user1', "old")
        with self.assertRaises(HTTPBadRequest):
            self._convert(convert_field='edited_comment',
                          convert_format='markdown', convert_text='x')

    def test_markdown_switch_is_hidden_without_markdown_it(self):
        self._ticket()
        req, data = self._post('/ticket/1', preview_comment='1',
                               edited_comment='text')
        self.assertTrue(data['markdown_available'])
        with patch('trac.wiki.markdown_convert.importlib.util.find_spec',
                   return_value=None):
            req, data = self._post('/ticket/1', preview_comment='1',
                                   edited_comment='text')
        self.assertFalse(data['markdown_available'])

    def test_xhr_comment_preview_permissions(self):
        ticket = self._ticket()
        ticket.save_changes('user1', "old")
        ps = PermissionSystem(self.env)
        ps.revoke_permission('anonymous', 'TICKET_VIEW')
        ps.grant_permission('viewer', 'TICKET_VIEW')

        def preview(authname, text_format, text, expected=None):
            req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                              authname=authname,
                              args={'preview_comment': '1', 'cnum_edit': '1',
                                    'edited_comment_format': text_format,
                                    'edited_comment': text})
            req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
            self.assertTrue(self.module.match_request(req))
            if expected is None:
                with self.assertRaises(PermissionError):
                    self.module.process_request(req)
            else:
                with self.assertRaises(RequestDone):
                    self.module.process_request(req)
                self.assertIn(expected, req.response_sent.getvalue())

        preview('anonymous', 'wiki', 'text')
        preview('viewer', 'markdown', '*preview*')
        preview('viewer', 'wiki', 'one[[BR]]two', b'one<br />two')
        preview('user1', 'markdown', '*preview*', b'<em>preview</em>')

    # Existing text

    def test_unsupported_old_description_is_kept(self):
        """A description that can't be converted is saved as is as long as
        it isn't changed."""
        old = "= Title =\n----\n[[BR]]\n"
        self._ticket(description=old)
        # adding a comment ...
        self._update(field_description=old, field_description_format='wiki',
                     comment="thanks", comment_format='wiki')
        ticket = Ticket(self.env, 1)
        self.assertEqual(old, ticket['description'])
        self.assertEqual({'comment'}, set(ticket.get_change(1)['fields']))
        # ... or changing the status
        self.env.config.set('ticket', 'workflow',
                            'ConfigurableTicketWorkflow')
        self._update(field_description=old, field_description_format='wiki',
                     action='resolve', action_resolve_resolve_resolution='fixed')
        self.assertEqual(old, Ticket(self.env, 1)['description'])
        self.assertEqual('closed', Ticket(self.env, 1)['status'])
        self.assertNotIn('description',
                         Ticket(self.env, 1).get_change(2)['fields'])

    def test_unchanged_description_with_crlf_is_not_a_change(self):
        old = "= Title =\n----\n[[BR]]\n"
        self._ticket(description=old)
        self._update(field_description=old.replace('\n', '\r\n'),
                     comment='x')
        self.assertEqual(old, Ticket(self.env, 1)['description'])
        self.assertEqual({'comment'},
                         set(Ticket(self.env, 1).get_change(1)['fields']))

    def test_changed_wiki_only_description_is_saved(self):
        old = "= Title =\n----\n"
        self._ticket(description=old)
        req, data = self._update(field_description=old + "more",
                                 field_description_format='wiki')
        self.assertEqual(old + "more", Ticket(self.env, 1)['description'])
        self.assertIsNone(data)

    def test_whitespace_that_changes_wiki_formatting_is_saved(self):
        self._ticket(description='text')
        req, data = self._update(field_description=' text')
        self.assertEqual(' text', Ticket(self.env, 1)['description'])
        self.assertIsNone(data)

    def test_switching_the_format_only_keeps_the_saved_text(self):
        old = "= Title =\n'''bold''' and ''it''\n * a\n * b\n"
        self._ticket(description=old)
        md = wiki_to_markdown(self.env, old)
        self.assertNotEqual(old, markdown_to_wiki(self.env, md))
        req, data = self._update(field_description=md,
                                 field_description_format='markdown',
                                 comment='', comment_format='wiki')
        self.assertIsNone(data)
        self.assertEqual(old, Ticket(self.env, 1)['description'])
        self.assertIsNone(Ticket(self.env, 1).get_change(1))

    def test_switching_the_comment_format_only_keeps_the_text(self):
        old = "'''bold''' text"
        ticket = self._ticket()
        ticket.save_changes('user1', old)
        md = wiki_to_markdown(self.env, old)
        self._post('/ticket/1', edit_comment='1', cnum_edit='1',
                   edited_comment=md, edited_comment_format='markdown',
                   view_time=self._view_time())
        self.assertEqual(old, Ticket(self.env, 1).get_change(1)
                              ['fields']['comment']['new'])
        self.assertEqual(1, len(Ticket(self.env, 1)
                                .get_comment_history(1)))

    def test_unchanged_markdown_survives_newline_setting_change(self):
        self.env.config.set('ticket', 'preserve_newlines', 'enabled')
        old = "one\ntwo"
        ticket = self._ticket(description=old)
        ticket.save_changes('user1', old)
        desc = self._convert(convert_format='markdown', convert_text=old)
        edit = self._convert(convert_field='edited_comment', convert_cnum='1',
                             convert_format='markdown', convert_text=old)
        self.assertEqual("one\\\ntwo\n", desc['text'])
        self.env.config.set('ticket', 'preserve_newlines', 'disabled')
        del self.module.must_preserve_newlines
        self.assertFalse(self.module.must_preserve_newlines)

        with patch('trac.ticket.web_ui.wiki_to_markdown') as compare:
            reply = self._convert(convert_format='wiki',
                                  convert_text=desc['text'],
                                  convert_baseline=desc['baseline'])
            self.assertEqual(old, reply['text'])
            self._update(field_description=desc['text'].replace('\n', '\r\n'),
                         field_description_format='markdown',
                         markdown_baseline_field_description=desc['baseline'])
            self._post('/ticket/1', edit_comment='1', cnum_edit='1',
                       edited_comment=edit['text'],
                       edited_comment_format='markdown',
                       markdown_baseline_edited_comment=edit['baseline'])
            compare.assert_not_called()
        ticket = Ticket(self.env, 1)
        self.assertEqual(old, ticket['description'])
        self.assertIsNone(ticket.get_change(2))
        self.assertEqual(1, len(ticket.get_comment_history(1)))

    def test_changed_markdown_does_not_convert_baseline_again(self):
        old = "'''original'''"
        self._ticket(description=old)
        reply = self._convert(convert_format='markdown',
                              convert_text="'''updated'''")
        args = {'field_description_format': 'markdown',
                'field_description': reply['text'],
                'markdown_baseline_field_description': reply['baseline']}
        with patch('trac.ticket.web_ui.wiki_to_markdown') as compare:
            req, preview = self._update(submit=None, preview='1', **args)
            self._update(**args)
            compare.assert_not_called()
        expected = "**updated**\n"
        self.assertEqual(expected, preview['ticket']['description'])
        self.assertEqual(expected, Ticket(self.env, 1)['description'])

    def test_stale_markdown_baseline_does_not_overwrite_newer_comment(self):
        old = "'''original'''"
        ticket = self._ticket()
        ticket.save_changes('user1', old)
        reply = self._convert(convert_field='edited_comment', convert_cnum='1',
                              convert_format='markdown', convert_text=old)
        change = ticket.get_change(1)
        ticket.modify_comment(change['date'], 'user1', 'newer')
        req, data = self._post('/ticket/1', edit_comment='1', cnum_edit='1',
                               edited_comment=reply['text'],
                               edited_comment_format='markdown',
                               markdown_baseline_edited_comment=
                                   reply['baseline'])
        self.assertIn('saved text changed', str(req.chrome['warnings'][0]))
        self.assertEqual('newer',
                         self.module._comment_text(ticket.get_change(1)))
        self.assertEqual(reply['text'],
                         data['text_inputs']['edited_comment']['text'])

    def test_invalid_markdown_description_preserves_ticket_and_draft(self):
        old = 'saved description'
        self._ticket(description=old)
        req, data = self._update(field_description='```\n```',
                                 field_description_format='markdown')
        self.assertEqual(old, data['ticket']['description'])
        self.assertEqual(old, Ticket(self.env, 1)['description'])
        self.assertNotIn('description', data['change_preview']['fields'])
        self.assertEqual({'format': 'markdown', 'text': '```\n```',
                          'conversion_failed': True},
                         data['text_inputs']['description'])

    # Conflicts

    def test_markdown_comment_detects_collisions(self):
        ticket = self._ticket()
        view_time = self._view_time()
        ticket.save_changes('user2', 'someone else')
        req, data = self._update(comment='mine', comment_format='markdown',
                                 view_time=view_time, start_time=view_time)
        self.assertIsNotNone(data)
        self.assertEqual(1, len(Ticket(self.env, 1).get_changelog()))
        self.assertTrue(any('modified' in str(w)
                            for w in req.chrome['warnings']))

    # Conversion requests

    def _convert(self, tid=1, authname='user1', **args):
        args.setdefault('convert_field', 'description')
        path = '/ticket/%d' % tid if tid else '/newticket'
        req = MockRequest(self.env, method='POST', path_info=path,
                          authname=authname, args=args)
        self.assertTrue(self.module.match_request(req))
        with self.assertRaises(RequestDone):
            self.module.process_request(req)
        self.assertEqual('application/json;charset=utf-8',
                         req.headers_sent['Content-Type'])
        return json.loads(req.response_sent.getvalue().decode('utf-8'))

    def test_convert_to_markdown_and_back(self):
        self._ticket(description="= T =\n''x''")
        reply = self._convert(convert_format='markdown',
                              convert_text="= T =\n''x''")
        self.assertTrue(reply['ok'])
        self.assertEqual('markdown', reply['format'])
        self.assertEqual("# T\n\n*x*\n", reply['text'])
        self.assertRegex(reply['baseline'], r'^[0-9a-f]{64}:[0-9a-f]{64}$')
        reply = self._convert(convert_format='wiki',
                              convert_text="# T\n\n*y*\n")
        self.assertEqual({'ok': True, 'format': 'wiki',
                          'text': "= T =\n\n''y''\n"}, reply)

    def test_last_format_opens_convertible_existing_text_in_markdown(self):
        original = "'''bold''' and ''italic''"
        ticket = self._ticket(description=original)
        req = MockRequest(self.env, authname='user1', args={'id': '1'})
        req.session['ticket_text_format'] = 'markdown'
        _, data = self.module.process_request(req)
        editor = data['initial_ticket_text']
        input_ = editor(original, saved=True)
        self.assertEqual('markdown', input_['format'])
        self.assertEqual("**bold** and *italic*\n", input_['text'])
        self.assertEqual('markdown', editor('')['format'])
        legacy = '> ' * 21 + 'quote'
        self.assertEqual({'format': 'wiki', 'text': legacy}, editor(legacy))
        self._update(field_description=input_['text'],
                     field_description_format='markdown',
                     markdown_baseline_field_description=input_['baseline'],
                     comment='next')
        self.assertNotIn('description', ticket.get_change(1)['fields'])

    def test_convert_of_unchanged_text_gives_the_saved_text(self):
        old = "= T =\n\n{{{\n#!python\nprint(1)\n}}}"
        self._ticket(description=old)
        reply = self._convert(convert_format='wiki',
                              convert_text=wiki_to_markdown(self.env, old))
        self.assertEqual(old, reply['text'])

    def test_markdown_code_language_is_previewed_and_saved(self):
        ticket = self._ticket()
        text = "```python\nprint(1)\n```"
        req, data = self._update(comment=text, comment_format='markdown',
                                 submit=None, preview='1')
        preview = data['change_preview']['comment']
        header = '#!python' if get_pygments_renderer(self.env) else ''
        self.assertEqual("{{{%s\nprint(1)\n}}}\n" % header, preview)
        self._update(comment=text, comment_format='markdown')
        self.assertEqual(preview,
                         self.module._comment_text(ticket.get_change(1)))

    def test_text_and_go_code_blocks_can_be_previewed_and_saved(self):
        ticket = self._ticket()
        message = "```text\n通常起動：\n  手順\n\n復旧：\n  手順\n```\n\n" \
                  "```go\npackage main\n```\n"
        header = '#!pygments/go' if get_pygments_renderer(self.env) else ''
        expected = ("{{{\n通常起動：\n  手順\n\n復旧：\n  手順\n}}}\n\n"
                    "{{{%s\npackage main\n}}}\n" % header)
        reply = self._convert(convert_format='wiki', convert_text=message)
        self.assertEqual(expected, reply['text'])
        req, data = self._update(comment=message, comment_format='markdown',
                                 submit=None, preview='1')
        self.assertEqual(expected, data['change_preview']['comment'])
        self._update(comment=message, comment_format='markdown')
        self.assertEqual(expected,
                         self.module._comment_text(ticket.get_change(1)))

    def test_conversion_limit_does_not_apply_to_wiki_save(self):
        ticket = self._ticket()
        text = "word " * 2000 + "end"
        reply = self._convert(convert_format='markdown',
                              convert_field='comment', convert_text=text)
        self.assertFalse(reply['ok'])
        req, data = self._update(comment=text, comment_format='markdown')
        self.assertEqual({'format': 'markdown', 'text': text},
                         data['text_inputs']['comment'])
        self.assertIsNone(ticket.get_change(1))
        self._update(comment=text, comment_format='wiki')
        self.assertEqual(text, self.module._comment_text(ticket.get_change(1)))

    def test_convert_failure_is_reported(self):
        self._ticket()
        reply = self._convert(convert_format='markdown',
                              convert_text='> ' * 21 + 'quote')
        self.assertFalse(reply['ok'])
        self.assertEqual(['The text has too many nested blocks.'],
                         reply['errors'])
        reply = self._convert(convert_format='wiki', convert_text="```\n```")
        self.assertEqual(['Empty code blocks are not supported.'], reply['errors'])

    def test_convert_in_new_ticket(self):
        reply = self._convert(tid=None, convert_format='wiki',
                              convert_text="**b**")
        self.assertEqual("**b**\n", reply['text'])

    def test_convert_requires_permission_of_the_field(self):
        ps = PermissionSystem(self.env)
        ps.revoke_permission('authenticated', 'TICKET_MODIFY')
        ps.grant_permission('append', 'TICKET_VIEW')
        ps.grant_permission('append', 'TICKET_APPEND')
        ps.grant_permission('editor', 'TICKET_VIEW')
        ps.grant_permission('editor', 'TICKET_EDIT_COMMENT')
        ps.grant_permission('editor', 'TICKET_EDIT_DESCRIPTION')
        ticket = self._ticket(reporter='someone')
        ticket.save_changes('user1', 'text')
        # (field, user allowed, user refused)
        for args, allowed, refused in (
                ({'convert_field': 'description'}, 'editor', 'append'),
                ({'convert_field': 'comment'}, 'append', 'editor'),
                ({'convert_field': 'edited_comment', 'convert_cnum': '1'},
                 'editor', 'append')):
            self._convert(authname=allowed, convert_format='markdown',
                          convert_text='x', **args)
            with self.assertRaises(PermissionError):
                self._convert(authname=refused, convert_format='markdown',
                              convert_text='x', **args)

    def test_convert_does_not_change_anything(self):
        ticket = self._ticket(description='old')
        self._convert(convert_format='markdown', convert_text='new',
                      comment='ignored')
        self.assertEqual('old', Ticket(self.env, 1)['description'])
        self.assertEqual([], Ticket(self.env, 1).get_changelog())

    def test_convert_rejects_invalid_requests(self):
        self._ticket()
        for args in ({'convert_format': 'html'},
                     {'convert_format': 'markdown',
                      'convert_field': 'summary'},
                     {'convert_format': 'markdown',
                      'convert_field': 'edited_comment'},
                     {'convert_format': 'markdown',
                      'convert_field': 'edited_comment',
                      'convert_cnum': 'x'}):
            with self.assertRaises(HTTPBadRequest):
                self._convert(**args)
        with self.assertRaises(TracError):
            self._convert(convert_format='markdown', convert_cnum='9',
                          convert_field='edited_comment')

    def test_convert_requires_form_token(self):
        """The conversion is a POST handled by the dispatcher, which
        checks the form token."""
        self._ticket()
        req = MockRequest(self.env, method='POST', path_info='/ticket/1',
                          authname='user1', form_token='token',
                          args={'convert_field': 'description',
                                'convert_format': 'markdown',
                                'convert_text': 'x'})
        req.environ['CONTENT_TYPE'] = 'application/x-www-form-urlencoded'
        with self.assertRaises(HTTPBadRequest) as cm:
            RequestDispatcher(self.env).dispatch(req)
        self.assertIn('form token', str(cm.exception))

    def test_newlines_follow_the_preserve_newlines_option(self):
        self.env.config.set('ticket', 'preserve_newlines', 'disabled')
        self._ticket()
        self._update(comment="a\nb  \nc", comment_format='markdown')
        self.assertEqual("a\nb\\\\\nc\n", Ticket(self.env, 1)
                         .get_change(1)['fields']['comment']['new'])
        self.env.config.set('ticket', 'preserve_newlines', 'enabled')
        self.module = TicketModule(self.env)
        self._update(comment="a\nb", comment_format='markdown')
        self.assertEqual("a\nb\n", Ticket(self.env, 1).get_change(2)
                         ['fields']['comment']['new'])



class TicketDraftAttachmentTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub(default_data=True)
        self.env.path = mkdtemp()
        PermissionSystem(self.env).grant_permission('user1', 'TICKET_ADMIN')
        self.module = TicketModule(self.env)

    def tearDown(self):
        self.env.reset_db_and_disk()

    def _request(self, files, **args):
        args = dict({'action': 'create', 'submit_editor_attachments': '1',
                     'field_summary': 'New ticket',
                     'field_description': '**Start**',
                     'field_description_format': 'markdown'}, **args)
        args['editor_attachment'] = [Mock(filename=name, file=io.BytesIO(raw))
                                     for name, raw in files]
        req = MockRequest(self.env, method='POST', path_info='/newticket',
                          authname='user1', args=args)
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        self.assertTrue(self.module.match_request(req))
        return req

    def _post(self, files, **args):
        req = self._request(files, **args)
        with self.assertRaises(RequestDone):
            self.module.process_request(req)
        self.assertEqual('application/json;charset=utf-8',
                         req.headers_sent['Content-Type'])
        self.status = req.status_sent[0]
        return json.loads(req.response_sent.getvalue())

    def test_create_saves_multiple_files_and_uses_actual_filenames(self):
        result = self._post([('same.PNG', b'first'), ('same.PNG', b'second'),
                             ('notes (rev1).txt', b'third'), ('vector.svg', b'svg')])
        self.assertTrue(result['ok'])
        ticket = Ticket(self.env, 1)
        self.assertIn('**Start**', ticket['description'])
        self.assertIn('[[Image(same.PNG, nolink)]]', ticket['description'])
        self.assertIn('[[Image(same.2.PNG, nolink)]]', ticket['description'])
        self.assertIn('[attachment:vector.svg]', ticket['description'])
        self.assertIn('[attachment:./notes%20%28rev1%29.txt]',
                      ticket['description'])
        payloads = {}
        for attachment in Attachment.select(self.env, 'ticket', 1):
            with attachment.open() as stream:
                payloads[attachment.filename] = stream.read()
        self.assertEqual({'same.PNG': b'first', 'same.2.PNG': b'second',
                          'notes (rev1).txt': b'third', 'vector.svg': b'svg'},
                         payloads)

    def test_workflow_side_effect_failure_reports_created_ticket(self):
        saved = []

        def fail(_req, ticket, _action):
            with Attachment(self.env, 'ticket', ticket.id, 'a.txt').open() as f:
                saved.append((Ticket(self.env, ticket.id)['summary'], f.read()))
            raise OSError('workflow backend detail')

        with patch.object(ConfigurableTicketWorkflow, 'apply_action_side_effects',
                          side_effect=fail) as apply, \
                patch.object(NotificationSystem, 'notify') as notify:
            result = self._post([('a.txt', b'file')])
        apply.assert_called_once()
        notify.assert_called_once()  # attachment event, not ticket creation
        self.assertEqual('attachment added', notify.call_args.args[0].category)
        self.assertEqual([('New ticket', b'file')], saved)
        self.assertTrue(result['ok'])
        self.assertEqual('/trac.cgi/ticket/1', result['href'])
        self.assertIn('The ticket was created', ' '.join(result['notices']))
        self.assertNotIn('workflow backend detail', ' '.join(result['notices']))
        self.assertEqual('New ticket', Ticket(self.env, 1)['summary'])
        with Attachment(self.env, 'ticket', 1, 'a.txt').open() as stream:
            self.assertEqual(b'file', stream.read())

    def test_invalid_attachment_rolls_back_ticket_and_files(self):
        self.env.config.set('attachment', 'max_size', 10)
        with patch.object(Attachment, 'notify_added') as notify, \
                patch.object(Ticket, 'notify_created') as notify_ticket:
            result = self._post([('a.txt', b'valid'), ('b.txt', b'x' * 11)])
        self.assertFalse(result['ok'])
        self.assertTrue(result['errors'])
        notify.assert_not_called()
        notify_ticket.assert_not_called()
        self._assert_nothing_saved()

    def test_preview_does_not_save_uploads(self):
        req = self._request([('a.txt', b'valid')], preview='1')
        self.assertEqual('ticket_box.html',
                         self.module.process_request(req)[0])
        self._assert_nothing_saved()

    def test_invalid_ticket_leaves_uploads_unsaved(self):
        result = self._post([('a.txt', b'valid')], field_summary='')
        self.assertFalse(result['ok'])
        self.assertTrue(result['errors'])
        self._assert_nothing_saved()

    def test_permission_failure_returns_json_without_creating_ticket(self):
        original = PermissionCache.require

        def require(permissions, action, *args, **kwargs):
            if action == 'ATTACHMENT_CREATE':
                raise PermissionError(action, env=self.env)
            return original(permissions, action, *args, **kwargs)

        with patch.object(PermissionCache, 'require', require):
            result = self._post([('a.txt', b'file')])
        self.assertTrue(self.status.startswith('403'))
        self.assertFalse(result['ok'])
        self.assertIn('ATTACHMENT_CREATE', result['errors'][0])
        self._assert_nothing_saved()

    def test_final_description_is_validated_before_creation(self):
        self.env.config.set('ticket', 'max_description_size', '20')
        result = self._post([('longfilename.png', b'data')])
        self.assertFalse(result['ok'])
        self.assertTrue(self.status.startswith('400'))
        self.assertIn('20 characters', ' '.join(result['errors']))
        self._assert_nothing_saved()

    def test_db_error_during_second_write_rolls_back_and_returns_json(self):
        original = Attachment._create_unique_file

        def create_file(attachment, directory, filename, **kwargs):
            if filename == 'b.png':
                raise self.env.db_exc.OperationalError('database detail')
            return original(attachment, directory, filename, **kwargs)

        with patch.object(Attachment, '_create_unique_file', create_file), \
                patch.object(Attachment, 'notify_added') as notify, \
                patch.object(Ticket, 'notify_created') as notify_ticket:
            result = self._post([('a.png', b'first'), ('b.png', b'second')])
        self.assertTrue(self.status.startswith('500'))
        self.assertFalse(result['ok'])
        self.assertIn('The ticket was not created', result['errors'][0])
        self.assertNotIn('database detail', ' '.join(result['errors']))
        notify.assert_not_called()
        notify_ticket.assert_not_called()
        self._assert_nothing_saved()

    def test_special_filenames_use_local_names_and_display_real_label(self):
        filenames = ('最終版 (2), [a].png', 'my notes (v2) [a] #2.txt')
        with patch.object(Ticket, 'notify_created', autospec=True) as notify:
            result = self._post([(name, b'data') for name in filenames])
        self.assertTrue(result['ok'])
        ticket = Ticket(self.env, 1)
        self.assertEqual(ticket['description'], notify.call_args.args[0]['description'])
        self.assertNotIn('/ticket/', ticket['description'])
        for prefix in ('/new-path', '/another/application-path'):
            req = MockRequest(self.env, authname='user1', script_name=prefix)
            html = str(format_to_html(self.env, web_context(req, ticket.resource),
                                      ticket['description']))
            self.assertIn(prefix + '/raw-attachment/ticket/1/', html)
            self.assertIn(prefix + '/attachment/ticket/1/', html)
            self.assertIn('>' + filenames[1] + '</a>', html)
            self.assertNotIn('missing attachment', html)

    def _assert_nothing_saved(self):
        self.assertEqual([], self.env.db_query("SELECT id FROM ticket"))
        self.assertEqual([], self.env.db_query("SELECT filename FROM attachment"))
        self.assertFalse(any(path.is_file() for path in
                             Path(self.env.attachments_dir).rglob('*')))
        # The shared realm directory may remain; per-ticket ones must not.
        self.assertFalse(any(path.is_dir() for path in
                             Path(self.env.attachments_dir).rglob('*/*')))


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(TicketModuleTestCase))
    suite.addTest(makeSuite(MarkdownInputTestCase))
    suite.addTest(makeSuite(TicketDraftAttachmentTestCase))
    suite.addTest(makeSuite(CustomFieldMaxSizeTestCase))
    suite.addTest(makeSuite(DefaultTicketPolicyTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
