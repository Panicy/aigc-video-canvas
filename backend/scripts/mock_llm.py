"""本地 LLM 桩：OpenAI 兼容的 /v1/chat/completions，按轮次返回预设 tool_calls。

存在的意义：**没有真实 key 也要能验证 Agent 循环**。
真 key 只能证明"模型会说话"，桩能证明"我们的循环、工具分发、落库、SSE 都对"。

启动：
    uv run uvicorn scripts.mock_llm:app --port 8765
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="mock-llm")

REQUESTS: list[dict[str, Any]] = []


def _sse(obj: dict[str, Any]) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _text_chunk(text: str) -> dict[str, Any]:
    return {"choices": [{"delta": {"content": text}, "finish_reason": None}]}


def _call_chunk(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(args, ensure_ascii=False),
                            },
                        }
                    ]
                },
                "finish_reason": None,
            }
        ]
    }


def _finish(reason: str) -> dict[str, Any]:
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def _tool_payloads(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in messages:
        if m.get("role") != "tool":
            continue
        try:
            out.append(json.loads(m.get("content") or "{}"))
        except json.JSONDecodeError:
            out.append({})
    return out


def _scene_id(tools: list[dict[str, Any]]) -> str:
    """从 upsert_episode 的返回里挖出 scene_id，喂给 upsert_segment。"""
    for t in reversed(tools):
        for item in t.get("scene_ids") or []:
            if item.get("scene_no") == 1:
                return str(item["id"])
        ep = t.get("episode") or {}
        for sc in ep.get("scenes") or []:
            if isinstance(sc, dict) and sc.get("id"):
                return str(sc["id"])
    return ""


EPISODE: dict[str, Any] = {
    "episode_no": 1,
    "title": "回魂",
    "logline": "林渊回魂三日，要查清自己怎么死的。",
    "target_duration_s": 90,
    "scenes": [
        {
            "scene_no": 1,
            "location": "堂屋",
            "time_of_day": "夜",
            "int_ext": "内景",
            "dramatic_goal": "赵敏逼林渊交出解契书",
            "power_geometry": "赵敏居高台俯视，林渊在堂下仰视",
            "characters": ["林渊", "赵敏"],
            "beats": [
                {
                    "beat_no": 1,
                    "kind": "action",
                    "characters": ["林渊"],
                    "action": "林渊蜷在土炕边，指节捏紧",
                    "tone": "隐忍",
                    "est_seconds": 2.5,
                },
                {
                    "beat_no": 2,
                    "kind": "dialogue",
                    "characters": ["赵敏"],
                    "dialogue": "你考的工作，现在是我的了。",
                    "tone": "宣判·一字一顿",
                    "est_seconds": 3.0,
                },
                {
                    "beat_no": 3,
                    "kind": "emotion",
                    "characters": ["林渊"],
                    "action": "指腹泛白，血从掌心渗进袖口",
                    "tone": "压住的怒",
                    "est_seconds": 2.0,
                },
                {
                    "beat_no": 4,
                    "kind": "action",
                    "characters": ["林渊", "赵敏"],
                    "action": "林渊撑炕站起，抬头直视高台",
                    "tone": "反扑前的静",
                    "est_seconds": 2.5,
                },
            ],
        }
    ],
}


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {"ok": True, "requests": len(REQUESTS)}


@app.get("/debug/requests")
async def debug_requests() -> dict[str, Any]:
    """自测用：看桩到底收到了什么 messages（验证 system prompt 是否含技能地图）。"""
    return {"total": len(REQUESTS), "items": REQUESTS[-3:]}


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Any:
    body = await request.json()
    messages = body.get("messages") or []
    tools = _tool_payloads(messages)
    REQUESTS.append(
        {
            "n_messages": len(messages),
            "n_tools": len(tools),
            "system_head": (messages[0].get("content") or "")[:600] if messages else "",
            "last_user": next(
                (m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""
            ),
        }
    )

    round_no = len(tools)
    if round_no == 0:
        call_id, name, args = "call_enum", "get_camera_enums", {}
    elif round_no == 1:
        call_id, name, args = "call_ep", "upsert_episode", {"episode": EPISODE}
    elif round_no == 2:
        sid = _scene_id(tools)
        if not sid:
            # 拿不到 scene_id 就退回读分镜，避免桩自己崩
            call_id, name, args = "call_seg", "list_segments", {}
        else:
            call_id, name, args = (
                "call_seg",
                "upsert_segment",
                {
                    "segment": {
                        "scene_id": sid,
                        "segment_no": 1,
                        "beat_start": 1,
                        "beat_end": 4,
                        "target_duration_s": 9,
                        "shots": [
                            {
                                "shot_no": 1,
                                "beat_start": 1,
                                "beat_end": 2,
                                "duration_s": 3,
                                "shot_size": "中景",
                                "camera_view": "斜角30-60°",
                                "camera_move": "固定",
                                "anchor_character": "林渊",
                                "action": "林渊蜷在土炕边，指节捏紧",
                                "sound": "雨砸瓦顶",
                                "light": "油灯偏左，冷调",
                            },
                            {
                                "shot_no": 2,
                                "beat_start": 2,
                                "beat_end": 3,
                                "duration_s": 3,
                                "shot_size": "近景",
                                "camera_view": "正面0°",
                                "camera_move": "跟拍跟镜",
                                "anchor_character": "赵敏",
                                "action": "赵敏站在高台俯视",
                                "dialogue": "你考的工作，现在是我的了。",
                                "tone": "宣判·一字一顿",
                            },
                            {
                                "shot_no": 3,
                                "beat_start": 3,
                                "beat_end": 4,
                                "duration_s": 3,
                                "shot_size": "特写",
                                "camera_view": "侧面90°",
                                "camera_move": "急速推镜",
                                "anchor_character": "林渊",
                                "action": "指腹泛白，血渗进袖口",
                                "light": "冷调，逆光",
                            },
                        ],
                    }
                },
            )
    else:
        call_id, name, args = "", "", {}

    if body.get("stream"):
        async def gen():
            if not name:
                for piece in ["第 1 集《回魂》已落库：", "1 场 4 节拍，", "切成 1 段 3 镜。"]:
                    yield _sse(_text_chunk(piece))
                yield _sse(_finish("stop"))
            else:
                yield _sse(_call_chunk(call_id, name, args))
                yield _sse(_finish("tool_calls"))
            yield _sse(
                {"usage": {"prompt_tokens": 1200, "completion_tokens": 80, "total_tokens": 1280}}
            )
            yield "data: [DONE]\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    # 非流式，给脚本单测用
    if not name:
        msg = {"role": "assistant", "content": "第 1 集《回魂》已落库：1 场 4 节拍，切成 1 段 3 镜。"}
        finish = "stop"
    else:
        msg = {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                }
            ],
        }
        finish = "tool_calls"
    return JSONResponse(
        {
            "id": "mock",
            "object": "chat.completion",
            "model": body.get("model") or "mock",
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 80, "total_tokens": 1280},
        }
    )
