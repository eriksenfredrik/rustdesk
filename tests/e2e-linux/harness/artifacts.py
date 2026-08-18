from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess

from .vm import E2E_STATE_DIR, Vm

RUN_START = os.environ.get(
    "E2E_RUN_START", datetime.now(timezone.utc).isoformat(timespec="seconds")
)


def artifact_dir() -> Path:
    directory = Path(
        os.environ.get("E2E_ARTIFACT_DIR", E2E_STATE_DIR / "artifacts/manual")
    ).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def save_screenshot(vm: Vm, label: str) -> Path:
    return vm.screenshot(artifact_dir() / f"{label}-{vm.role}.png")


def collect_logs(vm: Vm) -> Path:
    destination = artifact_dir() / f"logs-{vm.role}.tar.gz"
    remote = (
        "sudo tar -czf - --ignore-failed-read "
        "/var/log/journal /root/.config/rustdesk "
        "/root/.local/share/logs "
        "/home/testuser/.local/share/logs 2>/dev/null"
    )
    with destination.open("wb") as output:
        result = subprocess.run(
            [*vm.ssh_args(), remote], stdout=output, stderr=subprocess.PIPE
        )
    journal = vm.ssh("sudo journalctl -b --no-pager", check=False).stdout
    (artifact_dir() / f"journal-{vm.role}.log").write_text(
        journal, encoding="utf-8"
    )
    if result.returncode not in (0, 1):
        (artifact_dir() / f"logs-{vm.role}.error.txt").write_bytes(result.stderr)
    return destination


def collect_host_logs() -> Path:
    destination = artifact_dir() / "journal-host-rustdesk-server.log"
    result = subprocess.run(
        [
            "journalctl",
            "-u",
            "hbbs.service",
            "-u",
            "hbbr.service",
            "--since",
            RUN_START,
            "--no-pager",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    destination.write_text(result.stdout + result.stderr, encoding="utf-8")
    return destination
