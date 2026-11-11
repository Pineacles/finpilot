"""Who performs a request: the signed-in user, an agent key, an ingest key or a system task."""

from dataclasses import dataclass

from app.models.enums import ActorKind


@dataclass(frozen=True, slots=True)
class Actor:
    kind: ActorKind
    user_id: str
    agent_key_id: str | None = None
