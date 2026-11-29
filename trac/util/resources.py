# Copyright (c) 2006-2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.

from atexit import register
from contextlib import ExitStack
from importlib.resources import as_file, files
from pathlib import Path
from threading import RLock


_extracted = {}
_extractions = ExitStack()
_extraction_lock = RLock()
register(_extractions.close)


def resource_filename(package, name):
    """Return the filesystem name of a resource for long-lived consumers.

    Jinja and the static file handler keep paths beyond the original call,
    so files extracted from an archive must live until process exit.
    """
    resource = files(package).joinpath(name)
    if isinstance(resource, Path):
        return str(resource)
    key = (package, name)
    with _extraction_lock:
        if key not in _extracted:
            path = _extractions.enter_context(as_file(resource))
            _extracted[key] = str(path)
        return _extracted[key]
