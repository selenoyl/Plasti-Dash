#!/bin/bash
# Plasti-Dash, the P833 maintenance dashboard - installer for AlmaLinux 8 or 9
# By Ethan Brady & Ryan Raikes, 23 Dec 2026
#
# First setup or update, from the folder it came in:   sudo bash ~/plasti-dash/server/install.sh
#
# It puts the dashboard BESIDE Plasti-Page: a service (p833-dash), a port (8834), a folder (/opt/p833-dash), settings
# (/etc/p833-dash) and a database (/var/lib/p833-dash) of its own. Of Plasti-Page it changes and restarts nothing; the
# dashboard only reads its board key, its accounts, its call log and its certificate.
#
# Safe to run again any time. The new program is tried before the old one is stopped, an old install is backed up into
# a new folder first, your config.json is never replaced, and the database stays.
#
# Which networks may open the pages (firewalld) is as Plasti-Page has it, or as said here; the choice is kept:
#   sudo P833_ALLOW_FROM="10.180.0.0/24 10.180.5.20" bash ~/plasti-dash/server/install.sh     (any = every network)
#
# To take the dashboard off again (its database and settings stay):
#   sudo systemctl disable --now p833-dash

set -euo pipefail
cd "$(dirname "$0")"

APP=/opt/p833-dash
ETC=/etc/p833-dash
STATE=/var/lib/p833-dash
UNIT=/etc/systemd/system/p833-dash.service
PAGING=/etc/p833-receiver

stop() { echo; echo "STOPPED: $*"; exit 1; }

[ "$(id -u)" -eq 0 ] || stop "run it with sudo: sudo bash $0"
for f in p833_dash_server.py p833-dash.service config.example.json static/dash.css tables/rsp_lh.json; do
    [ -f "$f" ] || stop "$PWD/$f is missing. Get the whole folder again. Nothing was changed."
done

# --- Python: AlmaLinux 9 has /usr/bin/python3; AlmaLinux 8 may only have platform-python.
PY=
for p in /usr/bin/python3 /usr/libexec/platform-python; do
    if [ -x "$p" ] && "$p" -I -c 'import sqlite3, ssl, sys
sys.exit(sys.version_info < (3, 6) or sqlite3.sqlite_version_info < (3, 24))' 2>/dev/null; then PY=$p; break; fi
done
[ -n "$PY" ] || stop "no Python 3.6 or newer with SQLite 3.24 found: sudo dnf install python3. Nothing was changed."
echo "Python: $PY ($("$PY" --version 2>&1))"

# --- Who may open the pages: checked now, before anything changes.
ALLOW=${P833_ALLOW_FROM:-$(cat "$ETC/allow_from" 2>/dev/null || cat "$PAGING/allow_from" 2>/dev/null || echo any)}
if [ "$ALLOW" != any ]; then
    for src in $ALLOW; do
        "$PY" -I -c 'import ipaddress, sys; ipaddress.ip_network(sys.argv[1], strict=False)' "$src" 2>/dev/null \
            || stop "'$src' isn't an address or a network (like 10.180.0.0/24 or 10.180.5.20). Nothing was changed."
    done
fi

# --- Plasti-Page as it is now, to show at the end that nothing happened to it.
paging() {
    systemctl show -p ActiveState -p MainPID -p ExecMainStartTimestampMonotonic p833-receiver 2>/dev/null || true
}
BEFORE=$(paging)

# --- The service's user: Plasti-Page's own, so the dashboard may read its accounts and its call log.
if ! id p833 >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /sbin/nologin p833
    echo "Created user p833 (Plasti-Page is not on this machine)"
fi

# --- The new program is put beside the old one and tried first: every file loads, your settings are read, and every
# page is made once with an empty database.
rm -rf /opt/p833-dash.new
install -d -m 755 /opt/p833-dash.new /opt/p833-dash.new/static /opt/p833-dash.new/tables
install -m 644 p833_dash_*.py config.example.json /opt/p833-dash.new/
install -m 644 static/* /opt/p833-dash.new/static/
install -m 644 tables/* /opt/p833-dash.new/tables/
CONFIG=config.example.json
[ -e "$ETC/config.json" ] && CONFIG=$ETC/config.json
install -d -m 755 "$ETC"
install -m 644 "$CONFIG" "$ETC/config.json.try"
try() { runuser -u p833 -- "$PY" -I -B /opt/p833-dash.new/p833_dash_server.py --config "$ETC/config.json.try" --check; }
if ! SAID=$(try 2>&1); then
    echo "$SAID"
    rm -rf /opt/p833-dash.new /etc/p833-dash/config.json.try
    stop "the new program or $CONFIG does not load (why: above). Nothing was replaced; what ran goes on running."
fi
rm -f /etc/p833-dash/config.json.try
echo "Tried first: $(printf '%s\n' "$SAID" | tail -n 1 | sed 's/^INFO //')"

# --- Where it will listen. Something else on that port is a reason to stop, not to fight over it.
ADDRESS=$("$PY" -I -c 'import json, sys
c = json.load(open(sys.argv[1], encoding="utf-8"))
a = c.get("listen", "0.0.0.0")
print("127.0.0.1" if a in ("", "0.0.0.0", "::") else a, c.get("port", 8834))' "$CONFIG")
HOST=${ADDRESS% *}
PORT=${ADDRESS#* }
if ! systemctl is-active --quiet p833-dash && "$PY" -I -c 'import socket, sys
s = socket.socket(); s.settimeout(3); sys.exit(s.connect_ex((sys.argv[1], int(sys.argv[2]))) != 0)' "$HOST" "$PORT"
then
    rm -rf /opt/p833-dash.new
    stop "something else already answers on port $PORT. Set another \"port\" in $ETC/config.json and run this again."
fi

# --- An old install: stop it, and keep all of it in a new, empty folder.
if [ -e "$APP" ] || [ -e "$UNIT" ]; then
    systemctl stop p833-dash 2>/dev/null || true
    BK=$(mktemp -d "/root/p833-dash-backup-$(date +%Y%m%d-%H%M%S)-XXXX")
    chmod 700 "$BK"
    for p in "$APP" "$ETC" "$UNIT" "$STATE"/p833_dash.db*; do
        if [ -e "$p" ]; then cp -a --parents "$p" "$BK"/; fi
    done
    echo "Kept the old one in $BK"
fi

# --- The program, in one move.
rm -rf /opt/p833-dash
mv /opt/p833-dash.new "$APP"
chown -R root:root "$APP"

# --- Settings: yours stay; the new example lies beside them.
if [ -e "$ETC/config.json" ]; then
    install -m 644 config.example.json "$ETC/config.json.new"
    echo "Kept your $ETC/config.json (the new example is config.json.new beside it)"
else
    install -m 644 config.example.json "$ETC/config.json"
fi
if [ -n "${P833_ALLOW_FROM:-}" ]; then
    echo "$ALLOW" > "$ETC/allow_from"
    chmod 644 "$ETC/allow_from"
fi

# --- The boards' key and the admin password: Plasti-Page's own file. Only without Plasti-Page the dashboard has its own.
if ! grep -Eq '^P833_BOARD_KEY=.+' "$PAGING/secrets.env" 2>/dev/null; then
    if [ ! -s "$ETC/secrets.env" ]; then
        ( umask 077
          "$PY" -I -c 'import secrets
print("# Plasti-Dash. Root-only.\nP833_BOARD_KEY=%s\nP833_ADMIN_PASSWORD=%s" % (
    secrets.token_hex(16), secrets.token_urlsafe(12)))' > "$ETC/secrets.env" )
    fi
    echo "No Plasti-Page here: the sign-in is any name with the password in $ETC/secrets.env (sudo cat it)"
fi

# --- systemd service.
sed "s#@PYTHON@#$PY#" p833-dash.service > "$UNIT"
chmod 644 "$UNIT"

# --- SELinux: it stays on; the new files get their normal labels.
if command -v restorecon >/dev/null 2>&1; then
    restorecon -R "$APP" "$ETC" "$UNIT" 2>/dev/null || true
fi

# --- firewalld: only the dashboard's own port. No reload, so nothing else in the firewall moves.
if systemctl is-active --quiet firewalld; then
    for how in "--permanent" ""; do
        # shellcheck disable=SC2086
        firewall-cmd --quiet $how --remove-port="$PORT/tcp" 2>/dev/null || true
        # shellcheck disable=SC2086
        { firewall-cmd $how --list-rich-rules 2>/dev/null | grep "port=\"$PORT\"" || true; } | while read -r rule; do
            firewall-cmd --quiet $how --remove-rich-rule="$rule"
        done
        if [ "$ALLOW" = any ]; then
            # shellcheck disable=SC2086
            firewall-cmd --quiet $how --add-port="$PORT/tcp"
        else
            for src in $ALLOW; do
                fam=ipv4; case "$src" in *:*) fam=ipv6 ;; esac
                RULE="rule family=\"$fam\" source address=\"$src\" port port=\"$PORT\" protocol=\"tcp\" accept"
                # shellcheck disable=SC2086
                firewall-cmd --quiet $how --add-rich-rule="$RULE"
            done
        fi
    done
    echo "Firewall: port $PORT is open to $([ "$ALLOW" = any ] && echo "every network" || echo "only $ALLOW")"
else
    echo "Firewall: firewalld is not running, so port $PORT is open to every host"
fi

# --- Start it, and wait until it answers.
systemctl daemon-reload
systemctl enable p833-dash >/dev/null 2>&1
systemctl restart p833-dash
UP=
for _ in $(seq 60); do
    UP=$("$PY" -I -c 'import sys, urllib.request as u
print(u.build_opener(u.ProxyHandler({})).open("http://%s:%s/health" % tuple(sys.argv[1:]), timeout=3).read().decode())' \
        "$HOST" "$PORT" 2>/dev/null) && break
    sleep 0.5
done
if [ -z "$UP" ]; then
    journalctl --no-pager -u p833-dash -n 25 2>/dev/null || true
    echo
    echo "STOPPED: the dashboard does not answer (why: above). Plasti-Page is a program of its own and not affected."
    [ -n "${BK:-}" ] && echo "What was here before is in $BK"
    exit 1
fi

# --- Done.
VERSION=$(sed -n "s/^VERSION, DATED = '\([^']*\)', '\([^']*\)'.*/\1 of \2/p" "$APP/p833_dash_server.py")
IPS=$( { hostname -I 2>/dev/null || "$PY" -I -c 'import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("192.0.2.1", 9)); print(s.getsockname()[0])' \
        2>/dev/null; } | tr ' ' '\n' | grep -v : | grep . || true)
SCHEME=http
journalctl --no-pager -u p833-dash -n 40 2>/dev/null | grep -q "HTTPS for the sign-in" && SCHEME=https
echo
echo "DONE. Plasti-Dash $VERSION runs, and starts by itself with this machine."
for ip in ${IPS:-localhost}; do
    echo "  MONITOR, for the wall:       http://$ip:$PORT/monitor"
    echo "  The rest, with a sign-in:    $SCHEME://$ip:$PORT/log"
done
echo "  Sign in with the name and password you page with, or any name and Plasti-Page's admin password."
[ "$SCHEME" = http ] || echo "  The browser warns once about the certificate, as on Plasti-Page: it is the same one."
echo "  This machine's clock: $(date '+%a %d %b %Y, %I:%M %p %Z'). Shifts and reports go by it."
FREE=$(df -Pk "$STATE" | awk 'NR == 2 {print int($4 / 1048576)}')
echo "  Free on the drive: $FREE GB. The dashboard and its nightly copies take about 2 GB after a year."
[ "$FREE" -ge 5 ] || echo "  WARNING: that is little. Make room, or this machine's other programs run out of it too."
AFTER=$(paging)
if [ "$BEFORE" = "$AFTER" ]; then
    case "$AFTER" in
        *ActiveState=active*) echo "  Plasti-Page: runs on as before, not touched." ;;
        *) echo "  Plasti-Page: not running on this machine, before and after." ;;
    esac
else
    echo "  LOOK AT PLASTI-PAGE: it changed while this ran, though nothing here touches it."
    echo "    before: $(echo "$BEFORE" | tr '\n' ' ')"
    echo "    now:    $(echo "$AFTER" | tr '\n' ' ')"
    echo "    sudo systemctl status p833-receiver"
fi
echo "  What it says: sudo journalctl -u p833-dash -n 30        Take it off: sudo systemctl disable --now p833-dash"
