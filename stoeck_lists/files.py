"""Files that hold private data (tokens, backups, state): created with mode 600, written atomically."""

from __future__ import annotations

import json
import os
import stat


class InsecureFile(Exception):
    pass


def write_private(path: str, data: bytes) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    try:
        dfd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def write_json(path: str, obj) -> None:
    write_private(path, json.dumps(obj, indent=1, ensure_ascii=False).encode())


def append_private(path: str, line: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.write(fd, line.encode() + b"\n")
        os.fsync(fd)
    finally:
        os.close(fd)


def check_private(path: str) -> None:
    """Refuses a secret file that others can read or write, or that belongs to someone else."""
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode):
        raise InsecureFile(f"{path} is not a regular file")
    if st.st_mode & 0o077:
        raise InsecureFile(f"{path} is accessible by others (mode {stat.S_IMODE(st.st_mode):o}); run: chmod 600 {path}")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise InsecureFile(f"{path} belongs to another user")


def read_private(path: str) -> str:
    check_private(path)
    with open(path, encoding="utf-8") as f:
        return f.read()
