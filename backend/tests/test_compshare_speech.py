import io
import json
import wave

import httpx
import pytest

from app.domain.services.voice_service import wav_duration_ms
from app.providers.base import ProviderError_
from app.providers.compshare_speech import CompShareSpeech


def _wav(duration_ms: int = 1000, sample_rate: int = 8000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(b"\0\0" * round(sample_rate * duration_ms / 1000))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_create_custom_voice_uploads_registers_and_persists_voice() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/audio/v1/upload_urls":
            return httpx.Response(
                200,
                json={
                    "object_key": "uploads/reference.wav",
                    "upload_url": "https://upload.example/reference.wav?signature=1",
                },
            )
        if request.url.host == "upload.example":
            return httpx.Response(200)
        if request.url.path == "/audio/v1/assets":
            return httpx.Response(200, json={"asset": {"asset_id": "asset-voice-1"}})
        if request.url.path == "/audio/v1/voices":
            assert request.headers.get("Idempotency-Key")
            return httpx.Response(
                200,
                json={"voice": {"voice_id": "voice-1", "audio_url": "https://audio.example/a.wav"}},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        provider = CompShareSpeech("sk-ml-test", client=http)
        audio = _wav(1200)
        result = await provider.create_custom_voice(
            audio=audio,
            file_name="reference.wav",
            content_type="audio/wav",
            duration_ms=1200,
            name="林遥",
        )

    assert result.voice_id == "voice-1"
    assert result.asset_id == "asset-voice-1"
    assert [request.method for request in requests] == ["POST", "PUT", "POST", "POST"]
    upload_payload = json.loads(requests[0].content)
    assert upload_payload["file_size"] == len(audio)
    assert requests[1].content == audio
    asset_payload = json.loads(requests[2].content)
    assert asset_payload["duration_ms"] == 1200


@pytest.mark.asyncio
async def test_synthesize_uses_custom_voice_and_downloads_wav() -> None:
    generated = _wav(900)
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/audio/v1/speech/jobs" and request.method == "POST":
            payloads.append(json.loads(request.content))
            return httpx.Response(200, json={"task_id": "speech-1"})
        if request.url.path == "/audio/v1/speech/jobs/speech-1":
            return httpx.Response(
                200,
                json={
                    "task": {
                        "status": "succeeded",
                        "output_url": "https://audio.example/output.wav",
                        "point_cost": 0.33,
                    }
                },
            )
        if request.url.host == "audio.example":
            return httpx.Response(200, content=generated, headers={"Content-Type": "audio/wav"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await CompShareSpeech("sk-ml-test", client=http).synthesize(
            voice_id="voice-1",
            text="账本留下。",
            speed=0.9,
            emotion_description="克制、警觉",
            poll_interval_s=0,
        )

    assert result.audio == generated
    assert result.point_cost == 0.33
    assert payloads[0]["voice"] == {"source": "custom", "voice_id": "voice-1"}
    assert payloads[0]["text"] == "账本留下。"
    assert payloads[0]["emotion_description"] == "克制、警觉"


@pytest.mark.asyncio
async def test_list_presets_and_synthesize_with_preset_source() -> None:
    generated = _wav(700)
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/audio/v1/voices":
            assert request.url.params["kind"] == "preset"
            return httpx.Response(
                200,
                json={"items": [{"voice_id": "female-1", "name": "青年女声"}]},
            )
        if request.url.path == "/audio/v1/speech/jobs" and request.method == "POST":
            payloads.append(json.loads(request.content))
            return httpx.Response(200, json={"task_id": "speech-preset-1"})
        if request.url.path == "/audio/v1/speech/jobs/speech-preset-1":
            return httpx.Response(
                200,
                json={
                    "task": {
                        "status": "succeeded",
                        "output_url": "https://audio.example/preset.wav",
                    }
                },
            )
        if request.url.host == "audio.example":
            return httpx.Response(200, content=generated)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        provider = CompShareSpeech("sk-ml-test", client=http)
        voices = await provider.list_voices("preset")
        result = await provider.synthesize(
            voice_id=voices[0]["voice_id"],
            voice_source="preset",
            text="这是试音台词。",
            poll_interval_s=0,
        )

    assert result.audio == generated
    assert payloads[0]["voice"] == {"source": "preset", "voice_id": "female-1"}


def test_wav_duration_and_reference_duration_gate() -> None:
    audio = _wav(1250)
    assert wav_duration_ms(audio) == 1250


@pytest.mark.asyncio
async def test_custom_voice_rejects_too_short_reference() -> None:
    with pytest.raises(ProviderError_, match="0.5～15 秒"):
        await CompShareSpeech("sk-ml-test").create_custom_voice(
            audio=_wav(200),
            file_name="reference.wav",
            content_type="audio/wav",
            duration_ms=200,
            name="林遥",
        )
