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


def test_duration_bounds_allow_sixty_to_one_hundred_ten_seconds_for_ninety_second_episode() -> None:
    assert writer.duration_bounds(90) == (60, 110)
    assert writer.quality_report_from_metrics(
        est_seconds=60,
        target_duration_s=90,
        scene_count=1,
        beat_count=1,
    )["ok"] is True
    assert writer.quality_report_from_metrics(
        est_seconds=110,
        target_duration_s=90,
        scene_count=1,
        beat_count=1,
    )["ok"] is True


class FakeStreamClient:
    def __init__(self, responses: list[str], *, model: str = "deepseek-chat") -> None:
        self.model = model
        self.responses = responses
        self.calls: list[dict] = []

    async def stream(self, messages, tools=None, **kwargs):  # type: ignore[no-untyped-def]
        index = len(self.calls)
        self.calls.append({"messages": messages, **kwargs})
        yield StreamEvent(kind="text", text=self.responses[min(index, len(self.responses) - 1)])
        yield StreamEvent(kind="done", finish_reason="stop")


@pytest.mark.asyncio
async def test_write_episode_streams_and_revises_the_previous_draft() -> None:
    client = FakeStreamClient([_script(250), _script(380)])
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
    assert client.calls[1]["max_tokens"] == writer._revision_max_tokens(90)
    assert client.calls[0]["max_tokens"] < 3000
    assert client.calls[1]["max_tokens"] < client.calls[0]["max_tokens"]
    assert client.calls[1]["temperature"] == 0.1
    retry_prompt = client.calls[1]["messages"][-1]["content"]
    assert "待修订正文" in retry_prompt
    assert "2~3 场" in retry_prompt
    assert "90~94 秒" in retry_prompt
    assert "整份输出控制在" in retry_prompt
    assert "不得贴着下限" in retry_prompt
    assert _script(250) in retry_prompt
    assert client.calls[1]["messages"][0]["content"] == writer._revision_system_prompt(expand=True)
    assert "不得删除或缩短" in retry_prompt
    assert "项目故事约束" not in client.calls[0]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_write_episode_rejects_draft_outside_duration_gate() -> None:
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

    assert text == ""
    assert "预估 146 秒" in warning
    assert "拒绝落库" in warning
    assert len(client.calls) == 3


@pytest.mark.asyncio
async def test_write_episode_can_limit_queue_retry_to_two_versions() -> None:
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
            max_versions=2,
        )

    assert text == ""
    assert "2 版均未通过" in warning
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_write_episode_rejects_extremely_overlong_draft() -> None:
    client = FakeStreamClient([_script(1200), ""])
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

    assert text == ""
    assert "未通过时长门禁" in warning
    retry_prompt = client.calls[1]["messages"][-1]["content"]
    assert "上一版作废" in retry_prompt
    assert "只根据分集大纲从零重写" in retry_prompt
    assert _script(1200) not in retry_prompt


@pytest.mark.asyncio
async def test_write_episode_disables_thinking_only_for_spark() -> None:
    spark = FakeStreamClient([_script(380)], model="spark-x2.6")
    with patch(
        "app.domain.services.agent_service._client_for",
        new=AsyncMock(return_value=spark),
    ):
        text, warning = await writer.write_episode(
            object(),
            model="spark-x2.6",
            episode_no=1,
            total_episodes=40,
            target_duration_s=90,
            brief="项目故事约束",
            system_prompt="技能规范",
        )

    assert text
    assert warning == ""
    assert spark.calls[0]["extra_body"] == {"thinking": {"type": "disabled"}}

    deepseek = FakeStreamClient([_script(380)])
    with patch(
        "app.domain.services.agent_service._client_for",
        new=AsyncMock(return_value=deepseek),
    ):
        await writer.write_episode(
            object(),
            model="deepseek-chat",
            episode_no=1,
            total_episodes=40,
            target_duration_s=90,
            brief="项目故事约束",
            system_prompt="技能规范",
        )

    assert deepseek.calls[0]["extra_body"] is None
