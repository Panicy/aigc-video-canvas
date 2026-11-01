from types import SimpleNamespace as NS

from app.domain.services.canvas_service import (
    _episode_payload_from_canvas,
    _episode_text_data,
    _prepare_canvas_binding,
    _project_episode_nodes,
    _shots_from_canvas_prompt,
)


def test_episode_canvas_text_round_trips_without_turning_goal_into_dialogue() -> None:
    beats = [
        NS(
            beat_no=1,
            kind="action",
            characters_json=["林遥"],
            dialogue="",
            action="林遥推门进入。",
            stage_note="",
        ),
        NS(
            beat_no=2,
            kind="dialogue",
            characters_json=["林遥"],
            dialogue="账本留下。",
            action="",
            stage_note="压低声音",
        ),
    ]
    scene = NS(
        scene_no=1,
        int_ext="内景",
        location="旧仓库",
        time_of_day="夜",
        dramatic_goal="截住阿青",
        power_geometry="林遥在下",
        asset_prompt="固定仓库空间结构",
        characters_json=["林遥"],
        beats=beats,
    )
    episode = NS(
        episode_no=1,
        title="旧仓库护账本",
        logline="林遥追到账本。",
        id="ep-1",
        target_duration_s=90,
        status="draft",
        cast_json=[{"name": "林遥"}],
        props_json=[],
        scenes=[scene],
    )

    data = _episode_text_data(episode, [scene])
    data["title"] = "第 1 集 · 仓库里的第二本账"
    payload = _episode_payload_from_canvas(episode, data)

    assert payload["title"] == "仓库里的第二本账"
    assert payload["scenes"][0]["dramatic_goal"] == "截住阿青"
    assert payload["scenes"][0]["power_geometry"] == "林遥在下"
    assert payload["scenes"][0]["asset_prompt"] == "固定仓库空间结构"
    assert [beat["kind"] for beat in payload["scenes"][0]["beats"]] == [
        "action",
        "dialogue",
    ]
    assert payload["scenes"][0]["characters"] == ["林遥"]


def test_canvas_shot_prompt_round_trips_canonical_fields() -> None:
    prompt = """全景·斜角30-60°·急速推镜：林遥下坠，伸手抓向栏杆。
中景·仰拍·固定：阿青俯身看向下方。
<d>[Chinese] 账本留下。</d>"""

    shots = _shots_from_canvas_prompt(prompt)

    assert shots is not None
    assert shots[0] == {
        "shot_size": "全景",
        "camera_view": "斜角30-60°",
        "camera_move": "急速推镜",
        "action": "林遥下坠，伸手抓向栏杆。",
        "dialogue": "",
    }
    assert shots[1]["dialogue"] == "账本留下。"


def test_freeform_h3_prompt_is_not_guessed_into_shots() -> None:
    assert _shots_from_canvas_prompt("镜头跟随人物冲出仓库，风声持续增强。") is None


def test_binding_reuses_template_placeholders_without_mutating_saved_doc() -> None:
    canvas = NS(
        doc_json={
            "nodes": [
                {
                    "id": "text-1",
                    "kind": "text",
                    "data": {
                        "title": "第 1 集 · 剧本",
                        "content": "（把这一集的分场与节拍贴到这里，或让智能体先写一版）",
                    },
                },
                {"id": "video-1", "kind": "video", "data": {"prompt": ""}},
                {"id": "image-1", "kind": "image", "data": {"prompt": ""}},
                {"id": "custom", "kind": "text", "data": {"content": "用户自己的备注"}},
            ],
            "edges": [],
        }
    )
    episode = NS(id="episode-1")
    segment = NS(id="segment-1")
    setting = {
        "kind": "character",
        "data": {"subject_key": "林遥"},
    }

    working, reused = _prepare_canvas_binding(canvas, episode, [segment], [setting])
    nodes = {node["id"]: node for node in working.doc_json["nodes"]}

    assert reused == {"text": 1, "video": 1, "image": 1}
    assert nodes["text-1"]["data"]["episode_id"] == "episode-1"
    assert nodes["video-1"]["data"]["segment_id"] == "segment-1"
    assert nodes["image-1"]["data"]["subject_key"] == "林遥"
    assert "episode_id" not in canvas.doc_json["nodes"][0]["data"]
    assert "episode_id" not in nodes["custom"]["data"]


def test_project_episode_nodes_ignore_images_with_source_episode_id() -> None:
    nodes = [
        {"id": "episode-1", "kind": "text", "data": {"episode_id": "ep-1"}},
        {
            "id": "character-1",
            "kind": "image",
            "data": {"episode_id": "ep-1", "subject_kind": "character"},
        },
        {"id": "note-1", "kind": "text", "data": {"content": "自由备注"}},
    ]

    assert [node["id"] for node in _project_episode_nodes(nodes)] == ["episode-1"]
