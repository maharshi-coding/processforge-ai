import socket

import pytest

from processforge.ai.ollama_provider import OllamaProvider
from processforge.security.offline import OfflineViolation, StrictOfflineGuard
from processforge.security.paths import Workspace, WorkspaceError


def test_workspace_rejects_escape(tmp_path):
    ws = Workspace(tmp_path)
    ws.resolve("projects/a.json")  # ok
    with pytest.raises(WorkspaceError):
        ws.resolve("../outside.txt")
    with pytest.raises(WorkspaceError):
        ws.resolve("/etc/passwd")


def test_workspace_symlink_escape(tmp_path):
    ws = Workspace(tmp_path)
    outside = tmp_path.parent / "secret"
    outside.mkdir(exist_ok=True)
    link = ws.root / "link"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not supported here")
    with pytest.raises(WorkspaceError):
        ws.resolve("link/data.txt")


def test_strict_offline_blocks_non_local():
    guard = StrictOfflineGuard()
    with guard:
        with pytest.raises(OfflineViolation):
            socket.getaddrinfo("example.com", 80)
        s = socket.socket()
        with pytest.raises(OfflineViolation):
            s.connect(("93.184.216.34", 80))
        s.close()
        # loopback must still be allowed (refused connection is fine, not a violation)
        s2 = socket.socket()
        try:
            s2.connect(("127.0.0.1", 1))
        except OfflineViolation:
            pytest.fail("loopback should be allowed under strict offline")
        except OSError:
            pass
        finally:
            s2.close()
    assert guard.blocked  # recorded the blocked attempts
    # restored after context exit
    assert socket.getaddrinfo("127.0.0.1", 80)


def test_ollama_unavailable_under_offline_guard():
    with StrictOfflineGuard():
        ok, _ = OllamaProvider(host="http://10.11.12.13:11434").availability()
    assert ok is False
