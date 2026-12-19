#!/usr/bin/env bash
umask 077
Y="$(cd "$(dirname "$0")/.." && pwd)"
u=$(journalctl --user -u yield-tunnel.service --no-pager 2>/dev/null | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1)
[ -n "$u" ] || { echo "no url yet" >&2; exit 1; }
echo "$u" > "$Y/var/url.txt"; chmod 600 "$Y/var/url.txt"; echo "$u"
