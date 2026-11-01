"""CompShare IndexTTS 2.5 speech and reusable custom-voice adapter."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.providers.base import ProviderError_

MAX_REFERENCE_BYTES = 15 * 1024 * 1024
MIN_REFERENCE_DURATION_MS = 500
MAX_REFERENCE_DURATION_MS = 15_000


@dataclass(slots=True)
class CustomVoice:
    voice_id: str
    asset_id: str
    audio_url: str = ""


@dataclass(slots=True)
class SpeechResult:
    task_id: str
    audio: bytes
    output_url: str
    point_cost: float = 0


class CompShareSpeech:
    """Small async client kept separate from the video task runner.

    Voice cloning is immediate. TTS itself is asynchronous upstream, so ``synthesize``
    owns the short polling loop and returns the WAV bytes only after success.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://cp.compshare.cn",
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self._client = client

    def _headers(self, *, idempotency: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        if idempotency:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        own_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(60, read=120), follow_redirects=True
        )
        try:
            response = await client.request(
                method,
                f"{self.base_url}{path}",
                json=json,
                headers=headers or self._headers(),
            )
            if response.is_error:
                self._raise_response(response)
            payload = response.json()
            if not isinstance(payload, dict):
                raise ProviderError_("语音服务返回格式错误", body=payload)
            return payload
        except httpx.HTTPError as exc:
            raise ProviderError_(f"语音服务网络请求失败：{exc}") from exc
        finally:
            if own_client:
                await client.aclose()

    @staticmethod
    def _raise_response(response: httpx.Response) -> None:
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text[:1000]
        message = ""
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict):
                message = str(error.get("message") or error.get("code") or "")
            else:
                message = str(body.get("message") or error or "")
        raise ProviderError_(
            message or f"语音服务请求失败（HTTP {response.status_code}）",
            status=response.status_code,
            body=body,
        )

    async def create_custom_voice(
        self,
        *,
        audio: bytes,
        file_name: str,
        content_type: str,
        duration_ms: int,
        name: str,
    ) -> CustomVoice:
        if not self.api_key:
            raise ProviderError_("尚未配置 CompShare H3 API Key")
        if not (MIN_REFERENCE_DURATION_MS <= duration_ms <= MAX_REFERENCE_DURATION_MS):
            raise ProviderError_("参考音频时长必须为 0.5～15 秒", code="voice_duration_invalid")
        if not audio or len(audio) > MAX_REFERENCE_BYTES:
            raise ProviderError_("参考音频必须小于 15 MiB", code="voice_file_invalid")

        upload = await self._request(
            "POST",
            "/audio/v1/upload_urls",
            json={
                "file_name": file_name,
                "content_type": content_type,
                "file_size": len(audio),
            },
            headers={**self._headers(), "Content-Type": "application/json"},
        )
        upload_url = str(upload.get("upload_url") or "")
        object_key = str(upload.get("object_key") or "")
        if not upload_url or not object_key:
            raise ProviderError_("语音服务没有返回上传地址", body=upload)

        own_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(60, read=120), follow_redirects=True
        )
        try:
            response = await client.put(upload_url, content=audio, headers={"Content-Type": content_type})
            if response.is_error:
                self._raise_response(response)
        except httpx.HTTPError as exc:
            raise ProviderError_(f"参考音频上传失败：{exc}") from exc
        finally:
            if own_client:
                await client.aclose()

        registered = await self._request(
            "POST",
            "/audio/v1/assets",
            json={
                "object_key": object_key,
                "file_name": file_name,
                "content_type": content_type,
                "file_size": len(audio),
                "duration_ms": duration_ms,
            },
            headers={**self._headers(), "Content-Type": "application/json"},
        )
        asset = registered.get("asset")
        asset_id = str(asset.get("asset_id") or "") if isinstance(asset, dict) else ""
        if not asset_id:
            raise ProviderError_("参考音频登记失败：缺少 asset_id", body=registered)

        created = await self._request(
            "POST",
            "/audio/v1/voices",
            json={"asset_id": asset_id, "name": name[:64]},
            headers={
                **self._headers(idempotency=True),
                "Content-Type": "application/json",
            },
        )
        voice = created.get("voice")
        voice_id = str(voice.get("voice_id") or "") if isinstance(voice, dict) else ""
        if not voice_id:
            raise ProviderError_("自定义音色创建失败：缺少 voice_id", body=created)
        return CustomVoice(
            voice_id=voice_id,
            asset_id=asset_id,
            audio_url=str(voice.get("audio_url") or "") if isinstance(voice, dict) else "",
        )

    async def list_voices(self, kind: str = "preset") -> list[dict[str, Any]]:
        if kind not in {"preset", "custom"}:
            raise ProviderError_("音色类型只能是 preset 或 custom")
        payload = await self._request("GET", f"/audio/v1/voices?kind={kind}")
        items = payload.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    async def synthesize(
        self,
        *,
        voice_id: str,
        voice_source: str = "custom",
        text: str,
        speed: float = 1.0,
        emotion_description: str = "",
        timeout_s: float = 150,
        poll_interval_s: float = 3,
    ) -> SpeechResult:
        if voice_source not in {"preset", "custom"}:
            raise ProviderError_("语音生成只支持 preset 或 custom 音色")
        payload: dict[str, Any] = {
            "text": text[:2000],
            "language": "ZH",
            "voice": {"source": voice_source, "voice_id": voice_id},
            "speed": max(0.5, min(2.0, speed)),
            "auto_emotion": True,
            "emotion_strength": 0.8,
        }
        if emotion_description.strip():
            payload["emotion_description"] = emotion_description.strip()[:200]
        created = await self._request(
            "POST",
            "/audio/v1/speech/jobs",
            json=payload,
            headers={
                **self._headers(idempotency=True),
                "Content-Type": "application/json",
            },
        )
        task_id = str(created.get("task_id") or "")
        if not task_id:
            raise ProviderError_("语音任务提交失败：缺少 task_id", body=created)

        deadline = asyncio.get_running_loop().time() + timeout_s
        task: dict[str, Any] = {}
        while asyncio.get_running_loop().time() < deadline:
            queried = await self._request("GET", f"/audio/v1/speech/jobs/{task_id}")
            task = queried.get("task") if isinstance(queried.get("task"), dict) else {}
            status = str(task.get("status") or "")
            if status == "succeeded":
                break
            if status in {"failed", "cancelled"}:
                raise ProviderError_(
                    str(task.get("error_message") or "语音生成失败"),
                    code="speech_generation_failed",
                    body=task,
                )
            await asyncio.sleep(poll_interval_s)
        else:
            raise ProviderError_(
                f"语音生成超过 {int(timeout_s)} 秒，已停止等待",
                code="speech_generation_timeout",
            )

        output_url = str(task.get("output_url") or "")
        if not output_url:
            raise ProviderError_("语音任务成功但没有返回音频地址", body=task)
        own_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(60, read=120), follow_redirects=True
        )
        try:
            response = await client.get(output_url)
            if response.is_error:
                self._raise_response(response)
            audio = response.content
        except httpx.HTTPError as exc:
            raise ProviderError_(f"生成音频下载失败：{exc}") from exc
        finally:
            if own_client:
                await client.aclose()
        if not audio:
            raise ProviderError_("生成音频为空")
        return SpeechResult(
            task_id=task_id,
            audio=audio,
            output_url=output_url,
            point_cost=float(task.get("point_cost") or 0),
        )


__all__ = ["CompShareSpeech", "CustomVoice", "SpeechResult"]
