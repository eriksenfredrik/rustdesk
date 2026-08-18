#!/usr/bin/env bash
set -euo pipefail

log() {
    printf '[rustdesk-e2e] %s\n' "$*"
}

if (( EUID != 0 )); then
    log "Re-running setup as root"
    exec sudo -- "$0" "$@"
fi

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
NETWORK_XML="$SCRIPT_DIR/network-rustdesk-e2e.xml"
INSTALL_ROOT=/usr/local/lib/rustdesk-e2e
BIN_DIR="$INSTALL_ROOT/bin"
STATE_DIR=/var/lib/rustdesk-e2e/hbbs
SERVICE_USER=rustdesk-e2e
SERVER_VERSION=1.1.16
# The release asset name is current for 1.1.16 but may need adjustment for future releases.
SERVER_URL="https://github.com/rustdesk/rustdesk-server/releases/download/${SERVER_VERSION}/rustdesk-server-linux-amd64.zip"
VIRSH=(virsh -c qemu:///system)

install_packages() {
    # These package names are Arch Linux-specific.
    local packages=(
        qemu-desktop libvirt virt-install dnsmasq edk2-ovmf xorriso
        openbsd-netcat rsync python-pytest python-pillow python-numpy
    )
    log "Ensuring host packages are installed"
    pacman -S --needed --noconfirm "${packages[@]}"
}

ensure_socket() {
    local unit=$1
    if ! systemctl is-enabled --quiet "$unit"; then
        systemctl enable "$unit"
    fi
    if ! systemctl is-active --quiet "$unit"; then
        systemctl start "$unit"
    fi
}

configure_libvirt_group() {
    local invoking_user=${SUDO_USER:-} groups
    if [[ -z "$invoking_user" || "$invoking_user" == root ]]; then
        return
    fi
    groups=$(id -nG "$invoking_user")
    if ! grep -Fxq libvirt <<<"${groups// /$'\n'}"; then
        usermod -aG libvirt "$invoking_user"
        log "Added $invoking_user to libvirt; re-login or run 'newgrp libvirt' before using the harness"
    fi
}

configure_network() {
    local info
    if ! "${VIRSH[@]}" net-info rustdesk-e2e >/dev/null 2>&1; then
        log "Defining rustdesk-e2e libvirt network"
        "${VIRSH[@]}" net-define "$NETWORK_XML"
    fi
    info=$("${VIRSH[@]}" net-info rustdesk-e2e)
    if ! grep -Eq '^Autostart:[[:space:]]+yes$' <<<"$info"; then
        "${VIRSH[@]}" net-autostart rustdesk-e2e
    fi
    if ! grep -Eq '^Active:[[:space:]]+yes$' <<<"$info"; then
        "${VIRSH[@]}" net-start rustdesk-e2e
    fi
}

server_binaries_match() {
    local hbbs_version hbbr_version
    [[ -x "$BIN_DIR/hbbs" && -x "$BIN_DIR/hbbr" ]] || return 1
    hbbs_version=$("$BIN_DIR/hbbs" --version 2>&1) || return 1
    hbbr_version=$("$BIN_DIR/hbbr" --version 2>&1) || return 1
    grep -Fq "$SERVER_VERSION" <<<"$hbbs_version" || return 1
    grep -Fq "$SERVER_VERSION" <<<"$hbbr_version"
}

install_server() (
    if server_binaries_match; then
        log "rustdesk-server $SERVER_VERSION is already installed"
        return
    fi

    local temp_dir
    temp_dir=$(mktemp -d)
    trap 'rm -rf -- "$temp_dir"' EXIT
    log "Downloading rustdesk-server $SERVER_VERSION"
    curl --fail --location --retry 3 --output "$temp_dir/server.zip" "$SERVER_URL"
    bsdtar -xf "$temp_dir/server.zip" -C "$temp_dir"

    local hbbs_path hbbr_path
    hbbs_path=$(find "$temp_dir" -type f -name hbbs -print -quit)
    hbbr_path=$(find "$temp_dir" -type f -name hbbr -print -quit)
    if [[ -z "$hbbs_path" || -z "$hbbr_path" ]]; then
        log "Release archive does not contain hbbs and hbbr"
        return 1
    fi
    install -d -m 0755 "$BIN_DIR"
    install -m 0755 "$hbbs_path" "$BIN_DIR/hbbs"
    install -m 0755 "$hbbr_path" "$BIN_DIR/hbbr"
)

configure_state() {
    if ! id "$SERVICE_USER" >/dev/null 2>&1; then
        useradd -r -M -d /var/lib/rustdesk-e2e -s /usr/bin/nologin "$SERVICE_USER"
    fi
    install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$STATE_DIR"
}

install_units() {
    local changed=0 unit source destination
    for unit in hbbs.service hbbr.service; do
        source="$SCRIPT_DIR/$unit"
        destination="/etc/systemd/system/$unit"
        if [[ ! -f "$destination" ]] || ! cmp -s "$source" "$destination"; then
            install -m 0644 "$source" "$destination"
            changed=1
        fi
    done
    if (( changed )); then
        systemctl daemon-reload
    fi
    for unit in hbbs.service hbbr.service; do
        if ! systemctl is-enabled --quiet "$unit"; then
            systemctl enable "$unit"
        fi
        if ! systemctl is-active --quiet "$unit"; then
            systemctl start "$unit"
        elif (( changed )); then
            systemctl restart "$unit"
        fi
    done
}

warn_about_firewall() {
    if systemctl is-active --quiet firewalld.service || systemctl is-active --quiet ufw.service; then
        log "WARNING: An active firewall was detected. Allow TCP+UDP ports 21115-21117 on 192.168.130.1 from 192.168.130.0/24."
    fi
}

allow_bridge_through_docker() {
    # Docker sets the iptables FORWARD policy to DROP, which silently kills all
    # forwarded traffic for other bridges (VMs lose internet). DOCKER-USER is
    # Docker's sanctioned hook for user rules and survives Docker restarts.
    iptables -L DOCKER-USER -n >/dev/null 2>&1 || return 0
    local direction
    for direction in -i -o; do
        if ! iptables -C DOCKER-USER "$direction" virbr-rde2e -j ACCEPT 2>/dev/null; then
            iptables -I DOCKER-USER "$direction" virbr-rde2e -j ACCEPT
            log "Allowed virbr-rde2e ($direction) through Docker's FORWARD drop policy"
        fi
    done
}

self_check() {
    local failed=0 info
    log "Self-check summary"
    info=$("${VIRSH[@]}" net-info rustdesk-e2e)
    if grep -Eq '^Active:[[:space:]]+yes$' <<<"$info"; then
        log "  network active: yes"
    else
        log "  network active: no"
        failed=1
    fi
    if nc -z 192.168.130.1 21116; then
        log "  hbbs (192.168.130.1:21116): reachable"
    else
        log "  hbbs (192.168.130.1:21116): unreachable"
        failed=1
    fi
    if nc -z 192.168.130.1 21117; then
        log "  hbbr (192.168.130.1:21117): reachable"
    else
        log "  hbbr (192.168.130.1:21117): unreachable"
        failed=1
    fi
    return "$failed"
}

install_packages
ensure_socket libvirtd.socket
ensure_socket virtlogd.socket
configure_libvirt_group
configure_network
install_server
configure_state
install_units
warn_about_firewall
allow_bridge_through_docker
self_check
