"""StoreRepository — durable JSON persistence for alarms.

Guarantees (DESIGN §3.7, §8.7):
- **Atomic writes**: write temp + ``os.replace`` (POSIX atomic rename) so a
  crash never leaves a half-written store.
- **flock serialization**: read-modify-write runs under an exclusive advisory
  lock; concurrent CLI/daemon writers can't lose updates.
- **Corrupt recovery**: unreadable/invalid JSON is backed up to ``.bak`` and a
  fresh empty store is returned — load never raises on bad data.
- **First-run**: config dir is created on demand; missing store == empty store.
"""

from __future__ import annotations

import fcntl
import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import paths
from .models import Store


class StoreRepository:
    def __init__(self, store_file: Path | None = None, lock_file: Path | None = None):
        self._store = store_file or paths.store_path()
        self._lock = lock_file or paths.lock_path()

    # ---- low-level ----
    def _ensure_dir(self) -> None:
        self._store.parent.mkdir(parents=True, exist_ok=True)

    def _read_unlocked(self) -> Store:
        if not self._store.exists():
            return Store.empty()
        try:
            raw = json.loads(self._store.read_text())
            return Store.from_dict(raw)
        except (json.JSONDecodeError, OSError, KeyError, ValueError):
            self._backup_corrupt()
            return Store.empty()

    def _write_unlocked(self, store: Store) -> None:
        self._ensure_dir()
        tmp = self._store.with_suffix(".tmp")
        tmp.write_text(json.dumps(store.to_dict(), indent=2))
        tmp.replace(self._store)  # atomic rename

    def _backup_corrupt(self) -> None:
        try:
            shutil.copy2(self._store, self._store.with_suffix(".bak"))
        except OSError:
            pass

    @contextmanager
    def _flock(self) -> Iterator[None]:
        self._ensure_dir()
        f = open(self._lock, "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
            f.close()

    # ---- public API ----
    def load(self) -> Store:
        """Read the store (shared semantics; safe against corruption)."""
        with self._flock():
            return self._read_unlocked()

    def save(self, store: Store) -> None:
        """Atomically persist the store under an exclusive lock."""
        with self._flock():
            self._write_unlocked(store)

    @contextmanager
    def txn(self) -> Iterator[Store]:
        """Exclusive read-modify-write. Mutate the yielded Store; on clean exit
        it is atomically written back. Exceptions abort without writing.
        """
        with self._flock():
            store = self._read_unlocked()
            yield store
            self._write_unlocked(store)
