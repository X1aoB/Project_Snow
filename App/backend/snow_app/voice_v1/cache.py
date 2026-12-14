"""Bounded process-memory storage for labelled synthetic speech."""
from collections import OrderedDict
import threading
import time


class AudioCache:
    """Single-process bounded retention. The durable ledger contains no audio."""

    def __init__(self, *, ttl=86400, max_bytes=500_000_000, now=time.monotonic):
        if not 0 < ttl <= 86400 or not 0 < max_bytes <= 500_000_000:
            raise ValueError("invalid_voice_cache_limits")
        self.ttl, self.max_bytes, self.now = ttl, max_bytes, now
        self._values = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()
        self._timer = None

    def _drop(self, key):
        self._size -= len(self._values.pop(key)[1])

    def _expire(self):
        while self._values:
            key = next(iter(self._values))
            if self._values[key][0] > self.now():
                break
            self._drop(key)

    def _schedule_purge(self):
        if self._values and self._timer is None:
            first = next(iter(self._values.values()))
            self._timer = threading.Timer(max(0, first[0] - self.now()), self._purge_idle)
            self._timer.daemon = True
            self._timer.start()

    def _purge_idle(self):
        with self._lock:
            self._timer = None
            self._expire()
            self._schedule_purge()

    def get(self, key):
        with self._lock:
            self._expire()
            value = self._values.get(key)
            return value[1] if value else None

    def put(self, key, audio):
        with self._lock:
            self._expire()
            if key in self._values:
                self._drop(key)
            if len(audio) > self.max_bytes:
                return
            while self._size + len(audio) > self.max_bytes:
                self._drop(next(iter(self._values)))
            self._values[key] = self.now() + self.ttl, audio
            self._size += len(audio)
            self._schedule_purge()
