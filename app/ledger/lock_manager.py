from contextlib import contextmanager
import threading
from typing import Iterable


class LockTimeoutError(RuntimeError):
    """Raised when an account row lock cannot be acquired within timeout."""


class OrderedAccountLockManager:
    """
    Deadlock-free row-level lock manager using canonical resource ordering.

    DSA Principle:
    Coffman's circular-wait condition for deadlock is prevented by enforcing
    a strict total order (lexicographical sort on account_id) whenever multiple
    account locks are acquired concurrently.
    """

    def __init__(self) -> None:
        self._registry_guard = threading.Lock()
        self._locks: dict[str, threading.RLock] = {}

    def _get_lock(self, account_id: str) -> threading.RLock:
        with self._registry_guard:
            lock = self._locks.get(account_id)
            if lock is None:
                lock = threading.RLock()
                self._locks[account_id] = lock
            return lock

    @contextmanager
    def acquire_ordered(self, account_ids: Iterable[str], timeout: float = 5.0):
        ordered_ids = sorted(set(account_ids))
        acquired: list[threading.RLock] = []
        try:
            for acc_id in ordered_ids:
                lock = self._get_lock(acc_id)
                ok = lock.acquire(timeout=timeout)
                if not ok:
                    raise LockTimeoutError(f"Timed out acquiring lock for account {acc_id}")
                acquired.append(lock)
            yield ordered_ids
        finally:
            for lock in reversed(acquired):
                lock.release()


account_lock_manager = OrderedAccountLockManager()
