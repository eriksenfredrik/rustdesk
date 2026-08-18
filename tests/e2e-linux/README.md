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

## Images

`images/build-images.sh` downloads the official Arch Linux cloud image, creates qcow2 overlays and NoCloud seed ISOs, defines both VMs, and provisions them without interaction. It then records screenshots and creates post-provision snapshots. A first build normally takes 20–40 minutes, depending mostly on mirror and package download speed, and requires about 8–12 GB of disk space in `/var/lib/rustdesk-e2e/images` once both guests are provisioned.

Run the builder from `tests/e2e-linux`:

```bash
sudo images/build-images.sh
```

Successful live snapshots are named `pristine`. If a live snapshot is unsupported, the builder powers the guest down and creates a disk-only snapshot named `pristine-off`. Existing domains are left unchanged by default. Passing `--force` undefines each existing E2E domain and deletes its overlay before rebuilding it; the downloaded base image and user SSH key are retained.

## Deploy

Build the Rust library and Flutter bundle on the Arch host:

```bash
VCPKG_ROOT=$HOME/vcpkg CXXFLAGS="-include cstdint" cargo build --locked --features flutter --lib --release
cd flutter
VCPKG_ROOT=$HOME/vcpkg CXXFLAGS="-include cstdint" flutter build linux --release
```

The deployable bundle is `flutter/build/linux/x64/release/bundle/`. Deploy it to both VMs with:

```bash
deploy/deploy.sh flutter/build/linux/x64/release/bundle
```

Use `--vm controlled` or `--vm controller` for a single guest. DRM-instrumented deployments use `--variant drm --libdrmtap /path/to/libdrmtap.so`; `--password` overrides the generated harness password. Run `deploy/deploy.sh --help` for the complete syntax.

The guest installer synchronizes the bundle to `/usr/share/rustdesk`, creates `/usr/bin/rustdesk`, installs and enables `/etc/systemd/system/rustdesk.service`, and seeds the root and `testuser` RustDesk configuration. A DRM deployment also installs `/usr/lib/rustdesk/libdrmtap.so`. The controller's Openbox session is configured to launch the RustDesk GUI.

Deployment results are stored in `$E2E_STATE_DIR/state.json`, where `E2E_STATE_DIR` defaults to `~/.local/share/rustdesk-e2e`:

```json
{
  "variant": "stock",
  "password": "generated-or-supplied-password",
  "controlled": {"ip": "192.168.130.10", "id": "123456789"},
  "controller": {"ip": "192.168.130.11", "id": "987654321"}
}
```

## Harness usage

`e2e` is the single entry point for host setup, image management, deployment, VM lifecycle operations, and tests:

```bash
./e2e setup-host
./e2e build-images [--force]
./e2e deploy flutter/build/linux/x64/release/bundle
./e2e up [controlled|controller]
./e2e down [controlled|controller]
./e2e reset [controlled|controller]
./e2e status
./e2e ssh controlled systemctl --user status
./e2e screenshot controlled controlled.png
```

VM operations use the system libvirt connection. If the current login does not have active `libvirt` group membership, the harness invokes `virsh` through `sudo`, which may prompt.

Run the complete pytest suite or forward normal pytest selection arguments:

```bash
./e2e test
./e2e test -k direct_ip
pytest tests/ -k smoke
```

Each `./e2e test` invocation creates `$E2E_STATE_DIR/artifacts/<UTC-timestamp>/`. Function-scoped directories below it contain final VM screenshots, guest journals and RustDesk logs, host `hbbs`/`hbbr` journals, and test-specific captures. Bare pytest runs use a timestamped fallback directory under `$E2E_STATE_DIR/artifacts/` when `E2E_ARTIFACT_DIR` is unset.

### Wayland consent and test markers

An incoming controlled-side connection encounters two independent consent gates. RustDesk's connection-manager prompt is disabled for harness connections by password approval and permanent-password verification. GNOME's xdg-desktop-portal ScreenCast dialog is separate: it gates video capture, but does not gate the connection or RustDesk's root-service input path. The DRM variant bypasses the portal capture gate.

The test markers describe these differences:

- `requires_drm` skips functionality that cannot operate through stock Wayland capture, such as the login screen.
- `xfail_stock` runs on both variants but records the known stock limitation as an expected failure. Strict uses catch unexpected stock successes.
- `needs_screencast_consent` runs automatically with DRM. On stock it runs only when the controlled user's RustDesk configuration contains a saved `wayland-restore-token`; otherwise it skips with instructions to seed consent.

To seed stock ScreenCast consent once, open the controlled VM's SPICE console and initiate a RustDesk connection:

```bash
virt-viewer rd-controlled
```

In the GNOME **Share Screen** dialog, select the screen, check **Remember this selection**, and click **Share**. Confirm that `~/.config/rustdesk/RustDesk_local.toml` contains `wayland-restore-token`. To preserve the grant in a reusable image, recreate or update the `pristine` snapshot after seeding it. The DRM variant requires no portal interaction or consent seed.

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
