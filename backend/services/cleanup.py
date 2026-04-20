import os
import glob
import subprocess
from pathlib import Path
from backend.db.models import Session
from sqlalchemy import update as sa_update
from backend.db.database import AsyncSessionLocal


async def cleanupStaleStatuses() -> None:
    """Reset leftover active/running statuses from a previous server run."""
    async with AsyncSessionLocal() as db:
        await db.execute(
            sa_update(Session)
            .where(Session.status.not_in(["new", "switched"]))
            .values(status="switched")
        )
        await db.commit()


def cleanupOrphanedXProcesses() -> None:
    """Kill leftover Xvfb/x11vnc/mutter/tint2 from previous container runs."""
    subprocess.run(
        "pkill -9 -f 'Xvfb :' 2>/dev/null || true;"
        " pkill -9 -f x11vnc 2>/dev/null || true;"
        " pkill -9 -f mutter 2>/dev/null || true;"
        " pkill -9 -f tint2 2>/dev/null || true",
        shell=True,
    )
    for f in glob.glob("/tmp/.X*-lock"):
        try:
            os.remove(f)
        except OSError:
            pass


def cleanupOrphanedUsers() -> None:
    """Remove leftover session Linux users from previous container runs."""
    home = Path("/home")
    if not home.is_dir():
        return
    for entry in home.iterdir():
        if entry.name == "computeruse":
            continue
        sudoers = Path(f"/etc/sudoers.d/{entry.name}")
        if sudoers.exists() or entry.name.startswith("agent_"):
            subprocess.run(
                ["sudo", "userdel", "-r", entry.name],
                capture_output=True,
            )
            try:
                os.remove(str(sudoers))
            except OSError:
                pass
