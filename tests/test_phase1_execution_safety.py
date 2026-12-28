from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "backend" / "executor" / "pytest_harness.py"


def _run_harness(tmp_path: Path, suite: list[dict], base_url: str, timeout: float = 0.3) -> list[dict]:
    suite_path = tmp_path / "suite.json"
    results_path = tmp_path / "observations.jsonl"
    suite_path.write_text(json.dumps(suite, ensure_ascii=False), encoding="utf-8")
    env = {
        **os.environ,
        "TESTPILOT_SUITE": str(suite_path),
        "TESTPILOT_RESULTS": str(results_path),
        "TESTPILOT_BASE_URL": base_url,
        "TESTPILOT_REQUEST_TIMEOUT": str(timeout),
        "TESTPILOT_PROJECT_ROOT": str(ROOT),
        "PYTHONPATH": str(ROOT),
    }
    subprocess.run(
        [sys.executable, "-m", "pytest", str(HARNESS), "-q", "-p", "no:cacheprovider"],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if not results_path.exists():
        return []
    return [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _case(key: str, method: str = "POST", path: str = "/api/orders") -> list[dict]:
    return [
        {
            "case_key": key,
            "request": {
                "method": method,
                "path": path,
                "headers": {"Idempotency-Key": "tp-retry-test"},
                "json": {"product_id": 101, "quantity": 1},
            },
            "expected": {"status_code": 201, "json_assertions": [{"path": "$.order_id", "op": "exists"}]},
        }
    ]


def test_request_definitely_not_sent_is_retried_once(tmp_path):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # free closed port -> connection refused before any request is sent
    records = _run_harness(tmp_path, _case("TC-NOT-SENT"), f"http://127.0.0.1:{port}", timeout=0.3)
    assert len(records) == 1
    record = records[0]
    assert record["status"] == "error"
    assert record["attempt"] == 2
    assert record["request_state"] == "not_sent"
    assert record["result_unknown"] is False
    assert "request not sent after 2 attempts" in record["assertion_message"]


class _SlowWriteHandler(BaseHTTPRequestHandler):
    hits = 0

    def do_POST(self):  # noqa: N802
        type(self).hits += 1
        time.sleep(0.5)
        try:
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"order_id": 2001}')
        except OSError:
            pass

    def log_message(self, *args):  # noqa: D401
        return


def test_unknown_write_outcome_is_recorded_and_never_replayed(tmp_path):
    _SlowWriteHandler.hits = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowWriteHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        records = _run_harness(tmp_path, _case("TC-UNKNOWN-WRITE"), f"http://127.0.0.1:{port}", timeout=0.15)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert _SlowWriteHandler.hits == 1, "write with unknown outcome must not be replayed automatically"
    assert len(records) == 1
    record = records[0]
    assert record["status"] == "error"
    assert record["attempt"] == 1
    assert record["request_state"] == "unknown"
    assert record["result_unknown"] is True
    assert record["idempotency_key"] == "tp-retry-test"
    assert "REQUEST_STATE_UNKNOWN" in record["assertion_message"]
    assert "automatic replay disabled" in record["assertion_message"]


def test_read_timeout_is_unknown_but_not_a_write_unknown(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowWriteHandler)
    # GET reaches the same handler only via do_GET; add a minimal slow GET handler.
    def do_GET(handler):  # noqa: N802
        _SlowWriteHandler.hits += 1
        time.sleep(0.5)
        try:
            handler.send_response(200)
            handler.end_headers()
        except OSError:
            pass

    _SlowWriteHandler.do_GET = do_GET
    _SlowWriteHandler.hits = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        records = _run_harness(tmp_path, _case("TC-READ-TIMEOUT", method="GET", path="/api/products"), f"http://127.0.0.1:{port}", timeout=0.15)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert _SlowWriteHandler.hits == 1
    record = records[0]
    assert record["request_state"] == "unknown"
    assert record["result_unknown"] is False
    assert record["attempt"] == 1