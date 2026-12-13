"""Give one scan process its own /workspace and drop it to its scan user.

The Worker runs as root. `unshare --mount` puts the scan in a private mount namespace, where the job's own
folder is bind-mounted over /workspace (the path Strix's prompts, tools and path checks expect). Other jobs'
folders are not visible inside, and nothing mounted there leaks back out. /tmp, /var/tmp and /dev/shm are fresh
tmpfs mounts per scan. `setpriv` then drops to the job's
uid/gid before Strix starts. The job folder travels as an argument, never as shell text.
"""
from pathlib import Path

SANDBOX_ROOT = "/workspace"
_SCRIPT = (
    'mount --bind "$0" ' + SANDBOX_ROOT + ' || exit 97; '
    # Private scratch space: cookie jars, downloads and browser sockets never cross scans or outlive one.
    + ''.join(f'mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs {d} || exit 97; ' for d in ('/tmp', '/var/tmp', '/dev/shm'))
    + 'cd ' + SANDBOX_ROOT + ' || exit 97; '
    'u="$1"; g="$2"; shift 2; exec setpriv --reuid="$u" --regid="$g" --clear-groups -- "$@"'
)


def isolate(cmd: list[str], *, root: Path, uid: int, gid: int) -> list[str]:
    return ["unshare", "--mount", "--propagation", "private", "--", "/bin/sh", "-c", _SCRIPT,
            str(root), str(int(uid)), str(int(gid)), *cmd]
