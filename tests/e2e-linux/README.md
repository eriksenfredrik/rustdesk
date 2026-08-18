# Linux E2E harness

This directory contains an agent-drivable end-to-end test harness for RustDesk. It uses libvirt/QEMU to run a controlled Arch Linux GNOME/Wayland VM and a separate controller VM, with `hbbs` and `hbbr` running on the host to provide an isolated, reproducible remote-desktop environment.

## Architecture

```text
                         rustdesk-e2e NAT network
                            192.168.130.0/24

  host / hbbs + hbbr             controlled VM          controller VM
  192.168.130.1                  rd-controlled           rd-controller
  TCP/UDP 21115-21118            192.168.130.10          192.168.130.11
          |                             |                       |
          +-----------------------------+-----------------------+
```

The host provides discovery, ID, relay, and web-client-related RustDesk ports 21115-21118. Static DHCP leases keep the controlled and controller VM addresses stable.

## Quickstart

From `tests/e2e-linux`, run:

```bash
sudo host/setup-host.sh
```

VM provisioning and test execution will be added in later milestones.

## Building rustdesk on Arch (host)

Use the pinned vcpkg checkout and build RustDesk with the Flutter feature:

```bash
VCPKG_ROOT=$HOME/vcpkg CXXFLAGS="-include cstdint" cargo build --locked --features flutter
```

The `CXXFLAGS` workaround is needed with GCC 15 and newer because `<cstdint>` is no longer available through transitive includes. The vendored `libwebm` used by `rust-webm` otherwise fails to compile.

Pin vcpkg at commit `120deac3062162151622ca4860575a33844ba10b` and install the manifest dependencies into the configured root:

```bash
$VCPKG_ROOT/vcpkg install --x-install-root=$VCPKG_ROOT/installed
```

Use Flutter `3.24.5` and `flutter_rust_bridge_codegen` `1.80.1`.

Run unit tests without an X11 or Wayland display in the environment:

```bash
env -u DISPLAY -u WAYLAND_DISPLAY cargo test --locked
```

This is required because parallel `enigo` tests can trigger a libxdo/Xlib thread race under Xwayland.
