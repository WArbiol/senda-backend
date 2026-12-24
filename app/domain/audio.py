from dataclasses import dataclass

from pydantic import BaseModel, Field, field_validator


@dataclass(frozen=True)
class SynthesizedAudio:
    audio_bytes: bytes
    mime_type: str
    provider: str


class AudioSynthesizeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language_code: str = Field(default="en-US", min_length=2, max_length=16)
    voice_name: str | None = Field(default=None, max_length=100)

    @field_validator("text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("text must not be empty")
        return cleaned


class AudioSynthesizeResponse(BaseModel):
    audio_hash: str
    audio_url: str
    mime_type: str
    provider: str
    voice_name: str
    language_code: str
    cached: bool
    size_bytes: int


class AudioBatchRequest(BaseModel):
    items: list[AudioSynthesizeRequest] = Field(min_length=1, max_length=60)


class AudioBatchResponse(BaseModel):
    items: list[AudioSynthesizeResponse]
