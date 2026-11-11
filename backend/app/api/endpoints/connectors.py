"""Which statement connectors this installation offers."""

from fastapi import APIRouter, Depends

from app.api.deps.auth import current_actor
from app.connectors import registry
from app.core.config import settings
from app.schemas.imports import ConnectorInfo
from app.services.actor import Actor

router = APIRouter(prefix="/api/connectors", tags=["imports"])


@router.get("", response_model=list[ConnectorInfo])
async def list_connectors(_actor: Actor = Depends(current_actor)) -> list[ConnectorInfo]:
    """The statement connectors that are enabled (`CONNECTORS_DISABLED` hides the others)."""
    return [
        ConnectorInfo(
            code=c.code,
            label=c.label,
            account_kind=c.account_kind.value,
            institution=c.institution,
            needs_mapping=c.code == "generic_csv",
        )
        for c in registry.enabled_statement_connectors(settings)
    ]
