"""Agent writes that run an existing operation and record that the agent did: the mail poll."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import audit, mail_sync
from app.services.actor import Actor


async def poll_mail(db: AsyncSession, actor: Actor) -> dict[str, Any]:
    """Poll the mailbox now. The job commits what it books; the audit row follows in its own commit."""
    result = await mail_sync.poll_now(db, actor.user_id)
    await audit.record_for_actor(
        db,
        actor,
        "mail.poll",
        entity_type="mail",
        after={"status": result["status"], "new": result["new_transactions"]},
    )
    await db.commit()
    return result
