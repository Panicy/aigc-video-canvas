from app.domain.services.h3_prompt_service import format_prompt, validate_h3_text


def _valid_ref_fields() -> dict[str, str]:
    return {
        "subject_definitions": "<Subject 1> is a young woman in a dark coat.",
        "summary": "reference generation. A tense warehouse confrontation.",
        "retention_analysis": "<Subject 1>: fully_preserved. <Picture 2>: weak_reference.",
        "detailed_description": (
            "[Shot 1] <Subject 1> stands beside a metal railing. "
            "At 00:04.000, the camera cuts to her right hand closing around the ledger."
        ),
        "overall_soundscape": "Distant metal impacts and controlled breathing.",
        "non_diegetic_music": "Silence.",
    }


def test_ref_prompt_passes_native_h3_gate() -> None:
    text = format_prompt(_valid_ref_fields(), mode="refs")
    assert validate_h3_text(text, mode="refs", duration=5) == []


def test_h3_gate_rejects_chinese_outside_dialogue_and_seven_section_tokens() -> None:
    fields = _valid_ref_fields()
    fields["detailed_description"] += " 【站位声明】人物不要移动。"
    text = format_prompt(fields, mode="refs")
    rules = {item["rule"] for item in validate_h3_text(text, mode="refs", duration=5)}
    assert {"H2", "H4", "H8"}.issubset(rules)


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
