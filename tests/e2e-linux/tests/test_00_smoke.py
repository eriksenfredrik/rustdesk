from __future__ import annotations

import socket
import subprocess

import pytest

from harness.vm import Vm, load_state


def test_vms_reachable(clean_run, controlled: Vm, controller: Vm) -> None:
    for vm in (controlled, controller):
        vm.wait_ssh(timeout=10)
        assert vm.guest_agent_ping(), f"qemu-guest-agent did not answer on {vm.name}"


def test_controlled_wayland_session(clean_run, controlled: Vm) -> None:
    session = controlled.ssh(
        "loginctl show-user 1000 --property=Display --value"
    ).stdout.strip()
    assert session, "testuser has no display session"
    properties = controlled.ssh(
        ["loginctl", "show-session", session, "--property=Type", "--property=Seat"]
    ).stdout
    assert "Type=wayland" in properties
    assert "Seat=seat" in properties
    environment = controlled.get_session_env()
    assert environment.get("XDG_SESSION_TYPE") == "wayland"
    process = controlled.ssh("pgrep -u 1000 -x gnome-shell", check=False)
    assert process.returncode == 0, "gnome-shell is not running"


def test_hbbs_running(clean_run) -> None:
    for service in ("hbbs.service", "hbbr.service"):
        result = subprocess.run(
            ["systemctl", "is-active", service], capture_output=True, text=True
        )
        assert result.returncode == 0, f"{service}: {result.stdout.strip()}"
    for port in (21116, 21117):
        with socket.create_connection(("192.168.130.1", port), timeout=3):
            pass


def test_rustdesk_services(clean_run, controlled: Vm) -> None:
    state = load_state()
    if state is None or "controlled" not in state:
        pytest.skip("not deployed")
    service = controlled.ssh("systemctl is-active rustdesk.service")
    assert service.stdout.strip() == "active"
    server = controlled.ssh(
        "pgrep -u 1000 -f 'rustdesk.*--server'", check=False
    )
    assert server.returncode == 0, "testuser RustDesk server is not running"
    peer_id = controlled.ssh(
        "env XDG_RUNTIME_DIR=/run/user/1000 rustdesk --get-id"
    ).stdout.strip()
    assert peer_id.isdigit()
    assert peer_id == str(state["controlled"]["id"])
