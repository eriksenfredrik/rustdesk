from __future__ import annotations

from pathlib import Path
import shlex
import time

import pytest

from harness.artifacts import save_screenshot
from harness.verify import (
    capture_client_window,
    close_client_window,
    connect_direct,
    wait_for_client_window,
    window_geometry,
)
from harness.vm import Vm, load_state


def start_input_sink(controlled: Vm, controller: Vm, password: str) -> str:
    payload = Path(__file__).parents[1] / "harness/payload/input_sink.py"
    controlled.scp(payload, "/tmp/e2e-input-sink.py")
    controlled.run_in_session(
        "python /tmp/e2e-input-sink.py >/tmp/e2e-input-sink.out 2>&1 &"
    )
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if controlled.ssh("test -f /tmp/e2e-events.log", check=False).returncode == 0:
            break
        time.sleep(1)
    else:
        raise TimeoutError("input sink did not start")
    connect_direct(controller, password)
    return wait_for_client_window(controller)


def cleanup(controlled: Vm, controller: Vm) -> None:
    controlled.ssh("pkill -f e2e-input-sink.py", check=False)
    close_client_window(controller)


# RustDesk's controlling-side keyboard/mouse grab does not intercept xdotool's
# XTEST synthetic events, so injected input is never forwarded to the remote.
# Verifying input needs a controller-side injection the grab captures (e.g. a
# real evdev device via ydotool on the controller, or driving input over
# RustDesk's own protocol) — tracked as future work. Capture itself works.
_INPUT_GRAB_REASON = (
    "rustdesk client keyboard grab does not capture xdotool/XTEST synthetic "
    "events; input verification needs a real-device injection method"
)


@pytest.mark.xfail(reason=_INPUT_GRAB_REASON, strict=False)
@pytest.mark.needs_screencast_consent
def test_keyboard(clean_run: Path, controlled: Vm, controller: Vm) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    try:
        window = start_input_sink(controlled, controller, str(state["password"]))
        controller.run_in_session(
            f"xdotool windowactivate --sync {shlex.quote(window)}; "
            "xdotool type --delay 80 'hello-e2e-42'"
        )
        deadline = time.monotonic() + 15
        keys = ""
        while time.monotonic() < deadline:
            lines = controlled.ssh("cat /tmp/e2e-events.log", check=False).stdout.splitlines()
            keys = "".join(
                line.removeprefix("KEY ")
                for line in lines
                if line.startswith("KEY ") and len(line.removeprefix("KEY ")) == 1
            ).lower()
            if "hello" in keys:
                break
            time.sleep(1)
        capture_client_window(controller, window, "keyboard")
        save_screenshot(controlled, "keyboard")
        assert "hello" in keys, f"expected keyboard sequence not received: {keys!r}"
    finally:
        cleanup(controlled, controller)


@pytest.mark.xfail(reason=_INPUT_GRAB_REASON, strict=False)
@pytest.mark.needs_screencast_consent
def test_mouse(clean_run: Path, controlled: Vm, controller: Vm) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    try:
        window = start_input_sink(controlled, controller, str(state["password"]))
        x, y, width, height = window_geometry(controller, window)
        content_height = min(height, round(width * 9 / 16))
        content_top = y + height - content_height
        target_x = x + width // 2
        target_y = content_top + content_height // 2
        controller.run_in_session(
            f"xdotool mousemove --sync {target_x} {target_y} click 1"
        )
        deadline = time.monotonic() + 15
        click = None
        while time.monotonic() < deadline:
            lines = controlled.ssh("cat /tmp/e2e-events.log", check=False).stdout.splitlines()
            clicks = [line.split() for line in lines if line.startswith("CLICK ")]
            if clicks:
                click = (int(clicks[-1][1]), int(clicks[-1][2]))
                break
            time.sleep(1)
        capture_client_window(controller, window, "mouse")
        save_screenshot(controlled, "mouse")
        assert click is not None, "controlled VM received no click"
        assert abs(click[0] - 960) <= 40 and abs(click[1] - 540) <= 40, (
            f"click mapped to {click}, expected approximately (960, 540)"
        )
    finally:
        cleanup(controlled, controller)
