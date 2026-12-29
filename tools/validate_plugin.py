"""Validate the standalone plugin without publishing or changing Git references."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

import yaml

PLUGIN = "plugins/awp-codex"
MARKETPLACE = ".agents/plugins/marketplace.json"


def _validate_task_reminder(plugin: Path, definitions: list) -> None:
    # Only allow displaying the bundled literal. In particular, a per-turn
    # command must never consume stdin, expand prompt data or use the network.
    command = {
        "type": "command",
        "command": '/bin/cat "${PLUGIN_ROOT}/hooks/task_context.json"',
        "commandWindows": (
            '[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); '
            '[Console]::WriteLine([IO.File]::ReadAllText("$env:PLUGIN_ROOT/hooks/task_context.json"))'
        ),
        "timeout": 5,
        "additionalContextLimit": 2048,
    }
    if definitions != [{"hooks": [command]}]:
        raise ValueError("UserPromptSubmit must only display the static task reminder")
    reminder = json.loads((plugin / "hooks/task_context.json").read_text(encoding="utf-8"))
    context = reminder.get("hookSpecificOutput", {}).get("additionalContext")
    if (
        not isinstance(context, str) or "awp_get_task_context" not in context
        or len(context.encode("utf-8")) > command["additionalContextLimit"]
        or reminder != {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}
    ):
        raise ValueError("Invalid static task reminder")


def validate(root: Path) -> dict:
    root = root.resolve()
    plugin = root / PLUGIN
    entries = [root / MARKETPLACE, plugin, *plugin.rglob("*")]
    for entry in entries:
        if not entry.resolve().is_relative_to(root):
            raise ValueError("Plugin paths must stay inside the repository")
        for part in (entry, *entry.parents):
            if part == root:
                break
            if part.is_symlink():
                raise ValueError("Plugin symlinks are forbidden")
    manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
    if manifest["name"] != "awp-codex" or not re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"]):
        raise ValueError("Invalid plugin identity/version")
    if manifest.get("skills") != "./skills/" or manifest.get("hooks") != "./hooks/hooks.json":
        raise ValueError("Invalid declared resources")
    for field in ("composerIcon", "logo"):
        icon = manifest.get("interface", {}).get(field)
        if icon is not None and (
            not isinstance(icon, str)
            or not icon.startswith("./assets/")
            or not (plugin / icon).resolve().is_relative_to(plugin)
            or not (plugin / icon).is_file()
        ):
            raise ValueError(f"Invalid or missing icon: {field}")
    if "mcpServers" in manifest or any((plugin / name).exists() for name in (".mcp.json", "mcp.json")):
        raise ValueError("Use the existing awp MCP connection, not a second active configuration")
    marketplace = json.loads((root / MARKETPLACE).read_text(encoding="utf-8"))
    if marketplace["name"] != "awp" or len(marketplace["plugins"]) != 1:
        raise ValueError("Invalid marketplace")
    entry = marketplace["plugins"][0]
    if entry["name"] != "awp-codex" or entry["source"] != {"source": "local", "path": "./" + PLUGIN}:
        raise ValueError("Marketplace points outside the distributed plugin")
    config = json.loads((plugin / "hooks/hooks.json").read_text(encoding="utf-8"))
    hooks = config["hooks"]
    if set(config) != {"hooks"} or set(hooks) != {"SessionStart", "UserPromptSubmit"}:
        raise ValueError("Only SessionStart and the static UserPromptSubmit reminder are permitted")
    _validate_task_reminder(plugin, hooks["UserPromptSubmit"])
    definitions = hooks["SessionStart"]
    if len(definitions) != 1 or set(definitions[0]) != {"matcher", "hooks"} or len(definitions[0]["hooks"]) != 1:
        raise ValueError("Exactly one first-turn Hook is required")
    hook = definitions[0]["hooks"][0]
    if set(hook) != {"type", "command", "commandWindows", "timeout", "additionalContextLimit", "statusMessage"}:
        raise ValueError("Hook may not forward user input or transcript")
    runner = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$env:PLUGIN_ROOT/hooks/session_start.ps1"'
    if (
        hook["type"] != "command" or hook["command"] != '/bin/sh "${PLUGIN_ROOT}/hooks/session_start.sh"'
        or hook["commandWindows"] != "powershell.exe " + runner
        or definitions[0].get("matcher") != "^(startup|resume|clear|fork)$"
        or hook["additionalContextLimit"] != 16000
        or not (plugin / "hooks/session_start.ps1").is_file()
        or not (plugin / "hooks/session_start.sh").is_file()
        or not (plugin / "hooks/session_start.js").is_file()
    ):
        raise ValueError("Hook must run the packaged first-session MCP Prompt script")
    if type(hook["timeout"]) is not int or not 1 <= hook["timeout"] <= 10:
        raise ValueError("Invalid Hook timeout")
    for suffix in ("ps1", "js"):
        script = (plugin / f"hooks/session_start.{suffix}").read_text(encoding="utf-8")
        if not re.search(r"clientInfo.*'awp-codex-hook'.*version\s*[:=]\s*'" + re.escape(manifest["version"]) + "'", script):
            raise ValueError("Hook clientInfo version must match the plugin version")
    skill = (plugin / "skills/awp-workflow/SKILL.md").read_text(encoding="utf-8")
    parts = skill.split("---", 2)
    if len(parts) != 3 or parts[0].strip():
        raise ValueError("Skill requires YAML frontmatter")
    metadata = yaml.safe_load(parts[1])
    if (
        not isinstance(metadata, dict)
        or metadata.get("name") != "awp-workflow"
        or not isinstance(metadata.get("description"), str)
        or not metadata["description"].strip()
    ):
        raise ValueError("Invalid Skill metadata")
    files = {}
    for path in sorted(entries):
        if not path.is_file() or "__pycache__" in path.parts or ".pytest_cache" in path.parts:
            continue
        relative = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        if path.suffix.lower() == ".png" and path.parent == plugin / "assets":
            if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"Invalid PNG asset: {relative}")
            files[relative] = hashlib.sha256(raw).hexdigest()
            continue
        text = raw.decode("utf-8")
        if re.search(r"(?i)([A-Z]:[/\\](?:Git|Users)[/\\]|/Users/|/home/|glpat-[A-Za-z0-9_-]+|PRIVATE KEY-----)", text):
            raise ValueError(f"Private path or credential in {relative}")
        if "# 基础 Agent 治理规则" in text or "<UserEmail>" in text:
            raise ValueError("Backend business templates must not be packaged")
        files[relative] = hashlib.sha256(raw).hexdigest()
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"version": manifest["version"], "digest": digest, "files": files}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(json.dumps(validate(args.root), indent=2))


if __name__ == "__main__":
    main()
