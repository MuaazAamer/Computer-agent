import uuid
import logging
from backend.db.database import getDb
from datetime import datetime, timezone
from backend.db.models import Message, Session
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update as sa_update
from backend.services.user_manager import user_manager
from backend.services.agent_manager import agent_manager
from backend.services.display_manager import display_manager
from fastapi import APIRouter, Depends, HTTPException, Query
from backend.db.schemas import (
    ActivateRequest,
    MessageOut,
    SessionCreate,
    SessionDetail,
    SessionSummary,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


@router.post("", response_model=SessionDetail, status_code=201)
async def createSession(
    body: SessionCreate = SessionCreate(),
    db: AsyncSession = Depends(getDb),
):
    """Create a new session, optionally with a user-provided username."""

    session = Session(
        id=str(uuid.uuid4()),
        title=body.title,
        status="new",
        messages=[],
    )

    if body.username:
        try:
            user_manager.validateUsername(body.username)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        try:
            user_info = await user_manager.createUser(
                session.id, username=body.username
            )
            session.username = user_info.username
            session.home_dir = user_info.home_dir
        except Exception:
            logger.exception("Failed to create user for session %s", session.id)
            raise HTTPException(status_code=500, detail="Failed to create user")

    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


@router.get("", response_model=list[SessionSummary])
async def listSessions(
    db: AsyncSession = Depends(getDb),
):
    """Return all sessions ordered by most recently updated."""
    result = await db.execute(select(Session).order_by(Session.updated_at.desc()))
    return result.scalars().all()


@router.get("/{session_id}", response_model=SessionDetail)
async def getSession(
    session_id: str,
    db: AsyncSession = Depends(getDb),
):
    """Return full details for a single session."""
    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.get("/{session_id}/messages", response_model=list[MessageOut])
async def getSessionMessages(
    session_id: str,
    db: AsyncSession = Depends(getDb),
):
    """Return all persisted messages for a session in order."""
    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    result = await db.execute(
        select(Message).where(Message.session_id == session_id).order_by(Message.id)
    )
    return result.scalars().all()


@router.delete("/{session_id}", status_code=204)
async def deleteSession(
    session_id: str,
    delete_user: bool = Query(
        False,
        description="Also delete the Linux user and all sessions sharing it",
    ),
    db: AsyncSession = Depends(getDb),
):
    """Delete a session and all its messages, optionally cascading to the Linux user."""

    session = await db.get(Session, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    sessions_to_delete: list[Session] = [session]

    if delete_user and session.username:
        result = await db.execute(
            select(Session).where(
                Session.username == session.username,
                Session.id != session_id,
            )
        )
        sessions_to_delete.extend(result.scalars().all())

    for sess in sessions_to_delete:
        try:
            await agent_manager.stopTask(sess.id)
            await agent_manager.releaseSessionDisplay(sess.id)
        except Exception:
            pass

        msgs = await db.execute(select(Message).where(Message.session_id == sess.id))
        for msg in msgs.scalars().all():
            await db.delete(msg)
        await db.delete(sess)

    if session.username:
        if delete_user:
            await user_manager.deleteUser(session_id, session.username)
            info = user_manager.getUserByName(session.username)
            if info:
                info.session_ids.clear()
                await user_manager.deleteUser(session_id, session.username)
        else:
            await user_manager.deleteUser(session_id, session.username)

    await db.commit()


@router.post("/{session_id}/activate", response_model=SessionDetail)
async def activateSession(
    session_id: str,
    body: ActivateRequest = ActivateRequest(),
    db: AsyncSession = Depends(getDb),
):
    """Activate a session and allocate a display for it."""
    target = await db.get(Session, session_id)
    if not target:
        raise HTTPException(status_code=404, detail="Session not found")

    if body.reset_display:
        try:
            await display_manager.releaseDisplay(session_id)
        except Exception:
            logger.exception("Failed to release display for session %s", session_id)

    if not target.username:
        fallback_name = "agent_" + session_id.replace("-", "")[:8]
        try:
            user_info = await user_manager.createUser(
                session_id, username=fallback_name
            )
            target.username = user_info.username
            target.home_dir = user_info.home_dir
        except Exception:
            logger.exception("Failed to create user for session %s", session_id)

    try:
        display_info = display_manager.getDisplayInfo(session_id)
        if not display_info:
            display_info = await display_manager.allocateDisplay(
                session_id,
                username=target.username,
                home_dir=target.home_dir,
            )
        update_values: dict = {
            "updated_at": datetime.now(timezone.utc),
            "display_num": display_info.display_num,
            "vnc_port": display_info.vnc_port,
        }
    except Exception:
        logger.exception("Failed to allocate display for session %s", session_id)
        update_values = {"updated_at": datetime.now(timezone.utc)}

    if target.username:
        update_values["username"] = target.username
        update_values["home_dir"] = target.home_dir

    if target.status in ("new", "switched"):
        update_values["status"] = "active"
    await db.execute(
        sa_update(Session).where(Session.id == session_id).values(**update_values)
    )
    await db.commit()

    await db.refresh(target)
    return target
