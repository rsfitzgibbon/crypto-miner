"""Peer discovery — seed nodes + gossip."""

import threading
import time


class PeerManager:
    MAX_PEERS = 50

    def __init__(self, seeds: list[tuple[str, int]] | None = None):
        self._peers: dict[tuple[str, int], float] = {}  # (host, port) → last_seen
        self._lock = threading.Lock()
        if seeds:
            for s in seeds:
                self.add_peer(s[0], s[1])

    def add_peer(self, host: str, port: int) -> bool:
        """Add or refresh a peer. Returns True if new."""
        key = (host, port)
        with self._lock:
            is_new = key not in self._peers
            self._peers[key] = time.time()
            # Evict oldest if over limit
            if len(self._peers) > self.MAX_PEERS:
                oldest = min(self._peers, key=self._peers.get)  # type: ignore
                del self._peers[oldest]
            return is_new

    def remove_peer(self, host: str, port: int) -> None:
        with self._lock:
            self._peers.pop((host, port), None)

    def get_peers(self) -> list[tuple[str, int]]:
        with self._lock:
            return list(self._peers.keys())

    def get_active_peers(self, max_age: float = 600) -> list[tuple[str, int]]:
        """Peers seen within max_age seconds."""
        cutoff = time.time() - max_age
        with self._lock:
            return [k for k, v in self._peers.items() if v > cutoff]

    @property
    def count(self) -> int:
        return len(self._peers)
