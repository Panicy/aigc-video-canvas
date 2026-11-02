from app.domain.services.subject_prompt_service import (
    _derive_scene_requirements,
    _scene_contract_from_rows,
    build_brief,
    fallback_prompt,
)

from types import SimpleNamespace


def test_scene_prompt_uses_one_authoritative_spatial_layout() -> None:
    prompt = fallback_prompt("scene", "旧仓库", "铁门在后侧，楼梯沿右墙", "16:9")

    assert "2×2 四宫格" in prompt
    assert "唯一空间布局表" in prompt
    assert "真实反向平视全景" in prompt
    assert "正交俯视平面布局图" in prompt
    assert "3×3" not in prompt


def test_scene_runtime_brief_contains_reverse_projection_rules() -> None:
    brief = build_brief("scene")

    assert "平面左侧物体投影到画面右侧" in brief
    assert "不移动或复制门窗" in brief
    assert "前三格的正交投影" in brief


def test_parent_scene_prompt_builds_topology_master_from_child_scenes() -> None:
    prompt = fallback_prompt(
        "scene",
        "公司办公区",
        "资产层级：这是母场景“公司办公区”的空间母版。"
        "需要容纳的子区域包括：公司体验厅、前台、会议室；"
        "结合 3 张已确认子场景图重建。",
        "16:9",
    )

    assert "权威正交俯视总平面" in prompt
    assert "公共入口看向主通道" in prompt
    assert "反向宽角全景" in prompt
    assert "45°剖切轴测总览" in prompt
    assert "不能把多个子场景参考图简单拼贴" in prompt
    assert "左上为主视角平视全景" not in prompt


def test_scene_requirements_turn_fall_action_into_permanent_geometry() -> None:
    requirements = _derive_scene_requirements(
        "林遥从二层平台边缘下坠，后背撞上台阶，阿青从栏杆后探出。"
    )
    text = "".join(requirements)

    assert "上层平台" in text
    assert "下层净空落地区" in text
    assert "楼梯/通道" in text
    assert "不能画成单层平地" in text
    assert "栏杆" in text


def test_scene_contract_aggregates_all_episodes_and_keeps_evidence() -> None:
    rows = [
        (
            1,
            SimpleNamespace(
                int_ext="内景",
                time_of_day="夜",
                dramatic_goal="逃出仓库",
                power_geometry="二层压制",
                beats=[SimpleNamespace(action="林遥从二层平台下坠。", stage_note="栏杆在右侧")],
            ),
        ),
        (
            8,
            SimpleNamespace(
                int_ext="内景",
                time_of_day="夜",
                dramatic_goal="追逐",
                power_geometry="",
                beats=[SimpleNamespace(action="她穿过货架通道冲向出口。", stage_note="")],
            ),
        ),
    ]

    contract = _scene_contract_from_rows(rows)  # type: ignore[arg-type]

    assert contract["episodes"] == [1, 8]
    assert contract["scene_count"] == 2
    assert any("垂直动作成立" in item for item in contract["requirements"])
    assert any("移动调度成立" in item for item in contract["requirements"])
    assert contract["evidence"][0].startswith("第1集")


def test_scene_requirements_ignore_non_spatial_word_collisions() -> None:
    requirements = _derive_scene_requirements(
        "门锁咔哒落下。她看着名片边缘，票上先落下另一个名字。"
    )

    assert requirements == []


def test_scene_requirements_reserve_functional_mahjong_and_camera_layout() -> None:
    requirements = _derive_scene_requirements(
        "体验厅中央摆麻将桌与规则卡，四人围桌，观众机位持续录制，清洁车从入口经过。"
    )
    text = "".join(requirements)

    assert "麻将桌、四方座位" in text
    assert "主机位、反打位" in text
    assert "清洁车/推车" in text
