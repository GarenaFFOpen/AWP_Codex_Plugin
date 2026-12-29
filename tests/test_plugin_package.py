import importlib.util
import json
from pathlib import Path
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("validate_plugin", ROOT / "tools/validate_plugin.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


@pytest.fixture
def repository(tmp_path):
    shutil.copytree(ROOT / package.PLUGIN, tmp_path / package.PLUGIN)
    target = tmp_path / package.MARKETPLACE
    target.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / package.MARKETPLACE, target)
    return tmp_path


def test_standalone_package_has_only_declared_distribution_resources():
    result = package.validate(ROOT)
    assert len(result["digest"]) == 64
    manifest = json.loads((ROOT / package.PLUGIN / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
    assert result["version"] == manifest["version"]
    assert all(path.startswith(package.PLUGIN + "/") or path == package.MARKETPLACE for path in result["files"])
    assert not (ROOT / ".gitlab-ci.yml").exists()
    assert not (ROOT / "AIWorkflowDaemon").exists()
    assert not (ROOT / "AIWorkflowPlatform").exists()


def test_rejects_per_turn_prompt_request(repository):
    path = repository / package.PLUGIN / "hooks/hooks.json"
    hooks = json.loads(path.read_text(encoding="utf-8"))
    hooks["hooks"]["UserPromptSubmit"] = hooks["hooks"]["SessionStart"]
    path.write_text(json.dumps(hooks), encoding="utf-8")
    with pytest.raises(ValueError, match="static task reminder"):
        package.validate(repository)


@pytest.mark.parametrize("key,value", [
    ("input", {"prompt": "${prompt}"}),
    ("command", "cat"),
    ("commandWindows", "Get-Content -LiteralPath transcript"),
])
def test_rejects_turn_hook_reading_input_or_running_another_command(repository, key, value):
    path = repository / package.PLUGIN / "hooks/hooks.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["hooks"]["UserPromptSubmit"][0]["hooks"][0][key] = value
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="static task reminder"):
        package.validate(repository)


def test_rejects_other_hook_events(repository):
    path = repository / package.PLUGIN / "hooks/hooks.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["hooks"]["PreToolUse"] = config["hooks"]["UserPromptSubmit"]
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="Only SessionStart"):
        package.validate(repository)


@pytest.mark.parametrize("text", ["", "awp_get_task_context" + "中" * 2048])
def test_rejects_missing_or_oversized_reminder(repository, text):
    path = repository / package.PLUGIN / "hooks/task_context.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["hookSpecificOutput"]["additionalContext"] = text
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid static task reminder"):
        package.validate(repository)


@pytest.mark.parametrize("bad_input", [
    {"transcript": "${transcript}"},
    {"event_name": "${hook_event_name}", "session_id": "${session_id}", "cwd": "${cwd}", "prompt": "${prompt}"},
])
def test_hook_does_not_forward_user_messages(repository, bad_input):
    path = repository / package.PLUGIN / "hooks/hooks.json"
    hooks = json.loads(path.read_text(encoding="utf-8"))
    hooks["hooks"]["SessionStart"][0]["hooks"][0]["input"] = bad_input
    path.write_text(json.dumps(hooks), encoding="utf-8")
    with pytest.raises(ValueError, match="user input"):
        package.validate(repository)


def test_rejects_private_development_paths(repository):
    (repository / package.PLUGIN / "private.txt").write_text("D" + ":/Git/example", encoding="utf-8")
    with pytest.raises(ValueError, match="Private path"):
        package.validate(repository)


def test_rejects_marketplace_path_escape(repository):
    path = repository / package.MARKETPLACE
    data = json.loads(path.read_text(encoding="utf-8"))
    data["plugins"][0]["source"]["path"] = "../other-plugin"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="outside"):
        package.validate(repository)


def test_rejects_directory_symlink_before_reading_declared_skill(repository, monkeypatch):
    directory = repository / package.PLUGIN / "skills"
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == directory or original(path))
    with pytest.raises(ValueError, match="symlinks"):
        package.validate(repository)


def test_rejects_duplicate_active_mcp_configuration(repository):
    (repository / package.PLUGIN / ".mcp.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="second active"):
        package.validate(repository)


def test_rejects_invalid_skill_frontmatter(repository):
    (repository / package.PLUGIN / "skills/awp-workflow/SKILL.md").write_text("Missing metadata", encoding="utf-8")
    with pytest.raises(ValueError, match="frontmatter"):
        package.validate(repository)


@pytest.mark.parametrize("reference", ["./assets/missing.png", "./assets/../../../outside.png"])
def test_rejects_missing_or_escaping_icon(repository, reference):
    path = repository / package.PLUGIN / ".codex-plugin/plugin.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["interface"]["logo"] = reference
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="icon"):
        package.validate(repository)


def test_rejects_text_disguised_as_png(repository):
    (repository / package.PLUGIN / "assets/icon.png").write_bytes(b"not an image")
    with pytest.raises(ValueError, match="Invalid PNG"):
        package.validate(repository)
