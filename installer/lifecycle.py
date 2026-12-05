"""Ends the installer when its browser page is closed (stdlib only).

The page announces itself through the event stream (`/api/events?client=ID`) and says goodbye with a beacon when it is
closed. After a short grace period - a reload or a second tab cancels it - the installer stops, and with it the console
window of install.bat. A page that vanishes without goodbye keeps the installer running: browsers silently freeze or
discard tabs that sit in the background (memory saver, sleeping tabs) and reload them when the user comes back, so a
dead event stream alone does not mean the page is gone. Only a crashed browser leaves the console open for Ctrl+C.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

GRACE_S = 4.0      # after a goodbye: long enough for a reload to come back


class Lifecycle:
    def __init__(self, grace: float = GRACE_S, clock: Callable[[], float] = time.monotonic):
        self.grace, self.clock = grace, clock
        self.lock = threading.Lock()
        self.streams: dict[str, int] = {}      # client id -> open event streams
        self.gone: set[str] = set()            # clients that said goodbye; their dead streams may linger
        self.bye_at = 0.0

    def page_loaded(self) -> None:
        with self.lock:
            self.bye_at = 0.0

    def connect(self, client: str) -> None:
        with self.lock:
            self.streams[client] = self.streams.get(client, 0) + 1
            self.gone.discard(client)
            self.bye_at = 0.0

    def disconnect(self, client: str) -> None:
        with self.lock:
            n = self.streams.get(client, 0) - 1
            if n > 0:
                self.streams[client] = n
            else:
                self.streams.pop(client, None)

    def goodbye(self, client: str) -> None:
        with self.lock:
            self.gone.add(client)
            if not self._open():
                self.bye_at = self.clock()

    def _open(self) -> bool:
        return any(c not in self.gone for c in self.streams)

    def verdict(self) -> str:
        """"" = keep serving, "closed" = the user closed the page (it said goodbye and did not come back)."""
        with self.lock:
            if not self._open() and self.bye_at and self.clock() - self.bye_at >= self.grace:
                return "closed"
            return ""
