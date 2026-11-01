import pytest

from app.providers.base import ProviderError_
from app.providers.compshare_video import CompshareVideoProvider, VideoRequest, validate


def test_reference_video_is_emitted_with_h3_role() -> None:
    request = VideoRequest(
        prompt="A continuous shot.",
        ref_images=[b"image"],
        ref_mimes=["image/png"],
        ref_videos=[b"video"],
        ref_video_mimes=["video/mp4"],
    )

    content = CompshareVideoProvider()._build_content(request)

    assert content[1]["role"] == "reference_image"
    assert content[2]["type"] == "video_url"
    assert content[2]["role"] == "reference_video"
    assert content[2]["video_url"]["url"].startswith("data:video/mp4;base64,")


def test_reference_video_cannot_mix_with_first_frame() -> None:
    request = VideoRequest(
        prompt="A continuous shot.",
        first_frame=b"frame",
        ref_videos=[b"video"],
    )

    with pytest.raises(ProviderError_, match="首尾帧模式不能与参考素材混用"):
        validate(request)
