"""Files the app keeps, on a machine that may be killed at any moment.

Home Assistant OS puts a new file's name on the disk well before its contents (up to half a
minute). When the machine is killed in between, the file is there afterwards, but empty. So an
empty file says nothing by itself. Where a service has nothing to show, that is remembered as
an empty file made read-only, a mark that is kept along with the name; any other empty file
has lost its contents and is asked for again.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path


def lost(st: os.stat_result) -> bool:
    """Whether a file has lost its contents: empty, and not marked as rightly so."""
    return not st.st_size and bool(st.st_mode & stat.S_IWUSR)


def answered(path: Path) -> bool:
    """Whether a file holds an answer, also when that was "nothing here"."""
    try:
        return not lost(path.stat())
    except FileNotFoundError:
        return False


def nothing(path: Path) -> bool:
    """Whether the service is known to have nothing there."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return False
    return not st.st_size and not lost(st)


def filled(path: Path) -> bool:
    """Whether a file is there with something in it."""
    try:
        return path.stat().st_size > 0
    except FileNotFoundError:
        return False


def write(path: Path, body: bytes, durable: bool = False) -> None:
    """Write a file whole or not at all; b"" is "nothing here". ``durable`` waits until it is on
    the disk, for what wouldn't be asked for again if it were lost."""
    tmp = path.with_suffix(".tmp")
    for _ in range(2):  # twice: a prune may remove the folder between the steps
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(tmp, "wb") as f:
                f.write(body)
                if durable:
                    f.flush()
                    os.fsync(f.fileno())
            os.replace(tmp, path)
            if not body:
                os.chmod(path, 0o444)
            return
        except FileNotFoundError:
            continue
