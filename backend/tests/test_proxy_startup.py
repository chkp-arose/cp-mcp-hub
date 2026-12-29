"""Tests that mcp-proxy can start, and that a crash on startup is reported."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.orchestrator import manager
from app.orchestrator.manager import Orchestrator
from app.orchestrator.process import SupervisedProcess


def test_mcp_proxy_is_importable():
    """Catches an installed mcp SDK that is incompatible with mcp-proxy."""
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
    exe = shutil.which("mcp-proxy", path=path)
    assert exe, "mcp-proxy is not installed"
    result = subprocess.run([exe, "--help"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


class _RefusingHttp:
    async def get(self, *args, **kwargs):
        raise ConnectionError("nothing listening")


@pytest.fixture
def start_with(monkeypatch):
    """Start the orchestrator's proxy using a Python snippet in place of mcp-proxy."""

    async def _start(code: str) -> Orchestrator:
        def fake_process(argv, **kwargs):
            return SupervisedProcess([sys.executable, "-c", code], **kwargs)

        monkeypatch.setattr(manager, "SupervisedProcess", fake_process)
        orch = Orchestrator()
        orch._http = _RefusingHttp()  # type: ignore[assignment]
        orch._known_server_ids = {"quantum-management"}
        orch._running_servers = {"quantum-management"}
        await orch._start_proxy("")
        return orch

    return _start


async def test_startup_crash_is_reported_as_failed(start_with):
    orch = await asyncio.wait_for(start_with("raise SystemExit(1)"), timeout=10)
    try:
        # Let _await_exit observe the exit too; it must not mask the failure.
        await asyncio.sleep(0.5)
        assert orch.proxy_state() == "failed"
        assert orch.runtime_status("quantum-management")["state"] == "failed"
        assert len(orch._failures) == 1
    finally:
        await orch._stop_proxy()


async def test_slow_start_is_still_treated_as_running(start_with, monkeypatch):
    real_wait = Orchestrator._wait_for_ready
    monkeypatch.setattr(Orchestrator, "_wait_for_ready", lambda self, timeout: real_wait(self, 0.2))
    orch = await start_with("import time; time.sleep(60)")
    try:
        assert orch.proxy_state() == "running"
    finally:
        await orch._stop_proxy()
