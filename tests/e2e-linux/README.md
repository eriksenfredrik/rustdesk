# Linux E2E harness

This directory contains an agent-drivable end-to-end test harness for RustDesk. It uses libvirt/QEMU to run a controlled Arch Linux GNOME/Wayland VM and a separate controller VM, with `hbbs` and `hbbr` running on the host to provide an isolated, reproducible remote-desktop environment.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for architecture diagrams and design details.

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

Use `--vm controlled` or `--vm controller` for a single guest. `--variant drm --libdrmtap /path/to/libdrmtap.so` marks and configures the deployment as the DRM-enabled build; the default `--variant stock` CLI value denotes the default build. `--password` overrides the generated harness password. Run `deploy/deploy.sh --help` for the complete syntax.

The guest installer synchronizes the bundle to `/usr/share/rustdesk`, creates `/usr/bin/rustdesk`, installs and enables `/etc/systemd/system/rustdesk.service`, and seeds the root and `testuser` RustDesk configuration. A DRM deployment also installs `/usr/lib/rustdesk/libdrmtap.so`. The controller's Openbox session is configured to launch the RustDesk GUI.

Deployment results are stored in `$E2E_STATE_DIR/state.json`, where `E2E_STATE_DIR` defaults to `~/.local/share/rustdesk-e2e`. The literal `"variant": "stock"` value below identifies the default build; `"drm"` identifies the DRM-enabled build.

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

An incoming controlled-side connection encounters two independent consent gates. RustDesk's connection-manager prompt is disabled for harness connections by password approval and permanent-password verification. GNOME's xdg-desktop-portal ScreenCast dialog is separate: it gates video capture, but does not gate the connection or RustDesk's root-service input path. The DRM-enabled build bypasses the portal capture gate.

The test markers describe these differences:

- `requires_drm` skips functionality on the default build when it cannot operate through portal-based Wayland capture, such as login-screen capture. It runs normally on the DRM-enabled build.
- `xfail_stock` is the literal pytest annotation name for a known default-build limitation. The suite reports that test as an expected failure rather than a regression; strict expected failures also fail the suite if they unexpectedly pass. The same test runs normally on the DRM-enabled build.
- `needs_screencast_consent` runs on the default build only when the controlled user's RustDesk configuration contains a saved `wayland-restore-token`; otherwise it is skipped with instructions to seed consent. It runs without a portal seed on the DRM-enabled build.

To seed ScreenCast consent for the default build once, open the controlled VM's SPICE console and initiate a RustDesk connection:

```bash
virt-viewer rd-controlled
```

In the GNOME **Share Screen** dialog, select the screen, check **Remember this selection**, and click **Share**. Confirm that `~/.config/rustdesk/RustDesk_local.toml` contains `wayland-restore-token`. To preserve the grant in a reusable image, recreate or update the `pristine` snapshot after seeding it. The DRM-enabled build requires no portal interaction or consent seed.

## Continuous integration (sketch)

Linux GitHub-hosted `ubuntu-latest` runners have exposed `/dev/kvm` since 2023, so nested virtualization is available for this harness. A future GitHub Actions job can prepare libvirt, run `e2e setup-host`, restore or build the VM images with `e2e build-images`, deploy a previously built RustDesk bundle, and finish with `e2e test`. The current `setup-host` implementation uses Arch-specific package names and `pacman`; an Ubuntu package mapping is therefore the small host-bootstrap adaptation needed before that exact command sequence can run unchanged on `ubuntu-latest`.

The image bake is normally the dominant 15–20 minute VM step. Cache the downloaded Arch base image and provisioned qcow2 overlays with `actions/cache`, using a key that includes a hash of `images/cloud-init/**`. A cloud-init change must invalidate both overlays and their snapshots. The RustDesk bundle build—Cargo, Flutter, and vcpkg—is the other long pole. Cache those dependency/build inputs separately and publish the completed Flutter bundle as a workflow artifact so VM test jobs do not rebuild it.

A representative job shape is:

```yaml
jobs:
  e2e-linux:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Restore VM image cache
        uses: actions/cache@v4
        # Key includes runner OS and hashFiles('tests/e2e-linux/images/cloud-init/**').
      - name: Prepare libvirt host
        # Install the Ubuntu package equivalents, then run the host setup entry point.
      - name: Restore or build RustDesk bundle
        # Restore Cargo/vcpkg/Flutter caches or download a bundle artifact.
      - name: Build or reuse VM images
        run: tests/e2e-linux/e2e build-images
      - name: Deploy bundle
        run: tests/e2e-linux/e2e deploy flutter/build/linux/x64/release/bundle
      - name: Run default-build E2E suite
        run: tests/e2e-linux/e2e test
      - name: Upload E2E artifacts
        if: always()
        # Upload ~/.local/share/rustdesk-e2e/artifacts/.
```

Once cached images exist, the full default-build pytest invocation takes about one minute. On a runner without a saved portal consent token, only smoke and connection-path coverage is meaningful: video, input, and clipboard scenarios are skipped because their prerequisites cannot be established unattended, while unattended capture is reported as an expected failure. This still validates VM orchestration, deployment, RustDesk services, rendezvous, and direct-IP connectivity. A separate DRM-enabled-build CI lane exercises capture, input, and unattended operation without portal interaction.

The controlled and controller VMs request approximately 6 GB of RAM in total. Standard GitHub-hosted Linux runners currently provide 16 GB, leaving enough capacity for QEMU, libvirt, the host RustDesk servers, and pytest.

### Known limitations / step-2 work

GNOME/mutter's one-time ScreenCast portal consent cannot currently be granted programmatically. Mutter refuses the available synthetic-input approaches: it does not expose the virtual-keyboard protocol, and a hot-plugged uinput device is not reliably accepted by the running session. Video, input, and clipboard coverage with the default build therefore needs either the manual consent seed described above or the DRM-enabled build.

The GTK4 payload applications, `pattern.py` and `input_sink.py`, still need a Wayland/virtio-gpu rendering and window-presentation pass. When launched over SSH into the GNOME session they render with `GSK_RENDERER=cairo`, but do not reliably become the fullscreen foreground surface. Video verification therefore compares the RustDesk client view with a simultaneous virsh screenshot of the controlled desktop instead of depending on the synthetic pattern. The input payload remains relevant to tests that require screen-capture consent. `GSK_RENDERER=cairo` is required for GTK4 payload rendering on the virtio-gpu guest.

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
