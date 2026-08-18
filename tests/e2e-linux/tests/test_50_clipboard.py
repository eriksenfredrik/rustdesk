from __future__ import annotations

from pathlib import Path
import shlex
import time

import pytest

from harness.artifacts import save_screenshot
from harness.verify import close_client_window, connect_direct, wait_for_client_window
from harness.vm import Vm, load_state


def wait_for_value(read, expected: str, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    latest = ""
    while time.monotonic() < deadline:
        latest = read()
        if latest == expected:
            return
        time.sleep(1)
    raise AssertionError(f"clipboard contains {latest!r}, expected {expected!r}")


# Clipboard sync only runs once RustDesk has an active, granted session, so on
# stock Wayland this needs the one-time screen-share consent (like video/input).
@pytest.mark.needs_screencast_consent
def test_clipboard_roundtrip(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    to_controlled = "controller-to-controlled-e2e"
    to_controller = "controlled-to-controller-e2e"

    def set_x_clipboard(value: str) -> None:
        # xclip stays alive to own the X selection, so it must detach from the
        # ssh channel (setsid + redirect all fds) or the call never returns.
        controller.run_in_session(
            "setsid sh -c "
            + shlex.quote(f"printf %s {shlex.quote(value)} | xclip -selection clipboard")
            + " </dev/null >/dev/null 2>&1 &",
            check=False,
        )
        time.sleep(1)

    def set_wl_clipboard(value: str) -> None:
        # wl-copy likewise stays alive to own the Wayland selection.
        controlled.run_in_session(
            "setsid sh -c "
            + shlex.quote(f"printf %s {shlex.quote(value)} | wl-copy")
            + " </dev/null >/dev/null 2>&1 &",
            check=False,
        )
        time.sleep(1)

    try:
        connect_direct(controller, str(state["password"]))
        wait_for_client_window(controller)
        set_x_clipboard(to_controlled)
        wait_for_value(
            lambda: controlled.run_in_session(
                "timeout 5 wl-paste --no-newline", check=False
            ).stdout,
            to_controlled,
        )
        set_wl_clipboard(to_controller)
        wait_for_value(
            lambda: controller.run_in_session(
                "timeout 5 xclip -selection clipboard -o", check=False
            ).stdout,
            to_controller,
        )
        save_screenshot(controlled, "clipboard")
        save_screenshot(controller, "clipboard")
    finally:
        close_client_window(controller)
