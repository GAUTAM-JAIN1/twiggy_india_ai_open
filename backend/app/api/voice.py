from time import perf_counter

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_current_user
from app.services.voice_service import (
    VoiceUnavailable,
    synthesize_with_provider,
    transcribe,
)

router = APIRouter(prefix="/api/voice", tags=["voice"], dependencies=[Depends(get_current_user)])
MAX_AUDIO = 10 * 1024 * 1024


class Speech(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=1200)


@router.post("/stt")
async def stt(audio: UploadFile):
    started = perf_counter()
    mime = (audio.content_type or "audio/webm").split(";")[0].lower()
    if not mime.startswith("audio/") and mime not in {"application/octet-stream", "video/webm"}:
        raise HTTPException(415, "Expected an audio recording.")
    data = await audio.read(MAX_AUDIO + 1)
    if not data:
        raise HTTPException(400, "Empty audio recording.")
    if len(data) > MAX_AUDIO:
        raise HTTPException(413, "Recording exceeds 10 MiB.")
    try:
        transcript = await transcribe(data, mime)
    except VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return {"transcript": transcript, "latency_ms": round((perf_counter() - started) * 1000)}


@router.post("/tts")
async def tts(payload: Speech):
    try:
        audio, provider = await synthesize_with_provider(payload.text)
    except VoiceUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    return Response(
        audio,
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Provider": provider,
            "Access-Control-Expose-Headers": "X-TTS-Provider",
        },
    )
