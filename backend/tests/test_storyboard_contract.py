from types import SimpleNamespace

from app.domain.services.storyboard_writer_service import (
    H3_DURATIONS,
    MAX_SKILL_BRIEF_CHARS,
    MAX_OUTPUT_TOKENS,
    _json_object,
    build_skill_brief,
    _duration_plan,
    _route_panel_minimum,
    _scene_route,
    _validate_blackout_shots,
)
from app.domain.services.storyboard_service import _storyboard_video_safe
import pytest


def test_duration_plan_uses_only_h3_durations_and_stays_close() -> None:
    assert H3_DURATIONS == tuple(range(4, 16))
    for source in (5, 11, 24, 30, 90):
        plan = _duration_plan(source)
        assert plan
        assert all(value in H3_DURATIONS for value in plan)
        assert abs(sum(plan) - source) <= max(2, round(source * 0.1))


def test_storyboard_agent_has_bounded_context_and_output() -> None:
    assert MAX_SKILL_BRIEF_CHARS <= 8000
    assert MAX_OUTPUT_TOKENS <= 7000
    brief = build_skill_brief("drama")
    assert len(brief) <= MAX_SKILL_BRIEF_CHARS
    assert "## 四、工作流程" in brief
    assert "## 六、高频铁律速查" in brief
    assert "## 七、故事板图" in brief


def test_storyboard_json_repairs_missing_member_and_array_commas() -> None:
    value = _json_object(
        '{"scene_plan":{"axis":"左到右"} '
        '"segments":[{"shots":[{"beat_start":1} {"beat_start":2}]}]}'
    )
    assert value["scene_plan"]["axis"] == "左到右"
    assert [item["beat_start"] for item in value["segments"][0]["shots"]] == [1, 2]


def test_storyboard_json_does_not_hide_non_delimiter_damage() -> None:
    with pytest.raises(ValueError, match="JSON 输出语法错误"):
        _json_object('{"segments":[{"action":"他说"坏了"}]}')


def test_scene_route_selects_drama_combat_and_fantasy_contracts() -> None:
    beat = lambda text: SimpleNamespace(action=text, stage_note="", dialogue="")  # noqa: E731
    assert _scene_route([beat("她推开门，停在桌边")]) == "drama"
    assert _scene_route([beat("她失重坠落，伸手去抓栏杆")]) == "drama"
    assert _scene_route([beat("两人在楼梯口交手格挡")]) == "combat"
    assert _scene_route([beat("他结印召出剑阵，灵力爆开")]) == "fantasy_combat"
    assert _route_panel_minimum("drama") == 4
    assert _route_panel_minimum("combat") == 6
    assert _route_panel_minimum("fantasy_combat") == 8


def test_blackout_must_be_short_final_cue_without_visible_events_afterward() -> None:
    with pytest.raises(ValueError, match="最后 0.1~0.6 秒"):
        _validate_blackout_shots(
            [{"shot_no": 1, "action": "画面急速暗转至全黑，灰尘扬起。"}], 2
        )

    _validate_blackout_shots(
        [
            {
                "shot_no": 1,
                "action": "林遥与账本继续下坠，最后0.3秒切入黑场，闷响落在黑场上。",
            }
        ],
        2,
    )


def test_blackout_storyboard_stays_previs_only() -> None:
    assert _storyboard_video_safe("四格展示起势、过程、反应和出口。")
    assert not _storyboard_video_safe("第四格：底部黑暗吞没一切。")
