from unittest.mock import AsyncMock, patch

import pytest

from app.agent.llm import StreamEvent
from app.domain.services import script_writer_service as writer


def _script(dialogue_chars: int) -> str:
    return (
        "第1集 测试集\n"
        "第1场 日 内 房间\n"
        "林遥推门进屋。\n"
        "林遥：" + "我" * dialogue_chars
    )


class FakeStreamClient:
    def __init__(self, responses: list[str]) -> None:
        self.model = "deepseek-chat"
        self.responses = responses
        self.calls: list[dict] = []

    async def stream(self, messages, tools=None, **kwargs):  # type: ignore[no-untyped-def]
        index = len(self.calls)
        self.calls.append({"messages": messages, **kwargs})
        yield StreamEvent(kind="text", text=self.responses[min(index, len(self.responses) - 1)])
        yield StreamEvent(kind="done", finish_reason="stop")


@pytest.mark.asyncio
async def test_write_episode_streams_and_revises_the_previous_draft() -> None:
    client = FakeStreamClient([_script(30), _script(380)])
    with patch(
        "app.domain.services.agent_service._client_for",
        new=AsyncMock(return_value=client),
    ):
        text, warning = await writer.write_episode(
            object(),
            model="deepseek-chat",
            episode_no=1,
            total_episodes=40,
            target_duration_s=90,
            brief="项目故事约束",
            system_prompt="技能规范",
        )

    assert warning == ""
    assert writer.evaluate_script(text, 90)["ok"] is True
    assert len(client.calls) == 2
    assert client.calls[0]["timeout_s"] >= 120
    assert client.calls[0]["max_tokens"] == writer._script_max_tokens(90)
    retry_prompt = client.calls[1]["messages"][-1]["content"]
    assert "上一版完整正文" in retry_prompt
    assert _script(30) in retry_prompt


@pytest.mark.asyncio
async def test_write_episode_returns_closest_parseable_draft_for_revision() -> None:
    client = FakeStreamClient([_script(30), _script(650)])
    with patch(
        "app.domain.services.agent_service._client_for",
        new=AsyncMock(return_value=client),
    ):
        text, warning = await writer.write_episode(
            object(),
            model="deepseek-chat",
            episode_no=1,
            total_episodes=40,
            target_duration_s=90,
            brief="项目故事约束",
            system_prompt="技能规范",
        )

    assert text == _script(650)
    assert "预估 146 秒" in warning
    assert len(client.calls) == 2
