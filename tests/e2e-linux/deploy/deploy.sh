#!/usr/bin/env bash
set -euo pipefail

log() {
    printf '[rustdesk-e2e] %s\n' "$*"
}

usage() {
    cat <<'EOF'
Usage: deploy.sh <bundle-dir> [--vm controlled|controller|both]
                 [--variant stock|drm] [--libdrmtap <path>]
                 [--password <password>]
EOF
}

if (( EUID == 0 )); then
    log "Run this script as the normal host user, not root"
    exit 1
fi
if (( $# == 0 )); then
    usage >&2
    exit 2
fi

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd -- "$SCRIPT_DIR/../../.." && pwd)
BUNDLE_DIR=$1
shift
TARGET_VM=both
VARIANT=stock
LIBDRMTAP=''
PASSWORD=''
E2E_STATE_DIR=${E2E_STATE_DIR:-$HOME/.local/share/rustdesk-e2e}
SSH_DIR="$E2E_STATE_DIR/ssh"
SSH_KEY="$SSH_DIR/id_ed25519"
KNOWN_HOSTS="$SSH_DIR/known_hosts"
STATE_FILE="$E2E_STATE_DIR/state.json"
PASSWORD_FILE="$E2E_STATE_DIR/password"
INSTALLER="$SCRIPT_DIR/install-rustdesk.sh"
SERVICE_UNIT="$REPO_ROOT/res/rustdesk.service"
RENDEZVOUS=192.168.130.1

while (( $# )); do
    case $1 in
        --vm)
            [[ $# -ge 2 ]] || { usage >&2; exit 2; }
            TARGET_VM=$2
            shift 2
            ;;
        --variant)
            [[ $# -ge 2 ]] || { usage >&2; exit 2; }
            VARIANT=$2
            shift 2
            ;;
        --libdrmtap)
            [[ $# -ge 2 ]] || { usage >&2; exit 2; }
            LIBDRMTAP=$2
            shift 2
            ;;
        --password)
            [[ $# -ge 2 ]] || { usage >&2; exit 2; }
            PASSWORD=$2
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage >&2
            exit 2
            ;;
    esac
done

case $TARGET_VM in
    controlled|controller|both) ;;
    *) log "Invalid VM target: $TARGET_VM"; exit 2 ;;
esac
case $VARIANT in
    stock|drm) ;;
    *) log "Invalid variant: $VARIANT"; exit 2 ;;
esac

if [[ ! -x "$BUNDLE_DIR/rustdesk" || ! -f "$BUNDLE_DIR/lib/liblibrustdesk.so" ]]; then
    log "Bundle must contain rustdesk and lib/liblibrustdesk.so"
    exit 1
fi
if [[ "$VARIANT" == drm && -z "$LIBDRMTAP" ]]; then
    log "--variant drm requires --libdrmtap"
    exit 2
fi
if [[ -n "$LIBDRMTAP" && ! -f "$LIBDRMTAP" ]]; then
    log "libdrmtap not found: $LIBDRMTAP"
    exit 1
fi
if [[ ! -f "$SSH_KEY" ]]; then
    log "SSH key not found: $SSH_KEY"
    exit 1
fi
if [[ ! -f "$INSTALLER" || ! -f "$SERVICE_UNIT" ]]; then
    log "Installer or RustDesk service unit is missing"
    exit 1
fi

install -d -m 0700 "$E2E_STATE_DIR" "$SSH_DIR"
touch "$KNOWN_HOSTS"
chmod 0600 "$KNOWN_HOSTS"

if [[ -z "$PASSWORD" ]]; then
    if [[ -f "$PASSWORD_FILE" ]]; then
        PASSWORD=$(<"$PASSWORD_FILE")
    else
        PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
        printf '%s\n' "$PASSWORD" > "$PASSWORD_FILE"
        chmod 0600 "$PASSWORD_FILE"
    fi
fi
if [[ -z "$PASSWORD" || "$PASSWORD" == *$'\n'* || "$PASSWORD" == *"'"* ]]; then
    log "Password must be non-empty and cannot contain a newline or single quote"
    exit 2
fi

if [[ -r /var/lib/rustdesk-e2e/hbbs/id_ed25519.pub ]]; then
    HBBS_KEY=$(</var/lib/rustdesk-e2e/hbbs/id_ed25519.pub)
else
    # The host service key is normally readable; sudo is a fallback for restrictive modes.
    HBBS_KEY=$(sudo cat /var/lib/rustdesk-e2e/hbbs/id_ed25519.pub)
fi
if [[ -z "$HBBS_KEY" ]]; then
    log "hbbs public key is empty"
    exit 1
fi

SSH_OPTIONS=(
    -i "$SSH_KEY"
    -o StrictHostKeyChecking=accept-new
    -o "UserKnownHostsFile=$KNOWN_HOSTS"
    -o ConnectTimeout=10
)

ssh_guest() {
    local ip=$1
    shift
    ssh "${SSH_OPTIONS[@]}" "testuser@$ip" "$@"
}

remote_command() {
    local ip=$1 argument command=''
    shift
    for argument in "$@"; do
        printf -v argument '%q' "$argument"
        command+="${command:+ }$argument"
    done
    ssh_guest "$ip" "$command"
}

fetch_peer_id() {
    local ip=$1 elapsed=0 output
    while (( elapsed < 60 )); do
        if output=$(remote_command "$ip" env XDG_RUNTIME_DIR=/run/user/1000 rustdesk --get-id 2>/dev/null); then
            output=${output//$'\r'/}
            output=${output//$'\n'/}
            if [[ "$output" =~ ^[0-9]+$ ]]; then
                printf '%s\n' "$output"
                return
            fi
        fi
        sleep 3
        (( elapsed += 3 ))
    done
    log "Timed out waiting for the RustDesk ID on $ip" >&2
    return 1
}

update_state() {
    local role=$1 ip=$2 id=$3
    python3 - "$STATE_FILE" "$VARIANT" "$PASSWORD" "$role" "$ip" "$id" <<'PY'
import json
import os
import sys
import tempfile

path, variant, password, role, ip, peer_id = sys.argv[1:]
try:
    with open(path, encoding="utf-8") as source:
        state = json.load(source)
except FileNotFoundError:
    state = {}
state["variant"] = variant
state["password"] = password
state[role] = {"ip": ip, "id": peer_id}
fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".state.")
try:
    with os.fdopen(fd, "w", encoding="utf-8") as destination:
        json.dump(state, destination, indent=2, sort_keys=True)
        destination.write("\n")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
except BaseException:
    try:
        os.unlink(temporary)
    except FileNotFoundError:
        pass
    raise
PY
}

deploy_vm() {
    local role=$1 ip=$2 id
    log "Deploying $VARIANT bundle to $role ($ip)"
    remote_command "$ip" mkdir -p /tmp/rustdesk-e2e/bundle
    rsync -az --delete -e "ssh ${SSH_OPTIONS[*]@Q}" \
        "$BUNDLE_DIR/" "testuser@$ip:/tmp/rustdesk-e2e/bundle/"
    scp "${SSH_OPTIONS[@]}" "$INSTALLER" "$SERVICE_UNIT" \
        "testuser@$ip:/tmp/rustdesk-e2e/"
    local install_args=(
        sudo /tmp/rustdesk-e2e/install-rustdesk.sh
        --role "$role" --rendezvous "$RENDEZVOUS"
        --key "$HBBS_KEY" --password "$PASSWORD"
    )
    if [[ -n "$LIBDRMTAP" ]]; then
        scp "${SSH_OPTIONS[@]}" "$LIBDRMTAP" \
            "testuser@$ip:/tmp/rustdesk-e2e/libdrmtap.so"
        install_args+=(--libdrmtap /tmp/rustdesk-e2e/libdrmtap.so)
    fi
    remote_command "$ip" "${install_args[@]}"
    id=$(fetch_peer_id "$ip")
    update_state "$role" "$ip" "$id"
    log "$role: $ip, RustDesk ID $id"
}

case $TARGET_VM in
    controlled)
        deploy_vm controlled 192.168.130.10
        ;;
    controller)
        deploy_vm controller 192.168.130.11
        ;;
    both)
        deploy_vm controlled 192.168.130.10
        deploy_vm controller 192.168.130.11
        ;;
esac

log "Deployment state written to $STATE_FILE"
