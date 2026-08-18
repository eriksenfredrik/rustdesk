#!/usr/bin/env bash
set -euo pipefail

log() {
    printf '[rustdesk-e2e] %s\n' "$*"
}

usage() {
    cat <<'EOF'
Usage: install-rustdesk.sh --role controlled|controller --rendezvous <host>
                           --key <hbbs-public-key> --password <password>
                           [--libdrmtap <path>]
EOF
}

if (( EUID != 0 )); then
    log "This installer must run as root"
    exit 1
fi

ROLE=''
RENDEZVOUS=''
KEY=''
PASSWORD=''
LIBDRMTAP=''
while (( $# )); do
    case $1 in
        --role) ROLE=${2:-}; shift 2 ;;
        --rendezvous) RENDEZVOUS=${2:-}; shift 2 ;;
        --key) KEY=${2:-}; shift 2 ;;
        --password) PASSWORD=${2:-}; shift 2 ;;
        --libdrmtap) LIBDRMTAP=${2:-}; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

case $ROLE in
    controlled|controller) ;;
    *) log "Invalid or missing role"; exit 2 ;;
esac
if [[ -z "$RENDEZVOUS" || -z "$KEY" || -z "$PASSWORD" ]]; then
    log "Rendezvous server, key, and password are required"
    exit 2
fi
for value in "$RENDEZVOUS" "$KEY" "$PASSWORD"; do
    if [[ "$value" == *$'\n'* || "$value" == *"'"* ]]; then
        log "Configuration values cannot contain a newline or single quote"
        exit 2
    fi
done
if [[ ! -x /tmp/rustdesk-e2e/bundle/rustdesk || \
      ! -f /tmp/rustdesk-e2e/bundle/lib/librustdesk.so ]]; then
    log "Staged RustDesk bundle is incomplete"
    exit 1
fi
if [[ ! -f /tmp/rustdesk-e2e/rustdesk.service ]]; then
    log "Staged rustdesk.service is missing"
    exit 1
fi
if [[ -n "$LIBDRMTAP" && ! -f "$LIBDRMTAP" ]]; then
    log "Staged libdrmtap is missing: $LIBDRMTAP"
    exit 1
fi

if systemctl is-active --quiet rustdesk.service; then
    systemctl stop rustdesk.service
fi

install -d -m 0755 /usr/share/rustdesk
rsync -a --delete /tmp/rustdesk-e2e/bundle/ /usr/share/rustdesk/
ln -sfn /usr/share/rustdesk/rustdesk /usr/bin/rustdesk

if [[ -n "$LIBDRMTAP" ]]; then
    # The root --service loads this by absolute path as libdrmtap.so.0 (bare
    # sonames are dev-only and refused for root); see libs/scrap/src/common/drmtap_dl.rs.
    install -D -m 0755 "$LIBDRMTAP" /usr/lib/rustdesk/libdrmtap.so.0
fi

install -m 0644 /tmp/rustdesk-e2e/rustdesk.service \
    /etc/systemd/system/rustdesk.service
systemctl daemon-reload
systemctl enable rustdesk.service

write_config() {
    local path=$1
    install -d -m 0755 "$(dirname -- "$path")"
    {
        printf '[options]\n'
        printf "custom-rendezvous-server = '%s'\n" "$RENDEZVOUS"
        printf "relay-server = '%s'\n" "$RENDEZVOUS"
        printf "key = '%s'\n" "$KEY"
        if [[ "$ROLE" == controlled ]]; then
            printf "direct-server = 'Y'\n"
            # Auto-accept password-authenticated connections so no local user
            # has to click "Accept" on the connection-manager prompt.
            printf "verification-method = 'use-permanent-password'\n"
            printf "approve-mode = 'password'\n"
        else
            printf "default-connect-password = '%s'\n" "$PASSWORD"
        fi
    } > "$path"
}

write_config /root/.config/rustdesk/RustDesk2.toml
write_config /home/testuser/.config/rustdesk/RustDesk2.toml
chown -R testuser:testuser /home/testuser/.config/rustdesk

systemctl start rustdesk.service

get_user_id() {
    runuser -u testuser -- env XDG_RUNTIME_DIR=/run/user/1000 rustdesk --get-id 2>/dev/null
}

wait_for_user_server() {
    local elapsed=0 output
    while (( elapsed < 60 )); do
        if output=$(get_user_id); then
            output=${output//$'\r'/}
            output=${output//$'\n'/}
            if [[ "$output" =~ ^[0-9]+$ ]]; then
                USER_ID=$output
                return
            fi
        fi
        sleep 3
        (( elapsed += 3 ))
    done
    log "Timed out waiting for the testuser RustDesk server"
    return 1
}

USER_ID=''
wait_for_user_server

if [[ "$ROLE" == controlled ]]; then
    # The user server answers --get-id before it can persist the permanent
    # password, so set it and confirm it actually landed in the config,
    # retrying until it does.
    user_config=/home/testuser/.config/rustdesk/RustDesk.toml
    password_set=0
    for _ in $(seq 1 20); do
        password_output=$(rustdesk --password "$PASSWORD" 2>&1) || true
        if grep -Eq "^password = '.+'" "$user_config" 2>/dev/null; then
            password_set=1
            break
        fi
        sleep 2
    done
    if (( ! password_set )); then
        log "Failed to persist the controlled VM password:"
        printf '%s\n' "$password_output" >&2
        exit 1
    fi
elif [[ "$ROLE" == controller ]]; then
    AUTOSTART=/home/testuser/.config/openbox/autostart
    install -d -m 0755 -o testuser -g testuser "$(dirname -- "$AUTOSTART")"
    touch "$AUTOSTART"
    if ! grep -Fxq '/usr/bin/rustdesk &' "$AUTOSTART"; then
        printf '%s\n' '/usr/bin/rustdesk &' >> "$AUTOSTART"
    fi
    chown testuser:testuser "$AUTOSTART"
    # The controller session is stateless, so restarting it is safe during deployment.
    systemctl restart lightdm
    USER_ID=''
    wait_for_user_server
fi

service_state=$(systemctl is-active rustdesk.service || true)
server_pid=$(pgrep -u testuser -f 'rustdesk.*--server' || true)
log "rustdesk.service: $service_state"
log "testuser server PID: ${server_pid:-not found}"
log "testuser RustDesk ID: $USER_ID"
