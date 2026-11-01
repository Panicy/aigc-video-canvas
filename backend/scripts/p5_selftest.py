"""P5 视频链路的离线自测：状态语义 + 参数校验 + 计费。

不需要 CompShare Key —— 验的是「平台的判断逻辑」，与真实接口无关。
真实出片要等 key 配好后再跑 _live 部分（默认跳过）。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 直接跑脚本时把 backend/ 加进 sys.path，否则 import app.* 会失败
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.providers.base import ProviderError_
from app.providers.compshare_video import VideoRequest, parse_task, validate

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> bool:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✅' if ok else '❌'} {name}{(' · ' + extra) if extra else ''}")
    return ok


def expect_error(name: str, fn, keyword: str) -> None:  # type: ignore[no-untyped-def]
    try:
        fn()
        check(name, False, "没有报错")
    except ProviderError_ as exc:
        hit = keyword in (exc.message + (exc.hint or ""))
        check(name, hit, exc.message[:60])


def test_status_mapping() -> None:
    print("\n[1] 状态语义映射（错一个就会误退款）")

    s = parse_task({"status": "running", "estimated_remaining_seconds": 40})
    check("running → running", s.status == "running", f"progress={s.progress}")

    s = parse_task({"status": "queued"})
    check("queued → queued（不是失败）", s.status == "queued")

    # 关键：running 退回 queued 是平台自动重试
    s = parse_task({"status": "queued", "model": "MiniMax-H3"})
    check("running→queued 不会被判成 failed", s.status != "failed", s.status)

    for st in ("scheduled", "moderating"):
        check(f"{st} → 排队", parse_task({"status": st}).status == "queued")

    s = parse_task(
        {
            "status": "succeeded",
            "content": {"url": "https://example.com/a.mp4"},
            "usage": {"total_seconds": 6.2},
        }
    )
    check("succeeded → succeeded", s.status == "succeeded")
    check("取到产物地址", s.url == "https://example.com/a.mp4")
    check("取到实际秒数", s.usage_seconds == 6.2, str(s.usage_seconds))

    s = parse_task({"status": "blocked"})
    check("blocked → failed", s.status == "failed")
    check("blocked 给中文原因", "审核" in (s.error_message or ""), s.error_message or "")

    s = parse_task({"status": "failed", "error": {"code": "1024", "message": "内容不合法"}})
    check("failed 传回上游错误码", s.error_code == "1024" and s.error_message == "内容不合法")


def test_validation() -> None:
    print("\n[2] 参数校验")

    good = VideoRequest(prompt="测试", model="MiniMax-H3", resolution="768P", duration=5)
    try:
        validate(good)
        check("合法请求通过", True)
    except ProviderError_ as exc:
        check("合法请求通过", False, exc.message)

    expect_error(
        "分辨率大小写错误被拒",
        lambda: validate(VideoRequest(prompt="x", resolution="768p")),
        "480P",
    )
    expect_error(
        "时长 < 4s 被拒",
        lambda: validate(VideoRequest(prompt="x", duration=3)),
        "4~30",
    )
    expect_error(
        "时长 > 30s 被拒",
        lambda: validate(VideoRequest(prompt="x", duration=31)),
        "4~30",
    )
    expect_error(
        "画幅非法被拒",
        lambda: validate(VideoRequest(prompt="x", ratio="2:1")),
        "画幅",
    )
    expect_error(
        "首尾帧与参考图混用被拒",
        lambda: validate(
            VideoRequest(
                prompt="x",
                first_frame=b"fake",
                ref_images=[b"fake2"],
            )
        ),
        "混用",
    )

    # 首尾帧互相同意（只有首帧 + 只有尾帧）
    for label, kwargs in (
        ("只给首帧", {"first_frame": b"a"}),
        ("只给尾帧", {"last_frame": b"a"}),
        ("首帧+尾帧", {"first_frame": b"a", "last_frame": b"b"}),
    ):
        try:
            validate(VideoRequest(prompt="x", **kwargs))
            check(f"{label} 允许", True)
        except ProviderError_ as exc:
            check(f"{label} 允许", False, exc.message)


def test_pricing() -> None:
    print("\n[3] 按秒计价")
    from app.domain import catalog

    for res, pps in (("480P", 30), ("768P", 60), ("1080P", 110), ("2K", 130), ("4K", 160)):
        got = catalog.video_points_per_second("MiniMax-H3", res)
        check(f"{res} 单价 {pps} 点/秒", got == pps, str(got))

    got = catalog.video_points_per_second("minimax-h3-lite", "768P")
    check("lite 档更便宜", got == 36, str(got))

    # 5s / 768P = 300 点；30s / 4K = 4800 点
    check("5s@768P = 300 点", catalog.video_points_per_second("MiniMax-H3", "768P") * 5 == 300)
    check(
        "30s@4K = 4800 点",
        catalog.video_points_per_second("MiniMax-H3", "4K") * 30 == 4800,
    )


def test_provider_requires_key() -> None:
    print("\n[4] 无 key 时不偷偷发请求")
    from app.providers.compshare_video import CompshareVideoProvider

    p = CompshareVideoProvider(api_key="")
    try:
        import asyncio

        asyncio.run(p.submit(VideoRequest(prompt="x")))
        check("无 key 直接抛错", False, "竟然没报错")
    except ProviderError_ as exc:
        check("无 key 直接抛错", exc.code == "provider_not_configured", exc.message)


def main() -> int:
    print("=" * 60)
    print("P5 视频链路离线自测")
    print("=" * 60)
    test_status_mapping()
    test_validation()
    test_pricing()
    test_provider_requires_key()

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    for f in FAIL:
        print(f"  - {f}")
    print("=" * 60)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
