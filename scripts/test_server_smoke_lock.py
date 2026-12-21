#!/usr/bin/env python3
"""server-smoke must finish instead of waiting on the lock it hands deploy.

`server-smoke.sh` holds the deploy lock for the whole run and then runs
`deploy-server.sh`, which asks for the same lock. A child that receives the
held descriptor on fd 9 returns from `hold_server_lock` immediately; closing
fd 9 for the child made it open the lock again and block on its parent. This
gate runs the real `server-smoke.sh` against a throwaway modlet and a fake
server binary that prints the one line the smoke checks for, so the lock
re-entrancy is exercised end to end in about a second.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from gate_report import check, result
from local_env import mod_dir
from modlet_tree import stage_modlet

FAKE_SERVER = """#!/usr/bin/env bash
echo "Loaded Mod: Wrench (0.5.0.0)"
trap 'exit 0' TERM
while :; do sleep 0.05; done
"""
CONFIG = """<?xml version="1.0" encoding="UTF-8"?>
<ServerSettings>
\t<property name="EACEnabled" value="false"/>
</ServerSettings>
"""
TIMEOUT_SECONDS = 20


def stage_server(root: str) -> str:
    """A server install the smoke runner accepts and that exits on SIGTERM."""
    server = os.path.join(root, "server")
    os.makedirs(os.path.join(server, "Mods"))
    binary = os.path.join(server, "7DaysToDieServer.x86_64")
    with open(binary, "w", encoding="utf-8") as handle:
        handle.write(FAKE_SERVER)
    os.chmod(binary, 0o755)
    with open(os.path.join(server, "serverconfig.wrench.xml"), "w", encoding="utf-8") as handle:
        handle.write(CONFIG)
    return server


def main() -> int:
    smoke = os.path.join(str(mod_dir()), "scripts", "server-smoke.sh")
    if not os.path.isfile(smoke):
        check("server-smoke-script-exists", False, smoke)
        return result()

    root = tempfile.mkdtemp(prefix="test-server-smoke-lock-")
    try:
        tree = stage_modlet(root, "Wrench")
        server = stage_server(root)
        if not os.path.isfile(os.path.join(tree, "scripts", "server-smoke.sh")):
            check("staged server-smoke exists", False, tree)
            return result()
        proc = subprocess.Popen(
            ["bash", os.path.join(tree, "scripts", "server-smoke.sh")],
            cwd=tree,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
            env={
                **os.environ,
                "SEVEN_DAYS_TO_DIE_SERVER_DIR": server,
                "WRENCH_SKIP_DLL": "1",
                "SEVEN_DAYS_TO_DIE_SERVER_RUN_SECONDS": "1",
            },
        )
        try:
            stdout, stderr = proc.communicate(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
            check(
                "server-smoke finishes instead of waiting on its own deploy lock",
                False,
                f"timed out; stdout={stdout[-300:]!r} stderr={stderr[-300:]!r}",
            )
            return result()
        check(
            "server-smoke exits 0",
            proc.returncode == 0,
            f"exit={proc.returncode} stdout={stdout[-300:]!r} stderr={stderr[-300:]!r}",
        )
        check(
            "server-smoke reports the smoke pass",
            "PASS: Wrench loaded on the dedicated server." in stdout,
            f"stdout={stdout[-300:]!r}",
        )
        log_dir = os.path.join(server, "logs")
        logs = sorted(os.listdir(log_dir)) if os.path.isdir(log_dir) else []
        check("server-smoke leaves one smoke log", len(logs) == 1, f"logs={logs}")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return result()


if __name__ == "__main__":
    sys.exit(main())
