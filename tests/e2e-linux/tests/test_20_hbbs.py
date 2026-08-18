from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shlex
import subprocess
import time

import pytest

from harness.artifacts import save_screenshot
from harness.verify import (
    capture_client_window,
    close_client_window,
    connect_by_id,
    wait_for_client_window,
)
from harness.vm import Vm, load_state


def test_hbbs_mediated_connect(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or not all(key in state for key in ("controlled", "password")):
        pytest.skip("not deployed")
    peer_id = str(state["controlled"]["id"])
    password = shlex.quote(str(state["password"]))
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    window = None
    connected = False
    try:
        connect_by_id(controller, peer_id, str(state["password"]))
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                window = wait_for_client_window(controller, title=peer_id, timeout=2)
            except TimeoutError:
                window = None
            # The connection signal ("Start cm" = connection manager started for
            # an authorized peer) lands in the user server's file log, not
            # journald. Connecting by ID at all already proves hbbs resolved it.
            log_activity = controlled.ssh(
                "grep -REl 'Start cm|authorized' "
                "/home/testuser/.local/share/logs/RustDesk/server 2>/dev/null "
                "| xargs -r grep -hE 'Start cm|authorized' | tail -1",
                check=False,
            ).stdout
            connected = bool(window) and bool(log_activity.strip())
            if connected:
                break
            time.sleep(2)

        label = "hbbs-success" if connected else "hbbs-timeout"
        save_screenshot(controlled, label)
        save_screenshot(controller, label)
        if window:
            capture_client_window(controller, window, label)
        host_log = subprocess.run(
            [
                "journalctl",
                "-u",
                "hbbs.service",
                "--since",
                started,
                "--no-pager",
            ],
            check=False,
            capture_output=True,
            text=True,
        ).stdout
        (clean_run / "hbbs-test.log").write_text(host_log, encoding="utf-8")
        # Connecting by ID (not IP) can only succeed if hbbs resolved the peer,
        # so an established session is itself proof of hbbs mediation.
        assert connected, "hbbs-mediated RustDesk connection did not establish"
    finally:
        close_client_window(controller, title=peer_id)
