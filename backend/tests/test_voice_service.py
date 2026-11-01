from app.domain.services.voice_service import _pick_preset_voice


PRESETS = [
    {"voice_id": "male-1", "name": "承泽", "voice_type": "中低音"},
    {"voice_id": "female-1", "name": "晚晴", "voice_type": "音色通透"},
    {"voice_id": "female-2", "name": "知夏", "voice_type": "轻快亲切"},
    {"voice_id": "male-2", "name": "明川", "voice_type": "自然亲切"},
]


def test_preset_voice_never_crosses_known_gender() -> None:
    female = _pick_preset_voice(PRESETS, target_id="character-linyao", gender="female")
    male = _pick_preset_voice(PRESETS, target_id="character-aqing", gender="male")

    assert female["name"] in {"晚晴", "知夏"}
    assert male["name"] in {"承泽", "明川"}


def test_preset_voice_assignment_is_stable_per_character() -> None:
    first = _pick_preset_voice(PRESETS, target_id="character-linyao", gender="female")
    second = _pick_preset_voice(PRESETS, target_id="character-linyao", gender="female")

    assert first["voice_id"] == second["voice_id"]
