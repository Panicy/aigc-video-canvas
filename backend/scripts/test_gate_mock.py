"""纯逻辑验证 write_episode 的重试门槛（不依赖任何真实 LLM Key）。

mock 掉 agent_service._client_for，让它返回造好的剧本，验证：
1. 第一版太短（字数 < char_lo）→ 必触发重试（调用 2 次）
2. 第二版达标 → 直接通过验收门返回
3. 第一版太长（秒数 > limit_hi）→ 触发重试
4. 第一版就达标 → 只调用 1 次

同时顺带验证：解析器认得这套格式、时长/字数能算出来。
"""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, ".")

import app.domain.services.script_writer_service as sws


def make_client(responses):
    """按顺序吐回 responses 里的内容；每调用一次 complete 记一次数。"""
    calls = {"n": 0}

    async def complete(messages, temperature=0.85):
        i = calls["n"]
        calls["n"] += 1
        text = responses[min(i, len(responses) - 1)]
        return SimpleNamespace(content=text, calls=calls)

    client = AsyncMock()
    client.complete.side_effect = complete
    client._calls = calls
    return client


# ---- 太长样本（秒数超上限，需 > 121s）----
LONG = """第1集 太长集
第1场 夜 内 麻将馆
林晚推门进屋，环顾四周。
林晚：我把父亲留下的那副老麻将重新摆上了牌桌，今晚我要当着所有人的面问清楚那笔钱的去向究竟藏在哪一局里。
赵伯：你父亲走之前确实来过这里，那晚他输得很厉害，可他从不赖账，这一点我敢用性命担保绝无半句虚言。
孙浩：我看这事没那么简单，账本上的数目对不上，有人动了手脚，你最好把那副牌先收起来免得惹祸上身。
周姨：姑娘你别冲动，馆子里眼线多，话一旦说出口就收不回去，咱们得想个万全的法子慢慢从长计议。
钱叔：当年那场牌局我也在场，你父亲最后一把推了所有人的牌，说他这辈子再也不碰麻将从此金盆洗手。
李哥：可第二天他就失踪了，谁也说不清那夜到底发生了什么，连监控都莫名其妙坏了至今查无对证。
王婶：我听见后屋有动静，像是有人在翻箱倒柜，可等我过去看的时候什么痕迹都没有留下干干净净。
陈叔：你父亲临走前塞给我一张纸条，上头只写了三个字，我藏在牌桌的夹层里至今没动完好无损。
吴姐：那纸条我见过一眼，是兴义老城的地址，可那地方十年前就拆了，如今哪还找得到当年那些故人。
郑伯：孩子你听我说，有些真相知道了未必是好事，可你父亲九泉之下一定盼着你把事情查个水落石出。
冯婶：我替你打听过了，当年常来馆子的几个老主顾，如今还在世的没有几个了，活口一个比一个含糊。
许哥：昨晚我梦到你父亲了，他站在牌桌那头冲我笑，可一转眼人就不见了踪影只留一阵穿堂的风。
何姨：你别怪你妈瞒你，她也是怕你卷进来，这潭水深得很，多少人栽进去就再没上来过安稳日子。
第2场 夜 内 包厢
沈老板慢悠悠沏了壶茶，眼皮都不抬一下。
沈老板：你父亲欠我的那笔债，白纸黑字写得清清楚楚，今日你既来了，便替他还个干净利落。
林晚：我父亲一生清白，绝不可能欠你分文，那纸借据怕是有人伪造了笔画想讹我一家老小。
赵伯：沈老板，这话可不能乱讲，当年那笔账我经手过，分明是你自己记账时多写了一个零。
孙浩：对，我也记得，那晚你喝得烂醉，硬说赢了钱，结果账本上全是你的笔迹，没人替你担这罪名。
第3场 夜 外 巷口
雨越下越大，林晚撑着伞站在巷口。
林晚：你们说的每一句我都会记在心里，等我把那张纸条上的地址查实，真相自然水落石出大白于天下。
"""

# ---- 太短样本（字数远不够）----
SHORT = """第1集 太短集
第1场 夜 内 麻将馆
林晚进门。
林晚：爸，我来了。
赵伯：坐。
"""

# ---- 达标样本（330+ 台词字、秒数在合格区间）----
GOOD = """第1集 麻将馆的暗流
第1场 夜 内 老牌馆
林晚推门走进烟雾缭绕的牌馆。
林晚：我把父亲留下的那副老麻将重新摆上了桌，今晚我要当众问清楚那笔钱的下落。
赵伯：你父亲走前那晚确实来过，他输得很惨，可他从不赖账，这一点我敢拿性命担保。
孙浩：这事没那么简单，账本的数目对不上，有人动了手脚，你先把那副牌收好再说。
周姨擦着杯子，眼神闪烁。
周姨：姑娘你别冲动，馆里眼线多，话出口就收不回，咱们得想个万全的法子慢慢来。
第2场 夜 内 包厢
钱叔把烟掐灭，压低了声音开口。
钱叔：当年那场牌局我也在场，你父亲最后一把推了所有人的牌，说他这辈子再不碰麻将。
李哥：可第二天他就失踪了，谁也说不清那夜到底发生了什么，连监控都莫名坏了。
王婶：我听见后屋有动静，像有人在翻箱倒柜，等我过去看时却什么痕迹都没留下。
陈叔掏出一张泛黄的纸条。
陈叔：你父亲临走前塞给我这张纸条，上头只写三个字，我藏在牌桌夹层里至今没动。
第3场 夜 外 巷口
吴姐拦住她，神色慌张地望向两头。
吴姐：那纸条我见过一眼，是兴义老城的地址，可那地方十年前就拆了，如今哪还找得到人。
郑伯：孩子你听好，有些真相知道了未必是福，可你父亲九泉之下一定盼你把事查个水落石出。
"""


async def run_one(name, responses):
    client = make_client(responses)
    with patch(
        "app.domain.services.agent_service._client_for",
        new=AsyncMock(return_value=client),
    ):
        text, err = await sws.write_episode(
            object(),  # session 用不到（已被 mock 掉）
            model="mock-model",
            episode_no=1,
            total_episodes=40,
            target_duration_s=90,
            brief="测试简介",
            system_prompt="系统提示",
        )
    est = sws.estimate_seconds(text)
    chars = sws.count_dialogue_chars(text)
    calls = client._calls["n"]
    print(f"[{name}] 调用次数={calls} 估算={est}s 台词={chars}字 错误={err!r}")
    return text, est, chars, calls, err


async def main():
    target_chars = sws.target_chars_for(90)
    char_lo = int(target_chars * 0.80)
    print(f"target_chars={target_chars}  char_lo={char_lo}  "
          f"limit_lo≈{int(90*0.7)}  limit_hi={max(115,int(90*1.35))}")

    # 1) 第一版短 → 重试到第二版 GOOD
    t, est, chars, calls, err = await run_one("短→好", [SHORT, GOOD])
    assert calls == 2, f"短样本应触发 1 次重试（共 2 次），实际 {calls}"
    assert chars >= char_lo, f"最终台词 {chars} 应 ≥ {char_lo}"

    # 2) 第一版长 → 重试到第二版 GOOD
    t, est, chars, calls, err = await run_one("长→好", [LONG, GOOD])
    assert calls == 2, f"长样本应触发 1 次重试（共 2 次），实际 {calls}"
    assert chars >= char_lo, f"最终台词 {chars} 应 ≥ {char_lo}"

    # 3) 第一版就达标 → 只调 1 次
    t, est, chars, calls, err = await run_one("好→(停)", [GOOD, GOOD])
    assert calls == 1, f"达标样本应只调 1 次，实际 {calls}"
    # 达标样本自身必须真的达标
    assert char_lo <= chars, f"GOOD 样本本身台词不够：{chars} < {char_lo}"
    assert 63 <= est <= 121, f"GOOD 样本秒数越界：{est}"

    print("\n✅ 全部断言通过：重试门槛逻辑正确（短/长都重来，达标即停）")


asyncio.run(main())
