from __future__ import annotations

from app.domain.script_parser import full_to_dict, parse_script_full


MARKDOWN_SCRIPT = """# 兴义血流·这局还没完

**40集真人写实漫剧｜每集目标90秒｜正式剧本初稿**

一名维修工回到故乡，要在牌桌上挣回父亲失去的名声，也查清旧比赛真相。

影像方向：9:16竖屏，真人实拍质感。

## 主要人物

| 人物 | 身份与表演抓手 |
|---|---|
| 周野，27岁 | 家电维修工，旧蓝工装。 |
| 许知夏，28岁 | 当地影像工作者，低马尾。 |

## 本剧使用的规则

这里是全剧规则说明，不属于第一集正文。

---

## 第01集｜别擦那个名字

### 01-1 内·周记茶室·日（0—30秒）

▲ 湿抹布擦过旧牌匾。

周野：别擦那个名字。

### 01-2 内·茶室门厅·连续（30—60秒）

许知夏：原始录像还在。

### 01-3 内·茶室柜台·连续（60—90秒）

▲ 周野签下报名表。

## 第02集｜密了，也没结束

### 02-1 内·赛场报到处·次日早（0—45秒）

▲ 裁判盖下圆章。

### 02-2 内·海选牌桌·稍后（45—90秒）

周野：继续。

**全剧终。**

---

## 末局核牌与结算附录

附录内容不属于最后一集正文。
"""


def test_parse_structured_markdown_keeps_front_matter_out_of_episode_one() -> None:
    parsed = parse_script_full(MARKDOWN_SCRIPT)
    output = full_to_dict(parsed)

    assert parsed.title == "兴义血流·这局还没完"
    assert parsed.logline.startswith("一名维修工回到故乡")
    assert len(parsed.episodes) == 2
    assert parsed.episodes[0].title == "别擦那个名字"

    episode = parsed.episodes[0].parsed
    assert [(s["location"], s["int_ext"], s["time_of_day"]) for s in episode.scenes] == [
        ("周记茶室", "内景", "日"),
        ("茶室门厅", "内景", "连续"),
        ("茶室柜台", "内景", "连续"),
    ]
    assert [(s["source_start_s"], s["source_end_s"]) for s in episode.scenes] == [
        (0, 30),
        (30, 60),
        (60, 90),
    ]
    assert [sum(b["est_seconds"] for b in s["beats"]) for s in episode.scenes] == [
        30,
        30,
        30,
    ]
    assert episode.stats()["est_seconds"] == 90
    actions = [b["action"] for s in episode.scenes for b in s["beats"] if b["action"]]
    assert actions == ["湿抹布擦过旧牌匾。", "周野签下报名表。"]
    assert all("影像方向" not in action and "规则说明" not in action for action in actions)

    cast = {item["name"]: item for item in output["cast"]}
    assert cast["周野"]["desc"].startswith("27岁；家电维修工")
    assert cast["许知夏"]["desc"].startswith("28岁；当地影像工作者")


def test_parse_structured_markdown_stops_last_episode_before_appendix() -> None:
    parsed = parse_script_full(MARKDOWN_SCRIPT)
    episode = parsed.episodes[-1].parsed

    assert [(s["location"], s["time_of_day"]) for s in episode.scenes] == [
        ("赛场报到处", "次日早"),
        ("海选牌桌", "稍后"),
    ]
    assert [(s["source_start_s"], s["source_end_s"]) for s in episode.scenes] == [
        (0, 45),
        (45, 90),
    ]
    assert episode.stats()["est_seconds"] == 90
    text = "\n".join(
        b["dialogue"] or b["action"] for s in episode.scenes for b in s["beats"]
    )
    assert "附录" not in text
    assert "全剧终" not in text


def test_parse_scene_time_range_from_round_trip_scene_head() -> None:
    parsed = parse_script_full(
        """# 第1集｜测试\n\n## 第 1 场：内景·仓库·夜（15—42秒）\n▲ 门打开。"""
    )
    scene = parsed.episodes[0].parsed.scenes[0]

    assert (scene["location"], scene["time_of_day"], scene["int_ext"]) == (
        "仓库",
        "夜",
        "内景",
    )
    assert (scene["source_start_s"], scene["source_end_s"]) == (15, 42)
    assert sum(beat["est_seconds"] for beat in scene["beats"]) == 27


def test_action_label_with_colon_is_not_parsed_as_a_character() -> None:
    parsed = parse_script_full(
        """# 第1集｜计分

### 01-1 内·茶室·日（0—30秒）
周野：继续。
▲ 当前阶段总分：周野161分，罗衡158分。
▲ 两份响应同时亮开：结果一致。"""
    )
    episode = parsed.episodes[0].parsed

    assert [item["name"] for item in episode.cast] == ["周野"]
    actions = [beat["action"] for scene in episode.scenes for beat in scene["beats"] if beat["action"]]
    assert actions == [
        "当前阶段总分：周野161分，罗衡158分。",
        "两份响应同时亮开：结果一致。",
    ]


def test_next_morning_is_time_not_part_of_location() -> None:
    parsed = parse_script_full(
        """# 第1集｜登门\n\n### 01-1 内·刘伯家·次日上午（0—30秒）\n▲ 刘伯开门。"""
    )
    scene = parsed.episodes[0].parsed.scenes[0]

    assert scene["location"] == "刘伯家"
    assert scene["time_of_day"] == "次日上午"


def test_work_title_in_book_marks_is_not_imported_as_a_prop() -> None:
    parsed = parse_script_full(
        """# 第34集｜这局，她真追上来了

### 34-2 内·剪辑室·夜（45—90秒）
▲ 小禾点开明早试稿文件，新建标题《罗桂香的一下午》，没有写逆袭神话。"""
    )
    episode = parsed.episodes[0].parsed

    assert episode.props == []
    assert episode.to_episode_payload(episode_no=34)["props"] == []

