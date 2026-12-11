# -*- coding: utf-8 -*-
#
# Copyright (C) 2003-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import re

from trac.config import ChoiceOption, ConfigurationError, ListOption
from trac.core import *
from trac.util.translation import _


class ISearchSource(Interface):
    """Extension point interface for adding search sources to the search
    system.
    """

    def get_search_filters(req):
        """Return a list of filters that this search source supports.

        Each filter must be a `(name, label[, default])` tuple, where `name` is
        the internal name, `label` is a human-readable name for display and
        `default` is an optional boolean for determining whether this filter
        is searchable by default.
        """

    def get_search_results(req, terms, filters):
        """Return a list of search results matching each search term in `terms`.

        The `filters` parameters is a list of the enabled filters, each item
        being the name of the tuples returned by `get_search_events`.

        The events returned by this function must be tuples of the form
        `(href, title, date, author, excerpt).`
        """


def search_to_sql(db, columns, terms):
    """Convert a search query into an SQL WHERE clause and corresponding
    parameters.

    The result is returned as an `(sql, params)` tuple.
    """
    assert columns and terms

    likes = ['%s %s' % (i, db.like()) for i in columns]
    c = ' OR '.join(likes)
    sql = '(' + ') AND ('.join([c] * len(terms)) + ')'
    args = []
    for t in terms:
        args.extend(['%' + db.like_escape(t) + '%'] * len(columns))
    return sql, tuple(args)


def search_to_regexps(terms):
    """Convert search query terms into regular expressions."""
    return [re.compile(re.escape(term), re.IGNORECASE | re.UNICODE)
            for term in terms]


def shorten_result(text='', keywords=[], maxlen=240, fuzz=60):
    if not text:
        text = ''
    text_low = text.lower()
    beg = -1
    for k in keywords:
        i = text_low.find(k.lower())
        if (-1 < i < beg) or beg == -1:
            beg = i
    excerpt_beg = 0
    if beg > fuzz:
        for sep in ('.', ':', ';', '='):
            eb = text.find(sep, beg - fuzz, beg - 1)
            if eb > -1:
                eb += 1
                break
        else:
            eb = beg - fuzz
        excerpt_beg = eb
    if excerpt_beg < 0:
        excerpt_beg = 0
    msg = text[excerpt_beg:beg+maxlen]
    if beg > fuzz:
        msg = '... ' + msg
    if beg < len(text)-maxlen:
        msg += ' ...'
    return msg


class AnonymousSearchPolicy(Component):
    """Settings and helpers for the anonymous search mode of public sites.

    Nothing is restricted unless `[search] anonymous_search_mode` is
    `public`; logged in users are never restricted.
    """

    BUILTIN_FILTERS = ('wiki', 'ticket', 'milestone', 'changeset')

    anonymous_search_mode = ChoiceOption('search', 'anonymous_search_mode',
        ['legacy', 'public'],
        """Behavior of the search for users who are not logged in.
        `legacy` keeps the search unrestricted. `public` restricts the
        anonymous search to the sources listed in `anonymous_search_filters`,
        excludes tickets as configured by `anonymous_ticket_excluded_*`, limits
        the size of the query and the number of result pages, and disables the
        quick-jump and the saving of the search filters in the session.
        """)

    anonymous_search_filters = ListOption('search', 'anonymous_search_filters',
        default='wiki',
        doc="""Search filters available to anonymous users in the `public`
        mode. Supported are the built-in filters `wiki`, `ticket`, `milestone`
        and `changeset`. If empty, no anonymous search is performed.
        """)

    anonymous_ticket_excluded_statuses = ListOption('search',
        'anonymous_ticket_excluded_statuses', default='',
        doc="""Tickets whose current status is in this list (e.g. `closed`)
        are excluded from the anonymous search in the `public` mode, together
        with their attachments.
        """)

    anonymous_ticket_excluded_resolutions = ListOption('search',
        'anonymous_ticket_excluded_resolutions', default='',
        doc="""Tickets whose current resolution is in this list (e.g.
        `duplicate`) are excluded from the anonymous search in the `public`
        mode, together with their attachments.
        """)

    # Limits of the anonymous search
    MAX_QUERY_LENGTH = 256
    MAX_TERMS = 8
    MAX_PAGE = 10

    def is_restricted(self, req):
        """Return `True` if the search of `req` has to be restricted."""
        return self.anonymous_search_mode == 'public' \
               and not req.is_authenticated

    def allowed_filters(self):
        """Return the list of filter names allowed for anonymous users."""
        filters = list(self.anonymous_search_filters)
        unknown = [f for f in filters if f not in self.BUILTIN_FILTERS]
        if unknown:
            raise ConfigurationError(_(
                "Unknown value %(value)s in [search] anonymous_search_filters."
                " Supported values are: %(supported)s.",
                value=', '.join(unknown),
                supported=', '.join(self.BUILTIN_FILTERS)))
        return filters

    def ticket_exclusion(self):
        """Return `(sql, params)` matching the tickets which can be searched
        anonymously, or `None` if no exclusion is configured.

        A ticket is excluded when its current status or resolution is
        configured. An empty or NULL resolution never excludes a ticket.
        """
        clauses = []
        params = []
        for column, values in (
                ('status', self.anonymous_ticket_excluded_statuses),
                ('resolution', self.anonymous_ticket_excluded_resolutions)):
            values = [v for v in values if v]
            if values:
                clauses.append("COALESCE(%s,'') NOT IN (%s)"
                               % (column, ','.join(['%s'] * len(values))))
                params.extend(values)
        if not clauses:
            return None
        return ' AND '.join(clauses), tuple(params)
