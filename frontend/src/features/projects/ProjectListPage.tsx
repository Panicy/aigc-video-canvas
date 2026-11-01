import { useCallback, useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { Project } from '@/api/types'
import AppHeader from '@/components/AppHeader'
import NewProjectDialog from '@/features/projects/NewProjectDialog'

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

const SHORTCUTS = [
  {
    key: 'storyboard',
    label: '竖屏短剧',
    hint: '剧本 → 分镜 → 视频',
    icon: 'M4 4h16v10H4zM8 18h8M12 14v4M7 7h4',
  },
  {
    key: 'image2video',
    label: '图生视频',
    hint: '首帧直接动起来',
    icon: 'M3.5 6h10.5v12H3.5zM14 10l6-3v10l-6-3',
  },
  {
    key: 'character',
    label: '角色设定',
    hint: '人设 → 三视图 → 定妆',
    icon: 'M12 4a3.6 3.6 0 1 1 0 7.2 3.6 3.6 0 0 1 0-7.2ZM5 20a7 7 0 0 1 14 0',
  },
  {
    key: 'agent',
    label: '让智能体搭',
    hint: '说一句，它铺节点',
    icon: 'M4 5h16v10H9l-5 4zM8.5 10h.01M12 10h.01M15.5 10h.01',
  },
]

/** 每个项目一个固定的低饱和渐变，避免整块死黑 */
const GRADIENTS = [
  'from-[#0e2a2c] via-[#151a1a] to-[#141414]',
  'from-[#241a2e] via-[#191a1d] to-[#141414]',
  'from-[#2b2317] via-[#1b1a17] to-[#141414]',
  'from-[#16202e] via-[#17191c] to-[#141414]',
]

function gradientOf(id: string) {
  let h = 0
  for (let i = 0; i < id.length; i += 1) h = (h * 31 + id.charCodeAt(i)) % 997
  return GRADIENTS[h % GRADIENTS.length]
}

function Glyph({ d }: { d: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-3.5 w-3.5"
      aria-hidden
    >
      <path d={d} />
    </svg>
  )
}

export default function ProjectListPage() {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const [projects, setProjects] = useState<Project[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState<string | null>(null)
  const [keyword, setKeyword] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await api.get<{ items: Project[]; total: number }>('/projects')
      setProjects(data.items)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // 侧栏「新建项目」跳过来时自动开弹窗；可带 template 预选起点
  useEffect(() => {
    if (params.get('new') === '1') {
      setCreating(params.get('template') || 'storyboard')
      params.delete('new')
      params.delete('template')
      setParams(params, { replace: true })
    }
  }, [params, setParams])

  const shown = keyword
    ? projects.filter((p) => p.name.toLowerCase().includes(keyword.toLowerCase()))
    : projects

  return (
    <div className="min-h-full">
      <AppHeader />

      <main className="mx-auto max-w-[1400px] px-8 py-7">
        {/* 新建入口：liblib 的大虚线卡 */}
        <button
          onClick={() => setCreating('storyboard')}
          className="panel-dashed group flex h-[150px] w-full flex-col items-center justify-center gap-3"
        >
          <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-white text-[20px] leading-none text-black transition-transform duration-200 group-hover:scale-[1.06]">
            +
          </span>
          <span className="text-[13px] text-ink-dim group-hover:text-ink">新建项目开始创作</span>
        </button>

        {/* 常用起点：点一下进向导，对应模板已选好 */}
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {SHORTCUTS.map((s) => (
            <button
              key={s.key}
              onClick={() => setCreating(s.key)}
              className="card-hover flex items-center gap-2.5 rounded-xl bg-white/[0.04] px-3 py-2.5 text-left"
            >
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/[0.07] text-ink-dim">
                <Glyph d={s.icon} />
              </span>
              <span className="min-w-0">
                <span className="block truncate text-[12px] text-ink">{s.label}</span>
                <span className="block truncate text-[10px] text-ink-faint">{s.hint}</span>
              </span>
            </button>
          ))}
        </div>

        {/* 我的项目 */}
        <div className="mt-8 flex items-center gap-3">
          <h2 className="section-title">我的项目</h2>
          <span className="text-[12px] text-ink-faint">{projects.length} 个</span>
          <div className="relative ml-auto w-56">
            <input
              className="field-pill"
              placeholder="搜索项目"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              className="pointer-events-none absolute right-4 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint"
            >
              <circle cx="11" cy="11" r="6.5" />
              <path d="m16 16 4 4" strokeLinecap="round" />
            </svg>
          </div>
        </div>

        {loading && (
          <div className="mt-4 grid gap-x-4 gap-y-6 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <div key={i}>
                <div className="skeleton aspect-video w-full rounded-2xl" />
                <div className="skeleton mt-3 h-3 w-2/3" />
                <div className="skeleton mt-2 h-2.5 w-1/3" />
              </div>
            ))}
          </div>
        )}

        {!loading && error && (
          <div className="mt-4 rounded-2xl border border-bad/30 bg-bad/[0.08] p-5 text-[13px] text-bad">
            {error}
            <button onClick={() => void load()} className="ml-3 underline">
              重试
            </button>
          </div>
        )}

        {!loading && !error && shown.length === 0 && (
          <div className="mt-4 flex flex-col items-center gap-3 rounded-2xl border border-white/[0.06] bg-white/[0.03] px-6 py-14 text-center">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-white/[0.06] text-[16px] text-ink-dim">
              🎬
            </div>
            <div>
              <p className="text-[13px] text-ink">
                {keyword ? '没有匹配的项目' : '还没有项目'}
              </p>
              <p className="mx-auto mt-1 max-w-md text-[12px] leading-relaxed text-ink-faint">
                点上面的虚线卡片新建：选一个起点，画布会跟着一起铺好。也可以选「让智能体搭」，
                说一句需求，它就把节点和连线摆到画布上。
              </p>
            </div>
          </div>
        )}

        {!loading && !error && shown.length > 0 && (
          <div className="mt-4 grid gap-x-4 gap-y-7 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {shown.map((p) => (
              <article
                key={p.id}
                onClick={() => navigate(`/projects/${p.id}`)}
                className="group cursor-pointer"
              >
                <div
                  className={`relative aspect-video overflow-hidden rounded-2xl border border-white/[0.06] bg-gradient-to-br ${gradientOf(p.id)}`}
                >
                  <div className="dot-grid absolute inset-0 opacity-30" />
                  <span className="absolute left-2.5 top-2.5">
                    <span className={`tag ${STATUS_TONE[p.status]}`}>{STATUS_LABEL[p.status]}</span>
                  </span>
                  <span className="absolute inset-0 flex items-center justify-center text-[40px] font-semibold text-white/[0.09] transition-transform duration-300 group-hover:scale-[1.04]">
                    {p.name.slice(0, 1)}
                  </span>
                  <span className="absolute inset-x-2.5 bottom-2.5 flex translate-y-1 items-center justify-between rounded-lg bg-black/50 px-2 py-1 text-[10px] text-white/85 opacity-0 backdrop-blur transition-all duration-200 group-hover:translate-y-0 group-hover:opacity-100">
                    <span>打开项目</span>
                    <span>→</span>
                  </span>
                </div>
                <div className="mt-2.5 flex items-start gap-2">
                  <span className="mt-[3px] flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-white/[0.08] text-[10px] text-ink-dim">
                    {p.name.slice(0, 1)}
                  </span>
                  <div className="min-w-0 flex-1">
                    <h3 className="truncate text-[13px] text-ink">{p.name}</h3>
                    <p className="mt-0.5 line-clamp-1 text-[11px] text-ink-faint">
                      {p.description || '暂无描述'}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[10px] text-ink-faint">
                      <span>{p.episode_count ? `${p.episode_count} 集` : '集数未定'}</span>
                      <span className="text-white/15">·</span>
                      <span>{p.target_duration_s ? `${p.target_duration_s}s` : '时长未定'}</span>
                      <span className="text-white/15">·</span>
                      <span>锁 v{p.lock_version}</span>
                      <span className="ml-auto">{p.created_at.slice(5, 10)}</span>
                    </div>
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
      </main>

      {creating && (
        <NewProjectDialog
          initialTemplate={creating}
          onClose={() => setCreating(null)}
          onCreated={(p, meta) => {
            setCreating(null)
            // 上传剧本已经完成分集落库，直接打开剧本页；空白项目进入画布。
            if (meta.importedEpisodes > 0 || p.episode_count > 0) {
              navigate(p.canvas_id ? `/projects/${p.id}?canvas=${p.canvas_id}&script=1` : `/projects/${p.id}/script`)
            } else if (p.canvas_id) {
              navigate(`/projects/${p.id}?canvas=${p.canvas_id}`)
            } else {
              const intent = meta.idea ? `&intent=${encodeURIComponent(meta.idea)}` : ''
              navigate(`/projects/${p.id}?agent=1${intent}`)
            }
          }}
        />
      )}
    </div>
  )
}
