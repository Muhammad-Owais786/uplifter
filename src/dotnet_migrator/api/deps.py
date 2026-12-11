from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import Settings
from ..db.session import session_scope


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    actor: str


def get_db(request: Request):
    factory = request.app.state.session_factory
    with session_scope(factory) as session:
        yield session


def get_principal(
    request: Request,
    x_api_key: Annotated[str | None, Header()] = None,
    x_actor: Annotated[str | None, Header(max_length=128)] = None,
) -> Principal:
    settings: Settings = request.app.state.settings
    if settings.api_keys:
        if not x_api_key or x_api_key not in settings.api_keys:
            raise HTTPException(status_code=401, detail="Invalid or missing API key")
        tenant_id = settings.api_keys[x_api_key]
    else:
        if settings.execution_mode == "production":
            raise HTTPException(status_code=503, detail="API authentication is not configured")
        tenant_id = settings.default_tenant
    actor = x_actor or "api-key"
    return Principal(tenant_id=tenant_id, actor=actor)


DbSession = Annotated[Session, Depends(get_db)]
CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
