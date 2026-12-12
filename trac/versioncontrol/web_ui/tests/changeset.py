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
# history and logs, available at https://trac.edgewall.org/.

import io
import unittest
from unittest.mock import Mock, patch

from trac.core import TracError
from trac.resource import Resource
from trac.test import EnvironmentStub, MockRequest, makeSuite
from trac.versioncontrol.api import Changeset, Node, RepositoryManager
from trac.versioncontrol.web_ui.changeset import AnyDiffModule, ChangesetModule
from trac.web.api import RequestDone


class ChangesetModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.cm = ChangesetModule(self.env)

    def test_default_repository_not_configured(self):
        """Test for regression of https://trac.edgewall.org/ticket/11599."""
        req = MockRequest(self.env, args={'new_path': '/'})
        self.assertRaises(TracError, self.cm.process_request, req)

    def test_properties_diff_view_modes(self):
        repos = Mock(reponame='', resource=Resource('repository', ''),
                     display_rev=str, short_rev=str, normalize_rev=int,
                     normalize_path=lambda path: path.lstrip('/'))

        def node(path, rev, text):
            return Mock(path=path, created_path=path, rev=rev, created_rev=rev,
                        content_type='text/plain',
                        resource=repos.resource.child('source', path, rev),
                        is_viewable=Mock(return_value=True),
                        get_properties=Mock(return_value={}),
                        get_content_length=Mock(return_value=len(text)),
                        get_content=Mock(side_effect=lambda: io.BytesIO(text)))

        def change(path, before=br'msg=\u524d\u63d0',
                   after=br'msg=\u5909\u66f4'):
            return (node(path, 1, before), node(path, 2, after),
                    Node.FILE, Changeset.EDIT)

        repos.get_changes.return_value = [
            change('messages_ja.properties'),
            change('messages.txt'),
            change('key.properties', br'review\u003dlabel=\u78ba\u8a8d',
                   br'review=label=\u78ba\u8a8d'),
        ]
        for mode in ('original', 'converted'):
            with self.subTest(mode=mode):
                req = MockRequest(self.env, args={
                    'new': '2', 'old': '1', 'new_path': '/',
                    'properties_unicode': mode,
                })
                with patch.object(RepositoryManager, 'get_repository_by_path',
                                  return_value=('', repos, '/')):
                    _, data = self.cm.process_request(req)
                self.assertTrue(data['has_properties_diffs'])
                properties, plain, key = data['changes']
                key_line = key['diffs'][0][0]['base']['lines'][0]
                self.assertIn(r'\u003d', key_line)
                if mode == 'converted':
                    self.assertIn('確認', key_line)
                properties_line = properties['diffs'][0][0]['base']['lines'][0]
                plain_line = plain['diffs'][0][0]['base']['lines'][0]
                if mode == 'converted':
                    self.assertEqual('msg=<del>前提</del>', properties_line)
                else:
                    self.assertEqual(plain_line, properties_line)
                self.assertIn(r'\u5', plain_line)

    def test_search_labels_identify_named_repositories(self):
        names = ('', 'docs', 'source')
        repositories = []
        with self.env.db_transaction as db:
            for repo_id, name in enumerate(names, 1):
                db("INSERT INTO revision (repos, rev, time, author, message) "
                   "VALUES (%s, %s, %s, %s, %s)",
                   (repo_id, '42', 0, 'alice', 'Update docs'))
                repos = Mock(params={'id': repo_id}, reponame=name,
                             resource=Resource('repository', name))
                repos.normalize_rev.return_value = 42
                repos.display_rev.return_value = '42'
                repos.get_changeset_uid.return_value = (name, 42)
                repositories.append(repos)

        req = MockRequest(self.env)
        with patch.object(RepositoryManager, 'get_real_repositories',
                          return_value=repositories):
            results = {href: title for href, title, *_ in
                       self.cm.get_search_results(req, ['Update'],
                                                  ['changeset'])}
        self.assertEqual({
            req.href.changeset(42): '[42]: Update docs',
            req.href.changeset(42, 'docs'): '[42/docs]: Update docs',
            req.href.changeset(42, 'source'): '[42/source]: Update docs',
        }, results)


class AnyDiffModuleTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.mod = AnyDiffModule(self.env)

    def test_normal(self):
        req = MockRequest(self.env, path_info='/diff', args={'term': '/'})
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        self.assertTrue(self.mod.match_request(req))
        self.assertRaises(RequestDone, self.mod.process_request, req)
        self.assertEqual(b'[]', req.response_sent.getvalue())
        self.assertEqual('application/json;charset=utf-8',
                         req.headers_sent.get('Content-Type'))

    def test_without_term(self):
        req = MockRequest(self.env, path_info='/diff')
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        self.assertTrue(self.mod.match_request(req))
        self.assertRaises(RequestDone, self.mod.process_request, req)
        self.assertEqual(b'[]', req.response_sent.getvalue())
        self.assertEqual('application/json;charset=utf-8',
                         req.headers_sent.get('Content-Type'))


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(ChangesetModuleTestCase))
    suite.addTest(makeSuite(AnyDiffModuleTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
