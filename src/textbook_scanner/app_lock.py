"""An OS-backed lock prevents another app instance from interrupting live jobs."""

import os
from pathlib import Path


class AppLock:
    def __init__(self, directory: Path):
        self.path = directory / "app.lock"
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+b")
        try:
            try:
                if self.path.stat().st_size == 0:
                    stream.write(b"1")
                    stream.flush()
                stream.seek(0)
            except BaseException:
                stream.close()
                raise
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                stream.close()
                raise RuntimeError(
                    "Another Textbook Scanner instance is using this data folder. Close it first"
                ) from exc
        except BaseException:
            if not stream.closed:
                stream.close()
            raise
        self.stream = stream
        return self

    def __exit__(self, *args):
        if self.stream:
            try:
                self.stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
            finally:
                try:
                    self.stream.close()
                finally:
                    self.stream = None
