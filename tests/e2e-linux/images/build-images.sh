#!/usr/bin/env bash
set -euo pipefail

log() {
    printf '[rustdesk-e2e] %s\n' "$*"
}

if (( EUID != 0 )); then
    log "Re-running image build as root"
    E2E_STATE_DIR=${E2E_STATE_DIR:-$HOME/.local/share/rustdesk-e2e}
    export E2E_STATE_DIR
    exec sudo --preserve-env=E2E_STATE_DIR -- "$0" "$@"
fi

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
DISK_DIR=/var/lib/rustdesk-e2e/images
INVOKING_USER=${SUDO_USER:-${USER:-root}}
INVOKING_HOME=$(getent passwd "$INVOKING_USER" | cut -d: -f6)
E2E_STATE_DIR=${E2E_STATE_DIR:-$INVOKING_HOME/.local/share/rustdesk-e2e}
SSH_DIR="$E2E_STATE_DIR/ssh"
ARTIFACT_DIR="$E2E_STATE_DIR/artifacts"
SSH_KEY="$SSH_DIR/id_ed25519"
KNOWN_HOSTS="$SSH_DIR/known_hosts"
BASE_IMAGE="$DISK_DIR/base.qcow2"
CLOUD_IMAGE_URL=https://geo.mirror.pkgbuild.com/images/latest/Arch-Linux-x86_64-cloudimg.qcow2
VIRSH=(virsh -c qemu:///system)
FORCE=0

usage() {
    printf 'Usage: %s [--force]\n' "$0"
}

while (( $# )); do
    case $1 in
        --force) FORCE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done

as_invoking_user() {
    if [[ "$INVOKING_USER" == root ]]; then
        "$@"
    else
        sudo -u "$INVOKING_USER" -- "$@"
    fi
}

prepare_directories() {
    install -d -m 0755 "$DISK_DIR"
    # Create the state dir explicitly, or the SSH_DIR install below creates the
    # parent as root and later user-mode tooling cannot write to it.
    install -d -m 0755 -o "$INVOKING_USER" -g "$INVOKING_USER" "$E2E_STATE_DIR"
    install -d -m 0700 -o "$INVOKING_USER" -g "$INVOKING_USER" "$SSH_DIR"
    install -d -m 0755 -o "$INVOKING_USER" -g "$INVOKING_USER" "$ARTIFACT_DIR"
    if [[ ! -f "$SSH_KEY" || ! -f "$SSH_KEY.pub" ]]; then
        log "Generating E2E SSH key"
        rm -f -- "$SSH_KEY" "$SSH_KEY.pub"
        as_invoking_user ssh-keygen -q -t ed25519 -N '' -f "$SSH_KEY"
    fi
    touch "$KNOWN_HOSTS"
    chown "$INVOKING_USER:$INVOKING_USER" "$KNOWN_HOSTS"
    chmod 0600 "$KNOWN_HOSTS"
}

download_base_image() {
    if [[ ! -f "$BASE_IMAGE" ]]; then
        log "Downloading the latest Arch Linux cloud image"
        curl --fail --location --retry 3 --output "$BASE_IMAGE.part" "$CLOUD_IMAGE_URL"
        mv "$BASE_IMAGE.part" "$BASE_IMAGE"
    else
        log "Using existing Arch Linux cloud image"
    fi

    local checksum_file="$DISK_DIR/Arch-Linux-x86_64-cloudimg.qcow2.SHA256"
    if [[ ! -f "$checksum_file" ]] && \
        curl --fail --location --retry 3 --output "$checksum_file.part" "${CLOUD_IMAGE_URL}.SHA256"; then
        mv "$checksum_file.part" "$checksum_file"
    fi
    if [[ -f "$checksum_file" ]]; then
        local expected actual remainder
        read -r expected remainder < "$checksum_file"
        actual=$(sha256sum "$BASE_IMAGE")
        actual=${actual%% *}
        if [[ "$actual" != "$expected" ]]; then
            log "Arch cloud image checksum mismatch"
            return 1
        fi
        log "Arch cloud image checksum verified"
    else
        rm -f -- "$checksum_file.part"
        log "WARNING: Cloud image checksum file is unavailable; continuing without verification"
    fi
}

domain_exists() {
    "${VIRSH[@]}" dominfo "$1" >/dev/null 2>&1
}

domain_is_running() {
    local state
    state=$("${VIRSH[@]}" domstate "$1")
    grep -Eq '^(running|idle|paused|in shutdown|pmsuspended)$' <<<"$state"
}

remove_domain() {
    local domain=$1 overlay=$2 seed=$3
    if domain_exists "$domain"; then
        if domain_is_running "$domain"; then
            "${VIRSH[@]}" destroy "$domain"
        fi
        "${VIRSH[@]}" undefine "$domain" --nvram --snapshots-metadata 2>/dev/null || \
            "${VIRSH[@]}" undefine "$domain" --snapshots-metadata
    fi
    rm -f -- "$overlay" "$seed"
}

render_seed() {
    local vm=$1 seed=$2 temp_dir pubkey
    temp_dir=$(mktemp -d)
    pubkey=$(<"$SSH_KEY.pub")
    sed "s|@SSH_PUBKEY@|$pubkey|g" "$SCRIPT_DIR/cloud-init/$vm/user-data" > "$temp_dir/user-data"
    cp "$SCRIPT_DIR/cloud-init/$vm/meta-data" "$temp_dir/meta-data"
    xorriso -as mkisofs -V cidata -J -r -o "$seed" \
        "$temp_dir/user-data" "$temp_dir/meta-data"
    rm -rf -- "$temp_dir"
}

create_domain() {
    local vm=$1 domain=$2 memory=$3 size=$4 mac=$5 video=$6
    local overlay="$DISK_DIR/$vm.qcow2" seed="$DISK_DIR/seed-$vm.iso"
    PROVISION_REQUIRED=1

    if domain_exists "$domain"; then
        if (( ! FORCE )); then
            log "$domain already exists; keeping it unchanged"
            PROVISION_REQUIRED=0
            return
        fi
        log "Removing existing $domain"
        remove_domain "$domain" "$overlay" "$seed"
    fi

    if [[ ! -f "$overlay" ]]; then
        qemu-img create -f qcow2 -F qcow2 -b "$BASE_IMAGE" "$overlay" "$size"
    fi
    render_seed "$vm" "$seed"
    log "Defining $domain"
    virt-install --connect qemu:///system \
        --name "$domain" --memory "$memory" --vcpus 2 --cpu host-passthrough \
        --import --disk "path=$overlay,bus=virtio" --disk "path=$seed,device=cdrom" \
        --os-variant archlinux --network "network=rustdesk-e2e,mac=$mac,model=virtio" \
        --graphics spice,listen=none --video "$video" \
        --xml "xpath.set=./devices/video/model/resolution/@x=1920" \
        --xml "xpath.set=./devices/video/model/resolution/@y=1080" \
        --channel spicevmc \
        --channel unix,target.type=virtio,target.name=org.qemu.guest_agent.0 \
        --serial pty --noautoconsole --autoconsole none --noreboot
}

ensure_started() {
    if ! domain_is_running "$1"; then
        "${VIRSH[@]}" start "$1"
    fi
}

wait_for_poweroff() {
    local domain=$1 elapsed=0 state
    while (( elapsed < 2400 )); do
        state=$("${VIRSH[@]}" domstate "$domain")
        if grep -Eq '^shut off$' <<<"$state"; then
            log "$domain completed cloud-init"
            return
        fi
        log "Waiting for $domain cloud-init (${elapsed}s elapsed, state: $state)"
        sleep 30
        (( elapsed += 30 ))
    done
    log "Timed out waiting for $domain cloud-init"
    return 1
}

eject_seed() {
    local domain=$1 blocks target='' type device source
    blocks=$("${VIRSH[@]}" domblklist "$domain" --details)
    while read -r type device target source; do
        if [[ "$device" == cdrom ]]; then
            break
        fi
        target=''
    done <<<"$blocks"
    if [[ -z "$target" ]]; then
        log "Seed CD-ROM for $domain is already absent"
        return
    fi
    "${VIRSH[@]}" change-media "$domain" "$target" --eject --config 2>/dev/null || \
        log "Seed CD-ROM for $domain was already ejected"
}

wait_for_agent() {
    local domain=$1 elapsed=0
    while (( elapsed < 600 )); do
        if "${VIRSH[@]}" qemu-agent-command "$domain" '{"execute":"guest-ping"}' >/dev/null 2>&1; then
            return
        fi
        if (( elapsed % 30 == 0 )); then
            log "Waiting for qemu-guest-agent on $domain (${elapsed}s elapsed)"
        fi
        sleep 5
        (( elapsed += 5 ))
    done
    log "Timed out waiting for qemu-guest-agent on $domain"
    return 1
}

wait_for_ssh() {
    local ip=$1 elapsed=0
    while (( elapsed < 600 )); do
        if nc -z "$ip" 22; then
            return
        fi
        if (( elapsed % 30 == 0 )); then
            log "Waiting for SSH on $ip (${elapsed}s elapsed)"
        fi
        sleep 5
        (( elapsed += 5 ))
    done
    log "Timed out waiting for SSH on $ip"
    return 1
}

ssh_guest() {
    local ip=$1
    shift
    as_invoking_user ssh -i "$SSH_KEY" \
        -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$KNOWN_HOSTS" \
        -o ConnectTimeout=10 "testuser@$ip" "$@"
}

wait_for_gdm() {
    local ip=$1 elapsed=0 status
    while (( elapsed < 600 )); do
        if status=$(ssh_guest "$ip" systemctl is-active gdm 2>/dev/null) && \
            grep -Fxq active <<<"$status"; then
            return
        fi
        if (( elapsed % 30 == 0 )); then
            log "Waiting for GDM on $ip (${elapsed}s elapsed)"
        fi
        sleep 5
        (( elapsed += 5 ))
    done
    log "Timed out waiting for GDM on $ip"
    return 1
}

wait_for_shutdown() {
    local domain=$1 elapsed=0 state
    while (( elapsed < 300 )); do
        state=$("${VIRSH[@]}" domstate "$domain")
        if grep -Eq '^shut off$' <<<"$state"; then
            return
        fi
        sleep 5
        (( elapsed += 5 ))
    done
    return 1
}

take_snapshot() {
    local domain=$1
    # Internal full-system snapshot (disk+RAM); --live is not supported for these.
    if "${VIRSH[@]}" snapshot-create-as "$domain" pristine \
        --description post-provision; then
        return
    fi
    log "Live snapshot failed for $domain; falling back to a powered-off disk snapshot"
    "${VIRSH[@]}" shutdown "$domain"
    if ! wait_for_shutdown "$domain"; then
        log "Timed out waiting for $domain to shut down for fallback snapshot"
        return 1
    fi
    "${VIRSH[@]}" snapshot-create-as "$domain" pristine-off \
        --description post-provision --disk-only
    "${VIRSH[@]}" start "$domain"
}

provision_domain() {
    local vm=$1 domain=$2 ip=$3
    # A rebuilt VM has new host keys; a stale entry makes every ssh wait fail.
    as_invoking_user ssh-keygen -R "$ip" -f "$KNOWN_HOSTS" >/dev/null 2>&1 || true
    ensure_started "$domain"
    wait_for_poweroff "$domain"
    eject_seed "$domain"
    "${VIRSH[@]}" start "$domain"
    wait_for_agent "$domain"
    wait_for_ssh "$ip"
    if [[ "$vm" == controlled ]]; then
        wait_for_gdm "$ip"
    fi
    log "Allowing $domain desktop to settle"
    sleep 20
    "${VIRSH[@]}" screenshot "$domain" "$ARTIFACT_DIR/provision-$vm.ppm"
    chown "$INVOKING_USER:$INVOKING_USER" "$ARTIFACT_DIR/provision-$vm.ppm"
    take_snapshot "$domain"
    ensure_started "$domain"
    wait_for_agent "$domain"
    wait_for_ssh "$ip"
}

self_check() {
    local failed=0 domain ip state
    log "Self-check summary"
    for domain in rd-controlled rd-controller; do
        if domain_exists "$domain"; then
            state=$("${VIRSH[@]}" domstate "$domain")
            log "  $domain: defined ($state)"
        else
            log "  $domain: missing"
            failed=1
        fi
        if "${VIRSH[@]}" snapshot-info "$domain" pristine >/dev/null 2>&1 || \
            "${VIRSH[@]}" snapshot-info "$domain" pristine-off >/dev/null 2>&1; then
            log "  $domain snapshot: present"
        else
            log "  $domain snapshot: missing"
            failed=1
        fi
    done
    for ip in 192.168.130.10 192.168.130.11; do
        if nc -z "$ip" 22; then
            log "  SSH $ip: reachable"
        else
            log "  SSH $ip: unreachable"
            failed=1
        fi
    done
    return "$failed"
}

prepare_directories
download_base_image

ensure_snapshot() {
    local domain=$1 ip=$2
    if "${VIRSH[@]}" snapshot-info "$domain" pristine >/dev/null 2>&1 || \
        "${VIRSH[@]}" snapshot-info "$domain" pristine-off >/dev/null 2>&1; then
        return
    fi
    log "$domain has no pristine snapshot; taking one"
    take_snapshot "$domain"
    ensure_started "$domain"
    wait_for_ssh "$ip"
}

create_domain controlled rd-controlled 4096 20G 52:54:00:e2:e0:10 virtio
if (( PROVISION_REQUIRED )); then
    provision_domain controlled rd-controlled 192.168.130.10
fi
ensure_snapshot rd-controlled 192.168.130.10

create_domain controller rd-controller 2048 12G 52:54:00:e2:e0:11 qxl
if (( PROVISION_REQUIRED )); then
    provision_domain controller rd-controller 192.168.130.11
fi
ensure_snapshot rd-controller 192.168.130.11

self_check
