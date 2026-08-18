from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import time
from typing import Any

from PIL import Image

E2E_STATE_DIR = Path(
    os.environ.get("E2E_STATE_DIR", Path.home() / ".local/share/rustdesk-e2e")
).expanduser()
SSH_KEY = E2E_STATE_DIR / "ssh/id_ed25519"
KNOWN_HOSTS = E2E_STATE_DIR / "ssh/known_hosts"
STATE_FILE = E2E_STATE_DIR / "state.json"
PORTS = (21115, 21116, 21117, 21118)
VM_SPECS = {
    "controlled": {
        "name": "rd-controlled",
        "ip": "192.168.130.10",
        "mac": "52:54:00:e2:e0:10",
    },
    "controller": {
        "name": "rd-controller",
        "ip": "192.168.130.11",
        "mac": "52:54:00:e2:e0:11",
    },
}


def _virsh_prefix() -> list[str]:
    groups = subprocess.run(
        ["id", "-nG"], check=True, capture_output=True, text=True
    ).stdout.split()
    prefix = [] if "libvirt" in groups else ["sudo"]
    return [*prefix, "virsh", "-c", "qemu:///system"]


def load_state() -> dict[str, Any] | None:
    try:
        with STATE_FILE.open(encoding="utf-8") as source:
            return json.load(source)
    except FileNotFoundError:
        return None


def require_state() -> dict[str, Any]:
    state = load_state()
    if state is None:
        raise RuntimeError(f"not deployed: {STATE_FILE} does not exist")
    return state


class Vm:
    def __init__(self, role: str):
        if role not in VM_SPECS:
            raise ValueError(f"unknown VM role: {role}")
        self.role = role
        self.name = str(VM_SPECS[role]["name"])
        self.ip = str(VM_SPECS[role]["ip"])
        self.mac = str(VM_SPECS[role]["mac"])
        self._session_cache: tuple[str, dict[str, str]] | None = None

    def clear_session_cache(self) -> None:
        self._session_cache = None

    def virsh(
        self,
        *args: str,
        check: bool = True,
        capture_output: bool = True,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*_virsh_prefix(), *args],
            check=check,
            capture_output=capture_output,
            text=True,
            timeout=timeout,
        )

    def state(self) -> str:
        return self.virsh("domstate", self.name).stdout.strip()

    def start(self) -> None:
        if self.state() == "shut off":
            self.virsh("start", self.name, capture_output=False)

    def stop(self, timeout: float = 30) -> None:
        if self.state() == "shut off":
            return
        self.virsh("shutdown", self.name, capture_output=False)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.state() == "shut off":
                return
            time.sleep(1)
        self.virsh("destroy", self.name, capture_output=False)

    def snapshot_exists(self, name: str) -> bool:
        result = self.virsh("snapshot-info", self.name, name, check=False)
        return result.returncode == 0

    def snapshot_revert(self) -> str:
        if self.snapshot_exists("pristine"):
            self.virsh("snapshot-revert", self.name, "pristine", "--running")
            snapshot = "pristine"
        elif self.snapshot_exists("pristine-off"):
            self.virsh("snapshot-revert", self.name, "pristine-off")
            self.start()
            snapshot = "pristine-off"
        else:
            raise RuntimeError(f"{self.name} has no pristine snapshot")
        self._session_cache = None
        return snapshot

    def ssh_args(self, *, connect_timeout: int = 10) -> list[str]:
        return [
            "ssh",
            "-i",
            str(SSH_KEY),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={KNOWN_HOSTS}",
            "-o",
            f"ConnectTimeout={connect_timeout}",
            f"testuser@{self.ip}",
        ]

    def ssh(
        self,
        cmd: str | list[str],
        *,
        timeout: float | None = 30,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        remote = cmd if isinstance(cmd, str) else shlex.join(cmd)
        return subprocess.run(
            [*self.ssh_args(), remote],
            check=check,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def scp(self, source: str | Path, destination: str) -> None:
        args = self.ssh_args()
        subprocess.run(
            ["scp", *args[1:-1], str(source), f"testuser@{self.ip}:{destination}"],
            check=True,
        )

    def scp_from(self, source: str, destination: str | Path) -> None:
        args = self.ssh_args()
        subprocess.run(
            ["scp", *args[1:-1], f"testuser@{self.ip}:{source}", str(destination)],
            check=True,
        )

    def rsync(self, source: str | Path, destination: str, *, delete: bool = False) -> None:
        ssh_command = shlex.join(self.ssh_args()[:-1])
        args = ["rsync", "-az"]
        if delete:
            args.append("--delete")
        subprocess.run(
            [*args, "-e", ssh_command, str(source), f"testuser@{self.ip}:{destination}"],
            check=True,
        )

    def wait_ssh(self, timeout: float = 120) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                result = self.ssh("true", timeout=10, check=False)
            except subprocess.TimeoutExpired:
                # During a reboot the port may accept before sshd answers, so a
                # hung probe means "not ready yet", not a failure.
                continue
            if result.returncode == 0:
                return
            time.sleep(2)
        raise TimeoutError(f"SSH did not become ready on {self.name}")

    def guest_agent_ping(self) -> bool:
        result = self.virsh(
            "qemu-agent-command",
            self.name,
            '{"execute":"guest-ping"}',
            check=False,
        )
        return result.returncode == 0

    def get_session_env(self) -> dict[str, str]:
        boot_id = self.ssh("cat /proc/sys/kernel/random/boot_id").stdout.strip()
        if self._session_cache and self._session_cache[0] == boot_id:
            return dict(self._session_cache[1])

        pid_result = self.ssh(
            "pgrep -u 1000 -o -f 'gnome-session|openbox'", check=False
        )
        pid = pid_result.stdout.strip().splitlines()
        if not pid:
            session = self.ssh(
                "loginctl show-user 1000 --property=Display --value"
            ).stdout.strip()
            if not session:
                raise RuntimeError(f"no graphical session found on {self.name}")
            pid = [
                self.ssh(
                    ["loginctl", "show-session", session, "--property=Leader", "--value"]
                ).stdout.strip()
            ]
        read_environ = f"tr '\\0' '\\n' < /proc/{pid[0]}/environ"
        command = f"sudo sh -c {shlex.quote(read_environ)}"
        environ = self.ssh(command).stdout.splitlines()
        wanted = {
            "DBUS_SESSION_BUS_ADDRESS",
            "WAYLAND_DISPLAY",
            "DISPLAY",
            "XDG_RUNTIME_DIR",
            "XDG_SESSION_TYPE",
        }
        values = {
            key: value
            for line in environ
            if "=" in line
            for key, value in [line.split("=", 1)]
            if key in wanted
        }
        values.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
        # The compositor does not set WAYLAND_DISPLAY in its own environment, so
        # Wayland client tools (wl-copy/paste, the payload apps) get nothing.
        # Resolve the live socket from XDG_RUNTIME_DIR instead.
        if not values.get("WAYLAND_DISPLAY"):
            runtime = values["XDG_RUNTIME_DIR"]
            socket = self.ssh(
                f"ls {shlex.quote(runtime)} 2>/dev/null | "
                "grep -E '^wayland-[0-9]+$' | head -1",
                check=False,
            ).stdout.strip()
            if socket:
                values["WAYLAND_DISPLAY"] = socket
        if not values.get("DISPLAY") and self.role == "controller":
            display = self.ssh(
                "loginctl show-session $(loginctl show-user 1000 -p Display --value) "
                "-p Display --value",
                check=False,
            ).stdout.strip()
            if display:
                values["DISPLAY"] = display
        self._session_cache = (boot_id, values)
        return dict(values)

    def run_in_session(
        self,
        cmd: str,
        *,
        timeout: float | None = 30,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        env = self.get_session_env()
        assignments = " ".join(
            f"{key}={shlex.quote(value)}" for key, value in env.items() if value
        )
        # Wrap in `sh -c` so the environment covers the whole command, including
        # every stage of a pipeline — `env VAR=x a | b` sets VAR only for `a`.
        return self.ssh(
            f"env {assignments} sh -c {shlex.quote(cmd)}",
            timeout=timeout,
            check=check,
        )

    def screenshot(self, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.virsh("screenshot", self.name, str(destination))
        magic = destination.read_bytes()[:8]
        if magic == b"\x89PNG\r\n\x1a\n":
            return destination
        if magic[:2] in {b"P3", b"P6"}:
            temporary = destination.with_suffix(destination.suffix + ".png.tmp")
            with Image.open(destination) as image:
                image.save(temporary, format="PNG")
            temporary.replace(destination)
            return destination
        raise ValueError(f"unexpected screenshot format from {self.name}: {magic!r}")
