# RustDesk Linux E2E harness architecture

## Overview

This agent-drivable end-to-end harness boots two KVM virtual machines, deploys a freshly built RustDesk bundle, drives real remote-control sessions, and verifies their behavior mechanically. It exercises the same root service, desktop-session server, rendezvous services, capture paths, and client GUI used in production while retaining deterministic VM reset and host-side evidence collection.

The harness tests two builds produced from the same RustDesk master source:

- **Default build** — `cargo build --features flutter`; screen capture goes through xdg-desktop-portal and PipeWire and needs an interactive consent dialog.
- **DRM-enabled build** — the same source with the `drm` and `drm-wake` Cargo features enabled and `libdrmtap.so` installed; the root service captures the screen directly from the kernel's DRM/KMS scanout, with no consent dialog. This is the unattended path added in rustdesk#15420.

The following table summarizes the verified results for each build. An expected failure is a known limitation that the suite reports separately instead of treating it as a regression.

| Build | Passed | Skipped | Expected failures |
| --- | ---: | ---: | ---: |
| Default build | 6 | 6 | 1 |
| DRM-enabled build | 11 | 0 | 2 |

The DRM-enabled build result includes successful unattended capture after reboot and successful GDM login-screen capture. Its two expected failures are the input assertions described below.

## Topology

```mermaid
flowchart LR
    subgraph Host["Arch Linux host — libvirt / QEMU"]
        Pytest["pytest harness"]
        Virsh["virsh<br/>VM lifecycle + screenshots"]
        HBBS["hbbs.service<br/>192.168.130.1:21116"]
        HBBR["hbbr.service<br/>192.168.130.1:21117"]

        subgraph Network["rustdesk-e2e NAT network<br/>virbr-rde2e — 192.168.130.0/24"]
            Controlled["rd-controlled — 192.168.130.10<br/>Arch + GNOME Wayland<br/>GDM autologin<br/>virtio-gpu 1920×1080 — 4 GB<br/>root: rustdesk --service<br/>session: rustdesk --server"]
            Controller["rd-controller — 192.168.130.11<br/>Arch + X11 / Openbox<br/>LightDM autologin — 2 GB<br/>RustDesk GUI + xdotool + scrot"]
        end
    end

    Pytest -->|"SSH orchestration"| Controlled
    Pytest -->|"SSH orchestration"| Controller
    Pytest --> Virsh
    Virsh -->|"PNG ground truth"| Pytest
    Controller -->|"direct IP — TCP 21118"| Controlled
    Controller -->|"ID lookup / rendezvous"| HBBS
    HBBS -->|"hole-punch coordination"| Controlled
    Controller -.->|"relay when required"| HBBR
    HBBR -.-> Controlled
```

RustDesk uses ports 21115–21118 within the isolated network. The host services bind to the network gateway at `192.168.130.1`; static leases keep the controlled and controller guests at `.10` and `.11`.

## Harness layers

```mermaid
flowchart TB
    CLI["e2e CLI<br/>single agent-facing entry point"]
    Setup["host/setup-host.sh<br/>packages, libvirt network, hbbs/hbbr,<br/>scoped DOCKER-USER rules"]
    Images["images/build-images.sh + cloud-init<br/>unattended Arch bake, qcow2 overlays,<br/>pristine live-RAM snapshots"]
    Deploy["deploy/deploy.sh + install-rustdesk.sh<br/>bundle sync, service + config seed,<br/>password setup, state.json"]
    Harness["harness/ Python package<br/>Vm, verify, artifacts, imgcmp"]
    Tests["tests/<br/>pytest scenarios + build annotations"]

    CLI --> Setup
    CLI --> Images
    CLI --> Deploy
    CLI --> Tests
    Tests --> Harness
    Harness --> Images
    Deploy --> Images
```

### Host infrastructure

`host/setup-host.sh` installs QEMU/libvirt and test dependencies, defines `rustdesk-e2e`, installs `hbbs` and `hbbr` as system services, and applies narrowly scoped `DOCKER-USER` reachability rules where required. The network and services are idempotently managed and remain isolated from the normal host network.

### Image construction

`images/build-images.sh` renders NoCloud cloud-init data onto seed ISOs and builds thin qcow2 overlays from the official Arch cloud image. Cloud-init provisions the two desktop roles without interaction. Post-provision live snapshots include RAM and restore to a running, SSH-ready guest in approximately seven seconds.

### Build deployment

`deploy/deploy.sh` synchronizes the Flutter bundle and invokes `install-rustdesk.sh` in each guest. The installer seeds rendezvous and relay configuration, the hbbs public key, `approve-mode='password'`, permanent-password verification, and controlled-side direct-server mode before starting RustDesk. Permanent-password setup is retried through the running root service. Host state, including peer IDs, password, IPs, and the selected build type, is recorded in `state.json`.

The DRM-enabled build deployment loads libdrmtap v0.5.4 from the absolute path `/usr/lib/rustdesk/libdrmtap.so.0` in the root service. Validation records the first KMS dma-buf frame in approximately 12 ms and no PipeWire capture activity.

### Python harness and tests

`harness.vm.Vm` provides libvirt, SSH, session-environment, snapshot, transfer, and screenshot operations. `harness.verify` manages connections and client windows and compares the received image with virsh ground truth using color-histogram intersection. `harness.artifacts` retains guest and host logs and screenshots; `harness.imgcmp` supports targeted image checks. Pytest fixtures reset live RustDesk connection state between scenarios without reverting the deployed disks.

## Representative video-test flow

```mermaid
sequenceDiagram
    participant T as pytest
    participant H as harness
    participant C as Controller GUI
    participant S as Controlled server
    participant P as Capture backend
    participant V as virsh

    T->>H: clean connection state
    H->>C: reset GUI and session IPC
    T->>C: rustdesk --connect 192.168.130.10 --password ...
    Note over T,C: Command reaches the running GUI through the DBus uni-link
    C->>S: TCP 21118
    S->>S: Permanent-password authentication and auto-accept
    alt Default build (portal capture)
        S->>P: xdg-desktop-portal + PipeWire
        P-->>S: Frames after saved ScreenCast consent
    else DRM-enabled build
        S->>P: root service + libdrmtap + KMS dma-buf
        P-->>S: First frame approximately 12 ms
    end
    S-->>C: Encoded video frames
    C-->>T: RustDesk client window
    T->>V: Screenshot controlled VM
    V-->>T: Ground-truth PNG
    T->>C: scrot and crop client content
    C-->>T: Client-view PNG
    T->>T: RGB histogram intersection ≥ 0.6
    Note over T: Observed similarity approximately 0.88
```

## Build applicability and expected outcomes

Wayland presents two independent consent gates. The RustDesk connection-manager accept prompt is eliminated by password approval and permanent-password verification. GNOME's xdg-desktop-portal ScreenCast dialog gates video capture separately; it does not gate the authenticated connection or root-service input injection. A remembered restore token can satisfy that portal gate for selected default-build scenarios, while the DRM capture path bypasses the portal entirely.

Unattended capture after a fresh reboot is the defining difference between the builds. The default build cannot establish a new portal session with zero graphical interaction. Capture in the DRM-enabled build originates in the root service and remains available across user-session and greeter boundaries.

Each test declares which build and prerequisite it applies to, and the suite adjusts the expected outcome accordingly. These declarations are implemented as pytest markers, which are annotations attached to individual test functions. An expected failure is reported as a known limitation rather than a regression; a *strict* expected failure additionally fails the suite if the test unexpectedly passes.

| Annotation | On the default build | On the DRM-enabled build |
| --- | --- | --- |
| `requires_drm` | Skipped, because the capability requires direct DRM/KMS capture. | Runs normally and must pass. |
| `xfail_stock(strict=True)` | Runs as a strict expected failure because the default capture path cannot provide the capability unattended. | Runs normally and must pass. |
| `needs_screencast_consent` | Runs when a saved portal restore token exists; otherwise it is skipped because the consent dialog cannot be granted unattended. | Runs normally because direct DRM/KMS capture requires no portal consent seed. |

### Expected test matrix

| Test | Default build | DRM-enabled build |
| --- | --- | --- |
| VM reachability and guest agent | Passes. | Passes. |
| Controlled GNOME Wayland session | Passes. | Passes. |
| hbbs/hbbr host services | Passes. | Passes. |
| RustDesk services and peer ID | Passes. | Passes. |
| Direct-IP connection | Passes. | Passes. |
| hbbs-mediated connection | Passes. | Passes. |
| Video matches controlled screen | Skipped without a saved consent token, because the portal dialog cannot be granted unattended. | Passes. |
| Keyboard injection | Skipped without a saved consent token, because locating the target requires video. | Expected failure because XTEST events do not reach the input grab. |
| Mouse injection | Skipped without a saved consent token, because locating the target requires video. | Expected failure because XTEST events do not reach the input grab. |
| Clipboard round trip | Skipped without a saved consent token under this automated test configuration. | Passes. |
| Reconnect without portal reprompt | Skipped without a saved consent token, because video cannot resume unattended. | Passes. |
| Unattended capture after reboot | Strict expected failure because a new portal session requires interaction. | Passes. |
| GDM login-screen capture | Skipped because portal capture is unavailable before user login. | Passes. |

This produces the verified unseeded totals of `6 passed / 6 skipped / 1 expected failure` for the default build and `11 passed / 2 expected failures` for the DRM-enabled build.

## Verification primitives

| Capability | Mechanical verification |
| --- | --- |
| Connection | New established socket or authorization/connection log activity; client window must exist |
| Video | Color-histogram intersection between the cropped client view and simultaneous virsh ground truth; threshold `0.6`, observed approximately `0.88` |
| Input | Event-sink logging; currently an expected failure because the grab path does not observe XTEST synthetic events and requires real-device injection |
| Clipboard | Detached `xclip` and `wl-copy` owners with bidirectional value polling |
| Unattended | Controlled VM reboot followed by capture with zero consent or graphical-session interaction |
| Login screen | GDM autologin disabled, greeter reached after reboot, and client capture verified through DRM |

GTK payloads require `GSK_RENDERER=cairo` on the virtio-gpu guest. They remain useful for input/event development, but video correctness no longer depends on GTK window presentation.

## Extending to other operating systems

Most orchestration is already guest-OS-agnostic: libvirt lifecycle management, pristine snapshots, virsh screenshot ground truth, pytest markers and artifacts, host hbbs/hbbr, and the `Vm` SSH abstraction. Windows 10 and 11 provide an optional OpenSSH server, and qemu-guest-agent is available through virtio-win.

The guest-specific seams are image provisioning, installation, desktop automation, and display/session behavior. A Windows image would replace cloud-init with `autounattend.xml` and a first-boot PowerShell script. Installation would replace `install-rustdesk.sh` with PowerShell that runs the silent installer or deploys a portable executable, installs the service, and writes configuration below `%AppData%\RustDesk\config`. macOS virtualization is not a practical target for this CI design.

The lowest-cost first port keeps the Linux controller and replaces only the controlled VM. That immediately covers controlling a Windows host from Linux without replacing xdotool/scrot client automation. A future Windows controller could use AutoHotkey or pywinauto. Windows has no Wayland portal gate; its important seams are UAC and secure-desktop transitions and service-versus-user-session capture.

```mermaid
flowchart LR
    Tests["pytest scenarios"] --> Vm["Vm lifecycle / transport interface"]
    Vm --> Provision{"Provision image"}
    Vm --> Install{"Install + configure"}
    Vm --> Verify{"Session + display verification"}

    Provision --> LinuxProvision["Linux today<br/>cloud-init + qcow2 overlay"]
    Provision --> WindowsProvision["Windows future<br/>autounattend.xml + firstboot PowerShell"]

    Install --> LinuxInstall["Linux today<br/>rsync bundle + systemd"]
    Install --> WindowsInstall["Windows future<br/>silent or portable install + Windows service"]

    Verify --> LinuxVerify["Linux today<br/>SSH, xdotool/scrot, Wayland/DRM"]
    Verify --> WindowsVerify["Windows future<br/>OpenSSH, guest agent, UAC/session checks"]

    LinuxProvision --> GroundTruth["Shared virsh screenshot ground truth"]
    WindowsProvision --> GroundTruth
    LinuxVerify --> Artifacts["Shared assertions + artifacts"]
    WindowsVerify --> Artifacts
```

A realistic progression is:

1. Add a Windows-controlled VM with the existing Linux controller: bake an autounattend qcow2 image, deploy through PowerShell, reuse guest-agnostic tests, remove Wayland-only expectations, and add UAC/service-session cases.
2. Add a Windows controller using AutoHotkey or pywinauto for client-window automation.
3. Expand into a cross-version matrix covering supported Windows and Linux guest releases.

## Continuous integration

The [README CI sketch](../README.md#continuous-integration-sketch) describes KVM availability on GitHub-hosted Linux runners, caching the cloud base and provisioned overlays, sharing the built Flutter bundle, resource requirements, and separate CI lanes for the default build and the DRM-enabled build.
