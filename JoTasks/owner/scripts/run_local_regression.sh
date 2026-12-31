#!/bin/sh
# Reproduce the already established GitHub CI file-mode precondition locally.
# This is not a daemon, installer, privilege escalation or alternative runner.
set -eu
umask 0022
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$script_dir/.."

case "${1:-}" in
    --environment)
        [ "$#" -eq 1 ] || { echo "usage: $0 [--environment]" >&2; exit 2; }
        printf 'umask=%s\n' "$(umask)"
        printf 'python=%s\n' "$(python3 --version 2>&1)"
        printf 'uid=%s\n' "$(id -u)"
        exit 0
        ;;
    "")
        [ "$#" -eq 0 ] || { echo "usage: $0 [--environment]" >&2; exit 2; }
        ;;
    *)
        echo "usage: $0 [--environment]" >&2
        exit 2
        ;;
esac

# Keep the CI's security-sensitive test fixtures unchanged. No model, GitHub
# write, service, power or DMX action is performed by this entrypoint.
exec python3 -B -m unittest discover -s tests -v
