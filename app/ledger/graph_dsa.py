from collections import defaultdict, deque
from dataclasses import dataclass
import math
import threading
import time


@dataclass
class AccountStats:
    """Welford's online algorithm for O(1) streaming mean and variance."""

    count: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def update(self, value: float) -> None:
        self.count += 1
        delta = value - self.mean
        self.mean += delta / self.count
        delta2 = value - self.mean
        self.m2 += delta * delta2

    @property
    def variance(self) -> float:
        return self.m2 / (self.count - 1) if self.count > 1 else 0.0

    @property
    def std(self) -> float:
        return math.sqrt(self.variance)


class TransactionGraphTracker:
    """
    In-memory DSA structure for real-time risk feature extraction:
    - Sliding-window velocity via deque (O(1) amortized eviction)
    - Directed transfer graph (adjacency list) for fan-out & bounded DFS cycle detection
    - Welford online statistics for O(1) amount z-score computation
    """

    def __init__(self, window_seconds: float = 300.0, max_cycle_depth: int = 4) -> None:
        self._lock = threading.RLock()
        self.window_seconds = window_seconds
        self.max_cycle_depth = max_cycle_depth
        self._tx_timestamps: dict[str, deque[float]] = defaultdict(deque)
        self._adj: dict[str, dict[str, float]] = defaultdict(dict)
        self._in_degree: dict[str, set[str]] = defaultdict(set)
        self._amount_stats: dict[str, AccountStats] = defaultdict(AccountStats)

    def _evict_old(self, dq: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while dq and dq[0] < cutoff:
            dq.popleft()

    def _has_path(self, start: str, target: str, max_depth: int, now: float) -> bool:
        """Bounded DFS to detect if target -> ... -> start exists (wash/cycle risk)."""
        if start == target:
            return True
        visited: set[str] = set()
        stack: list[tuple[str, int]] = [(start, 0)]
        cutoff = now - 3600.0  # consider edges within last 1 hour
        while stack:
            node, depth = stack.pop()
            if depth >= max_depth:
                continue
            for nxt, ts in self._adj.get(node, {}).items():
                if ts < cutoff:
                    continue
                if nxt == target:
                    return True
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append((nxt, depth + 1))
        return False

    def peek_features(
        self,
        source_id: str,
        dest_id: str,
        amount_cents: int,
        now: float | None = None,
    ) -> dict[str, float]:
        ts = now if now is not None else time.time()
        with self._lock:
            dq = self._tx_timestamps[source_id]
            self._evict_old(dq, ts)
            velocity_5m = float(len(dq))

            stats = self._amount_stats[source_id]
            if stats.count >= 2 and stats.std > 1e-6:
                amount_zscore = (float(amount_cents) - stats.mean) / stats.std
            elif stats.count >= 1:
                amount_zscore = (float(amount_cents) - stats.mean) / max(stats.mean * 0.5, 100.0)
            else:
                amount_zscore = 0.0

            out_neighbors = self._adj.get(source_id, {})
            out_degree = float(len(out_neighbors))
            in_degree = float(len(self._in_degree.get(source_id, set())))
            is_new_counterparty = 0.0 if dest_id in out_neighbors else 1.0
            cycle_detected = 1.0 if self._has_path(dest_id, source_id, self.max_cycle_depth - 1, ts) else 0.0

            return {
                "velocity_5m": velocity_5m,
                "amount_zscore": round(amount_zscore, 4),
                "out_degree": out_degree,
                "in_degree": in_degree,
                "is_new_counterparty": is_new_counterparty,
                "cycle_detected": cycle_detected,
                "historical_tx_count": float(stats.count),
            }

    def record_transfer(
        self,
        source_id: str,
        dest_id: str,
        amount_cents: int,
        now: float | None = None,
    ) -> None:
        ts = now if now is not None else time.time()
        with self._lock:
            dq = self._tx_timestamps[source_id]
            self._evict_old(dq, ts)
            dq.append(ts)

            self._adj[source_id][dest_id] = ts
            self._in_degree[dest_id].add(source_id)
            self._amount_stats[source_id].update(float(amount_cents))

    def reset(self) -> None:
        with self._lock:
            self._tx_timestamps.clear()
            self._adj.clear()
            self._in_degree.clear()
            self._amount_stats.clear()


graph_tracker = TransactionGraphTracker()
