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

Authentication cookie storage
-----------------------------

Run ``trac-admin <environment> upgrade`` before serving requests with this
version. The upgrade hashes stored authentication cookies and preserves
existing sessions. Earlier database backups may still contain the original
cookie values.
