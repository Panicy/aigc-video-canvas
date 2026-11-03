from app.domain.services.h3_prompt_service import (
    _camera_contract_rows,
    _compile_extra_body,
    _bind_storyboard_references,
    _clean_workflow_language,
    _continuity_contract,
    _dedupe_shot_labels,
    _ensure_shot_handoffs,
    _ensure_camera_contract,
    _ensure_stage_layout,
    _ensure_source_dialogues,
    _json_object,
    _normalize_dialogue_tags,
    _normalize_incidental_cjk,
    _normalize_non_diegetic_music,
    _remove_unsupplied_storyboard_claim,
    _render_retention_analysis,
    _render_subject_definitions,
    _shot_linkage_report,
    _sanitize_shot_prompt_text,
    _stage_layout_for_prompt,
    _shot_timeline,
    _validate_shot_plan,
    format_prompt,
    validate_h3_text,
)


def _linked_shots() -> list[dict[str, object]]:
    return [
        {
            "shot_no": 1,
            "duration_s": 3.5,
            "shot_size": "全景",
            "camera_view": "斜角30-60°",
            "state_after": "林遥仰躺在台阶边，右手抓住账本",
        },
        {
            "shot_no": 2,
            "duration_s": 2.5,
            "shot_size": "中近景",
            "camera_view": "仰拍",
            "state_before": "林遥仰躺在台阶边，右手抓住账本",
        },
    ]


def test_shot_timeline_and_linkage_use_authored_cut_point() -> None:
    shots = _linked_shots()
    assert _shot_timeline(shots) == [
        {"shot_no": 1, "start_seconds": 0.0, "end_seconds": 3.5, "duration_seconds": 3.5},
        {"shot_no": 2, "start_seconds": 3.5, "end_seconds": 6.0, "duration_seconds": 2.5},
    ]
    report = _shot_linkage_report(shots)
    assert report[0]["cut_at_seconds"] == 3.5
    assert report[0]["status"] == "ok"


def test_h3_compiler_rewrites_repeated_written_sound_effects() -> None:
    action = '马桂珍抬手“啪、啪、啪”把三张八筒依次拍在桌边。'
    sound = '三张八筒“啪、啪、啪”落桌。'

    assert _sanitize_shot_prompt_text(action) == (
        '马桂珍抬手连续3次完成对应动作把三张八筒依次拍在桌边。'
    )
    assert _sanitize_shot_prompt_text(sound, sound=True) == (
        '三张八筒3次短促、自然的物体轻触声落桌。'
    )


def test_shot_linkage_reports_state_and_camera_risks() -> None:
    shots = _linked_shots()
    shots[1]["state_before"] = "林遥站在铁门前"
    shots[1]["shot_size"] = "全景"
    shots[1]["camera_view"] = "斜角30-60°"
    report = _shot_linkage_report(shots)
    assert report[0]["status"] == "warn"
    assert {item["dimension"] for item in report[0]["issues"]} == {"state", "camera"}


def test_shot_linkage_allows_progressive_wording_for_same_falling_action() -> None:
    shots = _linked_shots()
    shots[0]["state_after"] = "账本刚脱手向下旋转，林遥仍在其上方继续下坠。"
    shots[1]["state_before"] = "账本位于林遥下方，两者都在冷蓝光中继续下坠。"
    report = _shot_linkage_report(shots)
    assert report[0]["status"] == "ok"
    assert report[0]["issues"] == []


def test_h3_shot_plan_gate_requires_exact_cut_timeline() -> None:
    shots = _linked_shots()
    valid = (
        "[Shot 1] The woman catches the ledge. "
        "[Shot 2] At 00:03.500, the camera cuts to her hand."
    )
    assert _validate_shot_plan(valid, shots) == []
    invalid = valid.replace("00:03.500", "00:04.000")
    issues = _validate_shot_plan(invalid, shots)
    assert any(item["rule"] == "H15" for item in issues)


def test_h3_compiler_adds_explicit_adjacent_shot_handoff() -> None:
    detail = (
        "[Shot 1] The woman catches the ledge. "
        "[Shot 2] At 00:03.500, the camera cuts to her hand. Her fingers tighten."
    )
    repaired = _ensure_shot_handoffs(detail, 2)
    second = repaired.split("[Shot 2]", 1)[1]
    assert "开场动作承接上一镜末尾的身体姿态" in second
    assert "00:03.500" in second


def test_h3_compiler_injects_authored_camera_contract_into_every_shot() -> None:
    shots = _linked_shots()
    cached = {
        "axis": "林遥与阿青形成的关系轴",
        "camera_contract": [
            {
                "shot_no": 1,
                "camera_position": "摄影机位于平台内侧，朝向林遥与下方仓库",
                "camera_side": "关系轴北侧",
                "screen_direction": "林遥由画面右侧向左下方坠落",
                "background_anchor": "画面右后方固定可见高窗与铁栏杆",
            },
            {
                "shot_no": 2,
                "camera_position": "摄影机仍在关系轴北侧，降低至栏杆下方仰拍阿青",
                "camera_side": "关系轴北侧",
                "screen_direction": "阿青由画面左侧探向右下方",
                "background_anchor": "画面左后方固定可见同一扇高窗与铁栏杆",
            },
        ],
    }
    axis, rows = _camera_contract_rows(cached, shots)
    detail = (
        "[Shot 1] 林遥抓住账本继续下坠。 "
        "[Shot 2] At 00:03.500 镜头切至阿青探出栏杆。"
    )

    compiled = _ensure_camera_contract(detail, shots, axis=axis, camera_rows=rows)

    assert compiled.count("机位合同：") == 2
    assert "摄影机位置：摄影机位于平台内侧，朝向林遥与下方仓库" in compiled
    assert "机位侧：关系轴北侧" in compiled
    assert "屏幕方向：阿青由画面左侧探向右下方" in compiled
    assert "背景锚点：画面左后方固定可见同一扇高窗与铁栏杆" in compiled


def test_h3_compiler_uses_conservative_camera_inheritance_for_legacy_segments() -> None:
    axis, rows = _camera_contract_rows({"axis": "林遥与平台边缘形成的行动轴"}, _linked_shots())

    assert axis == "林遥与平台边缘形成的行动轴"
    assert rows[0]["camera_side"] == "保持本场主轴已建立侧"
    assert rows[1]["screen_direction"] == "继承上一镜已建立的视线与运动方向"
    assert "固定门窗、家具、通道与光源关系" in rows[0]["background_anchor"]


def test_h3_compiler_translates_director_stage_coordinates_to_relative_space() -> None:
    detail = (
        "[Shot 1] 罗桂香看向牌桌。 "
        "[Shot 2] At 00:03.500 镜头切至马桂珍。"
    )
    layout = {
        "source": "manual",
        "confirmed": True,
        "fixed_anchors": [{"label": "西侧入口"}, {"label": "北墙展示柜"}],
        "props": [{"label": "麻将桌", "position_label": "中央表演区"}],
        "shots": [
            {
                "shot_no": 1,
                "characters": [{"label": "罗桂香", "position_label": "西北侧"}],
                "camera": {"position_label": "西南侧", "camera_side": "主轴A侧"},
            },
            {
                "shot_no": 2,
                "characters": [{"label": "马桂珍", "position_label": "东北侧"}],
                "camera": {"position_label": "南侧", "camera_side": "主轴A侧"},
            },
        ],
    }

    compiled = _ensure_stage_layout(detail, _linked_shots(), layout)

    assert "罗桂香保持在西北侧" in compiled
    assert "摄影机位于西南侧，保持主轴A侧" in compiled
    assert "麻将桌位于中央表演区" in compiled
    assert "西侧入口、北墙展示柜" in compiled
    assert "80" not in compiled

    source = _stage_layout_for_prompt({
        **layout,
        "shots": [
            {**layout["shots"][0], "camera": {**layout["shots"][0]["camera"], "x": 80, "y": 80}},
        ],
    })
    assert source is not None
    assert "x" not in source["shots"][0]["camera"]
    assert source["shots"][0]["camera"]["position"] == "西南侧"

    auto_layout = {**layout, "source": "auto"}
    assert _ensure_stage_layout(detail, _linked_shots(), auto_layout) == detail
    assert _stage_layout_for_prompt(auto_layout) is None

    unconfirmed_layout = {**layout, "confirmed": False}
    assert _ensure_stage_layout(detail, _linked_shots(), unconfirmed_layout) == detail
    assert _stage_layout_for_prompt(unconfirmed_layout) is None


def _valid_ref_fields() -> dict[str, str]:
    visual_detail = " ".join(
        [
            "Cold blue side light defines the concrete depth, restrained contrast, shallow atmospheric haze, and crisp physical textures.",
            "[Shot 1] <Subject 1> stands beside a rusted metal railing in a medium close composition, her shoulders angled toward the open warehouse depth.",
        ]
        + [
            "Her jacket fabric tightens across the shoulder as controlled body weight shifts backward, while the camera holds stable screen direction and measured focus."
            for _ in range(9)
        ]
        + [
            "At 00:04.000, the camera cuts to her right hand closing around the worn ledger as the cold side light traces its leather edge."
        ]
    )
    return {
        "subject_definitions": "<Subject 1> is a young woman in a dark coat.",
        "summary": "[reference generation] <Subject 1> performs a tense warehouse action.",
        "retention_analysis": "<Subject 1> (appears in [Shot 1]): fully_preserved - identity and styling are retained.",
        "detailed_description": visual_detail,
        "overall_soundscape": "Distant metal impacts and controlled breathing.",
        "non_diegetic_music": "Silence.",
    }


def test_ref_prompt_passes_native_h3_gate() -> None:
    text = format_prompt(_valid_ref_fields(), mode="refs")
    assert validate_h3_text(text, mode="refs", duration=5) == []


def test_ref_prompt_accepts_chinese_h3_content_without_translation() -> None:
    fields = {
        "subject_definitions": "<Subject 1>：林遥，短发，深色旧外套，右手握住磨损账本。",
        "summary": "[reference generation] <Subject 1> 完成旧仓库内的紧张坠落动作。",
        "retention_analysis": (
            "<Subject 1>（出现在 [Shot 1]）：fully_preserved - "
            "保留身份、面部结构、发型、服装、配饰与身体比例。"
        ),
        "detailed_description": (
            "冷蓝侧光塑造旧仓库的纵深、铁锈材质和潮湿空气，画面保持克制写实质感。"
            "<Subject 1> 锁定林遥的人物身份、服装和身体比例。"
            "[Shot 1] <Subject 1> 位于二层平台边缘，身体突然失衡，右肩向后旋转，"
            "右手仍紧握磨损账本，左手向栏杆方向伸展。镜头从中景缓慢推近，保持她从画面右侧向下运动，"
            "冷光从高窗落在外套褶皱和铁栏杆锈迹上。她的鞋底擦过平台边缘，碎屑向下散落，"
            "呼吸突然收紧，视线越过栏杆寻找落点，身体重量继续向下转移。"
        ),
        "overall_soundscape": "鞋底摩擦铁板、衣料绷紧、急促呼吸与仓库深处的金属回声。",
        "non_diegetic_music": "低沉弦乐持续收紧。",
    }

    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5) == []


def test_ref_prompt_does_not_reject_complete_chinese_detail_for_being_long() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += " 冷蓝侧光固定仓库空间与人物位置。" * 120

    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=15) == []


def test_h3_gate_allows_chinese_but_rejects_seven_section_tokens() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += " 【站位声明】人物不要移动。"
    text = format_prompt(fields, mode="refs")
    rules = {item["rule"] for item in validate_h3_text(text, mode="refs", duration=5)}
    assert {"H2", "H8"}.issubset(rules)
    assert "H4" not in rules


def test_h3_gate_allows_verbatim_chinese_dialogue_in_d_tag() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += (
        " The young woman with a low, steady voice (S1) says: "
        "<d>[Chinese] 账本留下。</d>"
    )
    text = format_prompt(fields, mode="refs")
    assert validate_h3_text(text, mode="refs", duration=5) == []


def test_h3_gate_rejects_timecode_beyond_segment() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += " At 00:08.000, the shot cuts to the door."
    text = format_prompt(fields, mode="refs")
    assert any(item["rule"] == "H2" for item in validate_h3_text(text, mode="refs", duration=5))


def test_h3_gate_rejects_early_blackout_and_visible_action_after_black() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += (
        " [Shot 2] At 00:02.500, the camera cuts to solid black. "
        "A dust cloud rises and remains visible."
    )
    issues = validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5)
    assert [item["rule"] for item in issues].count("H13") == 2


def test_h3_gate_allows_blackout_in_final_fraction() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += (
        " [Shot 2] At 00:04.500, the camera cuts to solid black while the impact sound continues."
    )
    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5) == []

    fields["detailed_description"] = _valid_ref_fields()["detailed_description"] + (
        " For the final 0.3 seconds, the frame cuts to solid black while the impact sound continues."
    )
    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5) == []

    fields["detailed_description"] = _valid_ref_fields()["detailed_description"] + (
        " For the final 0.35 seconds, the frame cuts to solid black while the impact sound continues."
    )
    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5) == []


def test_h3_compile_restores_verbatim_dialogue_in_matching_shot() -> None:
    detail = (
        "[Shot 1] <Subject 1> drops through the opening. "
        "[Shot 2] At 00:03.500, the camera cuts to <Subject 2> beside the railing. "
        "For the final 0.35 seconds, the frame cuts to solid black."
    )
    repaired = _ensure_source_dialogues(
        detail,
        [
            {"shot_no": 1, "dialogue": "账本留下。"},
            {"shot_no": 2, "dialogue": "我不会让你们得逞。"},
        ],
    )

    first_block, second_block = repaired.split("[Shot 2]", 1)
    assert "<d>[Chinese] 账本留下。</d>" in first_block
    assert "<d>[Chinese] 我不会让你们得逞。</d>" in second_block
    assert second_block.index("<d>[Chinese] 我不会让你们得逞。</d>") < second_block.index("solid black")
    assert "</d>。 For the final 0.35 seconds" in second_block
    assert "0.35" in second_block


def test_h3_compile_disables_hidden_reasoning_only_for_spark() -> None:
    spark = type("Client", (), {"model": "spark-x2.6"})()
    deepseek = type("Client", (), {"model": "deepseek-chat"})()

    assert _compile_extra_body(spark) == {"thinking": {"type": "disabled"}}
    assert _compile_extra_body(deepseek) is None


def test_h3_compile_adds_language_tag_to_chinese_dialogue() -> None:
    assert _normalize_dialogue_tags("She says <d>账本留下。</d>") == (
        "She says <d>[Chinese] 账本留下。</d>"
    )
    assert _normalize_dialogue_tags("She says <d>[Chinese] 账本留下。</d>") == (
        "She says <d>[Chinese] 账本留下。</d>"
    )


def test_h3_compile_fills_empty_non_diegetic_music_layer() -> None:
    assert _normalize_non_diegetic_music(None) == "无配乐"
    assert _normalize_non_diegetic_music("") == "无配乐"
    assert _normalize_non_diegetic_music("Without music.") == "无配乐"
    assert _normalize_non_diegetic_music("Low strings build tension.") == (
        "Low strings build tension."
    )


def test_h3_compile_removes_cjk_name_gloss_but_preserves_dialogue() -> None:
    assert _normalize_incidental_cjk(
        "Lin Yao (林遥) says <d>[Chinese] 账本留下。</d>"
    ) == "Lin Yao says <d>[Chinese] 账本留下。</d>"
    assert _normalize_incidental_cjk(
        "Fabric flaps and抖动, while <d>[Chinese] 账本留下。</d>"
    ) == "Fabric flaps, while <d>[Chinese] 账本留下。</d>"
    assert _normalize_incidental_cjk("林遥从平台边缘坠落。") == "林遥从平台边缘坠落。"


def test_h3_json_parser_accepts_spark_literal_newline_in_string() -> None:
    value = _json_object('{"detailed_description":"line one\nline two"}')
    assert value["detailed_description"] == "line one\nline two"


def test_ref_structured_sections_render_as_official_prose_lines() -> None:
    manifest = [
        {"label": "<Picture 1>", "role": "storyboard", "name": "board", "subject_name": ""},
        {"label": "<Subject 2>", "role": "character", "name": "asset", "subject_name": "Lin Yao"},
    ]
    definitions = _render_subject_definitions(
        [
            {"label": "<Picture 1>", "definition": "a storyboard reference for the fall"},
            {"label": "<Subject 2>", "definition": "Lin Yao in a dark work jacket"},
        ],
        manifest,
    )
    retention = _render_retention_analysis(
        [
            {"label": "<Picture 1>", "scope": "guides [Shot 1]", "marker": "weak_reference", "detail": "action phases guide the shot."},
            {"label": "<Subject 2>", "scope": "appears in [Shot 1]", "marker": "fully_preserved", "detail": "identity is retained."},
        ],
        manifest,
        1,
    )

    assert definitions.splitlines() == [
        "<Picture 1>：a storyboard reference for the fall",
        "<Subject 2>：Lin Yao in a dark work jacket",
    ]
    assert retention.splitlines() == [
        "<Picture 1>（指导 [Shot 1]）：weak_reference - 保留机位、主体站位、动作相位顺序与镜头流向。",
        "<Subject 2>（出现在 [Shot 1]）：fully_preserved - 保留身份、面部结构、发型、服装、配饰与身体比例。",
    ]


def test_ref_gate_rejects_dict_sections_and_missing_reference_usage() -> None:
    fields = _valid_ref_fields()
    fields["subject_definitions"] = "{'<Subject 1>': 'a young woman'}"
    fields["summary"] = "reference generation: a tense warehouse action"
    issues = validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5)
    messages = "\n".join(item["message"] for item in issues)
    assert "JSON/Python" in messages
    assert "[reference generation]" in messages


def test_storyboard_reference_is_bound_in_style_opening() -> None:
    detail = "Cold blue side light and restrained contrast define the visual style. [Shot 1] <Subject 2> falls."
    bound = _bind_storyboard_references(
        detail,
        [{"label": "<Picture 1>", "role": "storyboard"}],
    )
    assert "使用 <Picture 1> 作为弱故事板参考" in bound.split("[Shot 1]", 1)[0]


def test_all_visual_subject_references_are_bound_before_gate() -> None:
    detail = "冷蓝侧光塑造旧仓库纵深。 [Shot 1] <Subject 1> 转身看向铁门。"
    bound = _bind_storyboard_references(
        detail,
        [
            {"label": "<Subject 1>", "role": "character", "subject_name": "林遥"},
            {"label": "<Subject 2>", "role": "character", "subject_name": "阿青"},
            {"label": "<Subject 3>", "role": "scene", "subject_name": "旧仓库"},
            {"label": "<Subject 4>", "role": "prop", "subject_name": "账本"},
        ],
    )
    opening = bound.split("[Shot 1]", 1)[0]

    assert "<Subject 2>" in opening
    assert "<Subject 3>" in opening
    assert "<Subject 4>" in opening
    assert "<Subject 1>" in bound


def test_continuity_frame_is_bound_before_first_shot() -> None:
    detail = "Cold blue side light defines the scene. [Shot 1] <Subject 2> turns toward the door."
    bound = _bind_storyboard_references(
        detail,
        [{"label": "<Picture 1>", "role": "continuity"}],
    )
    opening = bound.split("[Shot 1]", 1)[0]
    assert "<Picture 1>" in opening
    assert "保留人物位置、朝向、视线、持物与场景结构" in opening


def test_continuity_video_is_bound_before_first_shot() -> None:
    detail = "Cold blue light defines the space. [Shot 1] <Subject 1> turns toward the door."
    bound = _bind_storyboard_references(
        detail,
        [{"label": "<Video 1>", "role": "continuity_video"}],
    )

    assert "<Video 1>" in bound
    assert "以其末态进入首镜" in bound
    assert bound.index("<Video 1>") < bound.index("[Shot 1] <Subject 1>")


def test_h3_gate_accepts_video_reference_label() -> None:
    fields = _valid_ref_fields()
    fields["subject_definitions"] += "\n<Video 1> is the previous segment motion reference."
    fields["summary"] += " <Video 1> supplies the entrance motion."
    fields["retention_analysis"] += (
        "\n<Video 1> (controls [Shot 1]): partially_preserved - ending motion is retained."
    )
    fields["detailed_description"] = fields["detailed_description"].replace(
        "[Shot 1]", "<Video 1> supplies the entrance motion. [Shot 1]", 1
    )

    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5) == []


def test_voice_reference_is_bound_and_passes_h3_gate() -> None:
    detail = _valid_ref_fields()["detailed_description"]
    bound = _bind_storyboard_references(
        detail,
        [
            {
                "label": "<Audio 1>",
                "role": "voice",
                "name": "Lin Yao voice",
                "subject_name": "Lin Yao",
            }
        ],
    )
    fields = _valid_ref_fields()
    fields["subject_definitions"] += (
        "\n<Audio 1> is Lin Yao's voiceprint and delivery reference."
    )
    fields["summary"] += " <Audio 1> supplies Lin Yao's voice."
    fields["retention_analysis"] += (
        "\n<Audio 1> (applies to dialogue): attribute_transfer - voiceprint is retained."
    )
    fields["detailed_description"] = bound

    assert "指定说话角色的新台词使用 <Audio 1>" in bound
    assert validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5) == []


def test_continuity_contract_uses_previous_exit_as_authoritative_entrance() -> None:
    from types import SimpleNamespace

    previous = SimpleNamespace(
        segment_no=1,
        seven_seg_json={
            "storyboard": {
                "exit_frame": {
                    "characters": "Lin Yao stands left of the railing",
                    "hands": "right hand holds the ledger",
                    "axis": "camera remains on the east side",
                }
            }
        },
        shots=[
            SimpleNamespace(
                shot_no=2,
                state_after="standing left of the railing",
                action="she catches the railing",
                shot_size="中景",
                camera_view="斜角30-60°",
            )
        ],
    )
    current = SimpleNamespace(
        shots=[
            SimpleNamespace(
                shot_no=1,
                state_before="standing right of the railing",
                action="she looks up",
                shot_size="中景",
                camera_view="斜角30-60°",
            )
        ]
    )
    contract = _continuity_contract(
        current,
        previous,
        None,
        {
            "entrance_frame": {
                "characters": "Lin Yao stands right of the railing",
                "hands": "right hand holds the ledger",
                "axis": "camera remains on the east side",
            },
            "exit_frame": {"characters": "Lin Yao reaches the door"},
        },
    )

    assert contract["effective_entrance_frame"] == contract["previous_exit_frame"]
    assert contract["entrance_mismatches_repaired"] == ["characters"]
    assert contract["previous_last_shot"]["state_after"] == "standing left of the railing"


def test_compiler_cleans_workflow_terms_and_duplicate_shot_labels() -> None:
    text = (
        "9:16 vertical composition, 24 FPS. [Shot 1] <Subject 1> falls. "
        "[Shot 2] At 00:03.500, the camera cuts to an overhead view. "
        "[Shot 2] At 00:04.700, the shot switches to solid black with no visible event after full black."
    )
    cleaned = _dedupe_shot_labels(_clean_workflow_language(text))
    assert "9:16" not in cleaned
    assert "Ref2VA" not in cleaned
    assert "24 FPS" not in cleaned
    assert "no visible event" not in cleaned
    assert cleaned.count("[Shot 2]") == 1


def test_compiler_cleans_workflow_terms_next_to_chinese_text() -> None:
    cleaned = _clean_workflow_language(
        "电影感画幅9:16竖屏构图，24 FPS with restrained contrast; feeding reference slots into Ref2VA."
    )

    assert "9:16" not in cleaned
    assert "24 FPS" not in cleaned
    assert "feeding" not in cleaned
    assert "reference slots" not in cleaned
    assert "Ref2VA" not in cleaned


def test_h3_gate_rejects_workflow_parameters_and_duplicate_shot_numbers() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += (
        " [Shot 2] At 00:04.200, the camera cuts to a 9:16 Ref2VA framing."
        " [Shot 2] At 00:04.700, the shot switches to solid black."
    )
    issues = validate_h3_text(format_prompt(fields, mode="refs"), mode="refs", duration=5)
    rules = {item["rule"] for item in issues}
    assert {"H2", "H8"}.issubset(rules)
    assert any("detailed_description" in item["message"] and "9:16" in item["message"] for item in issues)


def test_summary_drops_storyboard_claim_when_storyboard_image_is_not_supplied() -> None:
    summary = (
        "[reference generation] <Subject 1> locks the character, while the upstream storyboard "
        "sheets act as weak references for action phases; these inputs create the fall."
    )
    cleaned = _remove_unsupplied_storyboard_claim(
        summary,
        [{"label": "<Subject 1>", "role": "character"}],
    )
    assert "storyboard" not in cleaned
    assert "these inputs create the fall" in cleaned
