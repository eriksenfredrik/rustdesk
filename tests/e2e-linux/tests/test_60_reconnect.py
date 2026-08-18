from __future__ import annotations

from pathlib import Path
import time

import pytest

from harness.verify import assert_client_matches_screen, close_client_window
from harness.vm import Vm, load_state


@pytest.mark.needs_screencast_consent
def test_reconnect_no_reprompt(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    try:
        assert_client_matches_screen(
            controller,
            controlled,
            "reconnect-first",
            password=str(state["password"]),
        )
        close_client_window(controller)
        time.sleep(3)
        assert_client_matches_screen(
            controller,
            controlled,
            "reconnect-second",
            password=str(state["password"]),
        )
    finally:
        close_client_window(controller)
