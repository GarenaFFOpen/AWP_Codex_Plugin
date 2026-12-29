"""Optional cross-repository test of the shipped Hook against real Daemon MCP/TLS."""
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest


@pytest.mark.skipif(not os.environ.get("AWP_DAEMON_ROOT"), reason="Set AWP_DAEMON_ROOT for real Daemon MCP/TLS")
def test_packaged_command_calls_real_daemon_prompt_with_verified_tls(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(os.environ["AWP_DAEMON_ROOT"])
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    from mcp.server.fastmcp import FastMCP
    from starlette.responses import JSONResponse
    import uvicorn
    from app import prompt_distribution as module
    from app.mcp import agent_context
    from app.platform_session import PlatformSession

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    trust_subject = f"AWP isolated test CA {os.getpid()} {time.time_ns()}"
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, trust_subject)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([
            x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]), critical=False).sign(key, hashes.SHA256())
    )
    certfile, keyfile = tmp_path / "ca.pem", tmp_path / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    base = f"https://127.0.0.1:{listener.getsockname()[1]}"
    session = PlatformSession(base, "synthetic-session", "test-daemon",
                              user_email="test@example.test", project="AWP")
    manager = SimpleNamespace(current=lambda: session, matches=lambda expected, project: expected is session)
    monkeypatch.setattr(module, "get_platform_session_manager", lambda: manager)
    # Trust the backend only inside the test runner. The Hook starts untrusted.
    monkeypatch.setenv("SSL_CERT_FILE", str(certfile))
    monkeypatch.setattr(agent_context, "select_project", lambda project_id: session)
    monkeypatch.setattr(agent_context, "note_session_opened", lambda _: None)
    monkeypatch.setattr(agent_context, "standalone_prompts", module.DistributedPrompts(standalone=True))
    monkeypatch.setattr(agent_context, "distributed_prompts", module.DistributedPrompts())
    mcp = FastMCP("real-daemon-test", stateless_http=True, json_response=True)
    agent_context.register_agent_context_prompts(mcp)
    backend_calls = []

    @mcp.custom_route("/api/prompts/base", methods=["GET"])
    async def backend(request):
        assert "Authorization" not in request.headers
        assert "X-AWP-Daemon-Id" not in request.headers
        assert dict(request.query_params) == {"audience": "standalone"}
        backend_calls.append(request.url.path)
        return JSONResponse({
            "audience": "standalone", "source_filename": "BasePrompt.md",
            "exists": True, "content": "Authoritative general rules for <UserEmail>", "hash": "test-hash",
        })

    server = uvicorn.Server(uvicorn.Config(
        mcp.streamable_http_app(), ssl_certfile=str(certfile), ssl_keyfile=str(keyfile), log_level="error",
    ))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    home, data = tmp_path / "codex home", tmp_path / "plugin data"
    home.mkdir()
    (home / "config.toml").write_text(f'[mcp_servers.awp]\nurl = "{base}/mcp"\n', encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    plugin = tmp_path / "plugin with spaces"
    (plugin / "hooks").mkdir(parents=True)
    for name in ("session_start.ps1", "session_start.sh", "session_start.js"):
        shutil.copyfile(root / "plugins/awp-codex/hooks" / name, plugin / "hooks" / name)
    hook = json.loads((root / "plugins/awp-codex/hooks/hooks.json").read_text(encoding="utf-8"))["hooks"]["SessionStart"][0]["hooks"][0]
    env = {
        **os.environ, "CODEX_HOME": str(home), "PLUGIN_DATA": str(data), "PLUGIN_ROOT": str(plugin),
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
    }
    env.pop("SSL_CERT_FILE", None)
    env.pop("SSL_CERT_DIR", None)
    env.pop("CURL_CA_BUNDLE", None)
    event = json.dumps({
        "hook_event_name": "SessionStart", "source": "startup", "session_id": "integration-thread",
        "transcript_path": "do-not-read",
    }).encode()
    command = (
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", hook["commandWindows"]]
        if os.name == "nt" else ["/bin/sh", "-c", hook["command"]]
    )
    thread.start()
    trusted_cert_installed = False
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        untrusted = subprocess.run(command, input=event, env=env, capture_output=True, timeout=15)
        assert untrusted.returncode != 0 and not untrusted.stdout
        assert not backend_calls
        if os.name == "nt":
            trust = subprocess.run(
                ["certutil.exe", "-user", "-addstore", "Root", str(certfile)],
                capture_output=True, timeout=15,
            )
            assert trust.returncode == 0, trust.stderr
            trusted_cert_installed = True
        else:
            # Trust only this test subprocess; never modify the user's Keychain.
            env["CURL_CA_BUNDLE"] = str(certfile)
        trusted = subprocess.run(command, input=event, env=env, capture_output=True, timeout=15)
        assert trusted.returncode == 0, trusted.stderr
        output = json.loads(trusted.stdout)["hookSpecificOutput"]
        assert output["hookEventName"] == "SessionStart"
        assert output["additionalContext"] == agent_context.marked_base(
            "AWP", "Authoritative general rules for test@example.test",
        )
        assert "awp_runtime" not in output["additionalContext"]
        assert "synthetic-session" not in output["additionalContext"]
        assert len(backend_calls) == 1
        resumed = subprocess.run(command, input=event, env=env, capture_output=True, timeout=15)
        assert resumed.returncode == 0 and not resumed.stdout
        assert len(backend_calls) == 1
    finally:
        if trusted_cert_installed:
            cleanup = subprocess.run(
                ["certutil.exe", "-user", "-delstore", "Root", trust_subject],
                capture_output=True, timeout=15,
            )
            assert cleanup.returncode == 0, cleanup.stderr
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive()
