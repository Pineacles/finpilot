"""Who is calling the agent API and what the request looks like to the idempotency check."""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.services.actor import Actor


@dataclass(slots=True)
class AgentContext:
    actor: Actor
    key_id: str
    key_name: str
    scope: str
    method: str
    path: str
    idempotency_key: str | None = None

    @property
    def user_id(self) -> str:
        return self.actor.user_id

    def fingerprint(self, body: BaseModel | dict[str, Any] | None = None, **extra: Any) -> str:
        """sha256 of method, path and canonical body: what makes two requests "the same" for an
        `Idempotency-Key`. `extra` carries what a body does not (a hash of an uploaded file)."""
        if isinstance(body, BaseModel):
            payload: Any = body.model_dump(mode="json")
        else:
            payload = body
        text = json.dumps(
            {"method": self.method, "path": self.path, "body": payload, "extra": extra},
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        return hashlib.sha256(text.encode()).hexdigest()

    def file_fingerprint(self, data: bytes, **fields: Any) -> str:
        """The fingerprint of an upload: the file's sha256 stands for the body (a multipart boundary
        changes with every retry, the file does not)."""
        return self.fingerprint(None, file_sha256=hashlib.sha256(data).hexdigest(), **fields)
