"""ESP32 USB serial → FastAPI bridge.

Reads JSON lines from the ESP32, routes them by "type" ("measurement" / "ecg"),
and POSTs them with a cached device JWT over verified HTTPS.

Run from the project root:   python -m bridge
Test without hardware:       SERIAL_PORT=- python -m bridge < readings.jsonl
  (Windows PowerShell:       $env:SERIAL_PORT='-'; Get-Content readings.jsonl | python -m bridge)
"""

import json
import logging
import os
import signal
import ssl
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, BinaryIO

import httpx
import serial

from bridge.config import BRIDGE_DIR, BridgeSettings

log = logging.getLogger("bridge")

ROUTES = {"measurement": "/api/v1/device/measurements", "ecg": "/api/v1/device/ecg"}
TOKEN_PATH = "/api/v1/auth/token"
MAX_SERVER_ERROR_RETRIES = 5  # a reading that keeps causing 5xx must not block live data forever


@dataclass
class Item:
    kind: str
    payload: dict[str, Any]
    # One key per reading, reused on every retry: if a response is lost after the server
    # committed, the retry returns the saved row instead of inserting a duplicate.
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    server_errors: int = 0


# ---------------------------------------------------------------- queue
class BoundedQueue:
    """FIFO kept in memory while the backend is unreachable. When full, the oldest item is dropped."""

    def __init__(self, maxlen: int) -> None:
        self._items: deque[Item] = deque()
        self._maxlen = maxlen
        self._cv = threading.Condition()
        self.dropped = 0

    def put(self, item: Item) -> None:
        with self._cv:
            if len(self._items) >= self._maxlen:
                self._items.popleft()
                self.dropped += 1
                log.warning("queue full (%d): dropped oldest reading (total dropped %d)", self._maxlen, self.dropped)
            self._items.append(item)
            self._cv.notify()

    def peek(self, timeout: float) -> Item | None:
        with self._cv:
            if not self._items:
                self._cv.wait(timeout)
            return self._items[0] if self._items else None

    def pop(self) -> None:
        with self._cv:
            if self._items:
                self._items.popleft()

    def __len__(self) -> int:
        with self._cv:
            return len(self._items)


# ---------------------------------------------------------------- serial reader
def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


def parse_line(raw: bytes) -> Item | None:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        # NaN / Infinity are valid for Python's json but not for the API (and httpx refuses to send them).
        msg = json.loads(text, parse_constant=_reject_constant)
    except ValueError as exc:
        if text.startswith("{"):
            log.warning("bad JSON line dropped (%s): %.120s", exc, text)
        else:
            log.debug("non-JSON serial line ignored: %.120s", text)  # ESP debug prints
        return None
    if not isinstance(msg, dict):
        log.warning("JSON line is not an object, ignored: %.120s", text)
        return None
    kind = msg.pop("type", None)
    if kind not in ROUTES:
        log.warning("unknown or missing type %r, ignored: %.120s", kind, text)
        return None
    return Item(kind, msg)


class SerialReader(threading.Thread):
    def __init__(self, cfg: BridgeSettings, queue: BoundedQueue, stop: threading.Event) -> None:
        super().__init__(name="serial-reader", daemon=True)
        self.cfg, self.queue, self.stop = cfg, queue, stop
        self.eof = threading.Event()  # stdin ended (test mode)

    def _consume(self, stream: BinaryIO, chunked: bool) -> None:
        buf = b""
        discarding = False  # inside an over-long line: skip until its newline
        while not self.stop.is_set():
            chunk = stream.readline()  # serial: may return a partial line on timeout
            if not chunk:
                if chunked:
                    continue  # serial timeout, nothing arrived
                if buf and not discarding and (item := parse_line(buf)):
                    self.queue.put(item)  # last stdin line without a trailing newline
                return  # stdin EOF
            if discarding:
                discarding = not chunk.endswith(b"\n")
                continue
            buf += chunk
            if len(buf) > self.cfg.max_line_bytes:
                log.warning("serial line longer than %d bytes, discarded", self.cfg.max_line_bytes)
                discarding = not buf.endswith(b"\n")
                buf = b""
                continue
            if not buf.endswith(b"\n"):
                continue
            line, buf = buf, b""
            item = parse_line(line)
            if item:
                self.queue.put(item)

    def run(self) -> None:
        if self.cfg.serial_port == "-":
            log.info("reading JSON lines from stdin")
            self._consume(sys.stdin.buffer, chunked=False)
            self.eof.set()
            return
        while not self.stop.is_set():
            try:
                with serial.Serial(self.cfg.serial_port, self.cfg.serial_baud, timeout=1) as port:
                    log.info("serial port %s open @ %d baud", self.cfg.serial_port, self.cfg.serial_baud)
                    port.reset_input_buffer()  # skip a half line left from before we opened
                    self._consume(port, chunked=True)
            except (serial.SerialException, OSError) as exc:
                log.warning("serial %s unavailable (%s); retrying in %.0fs",
                            self.cfg.serial_port, exc, self.cfg.reconnect_delay)
                self.stop.wait(self.cfg.reconnect_delay)


# ---------------------------------------------------------------- HTTP sender
class Outcome(Enum):
    SENT = auto()
    DROP = auto()
    RETRY = auto()  # network / auth: retry without limit, data is fine
    SERVER_ERROR = auto()  # 5xx: retry up to MAX_SERVER_ERROR_RETRIES, then drop


class TokenError(Exception):
    pass


class TokenManager:
    def __init__(self, cfg: BridgeSettings, http: httpx.Client) -> None:
        self.cfg, self.http = cfg, http
        self._token: str | None = None
        self._expires_at = 0.0  # monotonic

    def invalidate(self) -> None:
        self._token = None

    def get(self) -> str:
        if self._token and time.monotonic() < self._expires_at - self.cfg.token_refresh_margin:
            return self._token
        resp = self.http.post(TOKEN_PATH, data={
            "grant_type": "client_credentials",
            "client_id": self.cfg.client_id,
            "client_secret": self.cfg.client_secret.get_secret_value(),
        })
        if resp.status_code == 401:
            raise PermissionError("backend rejected CLIENT_ID / CLIENT_SECRET (invalid_client or revoked)")
        if resp.status_code != 200:
            raise TokenError(f"token request failed: HTTP {resp.status_code}")
        try:
            body = resp.json()
            token, expires_in = str(body["access_token"]), float(body["expires_in"])
        except (ValueError, KeyError, TypeError) as exc:
            raise TokenError("malformed token response") from exc
        self._token = token
        self._expires_at = time.monotonic() + expires_in
        log.info("got device token (valid %ss, scope %s)", body["expires_in"], body.get("scope"))
        return self._token


class Sender:
    def __init__(self, cfg: BridgeSettings, http: httpx.Client) -> None:
        self.cfg, self.http = cfg, http
        self.tokens = TokenManager(cfg, http)

    def send(self, item: Item) -> Outcome:
        kind, payload = item.kind, item.payload
        try:
            token = self.tokens.get()
            resp = self.http.post(ROUTES[kind], json=payload,
                                  headers={"Authorization": f"Bearer {token}", "Idempotency-Key": item.key})
        except PermissionError as exc:
            log.error("%s", exc)
            return Outcome.RETRY  # keep data; an operator can fix the credentials and restart
        except TokenError as exc:
            log.warning("%s", exc)
            return Outcome.RETRY
        except httpx.HTTPError as exc:  # connect / timeout / TLS
            log.warning("backend unreachable: %s", exc.__class__.__name__ + (f": {exc}" if str(exc) else ""))
            return Outcome.RETRY
        except Exception:
            # Anything unexpected is about this one reading: drop it, never crash and lose the queue.
            log.exception("unexpected error sending %s for patient %s; dropped", kind, payload.get("patient_id"))
            return Outcome.DROP

        code = resp.status_code
        pid = payload.get("patient_id")
        if 200 <= code < 300:
            log.info("%s for patient %s saved (HTTP %d)", kind, pid, code)
            return Outcome.SENT
        if code == 401:
            self.tokens.invalidate()  # expired / revoked → fetch a new one on retry
            log.warning("HTTP 401 on %s; refreshing token", kind)
            return Outcome.RETRY
        if code in (409, 422):
            log.warning("%s for patient %s rejected (HTTP %d), dropped: %.300s", kind, pid, code, resp.text)
            return Outcome.DROP
        if code == 429:
            log.warning("HTTP 429 from backend; will retry")
            return Outcome.RETRY
        if code >= 500:
            log.warning("HTTP %d from backend for %s (patient %s)", code, kind, pid)
            return Outcome.SERVER_ERROR
        log.error("%s for patient %s failed with HTTP %d, dropped: %.300s", kind, pid, code, resp.text)
        return Outcome.DROP


def sender_loop(cfg: BridgeSettings, queue: BoundedQueue, sender: Sender, stop: threading.Event,
                reader: SerialReader) -> None:
    backoff = 1.0
    while not stop.is_set():
        item = queue.peek(timeout=0.5)
        if item is None:
            if reader.eof.is_set():
                return  # stdin finished and everything sent
            continue
        outcome = sender.send(item)
        if outcome is Outcome.SERVER_ERROR:
            item.server_errors += 1
            if item.server_errors >= MAX_SERVER_ERROR_RETRIES:
                log.error("%s for patient %s dropped after %d server errors",
                          item.kind, item.payload.get("patient_id"), item.server_errors)
                outcome = Outcome.DROP
            else:
                outcome = Outcome.RETRY
        if outcome is Outcome.RETRY:
            log.info("retrying in %.0fs (%d queued)", backoff, len(queue))
            stop.wait(backoff)
            backoff = min(backoff * 2, cfg.max_backoff)
            continue
        queue.pop()
        backoff = 1.0


# ---------------------------------------------------------------- main
def main() -> int:
    cfg = BridgeSettings()  # type: ignore[call-arg]
    logging.basicConfig(level=cfg.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    env_file = BRIDGE_DIR / ".env"
    # POSIX mode bits only; on Windows the user-profile ACLs decide who can read the file.
    if os.name != "nt" and env_file.exists() and os.stat(env_file).st_mode & 0o077:
        log.warning("%s holds the client secret but is readable by other users; run: chmod 600 %s",
                    env_file, env_file)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    tls = ssl.create_default_context(cafile=str(cfg.ca_file))  # hostname + chain verification on
    queue = BoundedQueue(cfg.queue_max)
    reader = SerialReader(cfg, queue, stop)
    log.info("bridge → %s (CA %s), client %s", cfg.api_base_url, cfg.ca_file, cfg.client_id)

    with httpx.Client(base_url=cfg.api_base_url, verify=tls, timeout=cfg.http_timeout) as http:
        reader.start()
        sender_loop(cfg, queue, Sender(cfg, http), stop, reader)

    stop.set()
    if len(queue):
        log.warning("stopping with %d unsent readings (in-memory queue is lost)", len(queue))
    return 0


if __name__ == "__main__":
    sys.exit(main())
