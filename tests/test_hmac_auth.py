from __future__ import annotations

import hashlib
import json
import time
import socket
from http.client import HTTPConnection

import pytest

import _bridge
from _bridge import (
    SignatureError,
    parse_authorization,
    sign_request,
    sign_response,
    verify_request,
    verify_response,
)
from bridge.server import BridgeService, NonceCache
from tests.test_bridge import FakeSession, FakeSessionContext, start_http, stop_http

TOKEN = "test-token"
NONCE = "AAAAAAAAAAAAAAAAAAAAAA"
BODY = b'{"operation":"health"}'


def test_fixed_vectors() -> None:
    header, tag = sign_request(TOKEN, "POST", "/bridge?a=1", BODY, timestamp=1700000000, nonce=NONCE)
    assert tag == "cfd7f47e9f7915c7e4c46c0d364dd963a26512bf6e384d29530a6dd61071b2f3"
    assert header == f"IMCP-HMAC-V1 ts=1700000000, nonce={NONCE}, tag={tag}"
    assert sign_response(TOKEN, tag, 200, b"{}") == "826ddc2363a3a228ef8f33fd9565eae5dc6112d4f5fb22e3c50fdfbaf21c97cf"


def test_roundtrip_and_tamper() -> None:
    header, tag = sign_request(TOKEN, "POST", "/bridge", BODY)
    assert verify_request(TOKEN, "POST", "/bridge", BODY, header)[2] == tag
    for args in (
        ("POST", "/bridge?x=1", BODY),
        ("GET", "/bridge", BODY),
        ("POST", "/bridge", BODY + b" "),
    ):
        with pytest.raises(SignatureError):
            verify_request(TOKEN, *args, header)
    with pytest.raises(SignatureError):
        verify_request("other", "POST", "/bridge", BODY, header)


def test_timestamp_window() -> None:
    header, _ = sign_request(TOKEN, "POST", "/bridge", BODY, timestamp=1000)
    verify_request(TOKEN, "POST", "/bridge", BODY, header, now=1030)
    verify_request(TOKEN, "POST", "/bridge", BODY, header, now=970)
    for now in (1031, 969):
        with pytest.raises(SignatureError):
            verify_request(TOKEN, "POST", "/bridge", BODY, header, now=now)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "IMCP-HMAC-V1",
        f"IMCP-HMAC-V1 ts=01, nonce={NONCE}, tag={'a' * 64}",
        f"IMCP-HMAC-V1 ts=1, nonce={NONCE}, tag={'A' * 64}",
        f"IMCP-HMAC-V1 ts=1, nonce=short, tag={'a' * 64}",
        f"IMCP-HMAC-V1 nonce={NONCE}, ts=1, tag={'a' * 64}",
        f"IMCP-HMAC-V1  ts=1, nonce={NONCE}, tag={'a' * 64}",
        f"IMCP-HMAC-V1 ts=1, nonce={NONCE}, tag={'a' * 64}, extra=1",
        f"imcp-hmac-v1 ts=1, nonce={NONCE}, tag={'a' * 64}",
    ],
)
def test_malformed_header_rejected(value: str) -> None:
    with pytest.raises(SignatureError):
        parse_authorization(value)


def test_response_mac_binds_everything() -> None:
    _, tag = sign_request(TOKEN, "POST", "/bridge", BODY)
    mac = sign_response(TOKEN, tag, 200, b"x")
    assert verify_response(TOKEN, tag, 200, b"x", mac)
    assert not verify_response(TOKEN, tag, 201, b"x", mac)
    assert not verify_response(TOKEN, tag, 200, b"y", mac)
    assert not verify_response(TOKEN, "0" * 64, 200, b"x", mac)
    assert not verify_response(TOKEN, tag, 200, b"x", None)
    assert not verify_response(TOKEN, tag, 200, b"x", "zz")


def test_nonce_cache_bounds_and_expiry() -> None:
    mono = [0.0]
    wall = [1000.0]
    cache = NonceCache(ttl=60, capacity=2, clock=lambda: mono[0], wall_clock=lambda: wall[0])
    ts = 1000
    assert cache.admit("a", ts) == "reserved"
    mono[0], wall[0] = 10, 1010
    assert cache.admit("b", ts) == "reserved"
    assert cache.admit("a", ts) == "duplicate"
    assert cache.admit("c", ts) == "full"
    assert cache.admit("a", ts) == "duplicate"  # live entry not evicted
    mono[0], wall[0] = 61, 1031
    assert cache.admit("c", 1031) == "reserved"  # "a" expired on both clocks
    assert cache.admit("b", 1031) == "duplicate"


def test_nonce_cache_rechecks_freshness_under_lock() -> None:
    cache = NonceCache(wall_clock=lambda: 1000.0, clock=lambda: 0.0)
    assert cache.admit("a", 969) == "stale"
    assert cache.admit("a", 1031) == "stale"
    assert cache.admit("a", 970) == "reserved"


def test_backward_wall_clock_jump_cannot_readmit_nonce() -> None:
    mono = [0.0]
    wall = [1000.0]
    cache = NonceCache(ttl=60, clock=lambda: mono[0], wall_clock=lambda: wall[0])
    assert cache.admit("a", 1000) == "reserved"
    # Monotonic retention elapsed, but wall clock stepped back inside ts window.
    mono[0], wall[0] = 100, 990
    assert cache.admit("a", 1000) == "duplicate"
    # Both clocks past retention: entry is released (and ts is now stale anyway).
    mono[0], wall[0] = 200, 1100
    assert cache.admit("a", 1100) == "reserved"


def test_method_case_is_preserved() -> None:
    header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
    with pytest.raises(SignatureError):
        verify_request(TOKEN, "post", "/bridge", BODY, header)
    _, upper = sign_request(TOKEN, "POST", "/bridge", BODY, timestamp=1, nonce=NONCE)
    _, lower = sign_request(TOKEN, "post", "/bridge", BODY, timestamp=1, nonce=NONCE)
    assert upper != lower


def test_scheme_detection_is_loose() -> None:
    from _bridge import is_hmac_authorization

    for value in ("IMCP-HMAC-V1", "imcp-hmac-v1\tts=1", "  IMCP-HMAC-V1 x", "IMCP-HMAC-V1\tts=1"):
        assert is_hmac_authorization(value)
    for value in ("Bearer x", "IMCP-HMAC-V12 x", "IMCP-HMAC", None):
        assert not is_hmac_authorization(value)


# --- bridge dual mode ------------------------------------------------------


def _bridge_server(created: list[int] | None = None):
    service = BridgeService(session_factory=lambda: FakeSessionContext(FakeSession()))
    return start_http(service)


def _post(server, body: bytes, auth: list[str] | None, *, target="/bridge", method="POST", extra=None):
    host, port = server.server_address
    conn = HTTPConnection(host, port, timeout=2)
    try:
        conn.putrequest(method, target, skip_accept_encoding=True)
        for value in auth or []:
            conn.putheader("Authorization", value)
        for key, value in (extra or []):
            conn.putheader(key, value)
        if not any(k.lower() == "content-length" for k, _ in (extra or [])):
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        raw = response.read()
        return response.status, raw, response.getheader("IMCP-Response-MAC"), response.msg
    finally:
        conn.close()


def _signed(server, body=BODY, *, target="/bridge", method="POST", **kw):
    header, tag = sign_request(TOKEN, method, target, body, **kw)
    status, raw, mac, _ = _post(server, body, [header], target=target, method=method)
    return status, raw, mac, tag


def test_bearer_unchanged_and_unsigned() -> None:
    server, runtime, thread = _bridge_server()
    try:
        status, raw, mac, _ = _post(server, BODY, [f"Bearer {TOKEN}"])
    finally:
        stop_http(server, runtime, thread)
    assert status == 200 and mac is None
    assert json.loads(raw)["ok"] is True


def test_signed_success_and_error_responses_carry_mac() -> None:
    server, runtime, thread = _bridge_server()
    try:
        status, raw, mac, tag = _signed(server)
        assert status == 200
        assert verify_response(TOKEN, tag, status, raw, mac)
        # Signed but invalid JSON: authentic request, error response is signed.
        status, raw, mac, tag = _signed(server, b"not json")
        assert status == 400 and verify_response(TOKEN, tag, status, raw, mac)
        # Signed unknown path.
        status, raw, mac, tag = _signed(server, target="/nope")
        assert status == 404 and verify_response(TOKEN, tag, status, raw, mac)
        # Signed GET health with no body.
        status, raw, mac, tag = _signed(server, b"", method="GET")
        assert status == 200 and verify_response(TOKEN, tag, status, raw, mac)
    finally:
        stop_http(server, runtime, thread)


def test_signed_rejections_are_unsigned_401() -> None:
    server, runtime, thread = _bridge_server()
    try:
        good, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        cases = {
            "bad tag": [good[:-1] + ("0" if good[-1] != "0" else "1")],
            "stale": [sign_request(TOKEN, "POST", "/bridge", BODY, timestamp=int(time.time()) - 31)[0]],
            "future": [sign_request(TOKEN, "POST", "/bridge", BODY, timestamp=int(time.time()) + 31)[0]],
            "malformed": ["IMCP-HMAC-V1 ts=1"],
            "wrong token": [sign_request("nope", "POST", "/bridge", BODY)[0]],
            "duplicate": [good, good],
            "mixed": [good, f"Bearer {TOKEN}"],
            "bearer first": [f"Bearer {TOKEN}", good],
        }
        for name, auth in cases.items():
            status, raw, mac, _ = _post(server, BODY, auth)
            assert status == 401, name
            assert mac is None, name
            assert json.loads(raw)["error"]["code"] == "unauthorized", name
        # Tampered body / target relative to the signature.
        status, *_ = _post(server, BODY + b" ", [good])
        assert status == 401
        status, *_ = _post(server, BODY, [good], target="/bridge?x=1")
        assert status == 401
        # The unmodified request was never consumed by the failures above.
        status, *_ = _post(server, BODY, [good])
        assert status == 200
    finally:
        stop_http(server, runtime, thread)


def test_replay_rejected_without_implying_original_failed() -> None:
    server, runtime, thread = _bridge_server()
    try:
        header, tag = sign_request(TOKEN, "POST", "/bridge", BODY)
        assert _post(server, BODY, [header])[0] == 200
        status, raw, mac, _ = _post(server, BODY, [header])
    finally:
        stop_http(server, runtime, thread)
    assert status == 409
    error = json.loads(raw)["error"]
    assert error["code"] == "nonce_reused"
    assert "may have been processed" in error["message"]
    assert verify_response(TOKEN, tag, status, raw, mac)


def test_full_nonce_cache_rejects_without_eviction() -> None:
    server, runtime, thread = _bridge_server()
    server.nonce_cache = NonceCache(capacity=1)
    try:
        first, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        assert _post(server, BODY, [first])[0] == 200
        second, tag = sign_request(TOKEN, "POST", "/bridge", BODY)
        status, raw, mac, _ = _post(server, BODY, [second])
        assert status == 503 and verify_response(TOKEN, tag, status, raw, mac)
        # First reservation still live: replay is a duplicate, not accepted.
        assert _post(server, BODY, [first])[0] == 409
    finally:
        stop_http(server, runtime, thread)


def test_signed_framing_header_abuse_rejected() -> None:
    server, runtime, thread = _bridge_server()
    try:
        header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        status, *_ = _post(server, BODY, [header], extra=[("Transfer-Encoding", "chunked")])
        assert status == 401
        header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        status, *_ = _post(
            server,
            BODY,
            [header],
            extra=[("Content-Length", str(len(BODY))), ("Content-Length", str(len(BODY)))],
        )
        assert status == 400
    finally:
        stop_http(server, runtime, thread)


def test_primitives_import_without_side_effects() -> None:
    assert _bridge.HMAC_SCHEME == "IMCP-HMAC-V1"
    assert hashlib.sha256  # stdlib only


def _raw(server, request: bytes) -> tuple[int, bytes, str | None]:
    host, port = server.server_address
    with socket.create_connection((host, port), timeout=2) as sock:
        sock.sendall(request)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    mac = next((l.split(": ", 1)[1] for l in lines if l.lower().startswith("imcp-response-mac:")), None)
    return int(lines[0].split()[1]), body, mac


def _raw_request(target: str, auth_lines: list[str], extra: list[str] = (), body: bytes = BODY) -> bytes:
    lines = [f"POST {target} HTTP/1.0", *auth_lines, *extra]
    if not any(l.lower().startswith("content-length") for l in extra):
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def test_exact_wire_target_is_bound() -> None:
    server, runtime, thread = _bridge_server()
    try:
        # Signed for "/bridge" but sent as "//bridge" (handler normalizes it).
        header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        assert _raw(server, _raw_request("//bridge", [f"Authorization: {header}"]))[0] == 401
        # Signed for "//bridge", sent as "//bridge": still rejected (not the
        # normalized form the router would use); never accepted either way.
        header, _ = sign_request(TOKEN, "POST", "//bridge", BODY)
        status, _, mac = _raw(server, _raw_request("//bridge", [f"Authorization: {header}"]))
        assert status == 401 and mac is None
        # Signed for "//bridge" but sent as "/bridge".
        header, _ = sign_request(TOKEN, "POST", "//bridge", BODY)
        assert _raw(server, _raw_request("/bridge", [f"Authorization: {header}"]))[0] == 401
        # Control: exact match works.
        header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        assert _raw(server, _raw_request("/bridge", [f"Authorization: {header}"]))[0] == 200
    finally:
        stop_http(server, runtime, thread)


@pytest.mark.parametrize(
    "extra",
    [
        ["Transfer-Encoding:"],
        ["Transfer-Encoding: chunked", "Transfer-Encoding: identity"],
        ["Transfer-Encoding: identity"],
        ["Bad Header Line"],
    ],
)
def test_signed_framing_defects_rejected(extra: list[str]) -> None:
    server, runtime, thread = _bridge_server()
    try:
        header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        status, _, mac = _raw(server, _raw_request("/bridge", [f"Authorization: {header}"], extra))
        assert status in (400, 401, 411) and mac is None
    finally:
        stop_http(server, runtime, thread)


def test_mixed_bearer_and_tab_delimited_signed_rejected() -> None:
    server, runtime, thread = _bridge_server()
    try:
        header, _ = sign_request(TOKEN, "POST", "/bridge", BODY)
        tabbed = header.replace("IMCP-HMAC-V1 ", "IMCP-HMAC-V1\t", 1)
        for lines in (
            [f"Authorization: Bearer {TOKEN}", f"Authorization: {tabbed}"],
            [f"Authorization: {tabbed}", f"Authorization: Bearer {TOKEN}"],
            [f"Authorization: {tabbed}"],  # malformed per strict grammar, never bearer
        ):
            status, _, mac = _raw(server, _raw_request("/bridge", lines))
            assert status == 401 and mac is None
    finally:
        stop_http(server, runtime, thread)


def test_wall_clock_rollback_before_and_after_purge() -> None:
    mono = [0.0]
    wall = [1000.0]
    cache = NonceCache(ttl=60, clock=lambda: mono[0], wall_clock=lambda: wall[0])
    assert cache.admit("a", 1000) == "reserved"
    # Rollback before purge: still a duplicate.
    wall[0] = 900.0
    assert cache.admit("a", 1000) == "duplicate"
    # Time moves on past both retentions; entry is purged.
    mono[0], wall[0] = 100, 1100.0
    assert cache.admit("b", 1100) == "reserved"
    # Rollback after purge: floor keeps the old timestamp stale.
    wall[0] = 1000.0
    assert cache.admit("a", 1000) == "stale"


def test_non_ascii_signed_target_rejected() -> None:
    server, runtime, thread = _bridge_server()
    try:
        target = "/bridge?q=\u00e9"
        header, _ = sign_request(TOKEN, "POST", target, BODY)
        request = _raw_request("/bridge?q=\u00e9", [f"Authorization: {header}"]).replace(
            "/bridge?q=\u00e9".encode(), "/bridge?q=\u00e9".encode("latin-1"), 1
        )
        status, _, mac = _raw(server, request)
        assert status == 401 and mac is None
    finally:
        stop_http(server, runtime, thread)


def test_multiple_or_defective_authorization_rejected_for_bearer() -> None:
    server, runtime, thread = _bridge_server()
    try:
        bearer = f"Authorization: Bearer {TOKEN}"
        assert _raw(server, _raw_request("/bridge", [bearer]))[0] == 200
        assert _raw(server, _raw_request("/bridge", [bearer, bearer]))[0] == 401
        assert _raw(server, _raw_request("/bridge", [bearer, "Bad Header Line"]))[0] == 401
    finally:
        stop_http(server, runtime, thread)
