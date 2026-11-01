import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { LockDefinition, RuleCore } from '@/api/types'
import AppHeader from '@/components/AppHeader'

/** 平台级补强铁律（文档级知识，前端展示用）。 */
const TENETS: { title: string; body: string; tag: string }[] = [
  {
    title: '段缝换机位铁律',
    tag: '★权威',
    body:
      '多段任务每段衔接处必须「换视角」或「换景别」其一，禁止原样续接。换机位是"必须"，创意转场是"叠加"——两者不冲突，但换机位不可省。',
  },
  {
    title: '严禁默认跳过',
    tag: '硬门槛',
    body:
      '七道锁任一项用户未指定 = 任务不开始。C 锁（交付形态）与 I 锁（画风锁）已废止"未填就按默认走"的口子，必须显式选择。',
  },
  {
    title: '单段上限判定式',
    tag: '自动',
    body:
      '目标成片时长 ÷ A 锁单段上限 > 1 即判多段。Seedance 2.5=30s、Seedance 2.0=15s、MiniMax H3=15s。一旦多段，D 锁（段缝衔接）从"可选"变"必填"。',
  },
  {
    title: '模型版本强制锁定',
    tag: 'A 锁',
    body:
      'A 锁锁定后全流程提示词语法一律按该版本执行，禁止混写。Seedance 与 MiniMax H3 是两套语法体系，跨版本复用提示词会直接翻车。',
  },
  {
    title: '画幅强制三选一',
    tag: 'B 锁',
    body:
      'B 锁锁定后资产构图、分镜机位、提示词模板、API 回填全部按此执行。16:9 / 9:16 / 21:9 三选一无默认，未指定不动笔。',
  },
]

function DefCard({ def }: { def: LockDefinition }) {
  return (
    <section className="card p-4">
      <div className="mb-2 flex items-start gap-2.5">
        <span className="mt-0.5 shrink-0 rounded border border-white/15 bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-ink-dim">
          {def.code}
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium leading-tight">{def.title}</h3>
          <p className="mt-1 text-[11px] leading-relaxed text-ink-dim">{def.desc}</p>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          {def.required && <span className="tag tag-warn">必填</span>}
          {def.multi_only && <span className="tag">多段必填</span>}
        </div>
      </div>
      <div className="grid gap-1.5 sm:grid-cols-2">
        {def.options.map((opt) => (
          <div
            key={opt.value}
            className="rounded-xl border border-white/[0.07] bg-white/[0.02] px-3 py-2"
          >
            <div className="text-[12px] font-medium text-ink">{opt.label}</div>
            {opt.note && (
              <div className="mt-0.5 text-[10px] leading-relaxed text-ink-faint">
                {opt.note}
              </div>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}

export default function RuleCorePage() {
  const [core, setCore] = useState<RuleCore | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    api
      .get<RuleCore>('/rule-core')
      .then((d) => {
        if (alive) setCore(d)
      })
      .catch((err) => {
        if (alive) setError(err instanceof ApiError ? err.message : '加载失败')
      })
    return () => {
      alive = false
    }
  }, [])

  return (
    <>
      <AppHeader />
      <main className="mx-auto max-w-[1120px] px-8 py-7">
        <div className="mb-7">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <h1 className="text-[22px] font-semibold tracking-tight">规则内核</h1>
            <span className="tag">平台级</span>
            <span className="font-mono text-[10px] text-ink-faint">short-drama-director V7.4.26</span>
          </div>
          <p className="text-[13px] text-ink-dim">
            七道前置锁 + 机位铁律，全程校验。这是所有项目统一套用的创作方法论，不是某个项目私有的设置。
          </p>
        </div>

        {error && (
          <div className="card border-bad/40 p-6 text-sm text-bad">{error}</div>
        )}

        {!core && !error && (
          <div className="card p-10 text-center text-sm text-ink-dim">加载规则内核中…</div>
        )}

        {core && (
          <>
            <h2 className="section-title mb-3">七道前置锁</h2>
            <div className="grid gap-3 lg:grid-cols-2">
              {core.definitions.map((def) => (
                <DefCard key={def.key} def={def} />
              ))}
            </div>

            <h2 className="section-title mb-3 mt-9">跨锁铁律</h2>
            <div className="grid gap-3 lg:grid-cols-2">
              {TENETS.map((t) => (
                <section key={t.title} className="card p-4">
                  <div className="mb-1.5 flex items-center gap-2">
                    <h3 className="text-sm font-medium">{t.title}</h3>
                    <span className="tag tag-accent">{t.tag}</span>
                  </div>
                  <p className="text-[11px] leading-relaxed text-ink-dim">{t.body}</p>
                </section>
              ))}
            </div>

            <div className="mt-9 rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4 text-[12px] leading-relaxed text-ink-dim">
              单段上限：
              {Object.entries(core.segment_max_seconds).map(([m, s], i) => (
                <span key={m} className={i === 0 ? '' : 'ml-2'}>
                  <span className="font-mono text-ink">
                    {core.model_labels[m] ?? m}
                  </span>{' '}
                  {s}s
                </span>
              ))}
              。具体项目的合规进度与锁定操作，请回到对应项目的「七道锁向导」。
              <Link
                to="/"
                className="ml-1 underline decoration-dotted underline-offset-2 hover:text-ink"
              >
                前往项目
              </Link>
            </div>
          </>
        )}
      </main>
    </>
  )
}
