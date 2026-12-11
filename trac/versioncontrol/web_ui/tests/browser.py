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
import os.path
import posixpath
import unittest
import zipfile
from datetime import datetime
from unittest.mock import patch

from trac.core import Component, TracError, implements
from trac.perm import PermissionError
from trac.resource import ResourceNotFound
from trac.test import Mock, MockRequest, makeSuite
from trac.util.datefmt import utc
from trac.util.text import to_utf8
from trac.versioncontrol.api import (
    Changeset, DbRepositoryProvider, IRepositoryConnector, Node,
    NoSuchChangeset, NoSuchNode, Repository, RepositoryManager)
from trac.versioncontrol.web_ui.browser import BrowserModule, IPropertyRenderer
from trac.web.api import RequestDone
from trac.web.chrome import Chrome
from trac.web.tests.api import RequestHandlerPermissionsTestCaseBase


class MockRepositoryConnector(Component):

    implements(IRepositoryConnector)

    def get_supported_types(self):
        yield 'mock', 8

    def get_repository(self, repos_type, repos_dir, params):
        t = datetime(2017, 3, 31, 12, 34, 56, tzinfo=utc)
        youngest_rev = 1

        def get_changeset(rev):
            message = 'Rev %s' % rev
            return Mock(Changeset, repos, rev, message, 'author', t)

        def get_node(path, rev):
            if 'missing' in path:
                raise NoSuchNode(path, rev)
            basename = posixpath.basename(path)
            if 'file' in basename:
                kind = Node.FILE
                entries = ()
                if 'empty' in basename:
                    content = b''
                    annotations = []
                else:
                    content = b'Contents for %s' % to_utf8(path)
                    annotations = [rev]
            else:
                kind = Node.DIRECTORY
                if 'dir' in basename:
                    entries = ['file.txt']
                else:
                    entries = ['dir1', 'dir2']
                entries = [posixpath.join(path, entry) for entry in entries]
                content = b''
            history = [(path, r, Changeset.ADD if r == rev else Changeset.EDIT)
                       for r in range(rev, 0, -1)]
            properties = {}
            if 'properties' in path:
                properties['mock-1'] = 1
                properties['mock-9'] = 9
            node = Mock(Node, repos, path, rev, kind,
                        created_path=path, created_rev=rev,
                        get_entries=lambda: iter(get_node(entry, rev)
                                                 for entry in entries),
                        get_properties=lambda: properties,
                        get_content=lambda: io.BytesIO(content),
                        get_content_length=lambda: len(content),
                        get_content_type=lambda: 'text/plain',
                        get_last_modified=lambda: t,
                        get_annotations=lambda: annotations,
                        get_history=lambda: iter(history))
            return node

        def normalize_rev(rev):
            try:
                r = int(rev)
            except:
                pass
            else:
                if 0 <= r <= youngest_rev:
                    return r
            raise NoSuchChangeset(rev)

        if params['name'] == 'raise':
            raise TracError("")
        else:
            repos = Mock(Repository, params['name'], params, self.log,
                         get_youngest_rev=lambda: youngest_rev,
                         get_changeset=get_changeset,
                         get_node=get_node,
                         normalize_rev=normalize_rev,
                         previous_rev=lambda rev, path='': None,
                         next_rev=lambda rev, path='': None)
        return repos


class MockPropertyRenderer(Component):

    implements(IPropertyRenderer)

    def match_property(self, name, mode):
        if name.startswith('mock-'):
            return int(name[5:])
        return 0

    def render_property(self, name, mode, context, props):
        return '<name=%(name)r, mode=%(mode)r>' % locals()


class BrowserModulePermissionsTestCase(RequestHandlerPermissionsTestCaseBase):

    authz_policy = """\
[repository:allow@*/source:trunk/dir1@*]
anonymous = !BROWSER_VIEW

[repository:allow@*/source:trunk/dir2/file.txt@*]
anonymous = !FILE_VIEW

[repository:*allow*@*/source:*deny*]
anonymous = !BROWSER_VIEW, !FILE_VIEW

[repository:*deny*@*/source:*allow*]
anonymous = BROWSER_VIEW, FILE_VIEW

[repository:*allow*@*]
anonymous = BROWSER_VIEW, FILE_VIEW

[repository:*deny*@*]
anonymous = !BROWSER_VIEW, !FILE_VIEW

"""

    def setUp(self):
        super().setUp(BrowserModule)
        repodir = os.path.abspath('/')
        provider = DbRepositoryProvider(self.env)
        provider.add_repository('(default)', repodir, 'mock')
        provider.add_repository('allow', repodir, 'mock')
        provider.add_repository('deny', repodir, 'mock')
        provider.add_repository('raise', repodir, 'mock')

    def tearDown(self):
        RepositoryManager(self.env).reload_repositories()
        super().tearDown()

    def test_get_navigation_items_with_browser_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW')
        provider = DbRepositoryProvider(self.env)
        req = MockRequest(self.env, path_info='/')
        self.assertEqual('browser', next(self.get_navigation_items(req))[1])

        provider.remove_repository('allow')
        self.assertEqual('browser', next(self.get_navigation_items(req))[1])

        provider.remove_repository('deny')
        self.assertEqual('browser', next(self.get_navigation_items(req))[1])

        provider.remove_repository('(default)')
        self.assertEqual([], list(self.get_navigation_items(req)))

    def test_get_navigation_items_without_browser_view(self):
        provider = DbRepositoryProvider(self.env)
        req = MockRequest(self.env, path_info='/')
        self.assertEqual('browser', next(self.get_navigation_items(req))[1])

        provider.remove_repository('(default)')
        self.assertEqual('browser', next(self.get_navigation_items(req))[1])

        provider.remove_repository('deny')
        self.assertEqual('browser', next(self.get_navigation_items(req))[1])

        provider.remove_repository('allow')
        self.assertEqual([], list(self.get_navigation_items(req)))

    def test_repository_with_browser_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/')
        rv = self.process_request(req)
        self.assertEqual('', rv[1]['repos'].name)

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/allow')
        rv = self.process_request(req)
        self.assertEqual('allow', rv[1]['repos'].name)

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/deny')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('BROWSER_VIEW', e.action)
            self.assertEqual('source', e.resource.realm)
            self.assertEqual('/', e.resource.id)
            self.assertEqual('repository', e.resource.parent.realm)
            self.assertEqual('deny', e.resource.parent.id)

        DbRepositoryProvider(self.env).remove_repository('(default)')
        req = MockRequest(self.env, path_info='/browser/')
        rv = self.process_request(req)
        self.assertIsNone(rv[1]['repos'])

        req = MockRequest(self.env, path_info='/browser/blah-blah-file')
        try:
            self.process_request(req)
            self.fail('ResourceNotFound not raised')
        except ResourceNotFound as e:
            self.assertEqual('No node blah-blah-file', str(e))

    def test_empty_repository_no_last_change_link(self):
        repos = RepositoryManager(self.env).get_repository('')
        root = repos.get_node('/', repos.youngest_rev)
        root.get_entries = lambda: iter(())
        with patch.object(repos, 'get_node', return_value=root):
            req = MockRequest(self.env, path_info='/browser')
            self.process_request(req)
            self.assertTrue(any('Last Change' in str(link)
                                for link in req.chrome['ctxtnav']))
            with patch.object(repos, 'get_changeset',
                              side_effect=NoSuchChangeset(root.rev)):
                req = MockRequest(self.env, path_info='/browser')
                template, data = self.process_request(req)
                self.assertEqual('browser.html', template)
                self.assertEqual([], data['dir']['entries'])
                self.assertFalse(any('Last Change' in str(link)
                                     for link in req.chrome['ctxtnav']))
                self.assertTrue(any('Revision Log' in str(link)
                                    for link in req.chrome['ctxtnav']))

    def test_properties_preview_view_modes(self):
        repos = RepositoryManager(self.env).get_repository('')
        source = br'message=\u524d\u63d0\u003c'
        for path, mode, expected in (
                ('file.properties', None, source.decode('ascii')),
                ('file.properties', 'converted', 'message=前提&lt;'),
                ('file.txt', 'converted', source.decode('ascii'))):
            with self.subTest(path=path, mode=mode):
                node = repos.get_node(path, repos.youngest_rev)
                node.get_content_length = lambda: len(source)
                args = {'properties_unicode': mode} if mode else {}
                req = MockRequest(self.env, path_info='/browser/' + path,
                                  args=args)
                with patch.object(repos, 'get_node', return_value=node), \
                        patch.object(node, 'get_processed_content',
                                     return_value=io.BytesIO(source)) as read:
                    _, data = self.process_request(req)
                read.assert_called_once_with()
                preview = data['file']['preview']
                self.assertIn(expected, str(preview['rendered']))
                self.assertEqual((mode or 'original') if path.endswith(
                    '.properties') else None, preview.get('properties_unicode'))

    def test_preview_uses_bounded_processed_size(self):
        class ShortReadStream(io.BytesIO):
            def read(self, size):
                return super().read(min(size, 4096))

        limit = 8192
        self.env.config.set('mimeviewer', 'max_preview_size', str(limit))
        repos = RepositoryManager(self.env).get_repository('')
        path = 'file.txt'
        for stored_size, processed_size in ((None, 5000), (None, limit + 40),
                                            (5000, limit + 40), (5000, limit)):
            with self.subTest(stored=stored_size, processed=processed_size):
                source = b'x' * (processed_size - 3) + b'end'
                node = repos.get_node(path, repos.youngest_rev)
                node.get_content_length = lambda: stored_size
                req = MockRequest(self.env, path_info='/browser/' + path)
                with patch.object(repos, 'get_node', return_value=node), \
                        patch.object(node, 'get_processed_content',
                                     return_value=ShortReadStream(source)):
                    _, data = self.process_request(req)
                self.assertEqual(stored_size, data['file']['size'])
                preview = data['file']['preview']
                self.assertEqual(min(processed_size, limit + 1),
                                 preview['size'])
                self.assertEqual(processed_size >= limit,
                                 preview['max_file_size_reached'])
                if processed_size < limit:
                    self.assertIn(source.decode(), str(preview['rendered']))
                else:
                    self.assertIsNone(preview['rendered'])

    def test_directory_xhr_only_fetches_entry_changesets(self):
        repos = RepositoryManager(self.env).get_repository('')
        req = MockRequest(self.env, path_info='/browser/trunk')
        req.environ['HTTP_X_REQUESTED_WITH'] = 'XMLHttpRequest'
        with patch.object(repos, 'get_changeset',
                          wraps=repos.get_changeset) as changeset:
            template, data = self.process_request(req)
        self.assertEqual('dir_entries.html', template)
        self.assertEqual(['dir1', 'dir2'],
                         [entry.name for entry in data['dir']['entries']])
        changeset.assert_called_once_with(repos.youngest_rev)

    def test_repository_without_browser_view(self):
        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/')
        rv = self.process_request(req)
        # cannot view default repository but don't raise PermissionError
        self.assertIsNone(rv[1]['repos'])

        req = MockRequest(self.env, path_info='/browser/allow')
        rv = self.process_request(req)
        self.assertEqual('allow', rv[1]['repos'].name)

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/deny')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('BROWSER_VIEW', e.action)
            self.assertEqual('source', e.resource.realm)
            self.assertEqual('/', e.resource.id)
            self.assertEqual('repository', e.resource.parent.realm)
            self.assertEqual('deny', e.resource.parent.id)

        DbRepositoryProvider(self.env).remove_repository('(default)')
        req = MockRequest(self.env, path_info='/browser/')
        rv = self.process_request(req)
        self.assertIsNone(rv[1]['repos'])

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/blah-blah-file')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('BROWSER_VIEW', e.action)
            self.assertIsNone(e.resource)

    def test_node_with_file_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/file')
        rv = self.process_request(req)
        self.assertEqual('', rv[1]['repos'].name)
        self.assertEqual('file', rv[1]['path'])

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/allow-file')
        rv = self.process_request(req)
        self.assertEqual('', rv[1]['repos'].name)
        self.assertEqual('allow-file', rv[1]['path'])

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/deny-file')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('FILE_VIEW', e.action)
            self.assertEqual('source', e.resource.realm)
            self.assertEqual('deny-file', e.resource.id)
            self.assertEqual('repository', e.resource.parent.realm)
            self.assertEqual('', e.resource.parent.id)

    def test_node_with_blame_view(self):
        repodir = os.path.abspath('/')
        provider = DbRepositoryProvider(self.env)
        provider.add_repository('metachars-&<>"\'-', repodir, 'mock')
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/metachars-&<>"\'-/-&<>"\'-file',
                          args={'annotate': 'blame'})
        rv = self.process_request(req)
        fragment = str(Chrome(self.env).render_fragment(req, *rv))
        self.assertIn(
            {'attrs': {'src': '/trac.cgi/chrome/common/js/blame.js'}},
            req.chrome['scripts'])
        for line in fragment.splitlines():
            if ' enableBlame(' in line:
                break
        else:
            self.fail('Missing enableBlame(...) line')
        self.assertEqual(r'''enableBlame("/trac.cgi/changeset/"'''
                         r''', "metachars-\u0026\u003c\u003e\"'-"'''
                         r''', "-\u0026\u003c\u003e\"'-file");''',
                         line.strip())

    def test_empty_node_with_blame_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/allow/empty-file',
                          args={'annotate': 'blame'})
        rv = self.process_request(req)
        self.assertEqual(0, rv[1]['file']['size'])
        fragment = Chrome(self.env).render_fragment(req, *rv)
        self.assertIn(
            {'attrs': {'src': '/trac.cgi/chrome/common/js/blame.js'}},
            req.chrome['scripts'])
        self.assertIn('(The file is empty)', fragment)

    def test_node_in_allowed_repos_with_file_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/allow/file')
        rv = self.process_request(req)
        self.assertEqual('allow', rv[1]['repos'].name)
        self.assertEqual('file', rv[1]['path'])

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/allow/allow-file')
        rv = self.process_request(req)
        self.assertEqual('allow', rv[1]['repos'].name)
        self.assertEqual('allow-file', rv[1]['path'])

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/allow/deny-file')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('FILE_VIEW', e.action)
            self.assertEqual('source', e.resource.realm)
            self.assertEqual('deny-file', e.resource.id)
            self.assertEqual('repository', e.resource.parent.realm)
            self.assertEqual('allow', e.resource.parent.id)

    def test_node_in_denied_repos_with_file_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/deny/allow-file')
        rv = self.process_request(req)
        self.assertEqual('deny', rv[1]['repos'].name)
        self.assertEqual('allow-file', rv[1]['path'])

        for path in ('file', 'deny-file'):
            req = MockRequest(self.env, authname='anonymous',
                              path_info='/browser/deny/' + path)
            try:
                self.process_request(req)
                self.fail('PermissionError not raised (path: %r)' % path)
            except PermissionError as e:
                self.assertEqual('FILE_VIEW', e.action)
                self.assertEqual('source', e.resource.realm)
                self.assertEqual(path, e.resource.id)
                self.assertEqual('repository', e.resource.parent.realm)
                self.assertEqual('deny', e.resource.parent.id)

    def test_missing_node_with_browser_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW')
        req = MockRequest(self.env, path_info='/browser/allow/missing')
        self.assertRaises(ResourceNotFound, self.process_request, req)
        req = MockRequest(self.env, path_info='/browser/deny/missing')
        self.assertRaises(ResourceNotFound, self.process_request, req)
        req = MockRequest(self.env, path_info='/browser/missing')
        self.assertRaises(ResourceNotFound, self.process_request, req)

    def test_missing_node_without_browser_view(self):
        req = MockRequest(self.env, path_info='/browser/allow/missing')
        self.assertRaises(ResourceNotFound, self.process_request, req)
        req = MockRequest(self.env, path_info='/browser/deny/missing')
        self.assertRaises(ResourceNotFound, self.process_request, req)
        req = MockRequest(self.env, path_info='/browser/missing')
        self.assertRaises(ResourceNotFound, self.process_request, req)

    def test_repository_index_with_hidden_default_repos(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')
        provider = DbRepositoryProvider(self.env)
        provider.modify_repository('(default)', {'hidden': 'enabled'})
        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/')
        template, data = self.process_request(req)
        self.assertIsNone(data['repos'])
        repo_data = data['repo']  # for repository index
        self.assertEqual('allow', repo_data['repositories'][0][0])
        self.assertEqual('raise', repo_data['repositories'][1][0])
        self.assertEqual(2, len(repo_data['repositories']))

    def test_node_in_hidden_default_repos(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW', 'FILE_VIEW')
        provider = DbRepositoryProvider(self.env)
        provider.modify_repository('(default)', {'hidden': 'enabled'})
        req = MockRequest(self.env, path_info='/browser/blah-blah-file')
        template, data = self.process_request(req)
        self.assertEqual('', data['reponame'])
        self.assertEqual('blah-blah-file', data['path'])

    def test_no_viewable_repositories_with_browser_view(self):
        self.grant_perm('anonymous', 'BROWSER_VIEW')
        provider = DbRepositoryProvider(self.env)

        provider.remove_repository('allow')
        provider.remove_repository('(default)')
        provider.remove_repository('raise')

        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/')
        try:
            self.process_request(req)
            self.fail('ResourceNotFound not raised')
        except ResourceNotFound as e:
            self.assertEqual('No viewable repositories', str(e))
        req = MockRequest(self.env, path_info='/browser/allow/')
        try:
            self.process_request(req)
            self.fail('ResourceNotFound not raised')
        except ResourceNotFound as e:
            self.assertEqual('No node allow', str(e))
        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/deny/')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('BROWSER_VIEW', e.action)
            self.assertEqual('source', e.resource.realm)
            self.assertEqual('/', e.resource.id)
            self.assertEqual('repository', e.resource.parent.realm)
            self.assertEqual('deny', e.resource.parent.id)

        provider.remove_repository('deny')
        req = MockRequest(self.env, path_info='/browser/')
        try:
            self.process_request(req)
            self.fail('ResourceNotFound not raised')
        except ResourceNotFound as e:
            self.assertEqual('No viewable repositories', str(e))
        req = MockRequest(self.env, path_info='/browser/deny/')
        try:
            self.process_request(req)
            self.fail('ResourceNotFound not raised')
        except ResourceNotFound as e:
            self.assertEqual('No node deny', str(e))

    def test_no_viewable_repositories_without_browser_view(self):
        provider = DbRepositoryProvider(self.env)
        provider.remove_repository('allow')
        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('BROWSER_VIEW', e.action)
            self.assertIsNone(e.resource)
        provider.remove_repository('deny')
        provider.remove_repository('(default)')
        req = MockRequest(self.env, authname='anonymous',
                          path_info='/browser/')
        try:
            self.process_request(req)
            self.fail('PermissionError not raised')
        except PermissionError as e:
            self.assertEqual('BROWSER_VIEW', e.action)
            self.assertIsNone(e.resource)

    def test_zip_archive(self):
        req = MockRequest(self.env, path_info='/browser/trunk',
                          args={'format': 'zip'})
        self.assertRaises(RequestDone, self.process_request, req)

        z = zipfile.ZipFile(req.response_sent, 'r')
        self.assertEqual(['trunk/dir1/', 'trunk/dir1/file.txt',
                          'trunk/dir2/', 'trunk/dir2/file.txt'],
                         sorted(i.filename for i in z.infolist()))

        zi = z.getinfo('trunk/dir1/')
        self.assertEqual((0o40755 << 16) | 0x10, zi.external_attr)

        zi = z.getinfo('trunk/dir1/file.txt')
        self.assertEqual(0o644 << 16, zi.external_attr)
        self.assertEqual(b'Contents for trunk/dir1/file.txt',
                         z.read('trunk/dir1/file.txt'))
        self.assertEqual((2017, 3, 31, 12, 34, 56), zi.date_time)

        zi = z.getinfo('trunk/dir2/file.txt')
        self.assertEqual(0o644 << 16, zi.external_attr)
        self.assertEqual(b'Contents for trunk/dir2/file.txt',
                         z.read('trunk/dir2/file.txt'))
        self.assertEqual((2017, 3, 31, 12, 34, 56), zi.date_time)

    def test_zip_archive_skips_browser_metadata(self):
        self.env.config.set('browser', 'downloadable_paths', '*')
        repos = RepositoryManager(self.env).get_repository('')
        req = MockRequest(self.env, path_info='/browser', args={'format': 'zip'})
        with patch.object(repos, 'get_changeset',
                          wraps=repos.get_changeset) as changeset, \
                patch.object(BrowserModule, '_render_repository_index',
                             return_value={}) as browser_index:
            self.assertRaises(RequestDone, self.process_request, req)

        with zipfile.ZipFile(req.response_sent) as archive:
            self.assertEqual(['dir1/', 'dir1/file.txt', 'dir2/', 'dir2/file.txt'],
                             archive.namelist())
        changeset.assert_not_called()
        browser_index.assert_not_called()

    def test_zip_archive_respects_node_permissions(self):
        self.env.config.set('browser', 'downloadable_paths', '/allow/trunk')
        req = MockRequest(self.env, path_info='/browser/allow/trunk',
                          authname='anonymous', args={'format': 'zip'})
        self.assertRaises(RequestDone, self.process_request, req)

        with zipfile.ZipFile(req.response_sent) as archive:
            self.assertEqual(['trunk/dir2/'], archive.namelist())

    def test_properties_with_property_renderer(self):
        req = MockRequest(self.env, path_info='/browser/properties/file.txt')
        rv = self.process_request(req)
        self.assertEqual([{'name': 'mock-1', 'rendered': None,
                           'value': "<name='mock-1', mode='browser'>"},
                          {'name': 'mock-9', 'rendered': None,
                           'value': "<name='mock-9', mode='browser'>"}],
                         rv[1]['properties'])


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(makeSuite(BrowserModulePermissionsTestCase))
    return suite


if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
