from types import SimpleNamespace

from app.domain.services.storyboard_writer_service import (
    H3_DURATIONS,
    _duration_plan,
    _route_panel_minimum,
    _scene_route,
)


def test_duration_plan_uses_only_h3_durations_and_stays_close() -> None:
    assert H3_DURATIONS == tuple(range(4, 16))
    for source in (5, 11, 24, 30, 90):
        plan = _duration_plan(source)
        assert plan
        assert all(value in H3_DURATIONS for value in plan)
        assert abs(sum(plan) - source) <= max(2, round(source * 0.1))


def test_scene_route_selects_drama_combat_and_fantasy_contracts() -> None:
    beat = lambda text: SimpleNamespace(action=text, stage_note="", dialogue="")  # noqa: E731
    assert _scene_route([beat("她推开门，停在桌边")]) == "drama"
    assert _scene_route([beat("两人在楼梯口交手格挡")]) == "combat"
    assert _scene_route([beat("他结印召出剑阵，灵力爆开")]) == "fantasy_combat"
    assert _route_panel_minimum("drama") == 4
    assert _route_panel_minimum("combat") == 6
    assert _route_panel_minimum("fantasy_combat") == 8
