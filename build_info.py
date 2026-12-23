"""Does the running studio still match the files on disk?

After "git pull" or after unpacking a new version the page comes fresh from disk while this process keeps the Python it
started with. The page asks for `build` and `stale` (/api/status) and stops saving projects while the two do not fit."""
import glob
import hashlib
import os
import time

import common as C


class Watch:
    def __init__(self, root):
        self.root = root
        self._seen = {}                  # file -> ((mtime, size), digest)
        self.locked = False              # a file could not be read just now
        for n in range(10):              # (freshly unpacked files: a virus scanner may still hold one, which is no change)
            if n:
                time.sleep(0.2)
            self.locked = False
            self.build = self.now()
            if not self.locked:
                break

    def _digest(self, path):
        try:
            st = os.stat(path)
            key = (st.st_mtime_ns, st.st_size)
            old = self._seen.get(path)
            if old and old[0] == key:
                return old[1]
            with open(path, "rb") as f:
                digest = hashlib.sha1(f.read()).hexdigest()
        except FileNotFoundError:
            self._seen.pop(path, None)
            return ""
        except OSError:                  # locked for a moment (virus scanner): the last known content still counts
            self.locked = True
            return self._seen.get(path, (None, ""))[1]
        self._seen[path] = (key, digest)
        return digest

    def now(self):
        """Fingerprint of the studio's Python files as they are on disk. Only changed files are read again."""
        h = hashlib.sha1()
        for f in sorted(glob.glob(os.path.join(glob.escape(self.root), "*.py"))
                        + glob.glob(os.path.join(glob.escape(self.root), "installer", "*.py"))):
            h.update(("%s:%s\n" % (os.path.relpath(f, self.root).replace(os.sep, "/"), self._digest(f))).encode())
        return h.hexdigest()[:16]

    def status(self):
        return {"build": self.build, "stale": self.now() != self.build}


WATCH = Watch(C.HERE)
