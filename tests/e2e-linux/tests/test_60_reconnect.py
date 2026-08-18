from __future__ import annotations

from pathlib import Path
import time

import pytest

from harness.verify import assert_client_shows_pattern, close_client_window
from harness.vm import Vm, load_state


@pytest.mark.needs_screencast_consent
def test_reconnect_no_reprompt(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    payload = Path(__file__).parents[1] / "harness/payload/pattern.py"
    controlled.scp(payload, "/tmp/e2e-pattern.py")
    controlled.run_in_session(
        "python /tmp/e2e-pattern.py >/tmp/e2e-pattern.log 2>&1 &"
    )
    try:
        assert_client_shows_pattern(
            controller, controlled, "reconnect-first", password=str(state["password"])
        )
        close_client_window(controller)
        time.sleep(3)
        assert_client_shows_pattern(
            controller, controlled, "reconnect-second", password=str(state["password"])
        )
    finally:
        controlled.ssh("pkill -f e2e-pattern.py", check=False)
        close_client_window(controller)
