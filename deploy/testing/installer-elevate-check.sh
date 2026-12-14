#!/bin/sh
# install.sh run by a normal user re-runs itself through sudo or doas: every
# option must reach the root run. A fake sudo records what it gets, so run
# this where there is no real sudo or curl (install.sh puts the system
# directories first in PATH). CI runs it in Alpine:
#
#   docker run --rm --user 1000 -v "$PWD:/src:ro" alpine:3 \
#     sh /src/deploy/testing/installer-elevate-check.sh /src/api/app/install.sh
set -eu
INSTALL=${1:?usage: installer-elevate-check.sh <install.sh>}
[ "$(id -u)" -ne 0 ] || { echo "run as a normal user" >&2; exit 1; }
for t in sudo doas curl; do
    if command -v "$t" >/dev/null 2>&1; then echo "a real $t is installed; use a container without it" >&2; exit 1; fi
done
fake=$(mktemp -d)
trap 'rm -rf "$fake"' EXIT
printf '#!/bin/sh\nshift 2\necho " $* " >"%s/args"\n' "$fake" >"$fake/sudo" # drops "sh <script>"
# shellcheck disable=SC2016 # $3 belongs to the fake curl: curl -fsSL -o <file> <url>
printf '#!/bin/sh\n: >"$3"\n' >"$fake/curl"
chmod +x "$fake/sudo" "$fake/curl"

check() {
    want=$1
    shift
    PATH="$fake:$PATH" sh "$INSTALL" "$@"
    case "$(cat "$fake/args")" in
        *" $want "*) ;;
        *) echo "FAIL: '$*' reached the root run as:$(cat "$fake/args")" >&2; exit 1 ;;
    esac
}
check --traps --key k --traps
check --traps --key k --evidence
check --no-traps --key k --no-traps
check --no-logs --key k --no-logs
check --no-autoconfig --key k --no-autoconfig
check web,prod --key k --tags web,prod
check --keep-config --uninstall --keep-config
echo "PASS: every option reaches the root run"
