from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import time

import sys

import pytest

# Make the harness package importable under both `./e2e test` and bare pytest.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.artifacts import collect_host_logs, collect_logs, save_screenshot
from harness.verify import reset_controller_gui
from harness.vm import E2E_STATE_DIR, Vm, load_state

DEFAULT_RUN_DIR = E2E_STATE_DIR / "artifacts" / (
    "pytest-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
)
RUN_DIR = Path(os.environ.get("E2E_ARTIFACT_DIR", DEFAULT_RUN_DIR))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "requires_drm: requires a DRM deployment")
    config.addinivalue_line(
        "markers", "xfail_stock: expected to fail with the stock deployment"
    )
    config.addinivalue_line(
        "markers",
        "needs_screencast_consent: requires DRM capture or a saved stock portal consent",
    )


def pytest_runtest_setup(item: pytest.Item) -> None:
    state = load_state() or {}
    variant = state.get("variant", "stock")
    if item.get_closest_marker("requires_drm") and variant != "drm":
        pytest.skip("requires DRM deployment")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    variant = (load_state() or {}).get("variant", "stock")
    if variant != "stock":
        return
    for item in items:
        marker = item.get_closest_marker("xfail_stock")
        if marker:
            item.add_marker(
                pytest.mark.xfail(
                    reason="expected failure with stock deployment",
                    strict=bool(marker.kwargs.get("strict", False)),
                )
            )


@pytest.fixture(scope="session")
def controlled() -> Vm:
    return Vm("controlled")


@pytest.fixture(scope="session")
def controller() -> Vm:
    return Vm("controller")


@pytest.fixture(scope="session")
def variant() -> str:
    return str((load_state() or {}).get("variant", "stock"))


@pytest.fixture(scope="session")
def screencast_consent(controlled: Vm, variant: str) -> bool:
    if variant == "drm":
        return True
    controlled.start()
    controlled.wait_ssh()
    result = controlled.ssh(
        "grep -q 'wayland-restore-token' "
        "/home/testuser/.config/rustdesk/RustDesk_local.toml",
        check=False,
    )
    return result.returncode == 0


@pytest.fixture(autouse=True)
def enforce_screencast_consent(request: pytest.FixtureRequest) -> None:
    if not request.node.get_closest_marker("needs_screencast_consent"):
        return
    if not request.getfixturevalue("screencast_consent"):
        pytest.skip(
            "stock Wayland needs a one-time screen-share consent seed; see README"
        )


@pytest.fixture
def clean_run(
    request: pytest.FixtureRequest, controlled: Vm, controller: Vm
):
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.nodeid)
    test_dir = RUN_DIR / safe_name
    test_dir.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("E2E_ARTIFACT_DIR")
    os.environ["E2E_ARTIFACT_DIR"] = str(test_dir)
    try:
        for vm in (controlled, controller):
            vm.start()
            vm.wait_ssh()
        if load_state() is not None:
            warnings = []
            try:
                active = controlled.ssh(
                    "systemctl is-active rustdesk.service",
                    timeout=5,
                    check=False,
                )
                if active.stdout.strip() == "active":
                    controlled.ssh(
                        "sudo systemctl restart rustdesk.service",
                        timeout=15,
                        check=False,
                    )
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline:
                        peer_id = controlled.ssh(
                            "sudo runuser -u testuser -- env "
                            "XDG_RUNTIME_DIR=/run/user/1000 rustdesk --get-id",
                            timeout=5,
                            check=False,
                        ).stdout.strip()
                        if peer_id.isdigit():
                            break
                        time.sleep(1)
                    else:
                        warnings.append(
                            "controlled RustDesk user server did not recover within 30 seconds"
                        )
                else:
                    warnings.append("controlled rustdesk.service was not active")
            except subprocess.TimeoutExpired as error:
                warnings.append(f"controlled connection-state reset timed out: {error}")
            try:
                reset_controller_gui(controller)
            except (subprocess.SubprocessError, RuntimeError, TimeoutError) as error:
                warnings.append(f"controller GUI reset failed: {error}")
            if warnings:
                (test_dir / "setup-warnings.txt").write_text(
                    "\n".join(warnings) + "\n", encoding="utf-8"
                )
        yield test_dir
    finally:
        for vm in (controlled, controller):
            try:
                save_screenshot(vm, "final")
            except Exception as error:
                (test_dir / f"screenshot-{vm.role}.error.txt").write_text(
                    str(error), encoding="utf-8"
                )
            try:
                collect_logs(vm)
            except Exception as error:
                (test_dir / f"logs-{vm.role}.error.txt").write_text(
                    str(error), encoding="utf-8"
                )
        try:
            collect_host_logs()
        except Exception as error:
            (test_dir / "logs-host.error.txt").write_text(str(error), encoding="utf-8")
        if previous is None:
            os.environ.pop("E2E_ARTIFACT_DIR", None)
        else:
            os.environ["E2E_ARTIFACT_DIR"] = previous
