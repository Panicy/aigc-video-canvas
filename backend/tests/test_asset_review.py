from app.domain.models.asset import Asset
from app.domain.services.asset_service import (
    SUBJECT_REVIEW_CONFIRMED,
    SUBJECT_REVIEW_PENDING,
    is_confirmed_subject_asset,
    subject_review_status,
)


def _asset(*, target_kind: str = "subject", meta: dict | None = None) -> Asset:
    return Asset(kind="image", source="generated", target_kind=target_kind, meta_json=meta)


def test_legacy_subject_image_requires_confirmation() -> None:
    asset = _asset()

    assert subject_review_status(asset) == SUBJECT_REVIEW_PENDING
    assert is_confirmed_subject_asset(asset) is False


def test_confirmed_subject_image_is_production_ready() -> None:
    asset = _asset(meta={"review_status": SUBJECT_REVIEW_CONFIRMED})

    assert subject_review_status(asset) == SUBJECT_REVIEW_CONFIRMED
    assert is_confirmed_subject_asset(asset) is True


def test_non_subject_image_is_not_blocked_by_subject_review_gate() -> None:
    asset = _asset(target_kind="storyboard")

    assert subject_review_status(asset) is None
    assert is_confirmed_subject_asset(asset) is True
