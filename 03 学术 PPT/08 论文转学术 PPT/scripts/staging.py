"""Private staging on POSIX and inherited workspace permissions on Windows."""

import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


@contextmanager
def staging_dir(parent):
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / f".ppt-stage-{uuid4().hex}"
    path.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    try:
        yield path
    finally:
        if path.exists() and path.resolve() == path and path.parent == parent:
            shutil.rmtree(path)
