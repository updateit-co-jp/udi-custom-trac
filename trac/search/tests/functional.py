#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright (C) 2016-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import unittest

from trac.tests.functional import FunctionalTestCaseSetup, b, tc


class TestSearchFilterSelection(FunctionalTestCaseSetup):
    def runTest(self):
        """Check persistence of search filters in session (#11292)."""
        filters = ['milestone', 'changeset', 'ticket', 'wiki']
        def setfilters(checked):
            for i, f in enumerate(filters):
                tc.formvalue('fullsearch', f, checked[i])
        def checkfilters(checked):
            for i, f in enumerate(filters):
                is_checked = r'id="%s"[^>]* checked="checked"' % f
                if checked[i]:
                    tc.find(is_checked)
                else:
                    tc.notfind(is_checked)
        self._tester.go_to_front()
        # First sequence:
        tc.follow('^Search')
        seq_a = [True, False, True, False]
        setfilters(seq_a)
        tc.formvalue('fullsearch', 'q', 'anything...')
        tc.submit()
        # In the result page, the filters checkboxes reflect what's
        # been selected
        checkfilters(seq_a)
        # Now, this selection also persists after resetting the search page
        tc.follow('^Search')
        checkfilters(seq_a)
        # Second sequence:
        seq_b = [False, True, False, True]
        setfilters(seq_b)
        tc.formvalue('fullsearch', 'q', 'anything...')
        tc.submit()
        checkfilters(seq_b)
        tc.follow('^Search')
        checkfilters(seq_b)


class TestSearchHighlightQuery(FunctionalTestCaseSetup):
    def runTest(self):
        """Highlight the full search value, excluding the URL fragment."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait

        value = 'highlight=exact'
        tid = self._tester.create_ticket(value)
        href = '%s/search?noquickjump=1&ticket=on&q=%s#results' % (
            self._tester.url, value)
        tc.go(href)
        selector = '#results a[href$="/ticket/%s"] .searchword0' % tid
        match = WebDriverWait(b.driver, 5).until(
            lambda d: d.find_element(By.CSS_SELECTOR, selector))
        self.assertEqual(value, match.text)


class TestSearchHighlightMixedChildren(FunctionalTestCaseSetup):
    def runTest(self):
        """Highlight repeated matches without skipping adjacent elements."""
        self._tester.go_to_front()
        tc.follow('^Search')
        result = b.driver.execute_script("""
          var root = document.createElement('div');
          root.append('Match before MATCH. ');
          var emphasis = document.createElement('em');
          emphasis.textContent = 'match inside';
          root.append(emphasis);
          root.append(' match after');
          jQuery(root).highlightText('match', 'searchword0');
          return Array.from(root.querySelectorAll('.searchword0'),
                            function(el) { return el.textContent; });
        """)
        self.assertEqual(['Match', 'MATCH', 'match', 'match'], result)


def functionalSuite(suite=None):
    if not suite:
        import trac.tests.functional
        suite = trac.tests.functional.functionalSuite()
    suite.addTest(TestSearchFilterSelection())
    suite.addTest(TestSearchHighlightQuery())
    suite.addTest(TestSearchHighlightMixedChildren())
    return suite

test_suite = functionalSuite

if __name__ == '__main__':
    unittest.main(defaultTest='test_suite')
