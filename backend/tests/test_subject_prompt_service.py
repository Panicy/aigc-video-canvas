from app.domain.services.subject_prompt_service import build_brief, fallback_prompt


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
