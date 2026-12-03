"""Per-patient WebSocket fan-out.

Each connection gets its own bounded queue. `publish` only enqueues (never awaits a
socket), so a slow or stuck browser can never delay a device POST. A connection whose
queue overflows is closed; the frontend reconnects and gets the current reading again.
"""

import asyncio
import logging
from collections import defaultdict
from typing import Any

log = logging.getLogger(__name__)

QUEUE_SIZE = 100


class Subscription:
    def __init__(self, patient_id: int) -> None:
        self.patient_id = patient_id
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.overflowed = asyncio.Event()


class ConnectionManager:
    """Implements the Broadcaster Protocol. Single-process (one uvicorn worker), as planned."""

    def __init__(self) -> None:
        self._subs: dict[int, set[Subscription]] = defaultdict(set)

    def subscribe(self, patient_id: int) -> Subscription:
        sub = Subscription(patient_id)
        self._subs[patient_id].add(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        subs = self._subs.get(sub.patient_id)
        if subs is not None:
            subs.discard(sub)
            if not subs:
                del self._subs[sub.patient_id]

    def subscriber_count(self, patient_id: int | None = None) -> int:
        if patient_id is not None:
            return len(self._subs.get(patient_id, ()))
        return sum(len(s) for s in self._subs.values())

    async def publish(self, patient_id: int, message: dict[str, Any]) -> None:
        for sub in list(self._subs.get(patient_id, ())):
            try:
                sub.queue.put_nowait(message)
            except asyncio.QueueFull:
                log.warning("WS client for patient %s is too slow; closing it", patient_id)
                sub.overflowed.set()
