from typing import Any, Protocol


class Broadcaster(Protocol):
    async def publish(self, patient_id: int, message: dict[str, Any]) -> None:
        """Push a message to everyone watching this patient. Called only after commit."""
        ...


class NullBroadcaster:
    """Placeholder until the WS connection manager lands in Phase 3."""

    async def publish(self, patient_id: int, message: dict[str, Any]) -> None:
        return None
