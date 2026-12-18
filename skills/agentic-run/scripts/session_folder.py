"""The private folder of one session in the temporary folder, for the runner's Claude sessions and the agy harness alike.

A folder is made under a name `remove_left` does not look for, locked, and renamed to its name only then, so no other start
takes it for left; a kill before the rename leaves an empty folder with an empty lock file under the making name. The lock
lives as long as the open file of the process that made the folder, which a child does not inherit. A start removes the
folders of its kind that a killed process left: those of this user whose lock nobody holds."""
import fcntl
import glob
import os
import shutil
import stat
import tempfile

MAKING = "agentic-making-"


def made(prefix):
    """A new folder named `prefix` and a random part, mode 0700, with its lock held: (path, open lock file)."""
    remove_left(prefix)
    making = tempfile.mkdtemp(prefix=MAKING + prefix)
    lock = open(os.path.join(making, "lock"), "w", encoding="utf-8")
    fcntl.flock(lock, fcntl.LOCK_EX)
    folder = os.path.join(os.path.dirname(making), prefix + os.path.basename(making)[len(MAKING + prefix):])
    os.rename(making, folder)
    return folder, lock


def remove(folder, lock):
    """Removes a folder `made` gave, then lets its lock go."""
    shutil.rmtree(folder, ignore_errors=True)
    lock.close()


def remove_left(prefix):
    """Removes the folders named `prefix`* of this user whose lock nobody holds. A link, a folder of another user and a
    folder without a plain lock file are left."""
    for folder in glob.glob(os.path.join(tempfile.gettempdir(), glob.escape(prefix) + "*")):
        try:
            found = os.lstat(folder)
            if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
                continue
            descriptor = os.open(os.path.join(folder, "lock"), os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            continue
        with os.fdopen(descriptor) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue
            shutil.rmtree(folder, ignore_errors=True)
