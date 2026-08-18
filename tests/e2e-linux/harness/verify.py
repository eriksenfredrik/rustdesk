from __future__ import annotations

import os
from pathlib import Path
import shlex
import time

import numpy as np
from PIL import Image

from .artifacts import artifact_dir, save_screenshot
from .imgcmp import assert_grid_matches, grid_expected, sample_grid
from .vm import Vm, require_state


def wait_for_client_window(
    controller: Vm, title: str = "192.168.130.10", timeout: float = 45
) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = controller.run_in_session(
            f"xdotool search --name {shlex.quote(title)}", check=False
        )
        windows = result.stdout.splitlines()
        if result.returncode == 0 and windows:
            return windows[-1]
        time.sleep(1)
    raise TimeoutError(f"client window containing {title!r} did not appear")


def close_client_window(controller: Vm, title: str = "192.168.130.10") -> None:
    controller.run_in_session(
        "for window in $(xdotool search --name "
        f"{shlex.quote(title)} 2>/dev/null); do xdotool windowclose \"$window\"; done",
        check=False,
    )


def window_geometry(controller: Vm, window: str) -> tuple[int, int, int, int]:
    output = controller.run_in_session(
        f"xdotool getwindowgeometry --shell {shlex.quote(window)}"
    ).stdout.splitlines()
    values = {
        key: int(value)
        for line in output
        if "=" in line
        for key, value in [line.split("=", 1)]
        if key in {"X", "Y", "WIDTH", "HEIGHT"}
    }
    return values["X"], values["Y"], values["WIDTH"], values["HEIGHT"]


def capture_client_window(controller: Vm, window: str, label: str) -> Path:
    directory = artifact_dir()
    remote = f"/tmp/e2e-{os.getpid()}-{label}.png"
    controller.run_in_session(f"scrot {shlex.quote(remote)}")
    full = directory / f"{label}-controller-full.png"
    controller.scp_from(remote, full)
    controller.ssh(["rm", "-f", remote], check=False)
    x, y, width, height = window_geometry(controller, window)
    content_height = min(height, round(width * 9 / 16))
    top = y + height - content_height
    with Image.open(full) as image:
        crop = image.crop((x, top, x + width, top + content_height))
        destination = directory / f"{label}-client.png"
        crop.save(destination)
    return destination


def reset_controller_gui(controller: Vm, *, timeout: float = 20) -> None:
    """Return the controller to a clean GUI with only the main RustDesk window.

    A failed connection leaves a modal error dialog ("Wrong password",
    "Connection error") that a by-name window close does not clear and that
    blocks the next connection, so tests must start from a known-clean GUI.
    Killing every client process and relaunching the GUI as a user unit is the
    reliable reset — closing individual windows races the dialogs.
    """
    controller.ssh(
        "systemctl --user reset-failed rustdesk-gui 2>/dev/null; "
        "systemctl --user stop rustdesk-gui 2>/dev/null; "
        "pkill -u testuser -x rustdesk 2>/dev/null; true",
        check=False,
    )
    time.sleep(2)
    controller.ssh(
        "systemd-run --user --unit rustdesk-gui --setenv=DISPLAY=:0 "
        "/usr/bin/rustdesk",
        check=False,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if controller.ssh("pgrep -u testuser -x rustdesk", check=False).returncode == 0:
            time.sleep(2)
            return
        time.sleep(1)
    raise TimeoutError("controller RustDesk GUI did not start")


def connect_direct(controller: Vm, password: str) -> None:
    reset_controller_gui(controller)
    controller.run_in_session(
        "rustdesk --connect 192.168.130.10 --password " + shlex.quote(password)
    )


def connect_by_id(controller: Vm, peer_id: str, password: str) -> None:
    reset_controller_gui(controller)
    controller.run_in_session(
        f"rustdesk --connect {shlex.quote(peer_id)} --password {shlex.quote(password)}"
    )


def assert_client_shows_pattern(
    controller: Vm,
    controlled: Vm,
    label: str,
    *,
    password: str | None = None,
    timeout: float = 45,
) -> Path:
    if password is None:
        password = str(require_state()["password"])
    connect_direct(controller, password)
    window = wait_for_client_window(controller)
    save_screenshot(controlled, f"{label}-controlled")
    deadline = time.monotonic() + timeout
    last_failures: list[dict[str, object]] = []
    latest: Path | None = None
    while time.monotonic() < deadline:
        latest = capture_client_window(controller, window, label)
        last_failures = assert_grid_matches(
            sample_grid(latest), grid_expected(), tol=40
        )
        if not last_failures:
            return latest
        time.sleep(2)
    raise AssertionError(f"client video did not match the pattern: {last_failures}")


def is_nonblack_video(
    controller: Vm,
    label: str,
    *,
    title: str = "192.168.130.10",
    timeout: float = 30,
) -> bool:
    window = wait_for_client_window(controller, title=title, timeout=timeout)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        capture = capture_client_window(controller, window, label)
        with Image.open(capture) as image:
            pixels = np.asarray(image.convert("RGB"), dtype=np.float32)
        if float(pixels.mean()) > 18 and float(pixels.std()) > 12:
            return True
        time.sleep(2)
    return False
