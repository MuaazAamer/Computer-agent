import asyncio
import logging
from sqlalchemy import update
from backend.db.models import Session
from datetime import datetime, timezone
from collections.abc import AsyncGenerator
from backend.db.database import AsyncSessionLocal
from backend.services.agent_worker import AgentWorker
from backend.services.user_manager import user_manager
from backend.services.display_manager import display_manager


logger = logging.getLogger(__name__)


class AgentManager:
    """Singleton managing agent tasks, event queues, and SSE streams for all sessions."""

    def __init__(self) -> None:
        """Initialize session tracking dict."""
        self._sessions: dict[str, dict] = {}

    async def persistMessages(
        self,
        session_id: str,
        messages: list,
        status: str,
    ) -> None:
        """Save the full message list and final status to the database."""
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(Session)
                .where(Session.id == session_id)
                .values(
                    messages=messages,
                    status=status,
                    updated_at=datetime.now(timezone.utc),
                )
            )
            await db.commit()

    async def submitTask(
        self,
        session_id: str,
        user_message: str,
    ) -> None:
        """Spawn an asyncio task for this session, allocating display and user as needed."""

        user_info = user_manager.getUserInfo(session_id)
        if not user_info:
            async with AsyncSessionLocal() as db:
                session = await db.get(Session, session_id)
                username = session.username if session else None
            if not username:
                username = "agent_" + session_id.replace("-", "")[:8]
            user_info = await user_manager.createUser(session_id, username=username)

        display_info = display_manager.getDisplayInfo(session_id)
        if not display_info:
            display_info = await display_manager.allocateDisplay(
                session_id,
                username=user_info.username,
                home_dir=user_info.home_dir,
            )

        async with AsyncSessionLocal() as db:
            await db.execute(
                update(Session)
                .where(Session.id == session_id)
                .values(
                    display_num=display_info.display_num,
                    vnc_port=display_info.vnc_port,
                    username=user_info.username,
                    home_dir=user_info.home_dir,
                    updated_at=datetime.now(timezone.utc),
                )
            )
            await db.commit()

        if session_id not in self._sessions:
            queue: asyncio.Queue = asyncio.Queue()
            worker = AgentWorker(
                session_id,
                queue,
                display_num=display_info.display_num,
                username=user_info.username,
                home_dir=user_info.home_dir,
            )
            self._sessions[session_id] = {
                "queue": queue,
                "worker": worker,
                "task": None,
            }
        else:
            entry = self._sessions[session_id]
            if entry["worker"]:
                entry["worker"].display_num = display_info.display_num
                entry["worker"].username = user_info.username
                entry["worker"].home_dir = user_info.home_dir

        entry = self._sessions[session_id]
        existing = entry.get("task")

        if existing and not existing.done():
            existing.cancel()
            try:
                await existing
            except (asyncio.CancelledError, Exception):
                pass

        task = asyncio.create_task(
            entry["worker"].run(user_message, self.persistMessages)
        )
        entry["task"] = task

    async def getEventStream(self, session_id: str) -> AsyncGenerator[dict, None]:
        """Yield events from the session queue, with heartbeats on timeout."""
        if session_id not in self._sessions:
            queue: asyncio.Queue = asyncio.Queue()
            self._sessions[session_id] = {"queue": queue, "worker": None, "task": None}

        queue = self._sessions[session_id]["queue"]

        yield {"type": "connected", "session_id": session_id}
        await asyncio.sleep(0)

        TERMINAL = {"completed", "error", "cancelled"}

        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=15.0)
                yield event
                await asyncio.sleep(0)
                if event.get("type") in TERMINAL:
                    break
            except asyncio.TimeoutError:
                yield {"type": "heartbeat"}
                await asyncio.sleep(0)

    async def stopTask(self, session_id: str) -> None:
        """Cancel the running agent task and wait for it to finish."""
        entry = self._sessions.get(session_id)
        if not entry:
            return
        task = entry.get("task")
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def releaseSessionDisplay(self, session_id: str) -> None:
        """Release the display allocated to a session."""

        await display_manager.releaseDisplay(session_id)

    async def cleanupAll(self) -> None:
        """Stop all tasks, release all displays, and delete all users."""

        for session_id, entry in list(self._sessions.items()):
            task = entry.get("task")
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        await display_manager.cleanupAll()
        await user_manager.cleanupAll()


agent_manager = AgentManager()
