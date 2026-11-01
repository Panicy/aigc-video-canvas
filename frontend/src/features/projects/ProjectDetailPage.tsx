import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { LockState, Project } from '@/api/types'
import AppHeader from '@/components/AppHeader'
import LockWizard from '@/features/locks/LockWizard'
import SkillBindCard from '@/features/projects/SkillBindCard'

const STATUS_LABEL: Record<Project['status'], string> = {
  draft: '待锁',
  locked: '已锁',
  archived: '归档',
}

const STATUS_TONE: Record<Project['status'], string> = {
  draft: 'tag-warn',
  locked: 'tag-ok',
  archived: 'tag',
}

export default function ProjectDetailPage() {
  const { id = '' } = useParams()
  const [project, setProject] = useState<Project | null>(null)
  const [lockState, setLockState] = useState<LockState | null>(null)
  const [wizardOpen, setWizardOpen] = useState(true)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [p, l] = await Promise.all([
        api.get<Project>(`/projects/${id}`),
        api.get<LockState>(`/projects/${id}/locks`),
      ])
      setProject(p)
      setLockState(l)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [id])

  useEffect(() => {
    void load()
  }, [load])

  if (loading) {
    return (
      <>
        <AppHeader back={{ to: '/', label: '项目' }} />
        <div className="mx-auto max-w-4xl px-6 py-10 text-sm text-ink-dim">加载中…</div>
      </>
    )
  }

  if (error || !project || !lockState) {
    return (
      <>
        <AppHeader back={{ to: '/', label: '项目' }} />
        <div className="mx-auto max-w-4xl px-6 py-10">
          <div className="card border-bad/40 p-6 text-sm text-bad">
            {error || '项目不存在'}
            <button onClick={() => void load()} className="ml-3 underline">
              重试
            </button>
          </div>
        </div>
      </>
    )
  }

  const locked = project.status === 'locked'

  return (
    <>
      <AppHeader back={{ to: '/', label: '项目' }} />
      <main className="mx-auto max-w-[1120px] px-8 py-7">
        <div className="mb-7">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <h1 className="text-[22px] font-semibold tracking-tight">{project.name}</h1>
            <span className={`tag ${STATUS_TONE[project.status]}`}>
              {STATUS_LABEL[project.status]}
            </span>
            <span className="font-mono text-[10px] text-ink-faint">
              锁 v{project.lock_version}
            </span>
          </div>
          <p className="text-[13px] text-ink-dim">{project.description || '暂无描述'}</p>
          <div className="mt-3 flex flex-wrap gap-1.5">
            <span className="pill">计划 {project.episode_count || '—'} 集</span>
            <span className="pill">目标时长 {project.target_duration_s || '—'}s</span>
            <span className="pill">单段上限 {lockState.segment_max_seconds ?? '—'}s</span>
            <span className="pill">{lockState.is_multi_segment ? '多段任务' : '单段任务'}</span>
          </div>
        </div>

        {/* 本剧合规进度（只读概览） */}
        <div className="card mb-3 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 className="section-title mb-0">本剧合规进度</h2>
            <Link to="/rule-core" className="text-[11px] text-accent hover:underline">
              查看规则内核 →
            </Link>
          </div>
          {(() => {
            const reqCount = lockState.required.length
            const doneCount = reqCount - lockState.missing.length
            return (
              <>
                <div className="flex items-center gap-3">
                  <div className="flex-1">
                    <div className="mb-1.5 flex items-center justify-between text-[11px]">
                      <span className="text-ink-dim">
                        已锁 <span className="font-mono text-ink">{doneCount}</span> / {reqCount}
                      </span>
                      <span className={lockState.ready ? 'text-ok' : 'text-warn'}>
                        {lockState.ready
                          ? '七道锁已齐，可进入剧本层'
                          : `缺 ${lockState.missing.length} 项`}
                      </span>
                    </div>
                    <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]">
                      <div
                        className="h-full rounded-full bg-accent transition-all"
                        style={{ width: `${reqCount ? (doneCount / reqCount) * 100 : 0}%` }}
                      />
                    </div>
                  </div>
                </div>
                {lockState.missing.length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {lockState.missing.map((k) => {
                      const d = lockState.definitions.find((x) => x.key === k)
                      return (
                        <span key={k} className="tag tag-warn">
                          {d?.code} {d?.title ?? k}
                        </span>
                      )
                    })}
                  </div>
                )}
              </>
            )
          })()}

          <div className="mt-3 flex items-center justify-between">
            <button
              className="flex items-center gap-1.5 text-[12px] text-ink-dim transition-colors hover:text-ink"
              onClick={() => setWizardOpen((v) => !v)}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
                className={`h-3.5 w-3.5 transition-transform ${wizardOpen ? 'rotate-90' : ''}`}
              >
                <path d="M9 6l6 6-6 6" />
              </svg>
              七道锁向导
            </button>
            <span className="text-[11px] text-ink-faint">本剧的锁在此锁定与升版本</span>
          </div>
        </div>

        {wizardOpen && (
          <div className="max-h-[68vh] overflow-y-auto px-1">
            <LockWizard
              state={lockState}
              onSaved={(next) => {
                setLockState(next)
                setProject({ ...project, status: next.project_status, lock_version: next.lock_version })
              }}
            />
          </div>
        )}

        <div className="mt-9">
          <h2 className="section-title mb-2.5">Agent 技能</h2>
          <SkillBindCard projectId={project.id} />
        </div>

        <div className="mt-9">
          <h2 className="section-title mb-2.5">下一步</h2>
          {locked ? (
            <div>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {[
                  { to: `/projects/${project.id}/canvas`, label: '画布', hint: '节点式编排', mark: '画' },
                  { to: `/projects/${project.id}/script`, label: '剧本', hint: '阅读 / 编辑 / 分镜', mark: '剧' },
                  { to: `/projects/${project.id}/agent`, label: '智能体', hint: '对话驱动全流程', mark: 'AI' },
                  { to: `/projects/${project.id}/assets`, label: '资产库', hint: '出图出片都在这', mark: '资' },
                ].map((item) => (
                  <Link
                    key={item.to}
                    to={item.to}
                    className="card-hover flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.03] px-3.5 py-3"
                  >
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.07] text-[11px] text-ink-dim">
                      {item.mark}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate text-[13px] text-ink">{item.label}</span>
                      <span className="block truncate text-[11px] text-ink-faint">{item.hint}</span>
                    </span>
                  </Link>
                ))}
              </div>
              <p className="mt-3 text-[11px] text-ink-faint">
                锁已冻结，可以建集、写剧本、切分镜了。
              </p>
            </div>
          ) : (
            <div className="rounded-2xl border border-warn/25 bg-warn/[0.06] p-4 text-[12px] leading-relaxed text-ink-dim">
              把上面七道锁逐项选完再提交。锁未齐时服务端会拒绝建集、拒绝切分镜 ——
              这是技能明确要求的硬门槛，不是本平台的额外限制。
            </div>
          )}
        </div>
      </main>
    </>
  )
}
