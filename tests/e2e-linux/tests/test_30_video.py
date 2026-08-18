from __future__ import annotations

from pathlib import Path
import time

import pytest

from harness.imgcmp import assert_grid_matches, grid_expected, sample_grid
from harness.verify import assert_client_shows_pattern, close_client_window
from harness.vm import Vm, load_state


@pytest.mark.needs_screencast_consent
def test_video_pattern(clean_run: Path, controlled: Vm, controller: Vm) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    payload = Path(__file__).parents[1] / "harness/payload/pattern.py"
    controlled.scp(payload, "/tmp/e2e-pattern.py")
    controlled.run_in_session(
        "python /tmp/e2e-pattern.py >/tmp/e2e-pattern.log 2>&1 &"
    )
    try:
        rendered = clean_run / "pattern-controlled.png"
        deadline = time.monotonic() + 20
        failures = []
        while time.monotonic() < deadline:
            controlled.screenshot(rendered)
            failures = assert_grid_matches(
                sample_grid(rendered), grid_expected(), tol=40
            )
            if not failures:
                break
            time.sleep(1)
        assert not failures, f"controlled pattern did not render: {failures}"
        assert_client_shows_pattern(
            controller,
            controlled,
            "video-pattern",
            password=str(state["password"]),
        )
    finally:
        controlled.ssh("pkill -f e2e-pattern.py", check=False)
        close_client_window(controller)
