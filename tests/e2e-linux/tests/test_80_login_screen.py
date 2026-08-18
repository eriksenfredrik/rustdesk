from __future__ import annotations

import base64
from pathlib import Path
import time

import pytest

from harness.artifacts import save_screenshot
from harness.verify import close_client_window, connect_direct, is_nonblack_video
from harness.vm import Vm, load_state


GDM_CONFIG = "/etc/gdm/custom.conf"


def reboot_and_wait_for_gdm(controlled: Vm, timeout: float = 120) -> None:
    controlled.stop()
    controlled.start()
    controlled.wait_ssh(timeout=timeout)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = controlled.ssh("systemctl is-active gdm", check=False).stdout.strip()
        if state == "active":
            return
        time.sleep(2)
    raise TimeoutError("GDM did not become active")


@pytest.mark.requires_drm
def test_login_screen_capture(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    original = controlled.ssh(f"sudo cat {GDM_CONFIG}").stdout
    encoded = base64.b64encode(original.encode()).decode()
    try:
        controlled.ssh(
            "sudo sed -i "
            "'s/^AutomaticLoginEnable=.*/AutomaticLoginEnable=False/' "
            f"{GDM_CONFIG}"
        )
        reboot_and_wait_for_gdm(controlled)
        save_screenshot(controlled, "gdm-greeter")
        connect_direct(controller, str(state["password"]))
        assert is_nonblack_video(controller, "gdm-greeter"), (
            "DRM capture did not show the GDM greeter"
        )
    finally:
        close_client_window(controller)
        controlled.ssh(
            f"printf %s {encoded} | base64 -d | sudo tee {GDM_CONFIG} >/dev/null",
            check=False,
        )
        reboot_and_wait_for_gdm(controlled)
