from __future__ import annotations

from app.domain.services.asset_analysis_service import _ensure_theme_props, _normalise_result


def test_normalise_three_lists_keeps_only_source_backed_entities() -> None:
    result = _normalise_result(
        {
            "characters": [
                {
                    "name": "周野",
                    "source_names": ["周野"],
                    "role": "主角",
                    "desc": "27岁男性，旧蓝工装",
                },
                {
                    "name": "虚构人物",
                    "source_names": ["不存在"],
                    "role": "",
                    "desc": "",
                },
            ],
            "scenes": [
                {
                    "name": "周记茶室",
                    "source_locations": ["周记茶室", "茶室门厅", "不存在地点"],
                    "zones": {"周记茶室": "主厅", "茶室门厅": "入口"},
                    "desc": "主厅、门厅与柜台属于同一连续空间",
                },
                {
                    "name": "周记茶室门口",
                    "source_locations": ["周记茶室门口"],
                    "zones": {"周记茶室门口": "门口"},
                    "desc": "建筑外沿",
                },
            ],
            "props": [
                {
                    "name": "旧报名表",
                    "aliases": ["报名表"],
                    "desc": "推动报名线索",
                    "priority": "high",
                },
                {
                    "name": "扫帚",
                    "aliases": ["扫帚"],
                    "desc": "普通布景物",
                    "priority": "low",
                },
            ],
        },
        candidate_names={"周野", "许知夏"},
        source_locations={"周记茶室", "茶室门厅", "周记茶室门口", "赛场"},
    )

    assert [item["name"] for item in result["characters"]] == ["周野"]
    assert result["scenes"][0]["source_locations"] == [
        "周记茶室",
        "茶室门厅",
        "周记茶室门口",
    ]
    assert result["scenes"][0]["zones"] == {
        "周记茶室": "主厅",
        "茶室门厅": "入口",
        "周记茶室门口": "门口",
    }
    # 模型漏掉的原始地点保守保留，不能从剧本资产里消失。
    assert result["scenes"][1]["name"] == "赛场"
    assert result["props"][0]["aliases"] == ["旧报名表", "报名表"]
    assert [item["name"] for item in result["props"]] == ["旧报名表"]


def test_mahjong_theme_keeps_gameplay_system_assets() -> None:
    props = _ensure_theme_props(
        [],
        "四人坐到牌桌前，砌好牌墙后掷骰，换三张并定缺，桌边摆着计分筹码。",
    )

    assert [item["name"] for item in props] == [
        "麻将牌组",
        "麻将桌与牌墙布局",
        "麻将骰子",
        "麻将计分筹码",
    ]
    assert all(item["priority"] == "high" for item in props)
