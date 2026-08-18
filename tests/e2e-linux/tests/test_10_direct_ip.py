from __future__ import annotations

from pathlib import Path
import shlex
import time

import pytest

from harness.artifacts import save_screenshot
from harness.vm import Vm, load_state


def capture_connection_artifacts(
    controlled: Vm, controller: Vm, directory: Path, label: str
) -> None:
    controller.run_in_session(
        f"scrot {shlex.quote('/tmp/e2e-' + label + '.png')}", check=False
    )
    try:
        controller.scp_from(
            f"/tmp/e2e-{label}.png", directory / f"{label}-controller-scrot.png"
        )
    except Exception as error:
        (directory / f"{label}-scrot.error.txt").write_text(str(error), encoding="utf-8")
    save_screenshot(controlled, f"{label}-virsh")
    save_screenshot(controller, f"{label}-virsh")


def test_direct_ip_connect(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or not all(key in state for key in ("controlled", "controller", "password")):
        pytest.skip("not deployed")

    password = shlex.quote(str(state["password"]))
    controller.run_in_session(
        f"rustdesk --connect 192.168.130.10 --password {password}"
    )
    connected = False
    deadline = time.monotonic() + 45
    try:
        while time.monotonic() < deadline:
            sockets = controlled.ssh("ss -tn", check=False).stdout.splitlines()
            direct = any(
                line.startswith("ESTAB")
                and line.split()[3].rsplit(":", 1)[-1] == "21118"
                for line in sockets
                if len(line.split()) >= 4
            )
            window = controller.run_in_session(
                "xdotool search --name 192.168.130.10", check=False
            )
            if direct and window.returncode == 0 and window.stdout.strip():
                connected = True
                break
            time.sleep(2)
        capture_connection_artifacts(
            controlled, controller, clean_run, "direct-ip-success" if connected else "direct-ip-timeout"
        )
        assert connected, "direct-IP session did not establish within 45 seconds"
    finally:
        controller.run_in_session(
            "for window in $(xdotool search --name 192.168.130.10 2>/dev/null); do "
            "xdotool windowclose \"$window\"; done",
            check=False,
        )
