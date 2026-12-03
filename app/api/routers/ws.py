"""Live channel per patient: /ws/patients/{id}.

On connect the client gets the current measurement (if any), then every new one, each in
the same shape as `current_measurement`. An unknown id is accepted and starts receiving
once the patient's first reading arrives.
"""

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.api.deps import has_bearer_token
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.realtime.manager import ConnectionManager, Subscription
from app.repositories import SqlEcgRepository, SqlMeasurementRepository, SqlPatientRepository
from app.services.patients import PatientService

log = logging.getLogger(__name__)
router = APIRouter(tags=["live"])


def _origin_allowed(origin: str | None) -> bool:
    # Browsers always send Origin on WebSockets, and CORS does not protect WebSockets,
    # so without this any website open in the browser could read live patient data.
    # Non-browser clients (Postman, scripts) send no Origin and are allowed, like the open GET routes.
    return origin is None or origin in get_settings().cors_origins


async def _current(patient_id: int):
    async with SessionLocal() as session:
        service = PatientService(
            SqlPatientRepository(session), SqlMeasurementRepository(session), SqlEcgRepository(session), session
        )
        return await service.current_measurement(patient_id)


async def _pump(ws: WebSocket, sub: Subscription, greeting_id: int) -> None:
    while True:
        message = await sub.queue.get()
        # Skip only what the greeting already covered (we subscribe before the greeting query).
        # Do not track the last sent id: two overlapping POSTs may publish out of id order.
        if message["id"] <= greeting_id:
            continue
        await ws.send_json(message)


async def _until_disconnect(ws: WebSocket) -> None:
    while True:
        if (await ws.receive())["type"] == "websocket.disconnect":
            return  # client messages are ignored


@router.websocket("/ws/patients/{patient_id}")
async def patient_live(ws: WebSocket, patient_id: int) -> None:
    # Closing before accept makes the server answer the handshake with HTTP 403.
    if has_bearer_token(ws.headers.get("authorization")):
        await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="device tokens are not allowed")
        return
    if not _origin_allowed(ws.headers.get("origin")):
        log.warning("WS rejected: origin %r not in CORS_ORIGINS", ws.headers.get("origin"))
        await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="origin not allowed")
        return
    if not 1 <= patient_id <= 2**63 - 1:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION, reason="invalid patient id")
        return

    manager: ConnectionManager = ws.app.state.broadcaster
    await ws.accept()
    sub = manager.subscribe(patient_id)  # before the greeting query, so nothing committed meanwhile is missed
    tasks: list[asyncio.Task] = []
    try:
        current = await _current(patient_id)
        greeting_id = 0
        if current is not None:
            await ws.send_json(current.model_dump(mode="json"))
            greeting_id = current.id
        tasks = [
            asyncio.create_task(_pump(ws, sub, greeting_id)),
            asyncio.create_task(_until_disconnect(ws)),
            asyncio.create_task(sub.overflowed.wait()),
        ]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if tasks[2] in done:
            await ws.close(code=status.WS_1013_TRY_AGAIN_LATER, reason="client too slow")
        for t in done:
            if not t.cancelled() and t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                log.warning("WS for patient %s ended: %r", patient_id, t.exception())
    except WebSocketDisconnect:
        pass
    finally:
        # Nothing here may await: when the connection is torn down by cancellation (server
        # shutdown, client gone), an await in `finally` is itself cancelled and the rest skipped.
        manager.unsubscribe(sub)
        for t in tasks:
            t.cancel()
            t.add_done_callback(_consume_result)  # no "Task exception was never retrieved" noise


def _consume_result(task: asyncio.Task) -> None:
    if not task.cancelled():
        task.exception()
