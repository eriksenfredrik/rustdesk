from __future__ import annotations

from pathlib import Path

import pytest

from harness.verify import assert_client_matches_screen, close_client_window
from harness.vm import Vm, load_state


@pytest.mark.needs_screencast_consent
def test_video_matches_screen(
    clean_run: Path, controlled: Vm, controller: Vm
) -> None:
    state = load_state()
    if state is None or "password" not in state:
        pytest.skip("not deployed")
    try:
        assert_client_matches_screen(
            controller,
            controlled,
            "video",
            password=str(state["password"]),
        )
    finally:
        close_client_window(controller)
