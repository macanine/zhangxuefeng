import os
import stat
import tempfile
from pathlib import Path


def atomic_write(path, content):
    path = Path(path)
    previous = path.stat() if path.exists() else None
    fd, temporary = tempfile.mkstemp(prefix="." + path.stem + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, stat.S_IMODE(previous.st_mode) if previous else 0o644)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            uid = previous.st_uid if previous else int(os.environ.get("SUDO_UID", "0"))
            gid = previous.st_gid if previous else int(os.environ.get("SUDO_GID", "0"))
            os.chown(temporary, uid, gid)
        os.replace(temporary, path)
    finally:
        temporary_path = Path(temporary)
        if temporary_path.parent.resolve() == path.parent.resolve() and temporary_path.exists():
            temporary_path.unlink()
