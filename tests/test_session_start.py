from concurrent.futures import ThreadPoolExecutor
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import shutil
import sys
import threading
import time

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/awp-codex/hooks/session_start.ps1"
POWERSHELL = shutil.which("powershell.exe") or shutil.which("powershell")
PROTOCOL_VERSION = "2025-11-25"
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_CONTEXT_BYTES = 64 * 1024


@pytest.fixture(params=[
    pytest.param("powershell", marks=pytest.mark.skipif(not POWERSHELL, reason="Windows PowerShell 5.1 is required")),
    pytest.param("macos", marks=pytest.mark.skipif(sys.platform != "darwin", reason="Native macOS osascript is required")),
])
def environment(tmp_path, monkeypatch, request):
    state = {"calls": [], "mode": "ok", "text": "Current general rules \u4e2d\u6587"}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["calls"].append((body, dict(self.headers)))
            method = body["method"]
            if method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if method == "initialize":
                result = {
                    "protocolVersion": PROTOCOL_VERSION, "capabilities": {"prompts": {}},
                    "serverInfo": {"name": "fake-awp", "version": "1"},
                }
            elif method == "prompts/get":
                assert body["params"]["name"] == "awp_agent_context"
                assert set(body["params"]["arguments"]) == {"session_id"}
                assert body["params"]["arguments"]["session_id"] in {"session-1", "new-thread"}
                assert self.headers["MCP-Protocol-Version"] == PROTOCOL_VERSION
                if state.get("delay"):
                    time.sleep(state["delay"])
                result = {"messages": [{"role": "user", "content": {"type": "text", "text": state["text"]}}]}
                if state["mode"] == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/leak")
                    self.end_headers()
                    return
                if state["mode"] == "error":
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(b"secret error must not be printed")
                    return
                if state["mode"] == "nontext":
                    result["messages"][0]["content"] = {"type": "image", "data": "secret"}
                if state["mode"] == "empty":
                    result["messages"] = []
            else:
                raise AssertionError(method)
            response = {"jsonrpc": "2.0", "id": body["id"], "result": result}
            if method == "prompts/get" and state["mode"] == "wrong_id":
                response["id"] = 99
            if method == "prompts/get" and state["mode"] == "rpc_error":
                response = {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -1, "message": "secret"}}
            raw = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if state["mode"] == "sse" else "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    home = tmp_path / "codex"
    home.mkdir()
    config = home / "config.toml"
    config.write_text(f'[mcp_servers.awp]\nurl = "http://127.0.0.1:{server.server_port}/mcp"\n', encoding="utf-8")
    data = tmp_path / "plugin data"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("PLUGIN_DATA", str(data))
    event = {
        "hook_event_name": "SessionStart", "source": "startup",
        "session_id": "session-1", "cwd": str(tmp_path),
        "transcript_path": "private-transcript-do-not-read", "prompt": "private-message-do-not-send",
    }
    def run(payload=None):
        command = (
            [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)]
            if request.param == "powershell" else ["/bin/sh", str(SCRIPT.with_suffix(".sh"))]
        )
        return subprocess.run(
            command, input=json.dumps(payload or event).encode("utf-8"),
            capture_output=True, timeout=12,
            env={**os.environ, "PLUGIN_ROOT": str(SCRIPT.parents[2])},
        )
    try:
        yield state, event, data, config, run
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_script_fetches_real_mcp_prompt_once_and_never_forwards_transcript(environment):
    state, event, data, _, run = environment
    first = run()
    assert first.returncode == 0, first.stderr
    assert json.loads(first.stdout)["hookSpecificOutput"] == {
        "hookEventName": "SessionStart", "additionalContext": state["text"],
    }
    assert [body["method"] for body, _ in state["calls"]] == [
        "initialize", "notifications/initialized", "prompts/get",
    ]
    assert "private-" not in json.dumps(state["calls"])
    assert list(data.rglob("*.done"))
    assert all(state["text"] not in path.read_text() for path in data.rglob("*") if path.is_file())
    state["text"] = "Updated rules"
    repeated = run({**event, "source": "resume"})
    assert repeated.returncode == 0 and not repeated.stdout
    # Reopening injects nothing, but lets the Daemon know the session is open again.
    assert [body["method"] for body, _ in state["calls"][3:]] == [
        "initialize", "notifications/initialized", "prompts/get",
    ]
    assert "private-" not in json.dumps(state["calls"])
    duplicate = run()
    assert duplicate.returncode == 0 and not duplicate.stdout and len(state["calls"]) == 6
    new_session = run({**event, "source": "fork", "session_id": "new-thread"})
    assert json.loads(new_session.stdout)["hookSpecificOutput"]["additionalContext"] == "Updated rules"
    assert [body["params"]["arguments"]["session_id"] for body, _ in state["calls"] if body["method"] == "prompts/get"] == ["session-1", "session-1", "new-thread"]


@pytest.mark.parametrize("mode", ["error", "redirect", "wrong_id", "rpc_error", "nontext", "empty", "sse"])
def test_failures_return_no_context_and_can_retry(environment, mode):
    state, _, data, _, run = environment
    state["mode"] = mode
    failed = run()
    assert failed.returncode == 1
    assert not failed.stdout and b"secret" not in failed.stderr
    assert not list(data.rglob("*.done"))
    state["mode"] = "ok"
    recovered = run()
    assert recovered.returncode == 0, recovered.stderr
    assert json.loads(recovered.stdout)["hookSpecificOutput"]["additionalContext"] == state["text"]


def test_reopening_a_session_stays_silent_when_the_daemon_is_unavailable(environment):
    state, event, _, _, run = environment
    assert run().returncode == 0
    state["mode"] = "error"
    reopened = run({**event, "source": "resume"})
    assert reopened.returncode == 0 and not reopened.stdout and not reopened.stderr


@pytest.mark.parametrize("event,source", [
    ("UserPromptSubmit", "startup"), ("SessionStart", "compact"), ("SessionStart", "unknown"),
])
def test_only_first_session_events_run(environment, event, source):
    state, payload, _, _, run = environment
    result = run({**payload, "hook_event_name": event, "source": source})
    assert result.returncode == 0 and not result.stdout
    assert not state["calls"]


def test_concurrent_hooks_inject_once(environment):
    state, _, _, _, run = environment
    state["delay"] = 0.2
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: run(), range(4)))
    assert all(result.returncode == 0 for result in results)
    assert sum(bool(result.stdout) for result in results) == 1
    assert sum(body["method"] == "prompts/get" for body, _ in state["calls"]) == 1


def test_context_and_transport_size_limits_fail_without_success_marker(environment):
    state, _, data, _, run = environment
    for length in [MAX_CONTEXT_BYTES + 1, MAX_RESPONSE_BYTES + 1]:
        state["text"] = "x" * length
        response = run()
        assert response.returncode == 1 and not response.stdout
        assert not list(data.rglob("*.done"))


@pytest.mark.parametrize("url", [
    "https://example.test/mcp", "file:///mcp", "http://localhost/leak",
    "http://user:secret@localhost/mcp", "http://localhost/mcp#fragment",
])
def test_rejects_non_daemon_urls(environment, url):
    state, _, _, config, run = environment
    config.write_text('[mcp_servers.awp]\nurl = ' + json.dumps(url), encoding="utf-8")
    response = run()
    assert response.returncode == 1 and not response.stdout
    assert not state["calls"]


def test_disabled_mcp_and_missing_plugin_data_do_not_fetch(environment, monkeypatch):
    state, _, _, config, run = environment
    config.write_text(config.read_text() + "\nenabled = false\n", encoding="utf-8")
    assert run().returncode == 1
    config.write_text(config.read_text().replace("false", "true"), encoding="utf-8")
    monkeypatch.delenv("PLUGIN_DATA")
    monkeypatch.delenv("CLAUDE_PLUGIN_DATA", raising=False)
    assert run().returncode == 1
    assert not state["calls"]


def test_reuses_configured_headers_and_environment_token(environment, monkeypatch):
    state, _, _, config, run = environment
    monkeypatch.setenv("AWP_TEST_TOKEN", "synthetic-token")
    monkeypatch.setenv("AWP_TEST_HEADER", "synthetic-user")
    config.write_text(config.read_text() + (
        '\nbearer_token_env_var = "AWP_TEST_TOKEN"\n'
        '[mcp_servers.awp.http_headers]\nX-Custom = "value"\n'
        '[mcp_servers.awp.env_http_headers]\nX-User = "AWP_TEST_HEADER"\n'
    ), encoding="utf-8")
    assert run().returncode == 0
    for _, headers in state["calls"]:
        assert headers["Authorization"] == "Bearer synthetic-token"
        assert headers["X-Custom"] == "value"
        assert headers["X-User"] == "synthetic-user"


def test_toml_trailing_comments_preserve_hashes_inside_quotes(environment):
    state, _, _, config, run = environment
    url = config.read_text().splitlines()[1]
    config.write_text(
        '[mcp_servers.awp] # local daemon\n'
        f'{url} # current port\n'
        '[mcp_servers.awp.http_headers] # optional\n'
        '"X-Marker" = "before#after" # explanation\n'
        "X-Literal = 'x#y' # explanation\n",
        encoding="utf-8",
    )
    response = run()
    assert response.returncode == 0, response.stderr
    assert json.loads(response.stdout)["hookSpecificOutput"]["additionalContext"] == state["text"]
    for _, headers in state["calls"]:
        assert headers["X-Marker"] == "before#after"
        assert headers["X-Literal"] == "x#y"


def test_disabled_with_toml_comment_does_not_fetch(environment):
    state, _, data, config, run = environment
    config.write_text(config.read_text() + "enabled = false # disabled\n", encoding="utf-8")
    assert run().returncode == 1
    assert not state["calls"] and not list(data.rglob("*.done"))


def test_invalid_session_data_does_not_fetch(environment):
    state, event, _, _, run = environment
    for overrides in [{"session_id": ""}, {"session_id": " "}, {"session_id": "x" * 513}, {"session_id": 1}]:
        result = run({**event, **overrides})
        assert result.returncode == 1 and not result.stdout
    assert not state["calls"]


def test_prompt_request_does_not_require_cwd(environment):
    state, event, _, _, run = environment
    event.pop("cwd")
    result = run(event)
    assert result.returncode == 0, result.stderr
    assert any(body["method"] == "prompts/get" for body, _ in state["calls"])


def test_network_deadline_is_enforced(environment):
    state, _, data, _, run = environment
    state["delay"] = 8
    response = run()
    assert response.returncode == 1 and not response.stdout
    assert not list(data.rglob("*.done"))
