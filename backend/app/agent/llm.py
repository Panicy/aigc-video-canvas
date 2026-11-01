"""LLM 接入（OpenAI 兼容协议）。

只做三件事：把消息发出去、把 SSE 增量解出来、把错误翻译成人话。
选 OpenAI 兼容而不是绑死某一家，是因为 DeepSeek / 月之暗面 / Ollama / vLLM
都是这个协议 —— 换模型只改 base_url 和 model 两个字段。

**工具调用的增量拼接是这个文件里最容易写错的地方**：
OpenAI 流式返回中，`id` 和 `function.name` 只在第一个 chunk 出现，
后续 chunk 只带 `arguments` 的片段。所以必须按 `index` 累积，
否则会得到一堆无名工具或残缺 JSON。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.errors import AppError
from app.logging import get_logger
from app.utils.ids import new_id

log = get_logger(__name__)

StreamKind = Literal["text", "tool_call", "done", "usage", "error"]

# 本机 / 内网地址不走系统代理。开发机上常配着 HTTP_PROXY（公司网关、抓包工具），
# 不排除的话连本机 Ollama / mock 都会被打到代理上变成 502 —— 排查起来极冤。
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def _is_local(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").strip()
    if host in _LOCAL_HOSTS:
        return True
    return host.startswith(("10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19."))


@dataclass(slots=True)
class ToolCall:
    id: str = ""
    name: str = ""
    arguments: str = ""

    def parsed_args(self) -> dict[str, Any]:
        """容错解析。模型偶尔会给出空串或带尾逗号的 JSON。"""
        raw = (self.arguments or "").strip()
        if not raw:
            return {}
        try:
            out = json.loads(raw)
            return out if isinstance(out, dict) else {"value": out}
        except json.JSONDecodeError:
            # 常见退化：截断的 JSON。尽力补一个闭合括号
            for suffix in ("}", "}}", '"}}'):
                try:
                    out = json.loads(raw + suffix)
                    if isinstance(out, dict):
                        log.warning("工具参数 JSON 不完整，已补 `%s` 修复", suffix)
                        return out
                except json.JSONDecodeError:
                    continue
            log.warning("工具参数不是合法 JSON：%s", raw[:200])
            return {"_raw": raw}

    def to_message(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments or "{}"},
        }


@dataclass(slots=True)
class StreamEvent:
    kind: StreamKind
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    error: str = ""


@dataclass(slots=True)
class ChatResult:
    content: str
    tool_calls: list[ToolCall]
    finish_reason: str
    usage: dict[str, Any]


class ToolCallAccumulator:
    """按 index 累积流式 tool_calls。独立成类是为了能单测。"""

    def __init__(self) -> None:
        self._by_index: dict[int, ToolCall] = {}

    def feed(self, deltas: list[dict[str, Any]]) -> None:
        for d in deltas or []:
            idx = int(d.get("index") or 0)
            call = self._by_index.get(idx)
            if call is None:
                call = ToolCall()
                self._by_index[idx] = call
            fn = d.get("function") or {}
            if d.get("id"):
                call.id = str(d["id"])
            if fn.get("name"):
                call.name = str(fn["name"])
            if fn.get("arguments"):
                call.arguments += str(fn["arguments"])

    def result(self) -> list[ToolCall]:
        # 补齐空 id（有些兼容实现不回 id），否则回传 messages 时会被拒
        out: list[ToolCall] = []
        for i, call in sorted(self._by_index.items()):
            if not call.id:
                call.id = f"call_{i}"
            if call.name:
                out.append(call)
        return out

    def __bool__(self) -> bool:
        return bool(self._by_index)


def parse_sse_line(line: str) -> dict[str, Any] | None:
    """`data: {...}` → dict。`[DONE]` 与心跳注释返回 None。"""
    line = line.strip()
    if not line or line.startswith(":"):
        return None
    if not line.startswith("data:"):
        return None
    payload = line[5:].strip()
    if not payload or payload == "[DONE]":
        return None
    try:
        obj = json.loads(payload)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


class LLMClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_s: int = 120,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s

    @property
    def chat_url(self) -> str:
        # base_url 约定：只到「版本目录」或主机根，不要带 /chat/completions。
        # 兼容三种写法：
        #   https://api.deepseek.com        → .../v1/chat/completions   （DeepSeek 风格，无版本）
        #   https://x.example.com/v1         → .../v1/chat/completions
        #   https://maas-api.../v2           → .../v2/chat/completions   （讯飞 MaaS 风格，带版本）
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        if re.search(r"/v\d+$", base):
            return f"{base}/chat/completions"
        return f"{base}/v1/chat/completions"

    @property
    def trust_env(self) -> bool:
        return not _is_local(self.base_url)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }

    def _payload(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        *,
        stream: bool,
        temperature: float,
        max_tokens: int | None,
        extra_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "temperature": temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if max_tokens:
            body["max_tokens"] = max_tokens
        if stream:
            # 让上游把用量带在最后一个 chunk 里，用于统计消耗
            body["stream_options"] = {"include_usage": True}
        if extra_body:
            body.update(extra_body)
        return body

    def _raise_for_status(self, status: int, body: str) -> None:
        snippet = body[:400]
        if status == 401:
            raise AppError(
                "LLM 鉴权失败（401），Key 无效或已过期",
                code="llm_unauthorized",
                http_status=503,
                detail={"status": status},
                hint="到「管理后台 → 供应商 → DeepSeek」重新填 Key",
            )
        if status == 402 or status == 429:
            raise AppError(
                f"LLM 限流或额度不足（{status}）",
                code="llm_rate_limited",
                http_status=503,
                detail={"status": status, "body": snippet},
                hint="稍等再试，或换一个 key",
            )
        if status == 404:
            raise AppError(
                f"LLM 接口不存在（404）：检查 base_url 与模型名 `{self.model}`",
                code="llm_not_found",
                http_status=503,
                detail={"base_url": self.base_url, "body": snippet},
                hint="base_url 一般填 https://api.deepseek.com，不要带 /chat/completions",
            )
        raise AppError(
            f"LLM 调用失败（{status}）",
            code="llm_error",
            http_status=503,
            detail={"status": status, "body": snippet},
        )

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.4,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
        label: str = "llm",
        extra_body: dict[str, Any] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        from app.domain.services import activity_log

        start = time.monotonic()
        run_id = new_id()
        input_chars = sum(len(str(message.get("content") or "")) for message in messages)
        # httpx 的流式 timeout 是“相邻数据块最大静默时间”，不是整次生成总时长。
        # 长正文只要模型持续吐增量，就不会像非流式请求那样在总时长到点后被砍掉。
        limit = timeout_s or self.timeout_s
        activity_log.record(
            "llm",
            label,
            f"开始（流式）· {len(messages)} 条消息 · 输入约 {input_chars} 字",
            status="pending",
            meta={
                "model": self.model,
                "run_id": run_id,
                "event_kind": "start",
                "stream": True,
                "message_count": len(messages),
                "input_chars": input_chars,
                "available_tools": len(tools or []),
                "temperature": temperature,
                "max_tokens": max_tokens,
                "timeout_s": limit,
            },
        )
        acc = ToolCallAccumulator()
        usage: dict[str, Any] = {}
        finish = ""
        output_chars = 0

        payload = self._payload(
            messages,
            tools,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
            extra_body=extra_body,
        )
        try:
            async with httpx.AsyncClient(timeout=limit, trust_env=self.trust_env) as client:
                async with client.stream(
                    "POST", self.chat_url, headers=self._headers(), json=payload
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", "replace")
                        self._raise_for_status(resp.status_code, body)

                    async for line in resp.aiter_lines():
                        obj = parse_sse_line(line)
                        if obj is None:
                            continue
                        if obj.get("usage"):
                            usage = obj["usage"]
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            text = str(delta["content"])
                            output_chars += len(text)
                            yield StreamEvent(kind="text", text=text)
                        if delta.get("tool_calls"):
                            acc.feed(delta["tool_calls"])
                        if choice.get("finish_reason"):
                            finish = str(choice["finish_reason"])
        except httpx.TimeoutException as exc:
            activity_log.record(
                "llm",
                label,
                f"流式静默超时（{limit}s）",
                status="fail",
                meta={
                    "model": self.model,
                    "run_id": run_id,
                    "event_kind": "fail",
                    "stream": True,
                    "duration_s": round(time.monotonic() - start, 2),
                    "timeout_s": limit,
                    "input_chars": input_chars,
                    "output_chars": output_chars,
                    "error_code": "llm_timeout",
                },
            )
            raise AppError(
                f"LLM 流式静默超时（{limit}s）",
                code="llm_timeout",
                http_status=504,
                hint="模型长时间没有返回任何增量；可重试本集或切换其他已配置模型",
            ) from exc
        except httpx.HTTPError as exc:
            activity_log.record(
                "llm",
                label,
                f"网络错误：{exc}",
                status="fail",
                meta={
                    "model": self.model,
                    "run_id": run_id,
                    "event_kind": "fail",
                    "stream": True,
                    "duration_s": round(time.monotonic() - start, 2),
                    "input_chars": input_chars,
                    "output_chars": output_chars,
                    "error_code": "llm_unreachable",
                },
            )
            raise AppError(
                f"LLM 网络错误：{exc}",
                code="llm_unreachable",
                http_status=503,
                detail={"base_url": self.base_url},
            ) from exc

        calls = acc.result()
        if calls:
            yield StreamEvent(kind="tool_call", tool_calls=calls, finish_reason=finish)
        if usage:
            yield StreamEvent(kind="usage", usage=usage)
        yield StreamEvent(kind="done", finish_reason=finish, tool_calls=calls)
        activity_log.record(
            "llm",
            label,
            f"完成（流式）· {time.monotonic() - start:.1f}s · 输出 {output_chars} 字 · {len(calls)} 个工具",
            status="ok",
            meta={
                "model": self.model,
                "run_id": run_id,
                "event_kind": "finish",
                "stream": True,
                "duration_s": round(time.monotonic() - start, 2),
                "input_chars": input_chars,
                "output_chars": output_chars,
                "finish_reason": finish,
                "tool_calls": len(calls),
                "usage": usage,
            },
        )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.4,
        timeout_s: float | None = None,
        label: str = "llm",
    ) -> ChatResult:
        """非流式。脚本自测与"只要结果"的场景用它，写起来简单。

        `timeout_s` 可按次放宽：长文生成（设定图提示词那种 2000 字的）
        在默认 120s 下经常被砍，调用方要自己指定一个够用的值。

        `label` 用于运行日志里标识这次调用的用途（如「设定图提示词」「智能体」）。
        """
        from app.domain.services import activity_log

        start = time.monotonic()
        run_id = new_id()
        input_chars = sum(len(str(message.get("content") or "")) for message in messages)
        limit = timeout_s or self.timeout_s
        activity_log.record(
            "llm",
            label,
            f"开始 · {len(messages)} 条消息 · 输入约 {input_chars} 字",
            status="pending",
            meta={
                "model": self.model,
                "run_id": run_id,
                "event_kind": "start",
                "stream": False,
                "message_count": len(messages),
                "input_chars": input_chars,
                "available_tools": len(tools or []),
                "temperature": temperature,
                "timeout_s": limit,
            },
        )
        payload = self._payload(
            messages, tools, stream=False, temperature=temperature, max_tokens=None
        )
        try:
            async with httpx.AsyncClient(timeout=limit, trust_env=self.trust_env) as client:
                resp = await client.post(self.chat_url, headers=self._headers(), json=payload)
                if resp.status_code != 200:
                    self._raise_for_status(resp.status_code, resp.text)
                data = resp.json()
        except httpx.TimeoutException as exc:
            activity_log.record(
                "llm",
                label,
                f"超时（{limit}s）",
                status="fail",
                meta={
                    "model": self.model,
                    "run_id": run_id,
                    "event_kind": "fail",
                    "stream": False,
                    "duration_s": round(time.monotonic() - start, 2),
                    "timeout_s": limit,
                    "input_chars": input_chars,
                    "error_code": "llm_timeout",
                },
            )
            raise AppError(
                f"LLM 超时（{limit}s）", code="llm_timeout", http_status=504
            ) from exc
        except httpx.HTTPError as exc:
            activity_log.record(
                "llm",
                label,
                f"网络错误：{exc}",
                status="fail",
                meta={
                    "model": self.model,
                    "run_id": run_id,
                    "event_kind": "fail",
                    "stream": False,
                    "duration_s": round(time.monotonic() - start, 2),
                    "input_chars": input_chars,
                    "error_code": "llm_unreachable",
                },
            )
            raise AppError(
                f"LLM 网络错误：{exc}", code="llm_unreachable", http_status=503
            ) from exc
        except AppError as exc:
            activity_log.record(
                "llm",
                label,
                exc.message,
                status="fail",
                meta={
                    "model": self.model,
                    "run_id": run_id,
                    "event_kind": "fail",
                    "stream": False,
                    "duration_s": round(time.monotonic() - start, 2),
                    "input_chars": input_chars,
                    "error_code": exc.code,
                    "hint": exc.hint,
                },
            )
            raise

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls: list[ToolCall] = []
        for i, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"call_{i}"),
                    name=str(fn.get("name") or ""),
                    arguments=str(fn.get("arguments") or ""),
                )
            )
        elapsed = time.monotonic() - start
        usage = data.get("usage") or {}
        tokens = usage.get("total_tokens")
        output_chars = len(str(msg.get("content") or ""))
        activity_log.record(
            "llm",
            label,
            (
                f"完成 · {elapsed:.1f}s · 输出 {output_chars} 字 · {len(calls)} 个工具"
                + (f" · {tokens} tokens" if tokens else "")
            ),
            status="ok",
            meta={
                "model": self.model,
                "run_id": run_id,
                "event_kind": "finish",
                "stream": False,
                "duration_s": round(elapsed, 2),
                "input_chars": input_chars,
                "output_chars": output_chars,
                "finish_reason": choice.get("finish_reason"),
                "tool_calls": len(calls),
                "usage": usage,
            },
        )
        return ChatResult(
            content=str(msg.get("content") or ""),
            tool_calls=calls,
            finish_reason=str(choice.get("finish_reason") or ""),
            usage=data.get("usage") or {},
        )
