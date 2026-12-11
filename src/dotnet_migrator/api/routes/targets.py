from fastapi import APIRouter, HTTPException

from ...domain.target_policy import TARGET_FRAMEWORKS, get_target

router = APIRouter(prefix="/targets", tags=["policy"])


@router.get("")
def list_targets() -> dict:
    return {
        "as_of": "2026-11-26",
        "default": "net10.0",
        "targets": [
            {
                "moniker": target.moniker,
                "version": target.version,
                "channel": target.channel,
                "supported": target.supported,
                "support_ends": target.support_ends.isoformat(),
                "recommended": target.recommended,
                "requires_risk_acceptance": target.requires_risk_acceptance,
                "note": target.note,
            }
            for target in TARGET_FRAMEWORKS
        ],
    }


@router.get("/{moniker}")
def get_target_policy(moniker: str) -> dict:
    try:
        target = get_target(moniker)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "moniker": target.moniker,
        "channel": target.channel,
        "supported": target.supported,
        "support_ends": target.support_ends.isoformat(),
        "recommended": target.recommended,
        "requires_risk_acceptance": target.requires_risk_acceptance,
        "note": target.note,
    }
