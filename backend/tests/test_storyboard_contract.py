from types import SimpleNamespace

from app.domain.services.storyboard_writer_service import (
    H3_DURATIONS,
    MAX_SKILL_BRIEF_CHARS,
    MAX_OUTPUT_TOKENS,
    _close_truncated_json,
    bind_storyboard_scene_asset,
    _json_object,
    _panel_shot_ref,
    build_skill_brief,
    _duration_plan,
    _route_panel_minimum,
    _scene_route,
    _source_payload,
    _validate_and_normalize,
    _validate_blackout_shots,
)
from app.domain.services.storyboard_service import (
    _normalize_stage_layout,
    _repair_storyboard_value,
    _scene_anchor_key,
    _scene_asset_key,
    _scene_space_label,
    _storyboard_video_safe,
)
from app.domain.services.script_service import subject_target_anchor_map
from app.domain.services.subject_prompt_service import subject_id
import pytest


def test_duration_plan_uses_only_h3_durations_and_stays_close() -> None:
    assert H3_DURATIONS == tuple(range(4, 16))
    for source in (5, 11, 24, 30, 90):
        plan = _duration_plan(source)
        assert plan
        assert all(value in H3_DURATIONS for value in plan)
        assert abs(sum(plan) - source) <= max(2, round(source * 0.1))


def test_storyboard_agent_has_bounded_context_and_output() -> None:
    assert MAX_SKILL_BRIEF_CHARS <= 3200
    assert MAX_OUTPUT_TOKENS is None
    brief = build_skill_brief("drama")
    assert len(brief) <= MAX_SKILL_BRIEF_CHARS
    assert "## 四、工作流程" in brief
    assert "## 六、高频铁律速查" in brief
    assert "## 七、故事板图" in brief


def test_storyboard_lists_authored_scene_and_keeps_parent_as_metadata() -> None:
    scene = SimpleNamespace(
        asset_location="公司办公区",
        asset_zone="体验厅",
        location="公司体验厅",
    )
    assert _scene_asset_key(scene) == "公司体验厅"
    assert _scene_anchor_key(scene) == "公司办公区"
    assert _scene_space_label(scene) == "公司体验厅（所属空间 公司办公区）"


def test_stable_scene_target_recovers_legacy_name_based_anchor() -> None:
    anchors = {
        "characters": [],
        "scenes": [{"location": "公司办公区", "anchor": "@SCN-001"}],
        "scene_views": [
            {"location": "公司体验厅", "anchor": "@SCN-001-V01"},
        ],
        "props": [],
    }

    mapping = subject_target_anchor_map(anchors)

    assert mapping[subject_id("scene", "公司办公区")] == "@SCN-001"
    assert mapping[subject_id("scene", "公司体验厅")] == "@SCN-001-V01"


def test_storyboard_source_includes_scene_asset_contract() -> None:
    project = SimpleNamespace(name="项目", story_summary="故事", locks_json={})
    episode = SimpleNamespace(episode_no=1, title="标题", logline="梗概")
    scene = SimpleNamespace(
        scene_no=1,
        location="公司体验厅",
        asset_location="公司办公区",
        asset_zone="体验厅",
        asset_description="入口在南侧，牌桌位于中央。",
        time_of_day="日",
        int_ext="内景",
        dramatic_goal="立规则",
        power_geometry="段成居主位",
        characters_json=["段成"],
        bg_anchor_json=[],
    )
    beat = SimpleNamespace(
        beat_no=1,
        kind="action",
        characters_json=["段成"],
        dialogue="",
        action="段成走到牌桌边。",
        stage_note="",
        tone="",
        est_seconds=4,
    )
    source = _source_payload(project, episode, scene, [beat])
    assert '"location":"公司体验厅"' in source
    assert '"asset_location":"公司办公区"' in source
    assert '"asset_zone":"体验厅"' in source
    assert '"asset_description":"入口在南侧，牌桌位于中央。"' in source


def test_storyboard_scene_refs_are_bound_to_current_canonical_asset() -> None:
    storyboard = bind_storyboard_scene_asset(
        {
            "layout": "2×2",
            "panels": [
                {
                    "panel_id": "段1-P1",
                    "phase": "起始",
                    "camera": "中景·平视·固定",
                    "description": "段成站在牌桌北侧。",
                    "blocking_and_gaze": "看向门边。",
                    "asset_refs": ["图CHR-段成", "图SCN-牌桌北侧", "图SCN-规则卡"],
                }
            ],
        },
        "图SCN-公司办公区",
    )
    refs = storyboard["panels"][0]["asset_refs"]
    assert refs == ["图CHR-段成", "图SCN-公司办公区"]
    assert "图SCN-牌桌北侧" not in storyboard["clean_grid_prompt"]
    assert "图SCN-公司办公区" in storyboard["clean_grid_prompt"]


def test_storyboard_repair_covers_every_formal_shot_without_changing_shots() -> None:
    shots = [
        SimpleNamespace(
            shot_no=index,
            shot_size="中景",
            camera_view="平视",
            camera_move="固定",
            anchor_character=f"角色{index}",
            state_before=f"镜头{index}起态",
            state_after=f"镜头{index}终态",
            action=f"镜头{index}动作",
            expression=f"镜头{index}反应",
            light="右侧窗光",
        )
        for index in range(1, 5)
    ]
    segment = SimpleNamespace(
        segment_no=1,
        shots=shots,
        seven_seg_json={
            "axis": "牌桌关系轴",
            "storyboard": {
                "layout": "2×2",
                "panels": [
                    {"shot_no": 1, "phase": "起始"},
                    {"shot_no": 1, "phase": "过程"},
                    {"shot_no": 2, "phase": "反应"},
                    {"shot_no": 2, "phase": "出口"},
                ],
            },
        },
    )
    scene = SimpleNamespace(asset_location="周记茶室", location="茶室门厅")

    repaired = _repair_storyboard_value(segment, scene)

    assert [item["shot_no"] for item in repaired["panels"]] == [1, 2, 3, 4]
    assert [item["phase"] for item in repaired["panels"]] == ["起始", "过程", "反应", "出口"]
    assert all("图SCN-周记茶室" in item["asset_refs"] for item in repaired["panels"])
    assert "镜头4动作" in repaired["panels"][-1]["description"]
    assert repaired["panel_count"] == 4
    assert "CLEAN_GRID" in repaired["clean_grid_prompt"]


def test_director_stage_layout_normalizes_positions_and_shot_camera() -> None:
    layout = _normalize_stage_layout(
        {
            "scene_label": "公司体验厅",
            "zone_label": "麻将体验区",
            "fixed_anchors": [{"anchor": "door", "label": "入口", "x": -10, "y": 50}],
            "props": [{"anchor": "table", "label": "麻将桌", "x": 50, "y": 50}],
            "shots": [
                {
                    "shot_no": 1,
                    "characters": [{"anchor": "a", "label": "罗桂香", "x": 25, "y": 25}],
                    "camera": {
                        "anchor": "camera-1",
                        "label": "镜 1",
                        "x": 80,
                        "y": 80,
                        "camera_side": "主轴A侧",
                    },
                }
            ],
        }
    )

    assert layout["fixed_anchors"][0]["x"] == 4.0
    assert layout["shots"][0]["characters"][0]["position_label"] == "西北侧"
    assert layout["shots"][0]["camera"]["position_label"] == "东南侧"
    assert layout["shots"][0]["camera"]["camera_side"] == "主轴A侧"


def test_storyboard_json_repairs_missing_member_and_array_commas() -> None:
    value = _json_object(
        '{"scene_plan":{"axis":"左到右"} '
        '"segments":[{"shots":[{"beat_start":1} {"beat_start":2}]}]}'
    )
    assert value["scene_plan"]["axis"] == "左到右"
    assert [item["beat_start"] for item in value["segments"][0]["shots"]] == [1, 2]


def test_storyboard_json_repairs_panel_array_closed_with_object_brace() -> None:
    value = _json_object(
        '{"segments":[{"storyboard":{"panels":['
        '{"phase":"出口","asset_refs":["图CHR-段成"]}}'
        ',"entrance_frame":{"axis":"左右"}}}]}'
    )
    board = value["segments"][0]["storyboard"]
    assert board["panels"][0]["phase"] == "出口"
    assert board["entrance_frame"]["axis"] == "左右"


def test_storyboard_json_repairs_missing_segment_closer_at_document_tail() -> None:
    value = _json_object(
        '{"segments":[{"storyboard":{"exit_frame":{'
        '"axis":"麻将桌与门边之间。",'
        '"unfinished_action":"段成话未说完，规则争议悬而未决。"'
        '}}]}'
    )
    exit_frame = value["segments"][0]["storyboard"]["exit_frame"]
    assert exit_frame["axis"] == "麻将桌与门边之间。"
    assert exit_frame["unfinished_action"].startswith("段成话未说完")


def test_storyboard_panel_global_shot_number_is_mapped_to_segment_local_number() -> None:
    assert _panel_shot_ref(2, shot_count=3, shot_offset=4) == 2
    assert _panel_shot_ref(5, shot_count=3, shot_offset=4) == 1
    assert _panel_shot_ref(8, shot_count=3, shot_offset=4) == 0


def test_storyboard_json_does_not_hide_non_delimiter_damage() -> None:
    with pytest.raises(ValueError, match="JSON 输出语法错误"):
        _json_object('{"segments":[{"action":"他说"坏了"}]}')


def test_storyboard_can_close_only_structurally_complete_truncated_json() -> None:
    closed, count = _close_truncated_json(
        '{"segments":[{"storyboard":{"exit_frame":{"axis":"左右"}}}'
    )
    assert count == 2
    assert _json_object(closed)["segments"][0]["storyboard"]["exit_frame"]["axis"] == "左右"

    unchanged, count = _close_truncated_json('{"segments":[{"action":"还没说完')
    assert count == 0
    assert unchanged.endswith("还没说完")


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


def test_storyboard_engineering_fields_are_compiled_locally() -> None:
    frame = {
        "characters": "甲站在桌左侧",
        "hands": "右手按住桌面",
        "props": "杯子在桌中央",
        "light": "右侧窗光",
        "axis": "甲与桌面轴线",
        "unfinished_action": "甲正要抬手",
    }
    value = {
        "scene_plan": {},
        "segments": [
            {
                "shots": [
                    {
                        "beat_start": 1,
                        "beat_end": 1,
                        "duration_s": 4,
                        "shot_size": "中景",
                        "camera_view": "斜角30-60°",
                        "camera_move": "固定",
                        "camera_position": "摄影机位于桌面东南侧，朝向甲与杯子",
                        "camera_side": "主轴A侧",
                        "screen_direction": "甲由画面左侧看向右侧杯子",
                        "background_anchor": "甲身后固定可见右侧窗框",
                        "anchor_character": "甲",
                        "narrative_function": "建立决定",
                        "action": "甲按住杯子后抬眼。",
                        "expression": "眼睑微收，呼吸放慢。",
                        "state_before": "低头",
                        "state_after": "抬眼",
                        "dialogue": "",
                        "emphasis": "",
                        "tone": "冷",
                        "sound": "杯底碰桌",
                        "light": "右侧窗光",
                    }
                ],
                "storyboard": {
                    "layout": "2×2",
                    "panels": [
                        {
                            "phase": phase,
                            "shot_no": 1,
                            "description": f"{phase}画面",
                            "blocking_and_gaze": "甲在左侧朝右看",
                            "asset_refs": ["图CHR-甲", "图SCN-室内"],
                        }
                        for phase in ("起始", "过程", "反应", "出口")
                    ],
                    "entrance_frame": dict(frame),
                    "exit_frame": dict(frame),
                },
            }
        ],
    }

    payload = _validate_and_normalize(
        value,
        beat_numbers=[1],
        source_dialogues=[],
        source_duration_s=4,
        scene_id="scene-1",
        locks={"model_version": "minimax-h3", "aspect_ratio": "9:16"},
        duration_plan=[4],
    )[0]
    board = payload["seven_seg"]["storyboard"]

    assert board["panel_count"] == 4
    assert [panel["panel_id"] for panel in board["panels"]] == [
        "段1-P1",
        "段1-P2",
        "段1-P3",
        "段1-P4",
    ]
    assert all(panel["camera"] == "中景 / 斜角30-60° / 固定" for panel in board["panels"])
    assert "CLEAN_GRID" in board["clean_grid_prompt"]
    assert "全图无文字" in board["clean_grid_prompt"]
    camera = payload["seven_seg"]["camera_contract"][0]
    assert camera["camera_position"] == "摄影机位于桌面东南侧，朝向甲与杯子"
    assert camera["camera_side"] == "主轴A侧"
    assert camera["screen_direction"] == "甲由画面左侧看向右侧杯子"
    assert camera["background_anchor"] == "甲身后固定可见右侧窗框"
