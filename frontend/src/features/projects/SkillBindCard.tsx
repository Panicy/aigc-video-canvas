/** 项目已绑定技能：建项目时自动绑定，此处只展示。 */

import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { ProjectSkill, Skill } from '@/api/types'

export default function SkillBindCard({ projectId }: { projectId: string }) {
  const [all, setAll] = useState<Skill[]>([])
  const [bound, setBound] = useState<ProjectSkill[]>([])
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [a, b] = await Promise.all([
        api.get<{ items: Skill[] }>('/skills'),
        api.get<{ items: ProjectSkill[] }>(`/projects/${projectId}/skills`),
      ])
      setAll(a.items)
      setBound(b.items)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [projectId])

  useEffect(() => {
    void load()
  }, [load])

  if (all.length === 0) {
    return (
      <div className="rounded-2xl border border-warn/25 bg-warn/[0.06] p-4 text-[12px] leading-relaxed text-ink-dim">
        还没装任何技能。Agent 只能凭通用常识工作，无法按你这套漫剧的规矩来。
        <Link to="/admin" className="ml-1 text-ink underline">
          去管理后台装技能
        </Link>
      </div>
    )
  }

  const boundMap = new Map(bound.map((b) => [b.skill_id, b]))
  const unbound = all.filter((s) => !boundMap.has(s.id))

  return (
    <div className="card p-4">
      <p className="mb-2 text-[11px] leading-relaxed text-ink-faint">
        建项目时自动绑定所有已启用技能。新建项目后智能体将自动开始创作剧本。
      </p>
      {error && (
        <div className="mb-2 rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">{error}</div>
      )}
      <div className="space-y-1">
        {all.map((s) => {
          const on = boundMap.has(s.id)
          return (
            <div
              key={s.id}
              className={`flex items-start gap-2 rounded border px-2 py-1.5 ${
                on ? 'border-white/20 bg-white/[0.08]' : 'border-white/[0.06]'
              } ${s.enabled ? '' : 'opacity-50'}`}
            >
              <div className="mt-0.5 flex h-3.5 w-3.5 shrink-0 items-center justify-center">
                {on ? (
                  <span className="text-[9px] text-ok">✓</span>
                ) : (
                  <span className="text-[9px] text-ink-faint">○</span>
                )}
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-ink">{s.display_name || s.name}</span>
                  <span className="font-mono text-[9px] text-ink-faint">v{s.version}</span>
                  {!s.enabled && <span className="text-[9px] text-bad">已停用</span>}
                  {(s.stats.references ?? 0) > 0 && (
                    <span className="text-[9px] text-ink-faint">{s.stats.references} 参考</span>
                  )}
                  {on && <span className="text-[9px] text-ok">已绑定</span>}
                </div>
                <p className="truncate text-[9px] leading-relaxed text-ink-faint">{s.description}</p>
              </div>
            </div>
          )
        })}
      </div>
      {unbound.length > 0 && (
        <p className="mt-2 text-[9px] text-ink-faint">
          {unbound.length} 个技能未绑定（被停用或未启用）
        </p>
      )}
    </div>
  )
}
