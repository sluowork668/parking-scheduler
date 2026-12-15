"""Local service lifecycle tests without launchd, credentials or scheduled tasks."""

import plistlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from dashboard import server, service
from scheduling.launchd import CommandResult, LABEL as DRY_LABEL


def test_agent_config(tmp_path):
    config = service.agent_plist(tmp_path)
    assert config["Label"] != DRY_LABEL
    assert config["KeepAlive"] and config["RunAtLoad"]
    assert config["LimitLoadToSessionType"] == "Aqua"
    assert config["ProgramArguments"][1:] == ["-m", "dashboard.service", "run"]
    assert config["WorkingDirectory"] == str(tmp_path)
    assert plistlib.loads(plistlib.dumps(config)) == config


def test_background_does_not_open_a_browser_on_port_conflict(monkeypatch):
    monkeypatch.setattr(server, "Dashboard", Mock(side_effect=OSError()))
    opened = Mock()
    monkeypatch.setattr(server.webbrowser, "open", opened)
    assert server.main(background=True) == 1
    opened.assert_not_called()


def test_dead_worker_causes_background_exit(tmp_path):
    with server.Dashboard(tmp_path / "tasks.sqlite", 0) as dashboard:
        dashboard.background = True
        dashboard.worker = SimpleNamespace(is_alive=lambda: False)
        with pytest.raises(RuntimeError, match="worker exited"):
            dashboard.service_actions()


def test_status_requires_own_pid(monkeypatch):
    monkeypatch.setattr(service, "run_launchctl", lambda args: CommandResult(0, "  pid = 421\n"))
    state = dict(pid=422, online=True, background=True)
    monkeypatch.setattr(service, "health", lambda: state)
    assert not service.running()
    state["pid"] = 421
    assert service.running()
    state["online"] = False
    assert not service.running()


@pytest.mark.parametrize("healthy", [True, False])
def test_install_and_rollback(tmp_path, monkeypatch, healthy):
    agent = tmp_path / "agent.plist"
    monkeypatch.setattr(service, "AGENT", agent)
    monkeypatch.setattr(service, "project_root", lambda: tmp_path)
    monkeypatch.setattr(service.time, "sleep", lambda seconds: None)
    calls = []

    def ctl(args):
        calls.append(args)
        if args[0] == "print" and not any(c[0] == "bootstrap" for c in calls):
            return CommandResult(1)
        return CommandResult(0, "pid = 100")

    monkeypatch.setattr(service, "run_launchctl", ctl)
    monkeypatch.setattr(service, "health", lambda: dict(pid=100, online=healthy, background=True))
    if healthy:
        service.install()
        service.install()
        assert agent.exists()
        assert sum(c[0] == "bootstrap" for c in calls) == 1
        service.uninstall()
    else:
        with pytest.raises(RuntimeError):
            service.install()
    assert not agent.exists()
    assert calls[-1] == ["bootout", service.TARGET]
