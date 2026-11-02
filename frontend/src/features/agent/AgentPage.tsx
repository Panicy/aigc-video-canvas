/** Agent 工作台：左会话列表、中对话流、顶部技能与上下文预算。 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Link, useParams } from 'react-router-dom'

import { ApiError, api, tokens } from '@/api/client'
import type {
  AgentEvent,
  AgentMessageRow,
  AgentSession,
  ContextPreview,
  ModelCatalog,
  ProjectSkill,
} from '@/api/types'
import AppHeader from '@/components/AppHeader'
import { Icon } from '@/features/canvas/icons'
import {
  BRAIN_MODEL_CHANGED_EVENT,
  readBrainModelPreference,
  saveBrainModelPreference,
  type BrainModelChangedDetail,
} from '@/features/generation/brainModelPreference'

type LiveBlock =
  | { kind: 'text'; text: string }
  /** 等模型吐第一个字/第一个工具的空窗期占位。没有它，用户会以为发出去没反应。 */
  | { kind: 'thinking'; round: number }
  | { kind: 'tool'; callId: string; name: string; args: Record<string, unknown>; ok?: boolean; summary?: string }

/** 思考中占位：跳动三点 + 已等秒数（超过 4 秒才显秒，避免闪）。 */
function ThinkingCard({ round }: { round: number }) {
  const [sec, setSec] = useState(0)
  useEffect(() => {
    setSec(0)
    const t = window.setInterval(() => setSec((s) => s + 1), 1000)
    return () => window.clearInterval(t)
  }, [round])
  return (
    <div className="flex items-center gap-2 rounded-2xl rounded-tl-md border border-white/[0.06] bg-white/[0.03] px-3.5 py-2.5 text-[12px] text-ink-dim">
      <span className="flex items-center gap-1">
        {[0, 150, 300].map((d) => (
          <span
            key={d}
            className="h-1.5 w-1.5 animate-bounce rounded-full bg-accent/80"
            style={{ animationDelay: `${d}ms` }}
          />
        ))}
      </span>
      <span>{round > 1 ? `第 ${round} 轮处理中` : '正在思考'}</span>
      {sec >= 4 && <span className="font-mono text-[10px] text-ink-faint">{sec}s</span>}
    </div>
  )
}

const TOOL_LABEL: Record<string, string> = {
  get_project: '读项目',
  get_camera_enums: '查机位枚举',
  list_episodes: '列分集',
  get_episode: '读整集',
  upsert_episode: '写剧本',
  list_segments: '列分镜',
  upsert_segment: '写分镜',
  set_shot_camera: '改机位',
  get_beat_coverage: '节拍对账',
  compile_seven_seg: '编译七段式',
  run_qc: '质检',
  run_image: '出图',
  run_video: '出视频',
  get_task: '查任务',
  list_skills: '列技能',
  read_skill_file: '读技能',
  search_skill: '搜技能',
  list_canvases: '列画布',
  get_canvas: '读画布',
  ensure_canvas: '建画布',
  apply_canvas_ops: '改画布',
}

function ToolCard({ b }: { b: Extract<LiveBlock, { kind: 'tool' }> }) {
  const [open, setOpen] = useState(false)
  const running = b.ok === undefined
  const tone = running
    ? 'border-accent/40 bg-accent/8'
    : b.ok
      ? 'border-ok/35 bg-ok/8'
      : 'border-bad/40 bg-bad/10'

  return (
    <div className={`rounded border px-2 py-1.5 text-[11px] ${tone}`}>
      <button className="flex w-full items-center gap-2 text-left" onClick={() => setOpen((v) => !v)}>
        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${running ? 'animate-pulse bg-accent' : b.ok ? 'bg-ok' : 'bg-bad'}`} />
        <span className="shrink-0 font-medium text-ink">{TOOL_LABEL[b.name] ?? b.name}</span>
        <span className="min-w-0 flex-1 truncate text-ink-dim">
          {running ? '执行中…' : (b.summary ?? (b.ok ? 'ok' : '失败'))}
        </span>
        <span className="shrink-0 text-[9px] text-ink-faint">{open ? '收起' : '详情'}</span>
      </button>
      {open && (
        <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-canvas/60 p-1.5 font-mono text-[9px] leading-relaxed text-ink-dim">
          参数 {JSON.stringify(b.args, null, 2)}
        </pre>
      )}
    </div>
  )
}

function Bubble({ m }: { m: AgentMessageRow }) {
  if (m.role === 'tool') {
    return (
      <div className="ml-6">
        <ToolCard
          b={{
            kind: 'tool',
            callId: m.tool_call_id ?? '',
            name: m.tool_name ?? 'tool',
            args: {},
            ok: m.tool_status !== 'error',
            summary: m.summary ?? (m.content || '').slice(0, 120),
          }}
        />
      </div>
    )
  }
  if (m.role === 'assistant') {
    const hasText = m.content.trim().length > 0
    return (
      <div className="space-y-1.5">
        {hasText && (
          <div className="whitespace-pre-wrap rounded-2xl rounded-tl-md border border-white/[0.06] bg-white/[0.04] px-3.5 py-2.5 text-[13px] leading-relaxed text-ink">
            {m.content}
          </div>
        )}
        {(m.tool_calls ?? []).map((c) => (
          <div key={c.id} className="ml-1 text-[10px] text-ink-faint">
            调用 <span className="font-mono text-ink-dim">{TOOL_LABEL[c.function.name] ?? c.function.name}</span>
          </div>
        ))}
      </div>
    )
  }
  return (
    <div className="flex justify-end">
      <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-tr-md border border-white/10 bg-white/[0.09] px-3.5 py-2.5 text-[13px] leading-relaxed text-ink">
        {m.content}
      </div>
    </div>
  )
}

/**
 * 模型下拉：图标 + 名称，原生 select 透明盖在上面。
 *
 * 不用裸 <select>：它自带系统外观，跟深色底板格格不入。
 * 也不用完全自绘：会丢掉移动端原生选择器与键盘可达性。
 * 折中 —— select 透明覆盖在自绘外观上，点哪都能开下拉。
 *
 * `tag` 是常驻的前缀标签（「大脑」）。必须有它：顶栏一排技能 pill 长得
 * 都差不多，没有前缀的话这个芯片会被当成又一个技能，用户根本认不出。
 */
function ModelChip({
  icon,
  tag,
  value,
  options,
  onChange,
  title,
}: {
  icon: ReactNode
  /** 常驻前缀标签，用来跟周围的技能 pill 区分 */
  tag: string
  value: string
  options: { value: string; label: string; disabled?: boolean }[]
  onChange: (v: string) => void
  title: string
}) {
  const current = options.find((o) => o.value === value)
  return (
    <label
      className="group relative inline-flex h-6 max-w-[190px] shrink-0 cursor-pointer items-center gap-1 rounded-md border border-white/[0.10] bg-white/[0.04] pl-1.5 pr-1 text-[10.5px] text-ink-dim transition-colors hover:border-white/[0.18] hover:bg-white/[0.08]"
      title={title}
    >
      <span className="shrink-0 opacity-70">{icon}</span>
      <span className="shrink-0 font-medium text-ink-faint">{tag}</span>
      <span className="min-w-0 truncate">{current?.label ?? ''}</span>
      <svg
        className="h-2.5 w-2.5 shrink-0 opacity-50"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="m6 9 6 6 6-6" />
      </svg>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
        aria-label={title}
      >
        {options.map((o) => (
          <option key={o.value} value={o.value} disabled={o.disabled}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  )
}

/** 面板里的一组模型（带标题，比如「出图模型」） */
function ModelGroup({
  title,
  icon,
  options,
  value,
  onChange,
}: {
  title: string
  icon: ReactNode
  options: { value: string; label: string; hint?: string }[]
  value: string
  onChange: (v: string) => void
}) {
  return (
    <div>
      <div className="mb-1.5 flex items-center gap-1.5 text-[10px] font-medium text-ink-faint">
        <span className="opacity-70">{icon}</span>
        {title}
      </div>
      <div className="space-y-0.5">
        {options.map((o) => {
          const on = o.value === value
          return (
            <button
              key={o.value}
              onClick={() => onChange(o.value)}
              className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] transition-colors ${
                on ? 'bg-accent/15 text-accent' : 'text-ink-dim hover:bg-white/[0.06] hover:text-ink'
              }`}
            >
              <span
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${on ? 'bg-accent' : 'bg-white/20'}`}
              />
              <span className="min-w-0 flex-1 truncate">{o.label}</span>
              {o.hint && (
                <span className="shrink-0 font-mono text-[9.5px] text-ink-faint">{o.hint}</span>
              )}
            </button>
          )
        })}
      </div>
    </div>
  )
}

/**
 * 生成设置面板：出图 / 视频两组模型，收在一个触发按钮后面。
 *
 * 为什么不直接摆三个下拉：出图模型和视频模型是「这次生成用哪个」，
 * 属于操作参数，挤在输入框边上一排反而抢注意力、也分不清谁是谁。
 * 大脑模型是「这轮对话怎么思考」，属于会话配置，放顶栏更合语义。
 */
function GenSettingsMenu({
  imageModel,
  setImageModel,
  videoModel,
  setVideoModel,
  imageOptions,
  videoOptions,
  direction = 'down',
}: {
  imageModel: string
  setImageModel: (v: string) => void
  videoModel: string
  setVideoModel: (v: string) => void
  imageOptions: { value: string; label: string; hint?: string }[]
  videoOptions: { value: string; label: string; hint?: string }[]
  /** 'down' 从按钮下沿往下弹（顶栏用）；'up' 从上沿往上弹（贴近底部时用） */
  direction?: 'down' | 'up'
}) {
  const [open, setOpen] = useState(false)
  const boxRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  /** 面板用 fixed 定位，坐标按触发按钮算。挂到 body 上，避开所有 overflow 裁剪。 */
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)

  const place = useCallback(() => {
    const el = boxRef.current
    if (!el) return
    const r = el.getBoundingClientRect()
    const panelW = 248
    const left = Math.max(8, Math.min(r.left, window.innerWidth - panelW - 8))
    const estH = 120 + imageOptions.length * 26 + videoOptions.length * 26
    let top: number
    if (direction === 'down') {
      // 顶栏：往下弹，撞到屏幕下沿就往上翻
      top = r.bottom + 8 + estH > window.innerHeight - 8 ? r.top - 8 - estH : r.bottom + 8
    } else {
      // 贴底：默认往上弹，撞到上沿就往下翻
      top = r.top - 8 - estH < 8 ? r.bottom + 8 : r.top - 8 - estH
    }
    setPos({ left, top: Math.max(8, top) })
  }, [imageOptions.length, videoOptions.length, direction])

  // 打开时定位；滚动/缩放时跟随
  useEffect(() => {
    if (!open) {
      setPos(null)
      return
    }
    place()
    const onScroll = () => place()
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onScroll)
    return () => {
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', onScroll)
    }
  }, [open, place])

  // 点外面 / 按 Esc 关掉
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node
      if (boxRef.current?.contains(t) || panelRef.current?.contains(t)) return
      setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const curImage = imageOptions.find((o) => o.value === imageModel)
  const curVideo = videoOptions.find((o) => o.value === videoModel)

  return (
    <div className="relative" ref={boxRef}>
      <button
        onClick={() => setOpen((v) => !v)}
        className={`flex h-6 max-w-[168px] items-center gap-1.5 rounded-md border border-white/[0.10] bg-white/[0.04] pl-1.5 pr-1 text-[10.5px] text-ink-dim transition-colors hover:border-white/[0.18] hover:bg-white/[0.08] ${
          open ? 'border-white/[0.18] bg-white/[0.08] text-ink' : ''
        }`}
        title={`生成设置：出图 ${curImage?.label ?? ''} · 视频 ${curVideo?.label ?? ''}`}
      >
        <Icon name="palette" className="h-3 w-3 shrink-0 opacity-70" />
        <span className="shrink-0 font-medium text-ink-faint">生成</span>
        {/* 顶栏横向空间紧张，只留出图模型名；视频用小图标表示选了哪档 */}
        <span className="min-w-0 truncate">{curImage?.label ?? '设置'}</span>
        {curVideo && (
          <span className="shrink-0 text-ink-faint" title={`视频模型：${curVideo.label}`}>
            <Icon name="video" className="h-2.5 w-2.5" />
          </span>
        )}
        <svg
          className="h-2.5 w-2.5 shrink-0 opacity-50"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={panelRef}
            className="fixed z-50 w-[248px] rounded-xl border border-white/10 bg-[#1f1f1f] p-3 shadow-2xl shadow-black/60"
            style={{ left: pos.left, top: pos.top }}
            onClick={(e) => e.stopPropagation()}
          >
            {imageOptions.length > 0 && (
              <ModelGroup
                title="出图模型"
                icon={<Icon name="image" className="h-3 w-3" />}
                options={imageOptions}
                value={imageModel}
                onChange={setImageModel}
              />
            )}
            {videoOptions.length > 0 && (
              <div
                className={
                  imageOptions.length > 0 ? 'mt-3 border-t border-white/[0.07] pt-3' : ''
                }
              >
                <ModelGroup
                  title="视频模型"
                  icon={<Icon name="video" className="h-3 w-3" />}
                  options={videoOptions}
                  value={videoModel}
                  onChange={setVideoModel}
                />
              </div>
            )}
          </div>,
          document.body,
        )}
    </div>
  )
}

export default function AgentPage({
  compact = false,
  bare = false,
  canvasId,
  onCanvasChanged,
  onScriptChanged,
  seed,
  autoSend = false,
}: {
  compact?: boolean
  /** 嵌进别的页面（剧本右栏）用：不画顶栏、去掉外边距，只留对话本体 */
  bare?: boolean
  /** 当前画布：带上它，Agent 就改这张（不带则后端按项目第一张解析） */
  canvasId?: string
  /** Agent 动过画布后回调，父级据此静默重载 */
  onCanvasChanged?: () => void
  /** Agent 动过剧本（大纲/集/场/拍）后回调，剧本页据此刷新，别让两边对不上 */
  onScriptChanged?: () => void
  /** 预填输入（新建项目时把「一句话想法」带过来） */
  seed?: string
  /** 预填后直接发送 */
  autoSend?: boolean
}) {
  const { id: projectId = '' } = useParams()
  const [sessions, setSessions] = useState<AgentSession[]>([])
  const [current, setCurrent] = useState<string>('')
  const [messages, setMessages] = useState<AgentMessageRow[]>([])
  const [live, setLive] = useState<LiveBlock[]>([])
  const [input, setInput] = useState(seed ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [skills, setSkills] = useState<ProjectSkill[]>([])
  const [ctx, setCtx] = useState<ContextPreview | null>(null)
  const [showCtx, setShowCtx] = useState(false)
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null)
  const [llmModel, setLlmModel] = useState('')
  /** 用户选定的出图 / 视频模型：智能体调 run_image / run_video 时按这个来 */
  const [imageModel, setImageModel] = useState('')
  const [videoModel, setVideoModel] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  /** 当前这轮 SSE 的中止手柄 */
  const abortRef = useRef<AbortController | null>(null)
  // 用 ref 存回调：send 是长闭包，直接依赖 props 会拿到旧值
  const onCanvasChangedRef = useRef(onCanvasChanged)
  onCanvasChangedRef.current = onCanvasChanged
  const onScriptChangedRef = useRef(onScriptChanged)
  onScriptChangedRef.current = onScriptChanged
  const switchingModelRef = useRef<string>('')

  const loadSessions = useCallback(async () => {
    if (!projectId) return
    try {
      const [data, sk] = await Promise.all([
        api.get<{ items: AgentSession[] }>(`/projects/${projectId}/agent/sessions`),
        api.get<{ items: ProjectSkill[] }>(`/projects/${projectId}/skills`),
      ])
      setSessions(data.items)
      setSkills(sk.items)
      setCurrent((cur) => cur || data.items[0]?.id || '')
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [projectId])

  useEffect(() => {
    void loadSessions()
    void api
      .get<ModelCatalog>('/models')
      .then((m) => {
        setCatalog(m)
        const availableLlm = (m.catalog?.llm ?? []).filter((item) => {
          const provider = m.providers.find((candidate) => candidate.provider === item.provider)
          return provider?.configured && provider?.enabled
        })
        const savedModel = readBrainModelPreference(projectId)
        setLlmModel(
          (cur) =>
            cur ||
            availableLlm.find((item) => item.model === savedModel)?.model ||
            availableLlm.find((item) => item.model === m.catalog?.default_llm_model)?.model ||
            availableLlm[0]?.model ||
            m.catalog?.default_llm_model ||
            '',
        )
        setImageModel((cur) => cur || m.catalog?.default_model || m.catalog?.image?.[0]?.model || '')
        setVideoModel(
          (cur) => cur || m.catalog?.default_video_model || m.catalog?.video?.[0]?.model || '',
        )
      })
      .catch(() => setCatalog(null))
  }, [loadSessions])

  useEffect(() => {
    const showCreatedSession = (raw: Event) => {
      const event = raw as CustomEvent<{ sessionId?: string }>
      const sessionId = event.detail?.sessionId
      if (!sessionId) return
      void loadSessions().then(() => setCurrent(sessionId))
    }
    window.addEventListener('aidrama:agent-session-created', showCreatedSession)
    return () => window.removeEventListener('aidrama:agent-session-created', showCreatedSession)
  }, [loadSessions])

  const loadMessages = useCallback(async (sid: string) => {
    if (!sid) return
    try {
      const data = await api.get<{ messages: AgentMessageRow[] }>(`/agent/sessions/${sid}`)
      setMessages(data.messages)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '读取会话失败')
    }
  }, [])

  useEffect(() => {
    void loadMessages(current)
  }, [current, loadMessages])

  useEffect(() => {
    const sessionModel = sessions.find((item) => item.id === current)?.model
    if (sessionModel) setLlmModel(sessionModel)
  }, [current, sessions])

  const applyBrainModel = useCallback(
    async (newModel: string, announce = true) => {
      if (!newModel || switchingModelRef.current === newModel) return
      const previousModel = sessions.find((item) => item.id === current)?.model || llmModel
      switchingModelRef.current = newModel
      try {
        if (current && previousModel !== newModel) {
          await api.patch(`/agent/sessions/${current}/model`, { model: newModel })
          setSessions((items) =>
            items.map((item) => (item.id === current ? { ...item, model: newModel } : item)),
          )
        }
        setLlmModel(newModel)
        saveBrainModelPreference(projectId, newModel, 'agent')
        if (announce) {
          setNotice(current ? `已切换大脑模型 → ${newModel}` : `新会话将使用大脑模型：${newModel}`)
        }
      } catch (e) {
        setLlmModel(previousModel)
        if (previousModel) saveBrainModelPreference(projectId, previousModel, 'agent')
        setNotice(`切换模型失败：${e instanceof ApiError ? e.message : '未知错误'}`)
      } finally {
        switchingModelRef.current = ''
      }
    },
    [current, llmModel, projectId, sessions],
  )

  useEffect(() => {
    const syncProjectSelection = (raw: Event) => {
      const detail = (raw as CustomEvent<BrainModelChangedDetail>).detail
      if (detail?.projectId === projectId && detail.source === 'generation') {
        void applyBrainModel(detail.model)
      }
    }
    window.addEventListener(BRAIN_MODEL_CHANGED_EVENT, syncProjectSelection)
    return () => window.removeEventListener(BRAIN_MODEL_CHANGED_EVENT, syncProjectSelection)
  }, [applyBrainModel, projectId])

  // 智能体面板稍后才展开时，也要把项目此前选中的模型应用到当前会话。
  useEffect(() => {
    if (!catalog || !current) return
    const preferred = readBrainModelPreference(projectId)
    const sessionModel = sessions.find((item) => item.id === current)?.model
    const available = catalog.catalog.llm.some((item) => item.model === preferred)
    if (preferred && available && sessionModel && preferred !== sessionModel) {
      void applyBrainModel(preferred, false)
    }
  }, [applyBrainModel, catalog, current, projectId, sessions])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, live])

  const createSession = async () => {
    try {
      const s = await api.post<AgentSession>(`/projects/${projectId}/agent/sessions`, {
        model: llmModel || undefined,
      })
      await loadSessions()
      setCurrent(s.id)
      setMessages([])
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '新建会话失败')
    }
  }

  const openContext = async () => {
    try {
      setCtx(await api.get<ContextPreview>(`/agent/preview-context?project_id=${projectId}`))
      setShowCtx(true)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '读取上下文失败')
    }
  }

  /**
   * 手写 SSE 解析：EventSource 不支持 POST + 自定义 header。
   *
   * 几个必须的兜底（都踩过）：
   * - 会话创建放在 try 里：否则建会话失败是一个未捕获 rejection，界面完全没反应
   * - 发出后立刻插「正在思考」占位：模型首字要等十几秒，空着会被当成卡死
   * - 带 AbortController：长任务能停，fetch 也不会永远挂着把 busy 卡住
   */
  const send = async () => {
    const text = input.trim()
    if (!text || busy) return

    setBusy(true)
    setError(null)
    setNotice(null)
    setInput('')
    setLive([{ kind: 'thinking', round: 1 }])

    const ctrl = new AbortController()
    abortRef.current = ctrl
    let sid = current

    try {
      if (!sid) {
        const s = await api.post<AgentSession>(`/projects/${projectId}/agent/sessions`, {
          model: llmModel || undefined,
        })
        sid = s.id
        setCurrent(sid)
        await loadSessions()
      }

      setMessages((prev) => [
        ...prev,
        {
          id: `local-${Date.now()}`,
          role: 'user',
          content: text,
          tool_calls: null,
          tool_name: null,
          tool_call_id: null,
          tool_status: null,
          tokens: 0,
          loaded_files: null,
          created_at: new Date().toISOString(),
        },
      ])

      const res = await fetch(`/api/v1/agent/sessions/${sid}/chat`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${tokens.access ?? ''}`,
        },
        body: JSON.stringify({
          message: text,
          canvas_id: canvasId || undefined,
          // 用户选的模型：智能体出图/出视频时按这个来，不让它自己换
          image_model: imageModel || undefined,
          video_model: videoModel || undefined,
        }),
        signal: ctrl.signal,
      })
      if (!res.ok || !res.body) {
        const body = await res.json().catch(() => ({}))
        throw new ApiError(res.status, {
          code: body.code ?? 'unknown',
          message: body.message ?? `HTTP ${res.status}`,
          hint: body.hint,
        })
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buf = ''
      let acc = ''

      const apply = (ev: AgentEvent) => {
        // thinking 只在末尾当占位，真实事件一来就撤掉
        const dropThinking = (prev: LiveBlock[]) => prev.filter((b) => b.kind !== 'thinking')

        if (ev.type === 'round') {
          setLive((prev) => [...dropThinking(prev), { kind: 'thinking', round: ev.n }])
        } else if (ev.type === 'text') {
          acc += ev.delta
          setLive((prev) => {
            const base = dropThinking(prev)
            const last = base[base.length - 1]
            if (last?.kind === 'text') {
              return [...base.slice(0, -1), { kind: 'text', text: last.text + ev.delta }]
            }
            return [...base, { kind: 'text', text: ev.delta }]
          })
        } else if (ev.type === 'tool_start') {
          acc = '' // 工具会打断文本块
          setLive((prev) => [
            ...dropThinking(prev),
            { kind: 'tool', callId: ev.call_id, name: ev.name, args: ev.args },
          ])
        } else if (ev.type === 'tool_end') {
          setLive((prev) => {
            const base = prev.map((b) =>
              b.kind === 'tool' && b.callId === ev.call_id
                ? { ...b, ok: ev.ok, summary: ev.summary }
                : b,
            )
            // 工具跑完模型还要再想一轮，补回占位，别让工具卡后面空一片
            return [...dropThinking(base), { kind: 'thinking', round: 0 }]
          })
          // 工具改过画布：等这一帧的 tool 卡片落位后让父级重载，用户能直接看到节点长出来
          if (ev.canvas_changed) {
            window.setTimeout(() => onCanvasChangedRef.current?.(), 120)
          }
          // 改过剧本：让剧本页重新拉一次，否则用户在右栏改了大纲、左边正文区还是旧的
          if (ev.script_changed || ev.storyboard_changed) {
            window.setTimeout(() => onScriptChangedRef.current?.(), 120)
          }
        } else if (ev.type === 'notice') {
          setNotice(ev.message)
        } else if (ev.type === 'error') {
          setError(ev.hint ? `${ev.message} · ${ev.hint}` : ev.message)
        }
      }

      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        buf += decoder.decode(value, { stream: true })
        const chunks = buf.split('\n\n')
        buf = chunks.pop() ?? ''
        for (const chunk of chunks) {
          for (const line of chunk.split('\n')) {
            if (!line.startsWith('data:')) continue
            const payload = line.slice(5).trim()
            if (!payload || payload === '[DONE]') continue
            try {
              apply(JSON.parse(payload) as AgentEvent)
            } catch {
              /* 半截 JSON 忽略，下一个 chunk 会补齐 */
            }
          }
        }
      }
    } catch (e) {
      if (ctrl.signal.aborted) {
        setNotice('已停止生成')
      } else {
        setError(
          e instanceof ApiError
            ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}`
            : '请求失败：服务没响应或网络断了，重发一次试试',
        )
      }
    } finally {
      abortRef.current = null
      setBusy(false)
      setLive([])
      if (sid) await loadMessages(sid)
      await loadSessions()
    }
  }

  /** 中止当前这轮：长任务跑偏时能自救，不用刷新页面。 */
  const stop = () => {
    abortRef.current?.abort()
  }

  // 从「让智能体搭」进来：想法已经带过来了，直接开跑（只跑一次）
  const seededRef = useRef(false)
  useEffect(() => {
    if (!autoSend || seededRef.current) return
    if (!(seed ?? '').trim()) return
    seededRef.current = true
    const t = window.setTimeout(() => void send(), 320)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoSend, seed])

  return (
    <div className="flex h-full flex-col">
      {!bare && <AppHeader back={{ to: `/projects/${projectId}`, label: '返回项目' }} />}

      <div
        className={
          bare
            ? 'flex min-h-0 flex-1 gap-2 overflow-hidden p-2'
            : 'mx-auto flex w-full max-w-[1400px] flex-1 gap-3 overflow-hidden px-6 py-4'
        }
      >
        {/* 左：会话（画布右下浮动卡和嵌入模式里隐藏） */}
        <aside className={compact || bare ? 'hidden' : 'hidden w-56 shrink-0 flex-col gap-2 lg:flex'}>
          <button className="btn-primary w-full" onClick={createSession}>
            + 新对话
          </button>
          <div className="flex-1 space-y-1 overflow-auto pr-0.5">
            {sessions.map((s) => (
              <button
                key={s.id}
                onClick={() => setCurrent(s.id)}
                className={`w-full rounded-lg px-2.5 py-2 text-left transition-colors ${
                  s.id === current
                    ? 'bg-white/[0.08] text-ink'
                    : 'text-ink-dim hover:bg-white/[0.05] hover:text-ink'
                }`}
              >
                <div className="truncate text-[12px]">{s.title}</div>
                <div className="mt-0.5 text-[10px] text-ink-faint">
                  {s.message_count} 条 · {s.total_tokens} token
                </div>
              </button>
            ))}
            {sessions.length === 0 && (
              <p className="px-1 text-[11px] leading-relaxed text-ink-faint">还没有对话</p>
            )}
          </div>
        </aside>

        {/* 中：对话 */}
        <main
          className={`flex min-w-0 flex-1 flex-col overflow-hidden ${
            bare ? '' : 'rounded-2xl border border-white/[0.06] bg-white/[0.02]'
          }`}
        >
          <div className="flex flex-wrap items-center gap-2 border-b border-white/[0.06] px-3 py-2 text-[11px]">
            <span className="text-ink-faint">绑定技能</span>
            {/* 嵌进窄栏时别让技能 pill 铺三行，压成一句 */}
            {bare ? (
              <span className="text-ink-dim">{skills.length} 个已装配</span>
            ) : skills.length === 0 ? (
              <Link to={`/projects/${projectId}`} className="text-warn underline">
                未绑定 —— 到项目页绑定
              </Link>
            ) : (
              skills.map((s) => (
                <span key={s.skill_id} className="pill !h-6 !text-[11px] font-mono">
                  {s.name} v{s.version}
                </span>
              ))
            )}
            {/* 分隔：左边是这轮装了哪些技能，右边是 Agent 生成时用哪些模型 */}
            <span className="mx-0.5 h-3.5 w-px shrink-0 bg-white/[0.12]" />
            <GenSettingsMenu
              direction="down"
              imageModel={imageModel}
              setImageModel={setImageModel}
              videoModel={videoModel}
              setVideoModel={setVideoModel}
              imageOptions={(catalog?.catalog?.image ?? []).map((m) => ({
                value: m.model,
                label: m.label,
                hint: `${m.points}点`,
              }))}
              videoOptions={(catalog?.catalog?.video ?? []).map((m) => ({
                value: m.model,
                label: m.label,
              }))}
            />
            <button className="ml-auto text-ink-faint underline hover:text-ink" onClick={openContext}>
              上下文
            </button>
            {canvasId && !bare && (
              <span className="flex items-center gap-1 rounded-full bg-accent/[0.12] px-2 py-0.5 text-[10px] text-accent">
                <span className="h-1 w-1 rounded-full bg-accent" />
                可改当前画布
              </span>
            )}
          </div>

          {notice && (
            <div className="border-b border-warn/25 bg-warn/[0.08] px-4 py-2 text-[11px] leading-relaxed text-warn">
              {notice}
            </div>
          )}
          {error && (
            <div className="border-b border-bad/25 bg-bad/[0.08] px-4 py-2 text-[11px] leading-relaxed text-bad">
              {error}
            </div>
          )}

          <div ref={scrollRef} className="flex-1 space-y-3 overflow-auto px-4 py-4">
            {messages.length === 0 && live.length === 0 && (
              <div className="py-14 text-center text-[12px] leading-relaxed text-ink-faint">
                直接说要做什么。例如：
                <div className="mt-3 space-y-1.5 font-mono text-[11px] text-ink-dim">
                  {canvasId ? (
                    <>
                      <div>「搭一条 剧本→分镜图→视频 的工作流」</div>
                      <div>「给这段加一个 10 秒的首帧节点」</div>
                      <div>「把视频节点都改成 1080P」</div>
                    </>
                  ) : (
                    <>
                      <div>「把第 1 集剧本写进平台，然后切成分镜」</div>
                      <div>「按机位铁律检查第 1 段」</div>
                      <div>「给第 1 段出分镜图」</div>
                    </>
                  )}
                </div>
              </div>
            )}
            {messages.map((m) => (
              <Bubble key={m.id} m={m} />
            ))}
            {live.map((b, i) =>
              b.kind === 'text' ? (
                <div
                  key={`t-${i}`}
                  className="whitespace-pre-wrap rounded-2xl rounded-tl-md border border-white/[0.06] bg-white/[0.04] px-3.5 py-2.5 text-[13px] leading-relaxed text-ink"
                >
                  {b.text}
                  <span className="ml-0.5 inline-block h-3 w-0.5 animate-pulse bg-accent align-middle" />
                </div>
              ) : b.kind === 'thinking' ? (
                <ThinkingCard key={`k-${i}`} round={b.round} />
              ) : (
                <div key={b.callId} className="ml-4">
                  <ToolCard b={b} />
                </div>
              ),
            )}
          </div>

          <div className="border-t border-white/[0.06] p-3">
            <div className="rounded-xl border border-white/[0.08] bg-[#171717] transition-colors focus-within:border-white/20">
              <textarea
                className="max-h-40 min-h-[44px] w-full resize-none bg-transparent px-3 pt-2.5 text-[13px] leading-relaxed text-ink outline-none placeholder:text-ink-faint"
                placeholder={
                  busy ? '正在回复…可以先打好字，等这条回来再发' : '说一句要做什么…（Enter 发送，Shift+Enter 换行）'
                }
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  // 中文输入法里 Enter 是「上屏选词」，不能当发送，否则拼音打一半就被吞了
                  if (e.nativeEvent.isComposing) return
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    void send()
                  }
                }}
              />
              {/* 下排：左边是「谁在跟你说话」（大脑模型），右边是发送 */}
              <div className="flex items-center gap-1 px-2 pb-2 pt-1">
                <div className="min-w-0 flex-1 overflow-x-auto">
                  {catalog?.catalog?.llm && catalog.catalog.llm.length > 0 && (
                    <ModelChip
                      icon={<Icon name="chat" className="h-3 w-3" />}
                      tag="大脑"
                      value={llmModel}
                      title="大脑模型：决定 Agent 怎么思考、怎么写提示词"
                      options={catalog.catalog.llm.map((m) => {
                        const provider = catalog.providers.find((item) => item.provider === m.provider)
                        const available = Boolean(provider?.configured && provider?.enabled)
                        return {
                          value: m.model,
                          label: `${m.label}${available ? '' : '（不可用）'}`,
                          disabled: !available,
                        }
                      })}
                      onChange={(newModel) => void applyBrainModel(newModel)}
                    />
                  )}
                </div>
                <div className="ml-auto shrink-0 pl-1">
                  {busy ? (
                    <button className="btn-secondary shrink-0" onClick={stop} title="中止这一轮">
                      停止
                    </button>
                  ) : (
                    <button className="btn-primary shrink-0" onClick={send} disabled={!input.trim()}>
                      发送
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </main>
      </div>

      {showCtx && ctx && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 p-4" onClick={() => setShowCtx(false)}>
          <div
            className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl border border-white/10 bg-[#1b1b1b] p-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-2 flex items-center gap-3">
              <h3 className="text-sm font-medium text-ink">上下文装配</h3>
              <span className="text-[10px] text-ink-faint">
                {ctx.stats.chars} / {ctx.stats.budget} 字符 · ≈{ctx.stats.est_tokens} token
              </span>
              <button className="ml-auto text-xs text-ink-faint hover:text-ink" onClick={() => setShowCtx(false)}>
                关闭
              </button>
            </div>
            <div className="mb-2 grid grid-cols-4 gap-2 text-center">
              {[
                ['L0 骨架', ctx.stats.l0_chars],
                ['L1 索引', ctx.stats.l1_chars],
                ['L2 地图', ctx.stats.l2_chars],
                ['工具', ctx.tools.length],
              ].map(([k, v]) => (
                <div key={String(k)} className="rounded border border-border-soft bg-surface px-2 py-1.5">
                  <div className="text-[9px] text-ink-faint">{k}</div>
                  <div className="font-mono text-xs text-ink">{String(v)}</div>
                </div>
              ))}
            </div>
            <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded bg-canvas p-2.5 font-mono text-[10px] leading-relaxed text-ink-dim">
              {ctx.system_prompt}
            </pre>
          </div>
        </div>
      )}
    </div>
  )
}
