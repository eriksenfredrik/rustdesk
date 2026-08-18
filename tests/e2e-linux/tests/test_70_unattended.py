from __future__ import annotations

from pathlib import Path
import time

import pytest

from harness.artifacts import save_screenshot
from harness.verify import close_client_window, connect_direct, is_nonblack_video
from harness.vm import Vm, load_state


def wait_after_reboot(controlled: Vm, timeout: float = 120) -> None:
    controlled.wait_ssh(timeout=timeout)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        gdm = controlled.ssh("systemctl is-active gdm", check=False)
        service = controlled.ssh(
            "systemctl is-active rustdesk.service", check=False
        )
        peer_id = controlled.ssh(
            "env XDG_RUNTIME_DIR=/run/user/1000 rustdesk --get-id", check=False
        ).stdout.strip()
        if gdm.stdout.strip() == "active" and service.stdout.strip() == "active" and peer_id.isdigit():
            return
        time.sleep(2)
    raise TimeoutError("controlled desktop and RustDesk did not recover after reboot")


@pytest.mark.xfail_stock(strict=True)
def test_unattended_after_reboot(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    try:
        controlled.stop()
        controlled.start()
        wait_after_reboot(controlled)
        connect_direct(controller, str(state["password"]))
        assert is_nonblack_video(controller, "unattended"), (
            "no unattended video arrived after reboot"
        )
        save_screenshot(controlled, "unattended")
    finally:
        close_client_window(controller)
        controlled.snapshot_revert()
        controlled.wait_ssh()
