"""Optional native-runtime smoke test; never trusts or executes a Hook."""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

import pytest


@pytest.mark.skipif(not os.environ.get("AWP_CODEX_RUNTIME"), reason="Set AWP_CODEX_RUNTIME for isolated native loading")
def test_native_plugin_skill_and_first_turn_hook_load_in_isolated_home(tmp_path):
    root = Path(__file__).resolve().parents[1]
    runtime = os.environ["AWP_CODEX_RUNTIME"]
    home = tmp_path / "codex-home"
    home.mkdir()
    env = {**os.environ, "CODEX_HOME": str(home)}
    for command in [
        ["plugin", "marketplace", "add", str(root), "--json"],
        ["plugin", "add", "awp-codex@awp", "--json"],
    ]:
        result = subprocess.run([runtime, *command], cwd=root, env=env, capture_output=True,
                                text=True, encoding="utf-8", timeout=60)
        assert result.returncode == 0, result.stderr
    process = subprocess.Popen(
        [runtime, "app-server", "--stdio"], cwd=root, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", bufsize=1,
    )
    messages = queue.Queue()
    def read():
        for line in process.stdout:
            messages.put(json.loads(line))
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    def request(request_id, method, params):
        process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params}) + "\n")
        process.stdin.flush()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                message = messages.get(timeout=0.5)
            except queue.Empty:
                if process.poll() is not None:
                    pytest.fail("Native app-server exited")
                continue
            if message.get("id") == request_id:
                assert "error" not in message, message
                return message["result"]
        pytest.fail(f"Native runtime timed out on {method}")
    try:
        request(1, "initialize", {"clientInfo": {"name": "awp-plugin-loading-test", "version": "1"},
                                  "capabilities": {"experimentalApi": True}})
        process.stdin.write(json.dumps({"method": "initialized"}) + "\n")
        process.stdin.flush()
        hook_result = request(2, "hooks/list", {"cwds": [str(root)]})
        assert all(not item.get("errors") for item in hook_result["data"])
        hooks = [hook for item in hook_result["data"] for hook in item["hooks"]
                 if hook.get("pluginId") == "awp-codex@awp"]
        assert len(hooks) == 2
        assert {hook["eventName"]: hook["timeoutSec"] for hook in hooks} == {
            "sessionStart": 10, "userPromptSubmit": 5,
        }
        assert all(hook["trustStatus"] == "untrusted" for hook in hooks)
        skill_result = request(3, "skills/list", {"cwds": [str(root)], "forceReload": True})
        skills = [skill for item in skill_result["data"] for skill in item["skills"]
                  if skill.get("pluginId") == "awp-codex@awp"]
        assert [skill["name"] for skill in skills] == ["awp-codex:awp-workflow"]
    finally:
        if process.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True, timeout=10,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        reader.join(timeout=2)
