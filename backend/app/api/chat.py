import hashlib
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import bearer_scheme, get_current_user
from app.models import User
from app.services.agent_service import stream_turn

router = APIRouter(prefix="/api/chat", tags=["chat"])


class HistoryItem(BaseModel):
    role: Literal["assistant", "user"]
    content: str = Field(max_length=16000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    confirmation_id: str | None = Field(default=None, max_length=64)
    voice_mode: bool = False
    # Accepted for older clients. Only server-persisted history is trusted.
    history: list[HistoryItem] = Field(default_factory=list, max_length=12)


@router.post("/stream")
async def chat(
    payload: ChatRequest,
    user: Annotated[User, Depends(get_current_user, scope="function")],
    auth: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
):
    session_id = payload.session_id or hashlib.sha256(auth.credentials.encode()).hexdigest()

    async def events():
        async for event, data in stream_turn(
            user, session_id, payload.message, payload.confirmation_id, voice_mode=payload.voice_mode
        ):
            yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
