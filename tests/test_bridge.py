"""Serial bridge: line parsing, queue, and how each HTTP outcome is handled (no network)."""

import io
import threading

import httpx
import pytest

import bridge.__main__ as b
from bridge.config import BridgeSettings


@pytest.fixture
def cfg(tmp_path) -> BridgeSettings:
    ca = tmp_path / "ca.pem"
    ca.write_text("dummy")
    return BridgeSettings(_env_file=None, serial_port="-", api_base_url="https://localhost:8443", ca_file=ca,
                          client_id="dev_test", client_secret="s3cret")


# ---------------- parsing
def test_parse_routes_by_type_and_strips_it() -> None:
    item = b.parse_line(b'{"type":"ecg","patient_id":1,"sample_rate":250,"samples":[1]}\n')
    assert item.kind == "ecg" and "type" not in item.payload and len(item.key) == 32


@pytest.mark.parametrize("line", [b"boot ok\n", b"\n", b"[1,2]\n", b'{"type":"mystery"}\n', b'{"patient_id":1}\n',
                                  b'{"type":"measurement","t":NaN}\n', b'{"type":"measurement","t":Infinity}\n',
                                  b'{"type":"measurement",\n'])
def test_parse_drops_bad_lines(line: bytes) -> None:
    assert b.parse_line(line) is None


def test_reader_handles_long_lines_and_missing_final_newline(cfg) -> None:
    cfg.max_line_bytes = 100
    stream = io.BytesIO(b'{"type":"measurement","x":"' + b"a" * 200 + b'"}\n'
                        b'{"type":"measurement","n":1}\n{"type":"ecg","n":2}')
    q = b.BoundedQueue(10)
    reader = b.SerialReader(cfg, q, threading.Event())
    reader._consume(stream, chunked=False)
    got = []
    while (item := q.peek(0)) is not None:
        got.append(item.payload["n"])
        q.pop()
    assert got == [1, 2]


def test_queue_drops_oldest_when_full() -> None:
    q = b.BoundedQueue(2)
    for n in range(3):
        q.put(b.Item("measurement", {"n": n}))
    assert q.dropped == 1 and q.peek(0).payload["n"] == 1


# ---------------- sending
def sender(cfg, handler) -> b.Sender:
    return b.Sender(cfg, httpx.Client(base_url=cfg.api_base_url, transport=httpx.MockTransport(handler)))


def token_ok(request: httpx.Request):
    return httpx.Response(200, json={"access_token": "tok", "expires_in": 900, "scope": "x"})


@pytest.mark.parametrize(
    "status,outcome",
    [(201, b.Outcome.SENT), (200, b.Outcome.SENT), (409, b.Outcome.DROP), (422, b.Outcome.DROP),
     (400, b.Outcome.DROP), (403, b.Outcome.DROP), (429, b.Outcome.RETRY), (500, b.Outcome.SERVER_ERROR),
     (503, b.Outcome.SERVER_ERROR), (401, b.Outcome.RETRY)],
)
def test_outcomes(cfg, status, outcome) -> None:
    seen = {}

    def handler(request: httpx.Request):
        if request.url.path.endswith("/token"):
            return token_ok(request)
        seen.update(request.headers)
        return httpx.Response(status, json={"detail": "x"})

    item = b.Item("measurement", {"patient_id": 1})
    assert sender(cfg, handler).send(item) is outcome
    assert seen["authorization"] == "Bearer tok" and seen["idempotency-key"] == item.key


def test_token_cached_and_refreshed_after_401(cfg) -> None:
    calls = {"token": 0, "post": 0}

    def handler(request: httpx.Request):
        if request.url.path.endswith("/token"):
            calls["token"] += 1
            assert b"client_secret=s3cret" in request.content
            return token_ok(request)
        calls["post"] += 1
        return httpx.Response(401 if calls["post"] == 2 else 201, json={})

    s = sender(cfg, handler)
    item = b.Item("measurement", {"patient_id": 1})
    assert s.send(item) is b.Outcome.SENT and calls["token"] == 1
    assert s.send(item) is b.Outcome.RETRY          # 401 → token dropped
    assert s.send(item) is b.Outcome.SENT and calls["token"] == 2


@pytest.mark.parametrize(
    "token_response,outcome",
    [(httpx.Response(401, json={"error": "invalid_client"}), b.Outcome.RETRY),
     (httpx.Response(500), b.Outcome.RETRY),
     (httpx.Response(200, text="not json"), b.Outcome.RETRY),
     (httpx.Response(200, json={"nope": 1}), b.Outcome.RETRY)],
)
def test_token_problems_keep_data(cfg, token_response, outcome) -> None:
    assert sender(cfg, lambda r: token_response).send(b.Item("ecg", {"patient_id": 1})) is outcome


def test_network_error_retries(cfg) -> None:
    def handler(request):
        raise httpx.ConnectError("refused")
    assert sender(cfg, handler).send(b.Item("ecg", {"patient_id": 1})) is b.Outcome.RETRY


def test_unexpected_error_drops_only_that_item(cfg) -> None:
    def handler(request):
        if request.url.path.endswith("/token"):
            return token_ok(request)
        raise RuntimeError("boom")
    assert sender(cfg, handler).send(b.Item("ecg", {"patient_id": 1})) is b.Outcome.DROP


class _NoWait(threading.Event):
    def wait(self, timeout=None):  # noqa: ANN001
        return self.is_set()


def test_server_error_cap_lets_newer_data_through() -> None:
    class Fake:
        calls = []

        def send(self, item):
            self.calls.append(item.payload["n"])
            return b.Outcome.SERVER_ERROR if item.payload["n"] == 1 else b.Outcome.SENT

    class Reader:
        eof = threading.Event()

    q = b.BoundedQueue(10)
    q.put(b.Item("measurement", {"n": 1}))
    q.put(b.Item("measurement", {"n": 2}))
    Reader.eof.set()
    fake = Fake()
    b.sender_loop(type("C", (), {"max_backoff": 30})(), q, fake, _NoWait(), Reader)
    assert fake.calls == [1] * b.MAX_SERVER_ERROR_RETRIES + [2] and len(q) == 0


def test_config_requires_https(tmp_path) -> None:
    ca = tmp_path / "ca.pem"
    ca.write_text("x")
    with pytest.raises(ValueError):
        BridgeSettings(_env_file=None, api_base_url="http://localhost:8443", ca_file=ca, client_id="a",
                       client_secret="b")
