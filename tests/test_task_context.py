"""Run the exact per-turn command with a synthetic event and no Daemon."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/awp-codex"


def test_static_and_skill_guidance_match_context_protocol():
    data = json.loads((PLUGIN / "hooks/task_context.json").read_text(encoding="utf-8"))
    reminder = data["hookSpecificOutput"]["additionalContext"]
    assert len(reminder.encode("utf-8")) < 2048
    skill = (PLUGIN / "skills/awp-workflow/SKILL.md").read_text(encoding="utf-8")
    for guide in (reminder, skill):
        for token in ("明确要求执行才用", "default", "分组", "base_id", "[AWP base",
                      "base_cursor", "next_cursor", "skills.items", "gameplay-guide",
                      "awp_gameplay_guide", "task_node_id"):
            assert token in guide
        assert guide.index("gameplay-guide") < guide.index("awp_gameplay_guide")


@pytest.mark.parametrize("platform", ["windows", "posix"])
def test_reminder_is_constant_and_never_requests_a_prompt(tmp_path, platform):
    root = tmp_path / "plugin folder"
    shutil.copytree(PLUGIN, root)
    config = json.loads((root / "hooks/hooks.json").read_text(encoding="utf-8"))
    hook = config["hooks"]["UserPromptSubmit"][0]["hooks"][0]
    if platform == "windows":
        shell = shutil.which("powershell.exe")
        if not shell:
            pytest.skip("Windows PowerShell unavailable")
        command = [shell, "-NoProfile", "-NonInteractive", "-Command", hook["commandWindows"]]
    else:
        if not Path("/bin/sh").is_file():
            pytest.skip("POSIX shell unavailable")
        command = ["/bin/sh", "-c", hook["command"]]
    expected = json.loads((root / "hooks/task_context.json").read_text(encoding="utf-8"))
    for payload in [b"", b'{"prompt":"synthetic-private","transcript_path":"not-present"}']:
        result = subprocess.run(
            command, input=payload, capture_output=True, cwd=tmp_path, timeout=hook["timeout"],
            env={**os.environ, "PLUGIN_ROOT": str(root), "CODEX_HOME": str(tmp_path / "no-home")},
        )
        assert result.returncode == 0, result.stderr
        assert not result.stderr
        assert json.loads(result.stdout.decode("utf-8")) == expected
    output = expected["hookSpecificOutput"]
    assert output["hookEventName"] == "UserPromptSubmit"
    for word in ("awp_get_task_context", "project_id", "task_type", "ask", "plan", "agent",
                 "default", "awp_gameplay_guide", "普通聊天", "不自动建任务"):
        assert word in output["additionalContext"]
    assert not (tmp_path / "no-home").exists()
