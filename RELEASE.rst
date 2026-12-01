Release Notes for udi-custom-trac 1.8
=====================================

Upgrade notice for tracd Digest authentication
----------------------------------------------

If your reverse proxy strips a public path prefix before forwarding requests
to ``tracd``, configure ``--digest-public-url`` when upgrading. Without this
setting, Digest sign-in through that proxy fails after the upgrade.

For example, if the proxy forwards ``https://trac.example.org/trac/login`` to
``/login``, add ``--digest-public-url=https://trac.example.org/trac`` to the
``tracd`` startup arguments. The proxy must preserve the remaining path and
query string. Include only the stripped prefix in the public URL. For a prefix
that remains in the forwarded path, keep using ``--base-path``.

Release Notes for Trac 1.6 'Py3' Release
===========================================
September 23, 2023

Highlights
----------
* Supports Python 3.5 and later.
* Drop support for Python 2.

Detailed User Visible Changes
-----------------------------

A detailed view of the changes since 1.4.x can be found in
https://trac.edgewall.org/wiki/TracDev/ReleaseNotes/1.6

Developer-visible changes
-------------------------

A detailed view of the API changes since 1.4.x can be found in
https://trac.edgewall.org/wiki/TracDev/ApiChanges/1.6

Acknowledgements
----------------

Many thanks to the growing number of people who have, and continue to,
support the project. Also our thanks to all people providing feedback
and bug reports that helps us making Trac better, easier to use and
more effective. Starting with the 0.12 release, special thanks go to
our many translators.  Without your invaluable help, Trac would not
evolve. Thank you all.

Finally, we hope that Trac will prove itself useful to like-minded
programmers around the world, and that this release will prove an
improvement over the last version.

Please let us know. :-)

/The Trac Team https://trac.edgewall.org/
