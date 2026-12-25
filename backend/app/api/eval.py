from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.schemas.auth import EvalTokenRequest, EvalTokenResponse
from app.services.auth_service import AuthError, create_eval_user_and_token

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token", response_model=EvalTokenResponse)
async def issue_eval_token(
    payload: EvalTokenRequest,
    session: AsyncSession = Depends(get_db),
) -> EvalTokenResponse:
    """Required automated evaluation contract.

    Creates a fresh isolated user in Postgres with the exact requested profile,
    assigns valid city coordinates derived from the loaded dataset, and returns
    a signed JWT Bearer token valid for both REST APIs and /mcp.
    """
    try:
        _, token = await create_eval_user_and_token(session, payload)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return EvalTokenResponse(token=token)
