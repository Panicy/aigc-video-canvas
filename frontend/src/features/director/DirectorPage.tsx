import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { LockState, Project } from '@/api/types'
import AppHeader from '@/components/AppHeader'
import ScriptPanel from '@/features/director/ScriptPanel'
import StoryboardPanel from '@/features/director/StoryboardPanel'
import ScriptReaderPage from '@/features/director/ScriptReaderPage'

type View = 'reader' | 'edit' | 'advanced'

/**
 * 剧本页（阅读 / 编辑 / 分镜三视图）。
 *
 * `embedded` 用在画布的剧本弹窗里：弹窗自己有标题栏，不能再画全局 AppHeader。
 * 之前是靠外层 CSS 隐藏所有 <header>，结果把每集的集头（第N集 + 标题）也藏了。
 */
export default function DirectorPage({
  onAgent,
  embedded = false,
  active = true,
}: {
  onAgent?: () => void
  embedded?: boolean
  /** 页面当前是否可见：常驻但隐藏时关掉轮询，别在后台空转 */
  active?: boolean
} = {}) {
  const { id = '' } = useParams()
  const [project, setProject] = useState<Project | null>(null)
  const [locks, setLocks] = useState<LockState | null>(null)
  const [view, setView] = useState<View>('reader')
  const [openImportOnEdit, setOpenImportOnEdit] = useState(false)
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
      setLocks(l)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [id])

  useEffect(() => {
    void load()
  }, [load])

  // 弹窗里不需要全局顶栏
  const header = embedded ? null : <AppHeader back={{ to: '/', label: '项目' }} />

  if (loading) {
    return (
      <>
        {header}
        <div className="mx-auto max-w-7xl px-6 py-10 text-sm text-ink-dim">加载中…</div>
      </>
    )
  }

  if (error || !project || !locks) {
    return (
      <>
        {header}
        <div className="mx-auto max-w-7xl px-6 py-10">
          <div className="card border-bad/40 p-6 text-sm text-bad">{error || '项目不存在'}</div>
        </div>
      </>
    )
  }

  if (project.status !== 'locked') {
    return (
      <>
        {header}
        <div className="mx-auto max-w-3xl px-6 py-10">
          <div className="card border-warn/40 p-6">
            <h2 className="text-sm font-medium text-warn">七道前置锁未锁完</h2>
            <p className="mt-2 text-xs leading-relaxed text-ink-dim">
              锁未齐时不能建集、不能切分镜 —— 这是技能要求的硬门槛，服务端会直接拒绝。
            </p>
            <Link to={`/projects/${project.id}`} className="btn-primary mt-4 inline-flex">
              去配置锁
            </Link>
          </div>
        </div>
      </>
    )
  }

  return (
    <div className="flex h-full flex-col">
      {!embedded && <AppHeader back={{ to: '/', label: project.name }} />}

      {view === 'reader' ? (
        <div className="relative min-h-0 flex-1">
          <ScriptReaderPage
            onEdit={() => { setOpenImportOnEdit(false); setView('edit') }}
            onImport={() => { setOpenImportOnEdit(true); setView('edit') }}
            onAdvanced={() => setView('advanced')}
            onAgent={onAgent}
            active={active}
          />
        </div>
      ) : (
        <main className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1400px] px-3 py-4 sm:px-8 sm:py-6">
            <div className="mb-5 flex flex-wrap items-center gap-2">
              <button className="btn-ghost" onClick={() => setView('reader')}>
                ← 返回剧本
              </button>
              <h1 className="text-[20px] font-semibold tracking-tight">{project.name}</h1>
              <span className="pill">{locks.locks.aspect_ratio}</span>
              <span className="pill">{locks.locks.model_version}</span>
              <span className="pill">单段 {locks.segment_max_seconds}s</span>
              <span className="pill">{locks.is_multi_segment ? '多段' : '单段'}</span>
              <Link
                to={`/projects/${project.id}`}
                className="ml-auto text-[12px] text-ink-dim underline-offset-2 hover:text-ink hover:underline"
              >
                查看锁配置
              </Link>
            </div>

            {view === 'edit' ? (
              <ScriptPanel projectId={project.id} locks={locks} initialImportOpen={openImportOnEdit} />
            ) : (
              <StoryboardPanel projectId={project.id} />
            )}
          </div>
        </main>
      )}
    </div>
  )
}
