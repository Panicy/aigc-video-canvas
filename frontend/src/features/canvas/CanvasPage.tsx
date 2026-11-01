/** 画布页：无限画布 + 节点内参数 + 生成链路 + 版本面板。 */

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  Background,
  BackgroundVariant,
  Controls,
  ReactFlow,
  ReactFlowProvider,
  SelectionMode,
  useReactFlow,
  useStore,
  useViewport,
  type Connection,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'

import { ApiError, api } from '@/api/client'
import type { GenerationTask } from '@/api/types'
import AgentPage from '@/features/agent/AgentPage'
import { useAuth } from '@/features/auth/AuthContext'
import AssetsPage from '@/features/assets/AssetsPage'
import DirectorPage from '@/features/director/DirectorPage'
import ProjectDetailPage from '@/features/projects/ProjectDetailPage'
import { useBalance } from '@/features/billing/useBalance'
import AddNodeMenu from './AddNodeMenu'
import { CanvasContext, type CanvasCtx } from './CanvasContext'
import { EdgePlusMenu, GroupFrame, SelectionToolbar } from './CanvasSelection'
import { Icon, type IconName } from './icons'
import { EdgeCutCtx, LiblibEdge } from './LiblibEdge'
import NodeContextMenu, { type NodeMenuAction } from './NodeContextMenu'
import { nodeTypes } from './nodes'
import { VIDEO_MODELS } from './nodes/PromptPanel'
import { useCanvasDoc, type RFNode } from './useCanvasDoc'
import VersionPanel from './VersionPanel'
import type { CanvasDetail, CanvasMeta, CanvasStale, CanvasSummary } from './types'

const edgeTypes = { liblib: LiblibEdge }

/** 底部平铺节点条：kind=null 为未接入 */
const DOCK_NODES: { kind: string | null; label: string; icon: IconName; badge?: string }[] = [
  { kind: 'text', label: '文本', icon: 'text' },
  { kind: 'image', label: '图片', icon: 'image', badge: 'NEW' },
  { kind: 'video', label: '视频', icon: 'video' },
  { kind: 'compose', label: '合成', icon: 'clapper', badge: 'NEW' },
  { kind: null, label: '智能剪辑', icon: 'wand', badge: 'Beta' },
  { kind: null, label: '音频', icon: 'audio' },
]

/** 把 stale 摘要翻成一句话：剧本 · 段2、段3 · 新增段 7 */
function staleLabel(info: CanvasStale): string {
  const s = info.summary
  if (!s) return '项目数据有改动'
  const list = (arr: number[]) =>
    arr.length > 3 ? `${arr.slice(0, 3).join('、')} 等 ${arr.length} 段` : arr.join('、')

  const bits: string[] = []
  if (s.text_changed) bits.push('剧本')
  if (s.changed.length) bits.push(`段${list(s.changed.map((c) => c.segment_no))}`)
  if (s.added.length) bits.push(`新增段 ${list(s.added)}`)
  if (s.removed.length) bits.push(`删除段 ${list(s.removed)}`)
  // 角色/场景/道具也参与同步，只字不提会让用户以为没变
  if (s.settings_added?.length) bits.push(`新增素材 ${s.settings_added.length}`)
  if (s.settings_changed?.length) bits.push(`素材 ${s.settings_changed.length}`)
  if (s.settings_removed?.length) bits.push(`删除素材 ${s.settings_removed.length}`)
  if (s.assets_added?.length) bits.push(`新增资产 ${s.assets_added.length}`)
  if (s.assets_changed?.length) bits.push(`资产 ${s.assets_changed.length}`)
  if (s.assets_removed?.length) bits.push(`移出资产 ${s.assets_removed.length}`)
  return bits.length ? bits.join(' · ') : '项目数据有改动'
}

/** 画布上的弹窗页 */
const OVERLAY_TITLE: Record<'overview' | 'assets' | 'agent' | 'script', string> = {
  overview: '概览与锁',
  assets: '资产',
  agent: '智能体',
  script: '剧本',
}

/** 左面板「画布」页里，当前画布的节点按类型分组 */
const NODE_GROUPS: { type: string; label: string; icon: IconName }[] = [
  { type: 'text', label: '文本', icon: 'text' },
  { type: 'image', label: '图片', icon: 'image' },
  { type: 'video', label: '视频', icon: 'video' },
  { type: 'audio', label: '音频', icon: 'audio' },
  { type: 'compose', label: '合成', icon: 'clapper' },
  { type: 'asset', label: '素材', icon: 'folder' },
]

type GraphCategory = 'episode' | 'character' | 'scene' | 'prop' | 'storyboard' | 'asset' | 'other'

const GRAPH_CATEGORIES: { key: Exclude<GraphCategory, 'other'>; label: string }[] = [
  { key: 'episode', label: '剧集' },
  { key: 'character', label: '人物' },
  { key: 'scene', label: '场景' },
  { key: 'prop', label: '道具' },
  { key: 'storyboard', label: '分镜' },
  { key: 'asset', label: '生成资产' },
]

function graphCategory(node: RFNode): GraphCategory {
  const data = node.data ?? {}
  if (node.type === 'text' && data.episode_id) return 'episode'
  if (node.type === 'video' && data.segment_id) return 'storyboard'
  if (node.type === 'asset') return 'asset'
  if (node.type === 'image') {
    const kind = String(data.subject_kind ?? '')
    if (kind === 'character' || kind === 'scene' || kind === 'prop') return kind
  }
  return 'other'
}

/** 节点一行摘要：文本用标题、视频用段号、生成类用提示词前 16 字 */
function nodeBrief(n: RFNode): string {
  const d = n.data ?? {}
  if (n.type === 'text') return String(d.title ?? '').trim() || '文本'
  if (n.type === 'video') return `视频${d.segment_no ? ` · 段${d.segment_no}` : ''}`
  if (n.type === 'asset') return String(d.name ?? '素材')
  const p = String(d.prompt ?? '').replace(/\s+/g, ' ').trim()
  if (p) return p.length > 16 ? `${p.slice(0, 16)}…` : p
  return NODE_GROUPS.find((g) => g.type === n.type)?.label ?? '节点'
}

const SAVE_LABEL: Record<string, { text: string; tone: string }> = {
  idle: { text: '已保存', tone: 'text-ink-faint' },
  dirty: { text: '未保存…', tone: 'text-warn' },
  saving: { text: '保存中…', tone: 'text-accent' },
  saved: { text: '已保存', tone: 'text-ok' },
  conflict: { text: '有冲突', tone: 'text-bad' },
  error: { text: '保存失败', tone: 'text-bad' },
}

function ToolButton({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
  children: ReactNode
}) {
  return (
    <button
      title={label}
      onClick={onClick}
      disabled={disabled}
      className="flex h-7 w-8 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink disabled:opacity-30 disabled:hover:bg-transparent"
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="h-4 w-4"
      >
        {children}
      </svg>
    </button>
  )
}

/** 顶栏「⋯」菜单里的一行 */
function TopActionRow({
  name,
  label,
  onClick,
  disabled,
}: {
  name: IconName
  label: string
  onClick: () => void
  disabled?: boolean
}) {
  return (
    <button
      disabled={disabled}
      onClick={onClick}
      className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-[7px] text-left text-[12.5px] transition-colors ${
        disabled
          ? 'cursor-not-allowed text-ink-faint'
          : 'text-ink-dim hover:bg-white/[0.07] hover:text-ink'
      }`}
    >
      <Icon name={name} className="h-4 w-4 shrink-0" />
      <span>{label}</span>
    </button>
  )
}

function CanvasBar({
  projectName,
  list,
  activeId,
  onPick,
  onShare,
  onFitView,
  right,
}: {
  projectName: string
  list: CanvasSummary[]
  activeId: string
  onPick: (id: string) => void
  onShare?: () => void
  onFitView?: () => void
  right?: ReactNode
}) {
  return (
    <div className="absolute inset-x-0 top-0 z-20 flex h-12 items-center gap-1 px-3">
      {/* logo：回项目列表。项目内路由本身就是画布页，链到 /projects/:id 等于原地跳转 */}
      <Link
        to="/"
        title="返回项目列表"
        aria-label="返回项目列表"
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white text-black transition-transform hover:scale-[1.06] active:scale-95"
      >
        <svg viewBox="0 0 24 24" fill="currentColor" className="h-[15px] w-[15px]">
          <path d="M4 5.5A1.5 1.5 0 0 1 5.5 4h4A1.5 1.5 0 0 1 11 5.5v13a1.5 1.5 0 0 1-1.5 1.5h-4A1.5 1.5 0 0 1 4 18.5v-13Zm9 3A1.5 1.5 0 0 1 14.5 7h4A1.5 1.5 0 0 1 20 8.5v10a1.5 1.5 0 0 1-1.5 1.5h-4A1.5 1.5 0 0 1 13 18.5v-10Z" />
        </svg>
      </Link>

      {/* 工作区名。早前这里挂了个 chevron 但没绑任何菜单，点了没反应，删掉免得误导 */}
      <span className="ml-1 max-w-[150px] shrink-0 truncate text-[13px] text-ink">
        {projectName || '未命名工作区'}
      </span>
      <span className="mx-1 h-4 w-px shrink-0 bg-white/[0.12]" />

      {/* 画布切换 */}
      <span className="shrink-0 text-[13px] text-ink-dim">画布</span>
      <select
        className="h-7 max-w-[150px] shrink-0 rounded-md bg-white/[0.06] px-1.5 text-[12px] text-ink outline-none transition-colors hover:bg-white/[0.1]"
        value={activeId}
        onChange={(e) => onPick(e.target.value)}
      >
        {list.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>

      <ToolButton label="分享" onClick={() => onShare?.()}>
        <circle cx="6" cy="12" r="2.4" />
        <circle cx="18" cy="6" r="2.4" />
        <circle cx="18" cy="18" r="2.4" />
        <path d="M8.2 10.8 15.8 7.2M8.2 13.2l7.6 3.6" />
      </ToolButton>
      <ToolButton label="适应视图" onClick={() => onFitView?.()}>
        <path d="M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4" />
      </ToolButton>

      <div className="ml-auto flex items-center gap-2">{right}</div>
    </div>
  )
}

function CanvasInner({ projectId }: { projectId: string }) {
  const [search] = useSearchParams()
  // 新建项目后直接落在这张画布上；agent=1 是「让智能体搭」那条入口
  const wantCanvas = search.get('canvas') ?? ''
  const wantAgent = search.get('agent') === '1'
  // 建完项目智能体就在后台写剧本了，直接打开剧本页让用户看到进度
  const wantScript = search.get('script') === '1'
  const intent = search.get('intent') ?? ''

  const [list, setList] = useState<CanvasSummary[]>([])
  const [activeId, setActiveId] = useState<string>('')
  const [meta, setMeta] = useState<CanvasMeta | null>(null)
  const [showVersions, setShowVersions] = useState(false)
  const [actionsOpen, setActionsOpen] = useState(false)
  const [overlay, setOverlay] = useState<null | 'overview' | 'assets' | 'agent' | 'script'>(
    wantAgent ? 'agent' : wantScript ? 'script' : null,
  )
  /**
   * 剧本弹窗是否已经打开过。
   *
   * 打开过一次就常驻（关闭只是 hidden），因为右栏挂着智能体对话：
   * 关窗即卸载会把 SSE 读流一起掐掉，用户回来只能看到半截结果。
   */
  const [scriptMounted, setScriptMounted] = useState(wantScript)
  useEffect(() => {
    if (overlay === 'script') setScriptMounted(true)
  }, [overlay])
  const [toast, setToast] = useState<{ msg: string; tone: string } | null>(null)
  const [episodes, setEpisodes] = useState<{ id: string; episode_no: number; title: string }[]>([])
  const [busy, setBusy] = useState(false)
  const [projectName, setProjectName] = useState('')
  const [episodeMenu, setEpisodeMenu] = useState(false)
  const [episodeMenuMode, setEpisodeMenuMode] = useState<'create' | 'bind'>('create')
  const [pendingKind, setPendingKind] = useState<string | null>(null)
  const [selMenu, setSelMenu] = useState<{ x: number; y: number } | null>(null)
  const [nodeMenu, setNodeMenu] = useState<{ id: string; x: number; y: number } | null>(null)
  const [paneMenu, setPaneMenu] = useState<{ x: number; y: number; fx: number; fy: number } | null>(null)
  const [panelTab, setPanelTab] = useState<'canvases' | 'assets'>('canvases')
  const [arranging, setArranging] = useState(false)
  /**
   * 画布工具：select=选择/拖动节点，pan=左键移动画布。
   * 框选统一使用 Shift + 拖空白，避免全项目缩小时误把拖节点识别成框选。
   */
  const [tool, setTool] = useState<'select' | 'pan'>('select')
  const fileRef = useRef<HTMLInputElement>(null)
  const flow = useReactFlow()
  const vp = useViewport()
  // 画布可视区尺寸：算「双击放大」的合适 zoom 要用它
  const paneW = useStore((s) => s.width)
  const paneH = useStore((s) => s.height)
  const navigate = useNavigate()
  const { user } = useAuth()
  const { balance } = useBalance()

  const doc = useCanvasDoc(activeId)
  // 项目画布同时最多展示两集：既能对照连续性，也避免一次渲染整部剧拖慢画布。
  const [episodeFilters, setEpisodeFilters] = useState<string[]>([])
  const [showRelations, setShowRelations] = useState(true)
  const [visibleCategories, setVisibleCategories] = useState<Record<GraphCategory, boolean>>({
    episode: true,
    character: true,
    scene: true,
    prop: true,
    storyboard: true,
    asset: true,
    other: true,
  })
  const filterCanvasRef = useRef('')
  // 项目剧集、资产或分镜改过之后画布就“过期”了。不自动覆盖（用户可能正在画布上编辑），
  // 只在这里报一下，让他点一下才同步。
  const [staleInfo, setStaleInfo] = useState<CanvasStale | null>(null)
  const [syncingCanvas, setSyncingCanvas] = useState(false)

  const episodeNodeIds = useMemo(
    () =>
      new Set(
        doc.nodes
          .filter((node) => graphCategory(node) === 'episode')
          .map((node) => String(node.data.episode_id ?? ''))
          .filter(Boolean),
      ),
    [doc.nodes],
  )
  const isProjectGraph = doc.detail?.origin === 'from_project' || episodeNodeIds.size > 1
  const graphEpisodeOptions = useMemo(() => {
    const byId = new Map(episodes.map((episode) => [episode.id, episode]))
    return [...episodeNodeIds]
      .map((id) => {
        const known = byId.get(id)
        const node = doc.nodes.find((item) => String(item.data.episode_id ?? '') === id && item.type === 'text')
        const title = String(node?.data.title ?? '')
        const fallbackNo = Number(title.match(/第\s*(\d+)\s*集/)?.[1] ?? 0)
        return {
          id,
          episode_no: known?.episode_no ?? fallbackNo,
          title: known?.title ?? title.replace(/^第\s*\d+\s*集\s*[·｜|]?\s*/, ''),
        }
      })
      .sort((a, b) => a.episode_no - b.episode_no)
  }, [doc.nodes, episodeNodeIds, episodes])

  useEffect(() => {
    if (!activeId || !doc.detail || filterCanvasRef.current === activeId) return
    filterCanvasRef.current = activeId
    if (doc.detail.origin === 'from_project' && graphEpisodeOptions.length > 0) {
      // 大项目先展示第一集的工作链，避免首屏同时挂载上百节点和几百条边。
      setEpisodeFilters([graphEpisodeOptions[0].id])
      setShowRelations(true)
    } else {
      setEpisodeFilters([])
      setShowRelations(true)
    }
  }, [activeId, doc.detail, graphEpisodeOptions])

  /** 从左面板点某个节点：选中它并把视口居中过去 */
  const focusNode = useCallback(
    (nodeId: string) => {
      const n = doc.nodes.find((x) => x.id === nodeId)
      if (!n) return
      const nodeEpisode = String(
        n.data.episode_id ??
          (Array.isArray(n.data.episode_ids) ? n.data.episode_ids[0] : '') ??
          '',
      )
      if (isProjectGraph && nodeEpisode) {
        setEpisodeFilters((current) => {
          if (current.includes(nodeEpisode)) return current
          if (current.length < 2) return [...current, nodeEpisode]
          return [current[0], nodeEpisode]
        })
      }
      const category = graphCategory(n)
      setVisibleCategories((current) => ({ ...current, [category]: true }))
      doc.onNodesChange([
        ...doc.nodes
          .filter((x) => x.selected && x.id !== nodeId)
          .map((x) => ({ id: x.id, type: 'select' as const, selected: false })),
        { id: nodeId, type: 'select' as const, selected: true },
      ])
      const box = n.measured
      const w = box?.width ?? 320
      const h = box?.height ?? 240
      window.setTimeout(() => {
        void flow.setCenter(n.position.x + w / 2, n.position.y + h / 2, {
          zoom: Math.max(flow.getZoom(), 0.8),
          duration: 400,
        })
      }, 50)
    },
    [doc, flow, isProjectGraph],
  )

  /**
   * 双击节点：把它放大并居中。
   *
   * zoom 不是写死的 —— 按节点自身尺寸和可视区算「刚好铺满但留白」的比例，
   * 再夹在 0.6~1.8 之间：小文本节点不会被放到糊，长竖卡也不会顶出屏幕。
   */
  const zoomToNode = useCallback(
    (nodeId: string) => {
      const n = doc.nodes.find((x) => x.id === nodeId)
      if (!n) return
      const box = n.measured
      const w = box?.width ?? 320
      const h = box?.height ?? 240
      const vw = paneW || window.innerWidth
      const vh = paneH || window.innerHeight
      // 顶栏 48 + 底部工具条 ~92，再留一点呼吸
      const usableW = Math.max(220, vw - 200)
      const usableH = Math.max(220, vh - 200)
      const fit = Math.min(usableW / w, usableH / h)
      const zoom = Math.max(0.6, Math.min(1.8, fit))
      doc.onNodesChange([
        ...doc.nodes
          .filter((x) => x.selected && x.id !== nodeId)
          .map((x) => ({ id: x.id, type: 'select' as const, selected: false })),
        { id: nodeId, type: 'select' as const, selected: true },
      ])
      void flow.setCenter(n.position.x + w / 2, n.position.y + h / 2, {
        zoom,
        duration: 420,
      })
    },
    [doc, flow, paneW, paneH],
  )

  /* 给同类节点编号：卡片标题「图片节点 1 / 视频节点 2」这么来的 */
  const flowNodes = useMemo(() => {
    let candidates = doc.nodes
    if (isProjectGraph && episodeFilters.length > 0) {
      const selectedEpisodeIds = new Set(episodeFilters)
      const belongsToEpisode = (node: RFNode) => {
        const direct = String(node.data.episode_id ?? '')
        const episodeIds = Array.isArray(node.data.episode_ids)
          ? node.data.episode_ids.map(String)
          : []
        return selectedEpisodeIds.has(direct) || episodeIds.some((id) => selectedEpisodeIds.has(id))
      }
      const scoped = new Set(
        doc.nodes
          .filter((node) => node.type !== 'asset' && belongsToEpisode(node))
          .map((node) => node.id),
      )
      // 资产本身通常不重复写 episode_id，通过它连接到的设定/分镜归入本集。
      // 这里只补一层 asset，不能沿共享人物/场景继续扩散，否则一位跨集角色会
      // 把整部剧的节点重新串回来。
      const assetIds = new Set(
        doc.nodes.filter((node) => node.type === 'asset').map((node) => node.id),
      )
      for (const edge of doc.edges) {
        if (scoped.has(edge.source) && assetIds.has(edge.target)) scoped.add(edge.target)
        if (scoped.has(edge.target) && assetIds.has(edge.source)) scoped.add(edge.source)
      }
      candidates = doc.nodes.filter((node) => scoped.has(node.id))
    }
    candidates = candidates.filter((node) => visibleCategories[graphCategory(node)])
    const counts: Record<string, number> = {}
    return candidates.map((n) => {
      const t = String(n.type ?? 'unknown')
      counts[t] = (counts[t] ?? 0) + 1
      let data: Record<string, unknown> = { ...n.data, node_no: counts[t] }
      if (t === 'video') {
        // 旧画布可能存着 liblib 的模型名（平台未接入）—— 展示与提交都归一成真引擎
        const model = String(n.data.model ?? '')
        const known = VIDEO_MODELS.find((m) => m.backend === model)
        if (!known) {
          const issues = (n.data._issues as string[] | undefined)?.filter((i) => !i.includes('平台未接入'))
          data = { ...data, model: 'MiniMax-H3', lib_model: 'seedance-2.5', _issues: issues }
        } else if (known.id !== String(n.data.lib_model ?? '')) {
          data = { ...data, model: known.backend, lib_model: known.id }
        }
      }
      return { ...n, data }
    })
  }, [doc.edges, doc.nodes, episodeFilters, isProjectGraph, visibleCategories])

  const flowEdges = useMemo(
    () => {
      if (!showRelations) return []
      const visibleIds = new Set(flowNodes.map((node) => node.id))
      return doc.edges
        .filter((edge) => visibleIds.has(edge.source) && visibleIds.has(edge.target))
        .map((e) => ({
        ...e,
        // ToonFlow 导入的边带着 "text" 这类源平台 handle 名，v12 找不到对应 Handle 就整条不渲染
        sourceHandle: 'out',
        targetHandle: 'in',
        type: 'liblib' as const,
        }))
    },
    [doc.edges, flowNodes, showRelations],
  )

  useEffect(() => {
    if (!isProjectGraph || flowNodes.length === 0) return
    const timer = window.setTimeout(() => {
      void flow.fitView({ nodes: flowNodes, padding: 0.18, maxZoom: 0.9, duration: 320 })
    }, 80)
    return () => window.clearTimeout(timer)
  }, [episodeFilters, flow, flowNodes, isProjectGraph, visibleCategories])

  /** 多选时的虚线分组框（flow 坐标） */
  const groupBounds = useMemo(() => {
    const sel = doc.nodes.filter((n) => n.selected)
    if (sel.length < 2) return null
    let minX = Infinity
    let minY = Infinity
    let maxX = -Infinity
    let maxY = -Infinity
    for (const n of sel) {
      const w = n.measured?.width ?? n.width ?? 320
      const h = n.measured?.height ?? n.height ?? 440
      minX = Math.min(minX, n.position.x)
      minY = Math.min(minY, n.position.y)
      maxX = Math.max(maxX, n.position.x + w)
      maxY = Math.max(maxY, n.position.y + h)
    }
    return { x: minX, y: minY, w: maxX - minX, h: maxY - minY }
  }, [doc.nodes])

  const selectedGenCount = useMemo(
    () =>
      doc.nodes.filter(
        (n) => n.selected && ['image', 'video', 'asset'].includes(String(n.type)),
      ).length,
    [doc.nodes],
  )

  const notify = useCallback((msg: string, tone: 'ok' | 'warn' | 'bad' = 'ok') => {
    setToast({ msg, tone })
    window.setTimeout(() => setToast(null), 3600)
  }, [])

  /* ---------- 初始化 ---------- */

  const loadList = useCallback(async () => {
    try {
      const data = await api.get<{ items: CanvasSummary[] }>(`/projects/${projectId}/canvases`)
      setList(data.items)
      const saved = localStorage.getItem(`aidrama.canvas.${projectId}`)
      // 优先级：链接指定的画布 → 上次打开的 → 最新一张
      const pick =
        data.items.find((c) => c.id === wantCanvas) ??
        data.items.find((c) => c.id === saved) ??
        data.items[0]
      setActiveId((cur) => cur || pick?.id || '')
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '读取画布列表失败', 'bad')
    }
  }, [projectId, notify, wantCanvas])

  /**
   * 智能体动过画布后的同步。
   *
   * 顺序很重要：先把自己没保存的改动存掉，再拉服务端版本 ——
   * 反过来的话，本地编辑会被直接覆盖掉。存不上（冲突）就停在提示上，别静默丢改动。
   */
  const syncAgentCanvas = useCallback(async () => {
    if (!doc.detail) {
      // 空项目：智能体刚建了画布，列表带出来后 activeId 会自动切过去
      await loadList()
      notify('智能体已建好画布')
      return
    }
    if (doc.saveState === 'dirty' || doc.saveState === 'saving') {
      const ok = await doc.save({ note: 'before agent sync' })
      if (!ok) {
        notify('你有未保存的改动且与画布冲突，先「拉最新」再让智能体改', 'warn')
        return
      }
    }
    await doc.reload()
    await loadList()
    notify('智能体已更新画布')
  }, [doc, loadList, notify])

  /** 画布相对它那一集有没有过期。不轮询，画布版本变了才重查。 */
  const checkStale = useCallback(async () => {
    if (!activeId) {
      setStaleInfo(null)
      return
    }
    try {
      const data = await api.get<CanvasStale>(`/canvases/${activeId}/stale`)
      setStaleInfo(data.applicable && data.stale ? data : null)
    } catch {
      // 查不到就当没事，别让一个辅助提示变成新的噪音源
      setStaleInfo(null)
    }
  }, [activeId])

  /** 双向同步前先保存画布；回写后端会再用项目真值整理一次绑定节点。 */
  const handleSyncCanvas = useCallback(async (direction: 'to_canvas' | 'to_project') => {
    if (!activeId || syncingCanvas) return
    const bound = doc.nodes.some((node) => Boolean(node.data.episode_id))
    if (!bound && direction === 'to_project') {
      setEpisodeMenuMode('bind')
      setEpisodeMenu(true)
      notify('先选择当前画布对应的剧集', 'warn')
      return
    }
    if (doc.saveState === 'dirty' || doc.saveState === 'saving') {
      const ok = await doc.save({ note: `before ${direction} sync` })
      if (!ok) {
        notify('你有未保存的改动且与画布冲突，先「拉最新」再同步', 'warn')
        return
      }
    }
    setSyncingCanvas(true)
    try {
      const result = await api.post<{ report?: { warnings?: string[]; episodes?: number; relations?: number } }>(
        `/canvases/${activeId}/sync`,
        { direction, ...(direction === 'to_canvas' ? { scope: 'project' } : {}) },
      )
      await doc.reload()
      await loadList()
      setStaleInfo(null)
      const warningCount = result.report?.warnings?.length ?? 0
      if (direction === 'to_project') {
        notify(warningCount ? `已回写项目，另有 ${warningCount} 条未覆盖提示` : '剧集、资产和分镜已回写项目')
      } else {
        notify(`已同步 ${result.report?.episodes ?? 0} 集和 ${result.report?.relations ?? 0} 条关联`)
        window.setTimeout(() => void flow.fitView({ padding: 0.1, maxZoom: 0.85, duration: 420 }), 120)
      }
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '同步失败', 'bad')
    } finally {
      setSyncingCanvas(false)
    }
  }, [activeId, doc, flow, loadList, notify, syncingCanvas])

  // 浮层关掉、回到画布时重查一次 —— 用户刚在导演台改完分镜，回来就能看到提示。
  // 切画布时 checkStale 自己会因为 activeId 变化重跑。
  useEffect(() => {
    if (overlay === null) void checkStale()
  }, [overlay, checkStale])

  useEffect(() => {
    void loadList()
    void api
      .get<{ name: string }>(`/projects/${projectId}`)
      .then((p) => setProjectName(p.name))
      .catch(() => setProjectName(''))
    void api
      .get<CanvasMeta>('/canvas-meta')
      .then(setMeta)
      .catch(() => notify('读取画布字典失败', 'bad'))
    void api
      .get<{ items: { id: string; episode_no: number; title: string }[] }>(
        `/projects/${projectId}/episodes-for-canvas`,
      )
      .then((d) => setEpisodes(d.items))
      .catch(() => setEpisodes([]))
  }, [loadList, projectId, notify])

  useEffect(() => {
    if (activeId) localStorage.setItem(`aidrama.canvas.${projectId}`, activeId)
  }, [activeId, projectId])

  /* ---------- 生成 ---------- */

  const pollTask = useCallback(
    async (taskId: string, nodeId: string) => {
      for (let i = 0; i < 400; i += 1) {
        await new Promise((r) => window.setTimeout(r, 2500))
        try {
          const task = await api.get<GenerationTask & { error_message?: string }>(
            `/generations/${taskId}`,
          )
          doc.updateNodeData(nodeId, {
            status: task.status,
            task_id: taskId,
            ...(task.status === 'failed'
              ? { error: task.error_message ?? '生成失败，积分已退回' }
              : {}),
          })
          if (task.status === 'succeeded' && task.asset_id) {
            const asset = await api.get<{
              id: string
              name: string
              url?: string
              thumb_url?: string
              kind: string
            }>(`/assets/${task.asset_id}`)
            doc.updateNodeData(nodeId, {
              asset_id: asset.id,
              url: asset.url,
              thumb_url: asset.thumb_url,
              status: 'succeeded',
              error: null,
            })
            return asset
          }
          if (['failed', 'cancelled'].includes(task.status)) return null
        } catch {
          /* 网络抖动继续等 */
        }
      }
      return null
    },
    [doc],
  )

  const runImage = useCallback(
    async (nodeId: string) => {
      const node = doc.nodes.find((n) => n.id === nodeId)
      if (!node) return
      const refs = doc
        .incoming(nodeId)
        .filter((n) => n.type === 'asset' && n.data.asset_id)
        .map((n) => String(n.data.asset_id))
      doc.updateNodeData(nodeId, { status: 'queued', error: null })
      try {
        const task = await api.post<GenerationTask>(
          `/projects/${projectId}/generations/image`,
          {
            prompt: String(node.data.prompt ?? ''),
            model: String(node.data.model ?? 'gpt-image-2'),
            aspect_ratio: String(node.data.aspect_ratio ?? '9:16'),
            reference_asset_ids: refs,
            target_kind: 'project',
            created_via: 'canvas',
            force: true,
          },
        )
        doc.updateNodeData(nodeId, { task_id: task.id, status: task.status })
        notify(`已提交出图 · 预计 ${task.points_estimated} 点`)
        const asset = await pollTask(task.id, nodeId)
        if (asset) {
          notify('出图完成')
          spawnAsset(nodeId, asset)
        }
      } catch (e) {
        doc.updateNodeData(nodeId, {
          status: 'failed',
          error: e instanceof ApiError ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}` : '提交失败',
        })
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [doc, projectId, pollTask, notify],
  )

  const runVideo = useCallback(
    async (nodeId: string) => {
      const node = doc.nodes.find((n) => n.id === nodeId)
      if (!node) return
      const firstFrame = doc
        .incoming(nodeId)
        .filter((n) => n.type === 'asset' && n.data.media_kind === 'image' && n.data.asset_id)
        .map((n) => String(n.data.asset_id))[0]
      doc.updateNodeData(nodeId, { status: 'queued', error: null })
      try {
        // 平台真实引擎只有 MiniMax-H3 / minimax-h3-lite：下拉里那些 liblib 名字
        // 只是壳，提交时统一映射过去，否则后端会以「模型未接入」拒掉
        const rawModel = String(node.data.model ?? 'MiniMax-H3')
        const model = VIDEO_MODELS.some((m) => m.backend === rawModel)
          ? rawModel
          : 'MiniMax-H3'
        const task = await api.post<GenerationTask>(
          `/projects/${projectId}/generations/video`,
          {
            prompt: String(node.data.prompt ?? ''),
            model,
            resolution: String(node.data.resolution ?? '480P'),
            ratio: String(node.data.ratio ?? '9:16'),
            duration: Number(node.data.duration ?? 5),
            segment_id: node.data.segment_id ?? undefined,
            first_frame_asset_id: node.data.first_frame_asset_id ?? firstFrame,
            created_via: 'canvas',
            force: true,
          },
        )
        doc.updateNodeData(nodeId, { task_id: task.id, status: task.status })
        notify(`已提交视频 · 预计 ${task.points_estimated} 点，约 1~5 分钟`)
        const asset = await pollTask(task.id, nodeId)
        if (asset) {
          notify('视频生成完成')
          spawnAsset(nodeId, asset)
        }
      } catch (e) {
        doc.updateNodeData(nodeId, {
          status: 'failed',
          error: e instanceof ApiError ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}` : '提交失败',
        })
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [doc, projectId, pollTask, notify],
  )

  const refreshNode = useCallback(
    async (nodeId: string) => {
      if (!doc.detail) return
      try {
        const data = await api.get<{
          segment?: { target_duration_s: number; shots: number; qc_status: string; render_asset_id: string | null } | null
          asset?: { id: string; url?: string; thumb_url?: string } | null
          warning?: string
        }>(`/canvases/${doc.detail.id}/resolve-node/${nodeId}`)
        const patch: Record<string, unknown> = {}
        if (data.segment) {
          patch.duration = Math.max(4, Math.min(30, Math.round(data.segment.target_duration_s)))
          patch.segment_shots = data.segment.shots
          patch.segment_qc = data.segment.qc_status
        }
        if (data.asset) {
          patch.asset_id = data.asset.id
          patch.url = data.asset.url
          patch.thumb_url = data.asset.thumb_url
        }
        doc.updateNodeData(nodeId, patch)
        notify(data.warning ?? '已刷新')
      } catch (e) {
        notify(e instanceof ApiError ? e.message : '刷新失败', 'bad')
      }
    },
    [doc, notify],
  )

  const spawnAsset = useCallback(
    (
      sourceNodeId: string,
      asset: { id: string; name: string; url?: string; thumb_url?: string; kind: string },
    ) => {
      const src = doc.nodes.find((n) => n.id === sourceNodeId)
      if (!src) return
      if (doc.nodes.some((n) => n.id === `asset_${asset.id}`)) return
      doc.addNode({
        id: `asset_${asset.id}`,
        type: 'asset',
        position: { x: src.position.x + 400, y: src.position.y },
        data: {
          kind: 'asset',
          asset_id: asset.id,
          name: asset.name,
          anchor_code: '',
          media_kind: asset.kind === 'video' ? 'video' : asset.kind === 'audio' ? 'audio' : 'image',
          url: asset.url,
          thumb_url: asset.thumb_url,
        },
      } as RFNode)
      doc.connect({
        id: `e_${sourceNodeId}_${asset.id}`,
        source: sourceNodeId,
        target: `asset_${asset.id}`,
        sourceHandle: 'out',
        targetHandle: 'in',
        data: { source_type: asset.kind === 'video' ? 'VIDEO' : 'IMAGE' },
      })
    },
    [doc],
  )

  /* ---------- 节点操作 ---------- */

  const addNodeOfKind = useCallback(
    (
      kind: string,
      at?: { x: number; y: number; belowY?: number; centerX?: number },
      patch?: Record<string, unknown>,
      opts?: { anchor?: 'click' | 'topLeft' },
    ): string => {
      // 各类型默认占位尺寸（新节点还没有 measured，用它算排布）
      const SIZE: Record<string, { w: number; h: number }> = {
        text: { w: 300, h: 260 },
        image: { w: 300, h: 460 },
        video: { w: 372, h: 560 },
        compose: { w: 260, h: 180 },
      }
      const size = SIZE[kind] ?? { w: 320, h: 320 }
      const GAP = 80
      const GRID = 20
      const snap = (v: number) => Math.round(v / GRID) * GRID

      // 和所有已有节点做一次防重叠：dir=down 往下让，dir=right 向右让
      const placeFree = (x0: number, y0: number, dir: 'down' | 'right' = 'down') => {
        let x = snap(x0)
        let y = snap(y0)
        const blockedBy = (xx: number, yy: number) =>
          doc.nodes.filter((n) => {
            const nw = n.measured?.width ?? 320
            const nh = n.measured?.height ?? 240
            return (
              xx < n.position.x + nw + 24 &&
              xx + size.w + 24 > n.position.x &&
              yy < n.position.y + nh + 24 &&
              yy + size.h + 24 > n.position.y
            )
          })
        let guard = 0
        if (dir === 'right') {
          let blockers = blockedBy(x, y)
          while (blockers.length > 0 && guard < 40) {
            x = snap(
              Math.max(...blockers.map((n) => n.position.x + (n.measured?.width ?? 320) + 24)),
            )
            blockers = blockedBy(x, y)
            guard += 1
          }
        } else {
          while (blockedBy(x, y).length > 0 && guard < 60) {
            y += 40
            guard += 1
          }
        }
        return { x, y }
      }

      let x: number
      let y: number
      if (at && opts?.anchor === 'topLeft') {
        // 显式给左上角（框选后新建节点走这条）：优先贴选区右侧同一行；
        // 如果右侧被别的节点占满、要跨很远，就改到选区正下方另起一行
        let p = placeFree(at.x, at.y, 'right')
        if (at.belowY !== undefined && p.x > at.x + size.w + 240) {
          const cx = at.centerX ?? at.x + size.w / 2
          p = placeFree(cx - size.w / 2, at.belowY, 'down')
        }
        x = p.x
        y = p.y
      } else if (at) {
        const p = placeFree(at.x - 130, at.y - 80)
        x = p.x
        y = p.y
      } else if (doc.nodes.length === 0) {
        x = 0
        y = 0
      } else {
        // 自动排布：新节点另起一列，右缘留 80px；与最上面的节点顶对齐
        const tops = doc.nodes.map((n) => n.position.y)
        const rights = doc.nodes.map((n) => n.position.x + (n.measured?.width ?? 320))
        const p = placeFree(Math.max(...rights) + GAP, Math.min(...tops))
        x = p.x
        y = p.y
      }
      const defaults = meta?.node_kinds.find((k) => k.kind === kind)?.defaults ?? {}
      // liblib 默认就是最新档：新建图片节点直接给 2.5 Pro
      const preset: Record<string, unknown> =
        kind === 'image' ? { model: 'gpt-image-2.5' } : {}
      const id = `${kind}_${Math.random().toString(36).slice(2, 10)}`
      doc.addNode({
        id,
        type: kind,
        position: { x, y },
        data: { ...defaults, ...preset, ...patch, kind },
      } as RFNode)
      if (!at) {
        // 新节点可能落在视口外：平移过去（保持当前缩放，不用 fitView 打断视线）
        window.setTimeout(() => {
          void flow.setCenter(x + size.w / 2, y + size.h / 2, {
            zoom: Math.min(Math.max(flow.getZoom(), 0.5), 1),
            duration: 350,
          })
        }, 60)
      }
      return id
    },
    [doc, flow, meta],
  )

  const onConnect = useCallback(
    (c: Connection) => {
      if (!c.source || !c.target) return
      const src = doc.nodes.find((n) => n.id === c.source)
      const typeMap: Record<string, string> = {
        text: 'STRING',
        image: 'IMAGE',
        video: 'VIDEO',
        compose: 'VIDEO',
        agent: 'STRING',
        asset: String(src?.data.media_kind ?? 'image').toUpperCase(),
      }
      doc.connect({
        id: `e_${c.source}_${c.target}`,
        source: c.source,
        target: c.target,
        sourceHandle: c.sourceHandle ?? 'out',
        targetHandle: c.targetHandle ?? 'in',
        data: { source_type: (typeMap[String(src?.type ?? '')] ?? 'FILE') as 'STRING' },
      })
    },
    [doc],
  )

  /* ---------- 导入 / 从分集生成 ---------- */

  const importFile = async (file: File) => {
    setBusy(true)
    try {
      const text = await file.text()
      const parsed = JSON.parse(text)
      const data = await api.post<CanvasDetail & { report?: { warnings?: string[] } }>(
        `/projects/${projectId}/canvases/import`,
        { doc: parsed, name: file.name.replace(/\.json$/i, ''), format: 'auto' },
      )
      await loadList()
      setActiveId(data.id)
      const warns = data.report?.warnings ?? []
      notify(
        `已导入 ${data.node_count} 节点 / ${data.edge_count} 连线` +
          (warns.length ? `，${warns.length} 条提示` : ''),
        warns.length ? 'warn' : 'ok',
      )
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '导入失败，检查文件是否为合法 JSON', 'bad')
    } finally {
      setBusy(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const createFromEpisode = async (episodeId: string) => {
    if (!episodeId) return
    setBusy(true)
    try {
      const data = await api.post<CanvasDetail>(`/projects/${projectId}/canvases/from-episode`, {
        episode_id: episodeId,
      })
      await loadList()
      setActiveId(data.id)
      notify(`已铺开 ${data.node_count} 个节点`)
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '生成失败', 'bad')
    } finally {
      setBusy(false)
    }
  }

  const bindCurrentCanvas = async (episodeId: string) => {
    if (!activeId || !episodeId) return
    if (doc.saveState === 'dirty' || doc.saveState === 'saving') {
      const ok = await doc.save({ note: 'before episode binding' })
      if (!ok) {
        notify('画布尚未保存，先处理保存冲突再绑定剧集', 'warn')
        return
      }
    }
    setBusy(true)
    setSyncingCanvas(true)
    try {
      const data = await api.post<{ report?: { reused_placeholders?: Record<string, number> } }>(
        `/canvases/${activeId}/sync`,
        { direction: 'to_canvas', episode_id: episodeId },
      )
      await doc.reload()
      await loadList()
      setStaleInfo(null)
      const reused = Object.values(data.report?.reused_placeholders ?? {}).reduce((a, b) => a + b, 0)
      notify(reused ? `已绑定剧集，并复用 ${reused} 个模板节点` : '已绑定剧集并同步到当前画布')
      window.setTimeout(() => void flow.fitView({ padding: 0.18, maxZoom: 1, duration: 360 }), 120)
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '绑定剧集失败', 'bad')
    } finally {
      setBusy(false)
      setSyncingCanvas(false)
    }
  }

  // 空画布入口：新建画布，等它加载完再把对应节点补进去
  const createWithNode = async (kind: string) => {
    setBusy(true)
    try {
      const data = await api.post<CanvasDetail>(`/projects/${projectId}/canvases`, {
        name: `画布 ${list.length + 1}`,
      })
      await loadList()
      setPendingKind(kind)
      setActiveId(data.id)
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '新建失败', 'bad')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (pendingKind && activeId && doc.detail?.id === activeId) {
      addNodeOfKind(pendingKind)
      setPendingKind(null)
    }
  }, [pendingKind, activeId, doc.detail, addNodeOfKind])

  /* ---------- 上下文 ---------- */

  const ctx = useMemo<CanvasCtx>(
    () => ({
      canvasId: doc.detail?.id ?? '',
      projectId,
      meta,
      prices: doc.detail?.prices ?? {},
      updateNode: doc.updateNodeData,
      removeNode: doc.removeNode,
      duplicateNode: (id) => {
        const n = doc.nodes.find((x) => x.id === id)
        if (!n) return
        doc.addNode({
          ...n,
          id: `${n.type}_${Math.random().toString(36).slice(2, 10)}`,
          position: { x: n.position.x + 40, y: n.position.y + 60 },
          selected: false,
        } as RFNode)
      },
      incoming: doc.incoming,
      spawnAssetNode: (srcId, asset) =>
        spawnAsset(srcId, { ...asset, kind: asset.kind }),
      priceOf: doc.priceOf,
      multiSelected: doc.nodes.filter((n) => n.selected).length > 1,
      presets: meta?.camera_presets ?? [],
      runImage,
      runVideo,
      refreshNode,
      toast: notify,
    }),
    [doc, projectId, meta, runImage, runVideo, refreshNode, notify, spawnAsset],
  )

  const saveLabel = SAVE_LABEL[doc.saveState] ?? SAVE_LABEL.idle

  const handleShare = useCallback(() => {
    const url = `${window.location.origin}/projects/${projectId}/canvas`
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(url).then(
        () => notify('画布链接已复制', 'ok'),
        () => notify('复制失败', 'bad'),
      )
    } else {
      notify('画布链接已复制', 'ok')
    }
  }, [projectId, notify])

  const handleFitView = useCallback(() => {
    void flow.fitView({ padding: 0.25, maxZoom: 1 })
  }, [flow])

  /* ---------- 多选操作 ---------- */

  const duplicateSelected = useCallback(() => {
    const sel = doc.nodes.filter((n) => n.selected)
    if (sel.length === 0) return
    sel.forEach((n) => {
      doc.addNode({
        ...n,
        id: `${n.type}_${Math.random().toString(36).slice(2, 10)}`,
        position: { x: n.position.x + 48, y: n.position.y + 64 },
        selected: false,
      } as RFNode)
    })
    notify(`已创建 ${sel.length} 个副本`)
  }, [doc, notify])

  const downloadDoc = useCallback(() => {
    const blob = new Blob([JSON.stringify(doc.serialize(), null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${projectName || 'canvas'}.json`
    a.click()
    URL.revokeObjectURL(a.href)
    notify('已导出 JSON')
  }, [doc, projectName, notify])

  /* ---------- 节点右键菜单 ---------- */

  const clipboardRef = useRef<RFNode | null>(null)

  const copyNode = useCallback(
    (id: string) => {
      const n = doc.nodes.find((x) => x.id === id)
      if (!n) return
      clipboardRef.current = JSON.parse(JSON.stringify(n)) as RFNode
      notify('已复制节点')
    },
    [doc, notify],
  )

  const pasteNode = useCallback(() => {
    const n = clipboardRef.current
    if (!n) return
    const id = `${n.type}_${Math.random().toString(36).slice(2, 10)}`
    doc.addNode({
      ...n,
      id,
      position: { x: n.position.x + 60, y: n.position.y + 60 },
      selected: false,
    } as RFNode)
    clipboardRef.current = { ...n, position: { x: n.position.x + 60, y: n.position.y + 60 } }
    notify('已粘贴节点')
  }, [doc, notify])

  const duplicateNode = useCallback(
    (id: string) => {
      const n = doc.nodes.find((x) => x.id === id)
      if (!n) return
      doc.addNode({
        ...n,
        id: `${n.type}_${Math.random().toString(36).slice(2, 10)}`,
        position: { x: n.position.x + 48, y: n.position.y + 64 },
        selected: false,
      } as RFNode)
      notify('已创建副本')
    },
    [doc, notify],
  )

  const copyNodeText = useCallback(
    (id: string) => {
      const n = doc.nodes.find((x) => x.id === id)
      if (!n) return
      const text =
        String(n.data.prompt ?? '') || String(n.data.content ?? '') || String(n.data.url ?? '')
      if (!text) {
        notify('该节点没有可复制的文本', 'warn')
        return
      }
      void navigator.clipboard?.writeText(text)
      notify('已复制到剪贴板')
    },
    [doc, notify],
  )

  const downloadNode = useCallback(
    (id: string) => {
      const n = doc.nodes.find((x) => x.id === id)
      const url = n ? String(n.data.url ?? '') : ''
      if (!url) {
        notify('该节点还没有生成结果', 'warn')
        return
      }
      const a = document.createElement('a')
      a.href = url
      a.download = `${n?.type ?? 'node'}-${id}`
      a.target = '_blank'
      a.click()
    },
    [doc, notify],
  )

  const handleNodeMenu = useCallback(
    (action: NodeMenuAction) => {
      const id = nodeMenu?.id
      if (!id) return
      switch (action) {
        case 'saveAsset':
          void saveNow(doc, notify)
          notify('已保存到资产')
          break
        case 'createSubject':
          notify('创建主体即将上线', 'warn')
          break
        case 'download':
          downloadNode(id)
          break
        case 'copy':
          copyNode(id)
          break
        case 'duplicate':
          duplicateNode(id)
          break
        case 'paste':
          pasteNode()
          break
        case 'delete':
          doc.removeNode(id)
          break
        case 'copyText':
          copyNodeText(id)
          break
      }
      setNodeMenu(null)
    },
    [nodeMenu, doc, notify, saveNow, downloadNode, copyNode, duplicateNode, pasteNode, copyNodeText],
  )

  // 点空白画布：收起所有浮层菜单，避免残留拦截后续操作
  const handlePaneClick = useCallback(() => {
    setPaneMenu(null)
    setSelMenu(null)
    setNodeMenu(null)
  }, [])

  /** 按比例预设重排：后端按节点类型/画幅重摆剧本·段·设定图，其它节点原地不动 */
  const relayoutByPreset = useCallback(async () => {
    if (!activeId) return
    try {
      const data = await api.post<{ report?: { moved?: number; ratio_fixed?: string[] } }>(
        `/canvases/${activeId}/relayout`,
        {},
      )
      await doc.reload()
      const moved = data.report?.moved ?? 0
      notify(moved ? `已按预设重排 ${moved} 个节点` : '布局已符合预设，无需重排')
      if (moved) {
        window.setTimeout(() => void flow.fitView({ padding: 0.22, maxZoom: 1, duration: 320 }), 120)
      }
    } catch (e) {
      notify(e instanceof ApiError ? e.message : '按预设重排失败', 'bad')
    }
  }, [activeId, doc, flow, notify])

  /** 整理对齐：按当前位置排序，按行等距排布（3 列），带过渡动画 */
  const tidyNodes = useCallback(() => {
    if (doc.nodes.length < 2) return
    const GAP_X = 80
    const GAP_Y = 90
    const PER_ROW = 3
    const sorted = [...doc.nodes].sort(
      (a, b) => a.position.y - b.position.y || a.position.x - b.position.x,
    )
    let x = 0
    let y = 0
    let rowH = 0
    const changes = sorted.map((n, i) => {
      const w = n.measured?.width ?? 320
      const h = n.measured?.height ?? 240
      if (i > 0 && i % PER_ROW === 0) {
        x = 0
        y += rowH + GAP_Y
        rowH = 0
      }
      const pos = { x: Math.round(x), y: Math.round(y) }
      x += w + GAP_X
      rowH = Math.max(rowH, h)
      return { id: n.id, type: 'position' as const, position: pos }
    })
    setArranging(true)
    doc.onNodesChange(changes)
    window.setTimeout(() => {
      void flow.fitView({ padding: 0.22, maxZoom: 1, duration: 320 })
      window.setTimeout(() => setArranging(false), 380)
    }, 60)
    notify('已整理对齐')
  }, [doc, flow, notify])

  // 快捷键：⌘C 复制节点 / ⌘D 创建副本 / ⌘V 粘贴 / ⌘⌫ 删除
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return
      const k = e.key.toLowerCase()
      if (!(e.metaKey || e.ctrlKey)) {
        // 单键切换画布工具：V 框选 / H 移动
        if (k === 'v') setTool('select')
        else if (k === 'h') setTool('pan')
        return
      }
      const sel = doc.nodes.filter((n) => n.selected)
      if (k === 'c' && sel.length > 0) {
        e.preventDefault()
        copyNode(sel[0].id)
      } else if (k === 'd' && sel.length > 0) {
        e.preventDefault()
        duplicateNode(sel[0].id)
      } else if (k === 'v') {
        e.preventDefault()
        pasteNode()
      } else if (e.key === 'Backspace' && sel.length > 0) {
        e.preventDefault()
        sel.forEach((n) => doc.removeNode(n.id))
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [doc, copyNode, duplicateNode, pasteNode])

  /* ---------- 多选工具条「新建节点」 ---------- */

  const handleSelMenuPick = useCallback(
    (kind: string, patch?: Record<string, unknown>) => {
      if (!kind) {
        notify('该节点类型即将上线', 'warn')
        return
      }
      const sel = doc.nodes.filter((n) => n.selected)
      // 落点 = 选中区域的右边缘再留 80px，竖直方向与选区顶部对齐；不再插进选区里
      const GAP = 80
      const at = sel.length
        ? {
            x:
              Math.max(...sel.map((n) => n.position.x + (n.measured?.width ?? 320))) + GAP,
            y: Math.min(...sel.map((n) => n.position.y)),
            belowY:
              Math.max(...sel.map((n) => n.position.y + (n.measured?.height ?? 240))) + GAP,
            centerX:
              (Math.min(...sel.map((n) => n.position.x)) +
                Math.max(...sel.map((n) => n.position.x + (n.measured?.width ?? 320)))) /
              2,
          }
        : undefined
      const newId = addNodeOfKind(kind, at, patch, { anchor: 'topLeft' })
      sel.forEach((n) => {
        if (n.id === newId) return
        doc.connect({
          id: `e_${n.id}_${newId}`,
          source: n.id,
          target: newId,
          sourceHandle: 'out',
          targetHandle: 'in',
          data: { source_type: 'FILE' },
        })
      })
      // 新节点可能落在视口外：把它带进视野（保持缩放，不整屏 fitView）
      window.setTimeout(() => {
        const el = document.querySelector<HTMLElement>(
          `.react-flow__node[data-id="${newId}"]`,
        )
        if (!el) return
        const r = el.getBoundingClientRect()
        const pad = 80
        const off =
          r.left < pad ||
          r.top < 96 ||
          r.right > window.innerWidth - pad ||
          r.bottom > window.innerHeight - pad
        if (!off) return
        const c = flow.screenToFlowPosition({
          x: r.left + r.width / 2,
          y: r.top + r.height / 2,
        })
        void flow.setCenter(c.x, c.y, {
          zoom: Math.min(Math.max(flow.getZoom(), 0.5), 1),
          duration: 320,
        })
      }, 80)
    },
    [doc, addNodeOfKind, notify, flow],
  )

  /* ---------- 顶栏右侧 + 底部工具栏（空画布/主画布共用） ---------- */

  // 项目功能浮层：智能体=右下对话卡 / 资产=左侧面板 / 概览与锁+剧本=顶部居中弹窗
  const overlayHeader = (
    <div className="flex h-10 shrink-0 items-center gap-2 border-b border-white/[0.06] px-3.5">
      <span className="h-1.5 w-1.5 rounded-full bg-accent" />
      <span className="text-[12.5px] font-medium">{overlay ? OVERLAY_TITLE[overlay] : ''}</span>
      <button
        className="ml-auto flex h-6 w-6 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
        onClick={() => setOverlay(null)}
        title="关闭"
      >
        <Icon name="close" className="h-3.5 w-3.5" />
      </button>
    </div>
  )

  /**
   * 智能体浮层**常驻挂载**，关闭只是 hidden。
   *
   * 原来是条件渲染，关窗即卸载：SSE 读流的闭包跟着组件一起没了，
   * 用户看不到后半程，再打开也接不上 —— 体感就是「关一下任务就断了」。
   * 常驻之后后台继续收流，重新打开还在原地。
   */
  const agentDock = (
    <div
      data-agent-pane="float"
      className={
        overlay === 'agent'
          ? 'fixed bottom-4 right-4 z-50 flex h-[600px] max-h-[calc(100vh-72px)] w-[400px] flex-col overflow-hidden rounded-2xl bg-[#141414] shadow-[0_24px_70px_rgba(0,0,0,0.65)] anim-fade'
          : 'hidden'
      }
    >
      {overlay === 'agent' && overlayHeader}
      <div className="min-h-0 flex-1 overflow-hidden [&_header]:hidden">
        <AgentPage
          compact
          canvasId={activeId || undefined}
          onCanvasChanged={() => void syncAgentCanvas()}
          seed={intent}
          autoSend={wantAgent && Boolean(intent)}
        />
      </div>
    </div>
  )

  const overlayModal = overlay === 'agent' ? null : overlay === 'assets' ? (
    /* 左侧面板：画布列表 / 资产，双 tab 快速定位 */
    <div className="fixed inset-y-0 left-0 z-50 flex w-[360px] flex-col bg-[#141414] shadow-[16px_0_50px_rgba(0,0,0,0.5)] anim-slide-left">
      <div className="flex h-10 shrink-0 items-center gap-1 border-b border-white/[0.06] px-3">
        {(['canvases', 'assets'] as const).map((t) => (
          <button
            key={t}
            onClick={() => setPanelTab(t)}
            className={`flex h-7 items-center rounded-full px-3 text-[12px] transition-colors ${
              panelTab === t
                ? 'bg-white/[0.1] font-medium text-ink'
                : 'text-ink-dim hover:bg-white/[0.06] hover:text-ink'
            }`}
          >
            {t === 'canvases' ? '画布' : '资产'}
          </button>
        ))}
        <button
          className="ml-auto flex h-6 w-6 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
          onClick={() => setOverlay(null)}
          title="关闭"
        >
          <Icon name="close" className="h-3.5 w-3.5" />
        </button>
      </div>

      {panelTab === 'canvases' ? (
        <div className="min-h-0 flex-1 overflow-y-auto p-2.5">
          {(() => {
            const now = Date.now()
            const groups: { title: string; items: CanvasSummary[] }[] = [
              { title: '今天', items: [] },
              { title: '最近 7 天', items: [] },
              { title: '更早', items: [] },
            ]
            list.forEach((c) => {
              const t = new Date(c.updated_at).getTime()
              if (now - t < 86_400_000) groups[0].items.push(c)
              else if (now - t < 7 * 86_400_000) groups[1].items.push(c)
              else groups[2].items.push(c)
            })
            const shown = groups.filter((g) => g.items.length > 0)
            if (shown.length === 0) {
              return <p className="px-2 py-6 text-center text-[12px] text-ink-faint">还没有画布</p>
            }
            return shown.map((g) => (
              <div key={g.title} className="mb-3">
                <div className="mb-1 px-2 text-[10px] text-ink-faint">{g.title}</div>
                {g.items.map((c) => (
                  <div key={c.id} className="mb-0.5">
                    <button
                      onClick={() => {
                        setActiveId(c.id)
                        setOverlay(null)
                      }}
                      className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors ${
                        c.id === activeId
                          ? 'bg-white/[0.08] text-ink'
                          : 'text-ink-dim hover:bg-white/[0.06] hover:text-ink'
                      }`}
                    >
                      <Icon name="grid" className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
                      <span className="min-w-0 flex-1 truncate text-[12.5px]">{c.name}</span>
                      <span className="shrink-0 font-mono text-[10px] text-ink-faint">
                        {c.node_count} 节点
                      </span>
                    </button>

                    {/* 当前画布下的节点：按类型分组，点一下选中并居中 */}
                    {c.id === activeId && (
                      <div className="mb-1 mt-0.5 pl-2">
                        {doc.nodes.length === 0 ? (
                          <p className="px-2 py-1 text-[11px] text-ink-faint">
                            画布还是空的，从底部添加节点
                          </p>
                        ) : (
                          NODE_GROUPS.filter((g2) =>
                            doc.nodes.some((n) => (n.type ?? '') === g2.type),
                          ).map((g2) => (
                            <div key={g2.type} className="mb-1">
                              <div className="px-1.5 py-[3px] text-[9.5px] tracking-wide text-ink-faint">
                                {g2.label}
                              </div>
                              {doc.nodes
                                .filter((n) => (n.type ?? '') === g2.type)
                                .map((n) => (
                                  <button
                                    key={n.id}
                                    onClick={() => focusNode(n.id)}
                                    className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-[5px] text-left text-[11.5px] text-ink-dim transition-colors hover:bg-white/[0.07] hover:text-ink"
                                    title="定位到该节点"
                                  >
                                    <Icon
                                      name={g2.icon}
                                      className="h-3 w-3 shrink-0 text-ink-faint"
                                    />
                                    <span className="truncate">{nodeBrief(n)}</span>
                                  </button>
                                ))}
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ))
          })()}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto [&_header]:hidden">
          <AssetsPage key={projectId} projectId={projectId} />
        </div>
      )}
    </div>
  ) : overlay === 'overview' || scriptMounted ? (
    /* 概览与锁 / 剧本：顶部居中弹窗。剧本打开过后常驻，关闭只 hidden（右栏智能体还在收流） */
    <div
      className={
        overlay === 'overview' || overlay === 'script'
          ? `fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/60 ${
              overlay === 'script' ? 'p-3' : 'p-5'
            }`
          : 'hidden'
      }
      onClick={() => setOverlay(null)}
    >
      <div
        className={`flex w-full flex-col overflow-hidden rounded-2xl bg-[#141414] shadow-[0_30px_90px_rgba(0,0,0,0.7)] anim-pop ${
          overlay === 'script' ? 'mt-0 max-w-[1500px]' : 'mt-8 max-w-[1100px]'
        } ${
          scriptMounted
            ? overlay === 'script'
              ? 'h-[calc(100vh-24px)]'
              : 'h-[calc(100vh-64px)]'
            : 'max-h-[calc(100vh-64px)]'
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        {overlayHeader}
        {/* 剧本页自己管理左右三栏独立滚动，外层必须 overflow-hidden 锁住高度，
            否则阅读页的 h-full 会被撑成内容高度、几栏一起滚 */}
        <div
          className={`relative min-h-0 flex-1 ${
            overlay === 'script' ? 'overflow-hidden' : 'overflow-y-auto [&_header]:hidden'
          }`}
        >
          {overlay === 'overview' && <ProjectDetailPage />}
          {/* 剧本弹窗 = 阅读页 + 编辑/分镜切换（原来的「导演台」并进来了，避免两个入口同一页）
              注意不能给外层加 [&_header]:hidden —— 会把每集的集头（第N集 + 标题）一起藏掉
              常驻但隐藏：active 关掉轮询，省掉看不见时的空请求 */}
          {scriptMounted && (
            <div className={overlay === 'script' ? 'absolute inset-0' : 'hidden'}>
              <DirectorPage
                embedded
                active={overlay === 'script'}
                onAgent={() => setOverlay('agent')}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  ) : null

  const barRight = (
    <>
      {/* 项目功能：全部以画布上的弹窗打开 */}
      <div className="mr-1 flex items-center gap-0.5 rounded-full bg-[#1b1b1b]/90 px-1 py-1 shadow-[0_6px_20px_rgba(0,0,0,0.4)]">
        {(['overview', 'script', 'agent'] as const).map((k) => (
          <button
            key={k}
            onClick={() => setOverlay(k)}
            className={`flex h-7 items-center gap-1.5 rounded-full px-2.5 text-[11px] transition-colors ${
              overlay === k
                ? 'bg-white/[0.14] text-ink'
                : 'text-ink-dim hover:bg-white/[0.08] hover:text-ink'
            }`}
            title={OVERLAY_TITLE[k]}
          >
            <Icon
              name={k === 'overview' ? 'shield' : k === 'script' ? 'script' : 'chat'}
              className="h-3.5 w-3.5"
            />
            {OVERLAY_TITLE[k]}
          </button>
        ))}
      </div>
      <div className="relative">
        <button
          className="flex h-7 w-7 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
          title="更多操作"
          onClick={() => setActionsOpen((v) => !v)}
        >
          <svg viewBox="0 0 24 24" fill="currentColor" className="h-4 w-4">
            <circle cx="5" cy="12" r="1.7" />
            <circle cx="12" cy="12" r="1.7" />
            <circle cx="19" cy="12" r="1.7" />
          </svg>
        </button>
        {actionsOpen && (
          <>
            <div className="fixed inset-0 z-30" onClick={() => setActionsOpen(false)} />
            <div className="absolute right-0 top-9 z-40 w-44 overflow-hidden rounded-xl bg-[#1c1c1c] p-1.5 shadow-[0_16px_44px_rgba(0,0,0,0.6)]">
              <TopActionRow name="check" label="保存画布" onClick={() => { setActionsOpen(false); void saveNow(doc, notify) }} />
              <TopActionRow
                name="download"
                label={syncingCanvas ? '同步中…' : '项目 → 画布'}
                disabled={syncingCanvas}
                onClick={() => { setActionsOpen(false); void handleSyncCanvas('to_canvas') }}
              />
              <TopActionRow
                name="upload"
                label={syncingCanvas ? '同步中…' : '画布 → 项目'}
                disabled={syncingCanvas}
                onClick={() => { setActionsOpen(false); void handleSyncCanvas('to_project') }}
              />
              <div className="mx-2 my-1 border-t border-white/[0.07]" />
              <TopActionRow name="history" label="版本历史" onClick={() => { setActionsOpen(false); setShowVersions(true) }} />
              <TopActionRow name="grid" label="整理对齐" onClick={() => { setActionsOpen(false); tidyNodes() }} />
              <TopActionRow name="image" label="按比例预设重排" onClick={() => { setActionsOpen(false); void relayoutByPreset() }} />
              <TopActionRow name="download" label="导入工程" onClick={() => { setActionsOpen(false); fileRef.current?.click() }} />
              <TopActionRow
                name="grid"
                label="新建分集画布"
                disabled={episodes.length === 0}
                onClick={() => {
                  setActionsOpen(false)
                  setEpisodeMenuMode('create')
                  setEpisodeMenu(true)
                }}
              />
              <div className="mx-2 my-1 border-t border-white/[0.07]" />
              <TopActionRow name="link" label="分享画布" onClick={() => { setActionsOpen(false); handleShare() }} />
              <TopActionRow name="diamond" label="开通会员" onClick={() => { setActionsOpen(false); notify('会员中心即将上线', 'warn') }} />
              <div className="mx-2 my-1 border-t border-white/[0.07]" />
              <TopActionRow
                name="back"
                label="返回项目列表"
                onClick={() => {
                  // 只有真脏了才落盘；conflict / error 时不要替用户做决定，直接回列表
                  setActionsOpen(false)
                  void (async () => {
                    if (doc.saveState === 'dirty') {
                      await doc.save({ note: 'before leave canvas' }).catch(() => {})
                    }
                    navigate('/')
                  })()
                }}
              />
            </div>
          </>
        )}
      </div>
      <span
        className="flex h-7 items-center gap-1 rounded-full bg-white/[0.06] px-2.5 text-[11px] text-ink-dim"
        title="可用积分"
      >
        <svg viewBox="0 0 24 24" fill="currentColor" className="h-3 w-3 text-accent">
          <path d="M13 2 4.5 13.5H11l-1 8.5L19.5 10H13l0-8Z" />
        </svg>
        {balance ? balance.available.toLocaleString() : '—'}
      </span>
      {saveLabel.text !== '已保存' && (
        <span className={`hidden text-[11px] lg:block ${saveLabel.tone}`}>{saveLabel.text}</span>
      )}
      <div
        className="flex h-7 w-7 items-center justify-center rounded-full bg-gradient-to-br from-[#3ad8fb] to-[#8b5cf6] text-[11px] font-medium text-white"
        title={user?.display_name || user?.email || '用户'}
      >
        {(user?.display_name || user?.email || '?').slice(0, 1).toUpperCase()}
      </div>
    </>
  )

  // 加节点唯一入口 = 底部平铺条；分集铺开菜单由顶栏「⋯」触发
  const dock = (onCreateNode: (kind: string, patch?: Record<string, unknown>) => void) => (
    <>
      {/* 底部居中：节点平铺，点一下即加 */}
      <div className="absolute bottom-4 left-1/2 z-20 -translate-x-1/2">
        <div className="flex items-center gap-0.5 rounded-full bg-[#1b1b1b]/92 px-1.5 py-1.5 shadow-[0_14px_40px_rgba(0,0,0,0.55)] backdrop-blur">
          {DOCK_NODES.map((n) => (
            <button
              key={n.label}
              disabled={n.kind === null}
              onClick={() =>
                n.kind ? onCreateNode(n.kind) : notify(`${n.label}即将上线`, 'warn')
              }
              className={`flex h-8 items-center gap-1.5 rounded-full px-3 text-[12px] transition-colors ${
                n.kind === null
                  ? 'cursor-not-allowed text-ink-faint'
                  : 'text-ink-dim hover:bg-white/[0.08] hover:text-ink'
              }`}
              title={n.kind === null ? `${n.label}（敬请期待）` : `添加${n.label}节点`}
            >
              <Icon name={n.icon} className="h-4 w-4" />
              {n.label}
              {n.badge && (
                <span
                  className={`rounded px-1 py-px text-[8px] leading-none ${
                    n.badge === 'NEW' ? 'bg-accent/15 text-accent' : 'bg-white/[0.12] text-ink-dim'
                  }`}
                >
                  {n.badge}
                </span>
              )}
            </button>
          ))}
          <span className="mx-1 h-4 w-px bg-white/[0.08]" />
          <button
            onClick={() => fileRef.current?.click()}
            className="flex h-8 w-8 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
            title="上传"
          >
            <Icon name="upload" className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* 左下角：画布工具（框选 / 移动） */}
      <div className="absolute bottom-16 left-4 z-20 flex items-center gap-0.5 rounded-full bg-[#1b1b1b]/92 p-1 shadow-[0_14px_40px_rgba(0,0,0,0.55)] backdrop-blur">
        {(
          [
            { key: 'select', icon: 'cursor', label: '选择（V）· Shift 拖动框选' },
            { key: 'pan', icon: 'hand', label: '移动画布（H）' },
          ] as const
        ).map((t) => (
          <button
            key={t.key}
            onClick={() => setTool(t.key)}
            className={`flex h-7 w-7 items-center justify-center rounded-full transition-colors ${
              tool === t.key
                ? 'bg-white/[0.16] text-ink'
                : 'text-ink-dim hover:bg-white/[0.08] hover:text-ink'
            }`}
            title={t.label}
          >
            <Icon name={t.icon} className="h-4 w-4" />
          </button>
        ))}
      </div>

      {/* 左下角：资产（画布 / 资产抽屉） */}
      <button
        onClick={() => {
          setPanelTab('assets')
          setOverlay('assets')
        }}
        className="absolute bottom-4 left-4 z-20 flex h-10 items-center gap-2 rounded-full bg-[#1b1b1b]/92 px-4 text-[12px] text-ink-dim shadow-[0_14px_40px_rgba(0,0,0,0.55)] backdrop-blur transition-colors hover:bg-[#222] hover:text-ink anim-pop"
        title="资产"
      >
        <Icon name="folder" className="h-4 w-4" />
        资产
      </button>

      {/* 选择分集：既可新建一张画布，也可给当前模板画布补绑定 */}
      {episodeMenu && (
        <div className="absolute bottom-16 left-1/2 z-30 max-h-56 w-56 -translate-x-1/2 overflow-auto rounded-2xl bg-[#1b1b1b]/95 p-1.5 shadow-[0_16px_40px_rgba(0,0,0,0.55)] backdrop-blur">
          <div className="flex items-center justify-between px-2 py-1.5 text-[10px] text-ink-faint">
            <span>{episodeMenuMode === 'bind' ? '绑定到当前画布' : '新建分集画布'}</span>
            <button onClick={() => setEpisodeMenu(false)} className="text-ink-dim hover:text-ink">关闭</button>
          </div>
          {episodes.length === 0 ? (
            <p className="px-2 py-1.5 text-[11px] text-ink-faint">还没有分集</p>
          ) : (
            episodes.map((e) => (
              <button
                key={e.id}
                className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[11px] text-ink-dim hover:bg-white/[0.08] hover:text-ink"
                onClick={() => {
                  if (episodeMenuMode === 'bind') void bindCurrentCanvas(e.id)
                  else void createFromEpisode(e.id)
                  setEpisodeMenu(false)
                }}
              >
                <span className="font-mono text-[10px] text-ink-faint">
                  {String(e.episode_no).padStart(2, '0')}
                </span>
                <span className="truncate">{e.title}</span>
              </button>
            ))
          )}
        </div>
      )}
    </>
  )
  if (list.length === 0 && !busy) {
    return (
      <>
      <div className="relative h-screen overflow-hidden bg-canvas">
        <CanvasBar
            projectName={projectName}
          list={list}
          activeId={activeId}
          onPick={setActiveId}
          onShare={handleShare}
          onFitView={handleFitView}
          right={barRight}
        />

        {/* 全屏点阵 */}
        <div className="dot-grid pointer-events-none absolute inset-0" />

        {/* 居中空状态 + 一排入口 */}
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center px-6 pb-20">
          <div className="pointer-events-auto flex flex-col items-center">
            <div className="mb-7 flex items-center gap-2 text-[13px] text-ink-dim">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5">
                <path d="M5 3l14 8-6 1.5L11 19l-6-16Z" />
              </svg>
              <span>从底部选择节点，或双击画布快速创建</span>
            </div>
            <div className="flex flex-wrap items-center justify-center gap-2.5">
              {(meta?.node_kinds ?? []).map((k) => (
                <button
                  key={k.kind}
                  onClick={() => void createWithNode(k.kind)}
                  disabled={busy}
                  className="flex h-12 items-center gap-2 rounded-2xl bg-[#1b1b1b] px-4 text-[13px] text-ink transition-colors hover:bg-[#222] disabled:opacity-50"
                >
                  <span
                    className="flex h-7 w-7 items-center justify-center rounded-lg"
                    style={{ background: `color-mix(in oklab, ${k.color} 22%, transparent)` }}
                  >
                    <span className="h-2 w-2 rounded-full" style={{ background: k.color }} />
                  </span>
                  {k.label}
                </button>
              ))}
              <button
                onClick={() => fileRef.current?.click()}
                className="flex h-12 items-center gap-2 rounded-2xl bg-white/[0.05] px-4 text-[13px] text-ink-dim transition-colors hover:bg-white/[0.1] hover:text-ink"
              >
                <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-white/[0.06]">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4">
                    <path d="M12 4v10m0 0 4-4m-4 4-4-4" />
                    <path d="M5 17v2h14v-2" />
                  </svg>
                </span>
                导入工程
              </button>
            </div>
          </div>
        </div>

        <input
          ref={fileRef}
          type="file"
          accept=".json"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) void importFile(f)
          }}
        />
        {/* 空项目：+ 菜单先建画布 */}
        {dock((kind) => void createWithNode(kind))}
      </div>
      {/* 浮层放在容器外：智能体刚建出画布时列表会从「空」翻成「有」， */}
      {/* 如果浮层跟着分支走会被卸载，对话流直接断在半路 */}
      {overlayModal}
      {agentDock}
    </>
  )
  }

  return (
    <>
    <div className="relative h-screen overflow-hidden bg-canvas">
      <CanvasBar
        projectName={projectName}
        list={list}
        activeId={activeId}
        onPick={setActiveId}
        onShare={handleShare}
        onFitView={handleFitView}
        right={barRight}
      />
      <input
        ref={fileRef}
        type="file"
        accept=".json"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          if (f) void importFile(f)
        }}
      />

      {/* 项目数据改过但画布还没跟上 —— 不自动覆盖，让用户点一下 */}
      {staleInfo && !doc.error && (
        <div className="absolute inset-x-0 top-12 z-20 mx-auto flex w-fit max-w-[90vw] items-center gap-2.5 rounded-full border border-warn/35 bg-warn/[0.12] px-3.5 py-1.5 text-[11px] text-warn backdrop-blur">
          <span className="truncate">画布已过期：{staleLabel(staleInfo)}</span>
          <button
            onClick={() => void handleSyncCanvas('to_canvas')}
            disabled={syncingCanvas}
            className="shrink-0 rounded-full bg-warn/20 px-2 py-0.5 font-medium transition-colors hover:bg-warn/30 disabled:opacity-50"
          >
            {syncingCanvas ? '同步中…' : '拉取到画布'}
          </button>
          <button
            onClick={() => setStaleInfo(null)}
            title="先不管，我可以手动改"
            className="shrink-0 text-warn/60 transition-colors hover:text-warn"
          >
            ✕
          </button>
        </div>
      )}

      {isProjectGraph && (
        <div className="absolute left-1/2 top-[54px] z-20 flex max-w-[calc(100vw-24px)] -translate-x-1/2 items-center gap-1.5 overflow-x-auto rounded-xl border border-white/[0.08] bg-[#171717]/95 p-1.5 shadow-[0_12px_36px_rgba(0,0,0,0.45)] backdrop-blur">
          <select
            value={episodeFilters[0] ?? ''}
            onChange={(event) => {
              const value = event.target.value
              if (!value) return
              setEpisodeFilters((current) => [value, ...current.slice(1).filter((id) => id !== value)])
              setShowRelations(true)
            }}
            className="h-7 w-44 shrink-0 rounded-lg border border-white/[0.09] bg-white/[0.06] px-2 text-[11px] text-ink outline-none"
            title="主剧集"
          >
            {graphEpisodeOptions
              .filter((episode) => episode.id !== episodeFilters[1])
              .map((episode) => (
                <option key={episode.id} value={episode.id}>
                  第 {episode.episode_no} 集 · {episode.title}
                </option>
              ))}
          </select>
          <span className="shrink-0 text-[10px] text-ink-faint">对照</span>
          <select
            value={episodeFilters[1] ?? ''}
            onChange={(event) => {
              const value = event.target.value
              setEpisodeFilters((current) => (value ? [current[0], value].filter(Boolean) : current.slice(0, 1)))
              setShowRelations(true)
            }}
            className="h-7 w-44 shrink-0 rounded-lg border border-white/[0.09] bg-white/[0.06] px-2 text-[11px] text-ink outline-none"
            title="可选对照剧集，最多同时显示两集"
          >
            <option value="">＋ 添加对照剧集</option>
            {graphEpisodeOptions
              .filter((episode) => episode.id !== episodeFilters[0])
              .map((episode) => (
                <option key={episode.id} value={episode.id}>
                  第 {episode.episode_no} 集 · {episode.title}
                </option>
              ))}
          </select>
          <span className="mx-0.5 h-4 w-px shrink-0 bg-white/[0.09]" />
          {GRAPH_CATEGORIES.map((category) => {
            const active = visibleCategories[category.key]
            return (
              <button
                key={category.key}
                onClick={() =>
                  setVisibleCategories((current) => ({
                    ...current,
                    [category.key]: !current[category.key],
                  }))
                }
                className={`h-7 shrink-0 rounded-lg px-2 text-[11px] transition-colors ${
                  active
                    ? 'bg-accent/15 text-accent'
                    : 'bg-white/[0.035] text-ink-faint hover:bg-white/[0.07] hover:text-ink-dim'
                }`}
              >
                {category.label}
              </button>
            )
          })}
          <span className="mx-0.5 h-4 w-px shrink-0 bg-white/[0.09]" />
          <button
            onClick={() => setShowRelations((value) => !value)}
            className={`flex h-7 shrink-0 items-center gap-1 rounded-lg px-2 text-[11px] transition-colors ${
              showRelations
                ? 'bg-accent/15 text-accent'
                : 'bg-white/[0.035] text-ink-faint hover:bg-white/[0.07] hover:text-ink-dim'
            }`}
            title="关系数据始终保留，这里只控制是否渲染连线"
          >
            <Icon name="link" className="h-3 w-3" />
            连线 {showRelations ? '开' : '关'}
          </button>
          <span className="shrink-0 px-1 text-[10px] tabular-nums text-ink-faint">
            {flowNodes.length}/{doc.nodes.length} 节点 · {flowEdges.length}/{doc.edges.length} 线
          </span>
        </div>
      )}

      {doc.error && (
        <div className="absolute inset-x-0 top-12 z-20 mx-auto flex w-fit items-center gap-2 rounded-b-lg border border-bad/40 bg-bad/10 px-3 py-1.5 text-[11px] text-bad">
          {doc.error}
          {doc.saveState === 'conflict' && (
            <>
              <button className="underline" onClick={() => void doc.reload()}>
                拉最新
              </button>
              <button
                className="underline"
                onClick={() => void doc.save({ force: true, note: 'force overwrite' })}
              >
                强制覆盖
              </button>
            </>
          )}
        </div>
      )}

      {toast && (
        <div
          className={`absolute bottom-20 left-1/2 z-30 -translate-x-1/2 rounded-full border px-3.5 py-1.5 text-[11px] backdrop-blur ${
            toast.tone === 'ok'
              ? 'border-ok/40 bg-ok/10 text-ok'
              : toast.tone === 'warn'
                ? 'border-warn/40 bg-warn/10 text-warn'
                : 'border-bad/40 bg-bad/10 text-bad'
          }`}
        >
          {toast.msg}
        </div>
      )}

      <div
        className={`absolute inset-0 ${arranging ? 'canvas-arranging' : ''} ${
          tool === 'pan' ? '[&_.react-flow__pane]:cursor-grab' : ''
        }`}
      >
        <CanvasContext.Provider value={ctx}>
          <div
            className="relative h-full w-full"
            onDoubleClickCapture={(e) => {
              const target = e.target as HTMLElement
              const nodeEl = target.closest('.react-flow__node') as HTMLElement | null
              if (nodeEl) {
                // 参数面板 / 输入框 / 按钮里的双击是用户在编辑内容，
                // 不能把他放大到满脸（focused 面板也挂在节点 DOM 里）
                if (
                  target.closest(
                    'input, textarea, select, button, a, [contenteditable="true"], [data-node-ui]',
                  )
                ) {
                  return
                }
                const id = nodeEl.getAttribute('data-id') || ''
                if (id) {
                  e.preventDefault()
                  e.stopPropagation()
                  zoomToNode(id)
                }
                return
              }
              const pos = flow.screenToFlowPosition({ x: e.clientX, y: e.clientY })
              setPaneMenu({
                x: Math.min(e.clientX, window.innerWidth - 260),
                y: Math.min(e.clientY, window.innerHeight - 500),
                fx: pos.x,
                fy: pos.y,
              })
            }}
          >
            <EdgeCutCtx.Provider value={doc.removeEdge}>
            <ReactFlow
              nodes={flowNodes}
              edges={flowEdges}
              nodeTypes={nodeTypes}
              edgeTypes={edgeTypes}
              onNodesChange={doc.onNodesChange}
              onEdgesChange={doc.onEdgesChange}
              onConnect={onConnect}
              onSelectionChange={({ nodes }) => {
                if (nodes.length === 0) setSelMenu(null)
              }}
              onNodeContextMenu={(e, node) => {
                e.preventDefault()
                setNodeMenu({ id: node.id, x: e.clientX, y: e.clientY })
              }}
              onMoveEnd={(_, vp) => doc.setViewport(vp)}
              defaultViewport={doc.viewport}
              minZoom={0.15}
              maxZoom={2.5}
              proOptions={{ hideAttribution: true }}
              colorMode="dark"
              defaultEdgeOptions={{
                style: { stroke: 'rgba(255,255,255,0.16)', strokeWidth: 1.5 },
              }}
              fitView={doc.nodes.length > 0}
              fitViewOptions={{ padding: 0.25, maxZoom: 1 }}
              deleteKeyCode={['Backspace', 'Delete']}
              zoomOnDoubleClick={false}
              selectionOnDrag={false}
              panOnDrag={tool === 'select' ? [1, 2] : true}
              panActivationKeyCode="Space"
              selectionKeyCode="Shift"
              selectionMode={SelectionMode.Partial}
              onPaneClick={handlePaneClick}
            >
              <Background variant={BackgroundVariant.Dots} gap={14} size={1} color="#2f2f2f" />
              <Controls position="bottom-right" showInteractive={false} />
            </ReactFlow>
            </EdgeCutCtx.Provider>

            {/* 多选工具条 + 虚线分组框 + 选框右缘「+」：统一用屏幕坐标，避免被画布容器裁剪 */}
            {groupBounds &&
              (() => {
                const tl = flow.flowToScreenPosition({ x: groupBounds.x, y: groupBounds.y })
                const w = groupBounds.w * vp.zoom
                const h = groupBounds.h * vp.zoom
                return (
                  <>
                    <GroupFrame x={tl.x} y={tl.y} w={w} h={h} />
                    <div
                      className="fixed z-30 -translate-x-1/2"
                      style={{ left: tl.x + w / 2, top: Math.max(52, tl.y - 78) }}
                    >
                      <SelectionToolbar
                        onCreateNode={() =>
                          setSelMenu({
                            x: Math.min(tl.x + w + 26, window.innerWidth - 230),
                            y: tl.y + h / 2 - 12,
                          })
                        }
                        onSaveAssets={() => {
                          void saveNow(doc, notify)
                          notify('已保存到资产')
                        }}
                        onDuplicate={duplicateSelected}
                        onDownload={downloadDoc}
                        onChat={() => notify('添加到 Chat 即将上线', 'warn')}
                        onSkill={() => notify('创建为 Skill 即将上线', 'warn')}
                        onGroupToast={() => notify('打组功能即将上线', 'warn')}
                      />
                    </div>
                    <button
                      className="nodrag fixed z-30 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-full bg-white text-[20px] font-light leading-none text-black shadow-[0_10px_30px_rgba(0,0,0,0.5)] transition-transform hover:scale-105"
                      style={{ left: tl.x + w + 30, top: tl.y + h / 2 }}
                      title="新建节点（引用所选）"
                      onClick={() =>
                        setSelMenu({
                          x: Math.min(tl.x + w + 26, window.innerWidth - 230),
                          y: tl.y + h / 2 - 12,
                        })
                      }
                    >
                      +
                    </button>
                  </>
                )
              })()}

            {doc.nodes.length === 0 && (
              <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                <div className="flex items-center gap-2 text-[13px] text-ink-dim">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5">
                    <path d="M5 3l14 8-6 1.5L11 19l-6-16Z" />
                  </svg>
                  <span>从底部选择节点，或双击画布快速创建</span>
                </div>
              </div>
            )}
          </div>

          {showVersions && doc.detail && (
            <VersionPanel
              canvasId={doc.detail.id}
              currentRevision={doc.detail.head_revision}
              onRestored={() => void doc.reload()}
              onClose={() => setShowVersions(false)}
            />
          )}

          {/* 双击画布：添加节点菜单（liblib 同款，在光标处弹出） */}
          {paneMenu && (
            <AddNodeMenu
              pos={{ x: paneMenu.x, y: paneMenu.y }}
              onClose={() => setPaneMenu(null)}
              onCreate={(kind, patch) => addNodeOfKind(kind, { x: paneMenu.fx, y: paneMenu.fy }, patch)}
              onUpload={() => fileRef.current?.click()}
              onPickFromAssets={() => {
                setPanelTab('assets')
                setOverlay('assets')
              }}
              onSoon={(label) => notify(`${label}节点即将上线`, 'warn')}
            />
          )}

          {/* 节点右键菜单 */}
          {nodeMenu && (
            <NodeContextMenu
              x={nodeMenu.x}
              y={nodeMenu.y}
              canPaste={Boolean(clipboardRef.current)}
              onAction={handleNodeMenu}
              onClose={() => setNodeMenu(null)}
            />
          )}

          {/* 多选工具条「新建节点」引用菜单 */}
          {selMenu && (
            <EdgePlusMenu
              x={selMenu.x}
              y={selMenu.y}
              selectedCount={Math.max(1, selectedGenCount)}
              onPick={handleSelMenuPick}
              onClose={() => setSelMenu(null)}
            />
          )}
        </CanvasContext.Provider>
      </div>

      {dock((kind, patch) => {
        addNodeOfKind(kind, undefined, patch)
      })}
      </div>
      {overlayModal}
      {agentDock}
    </>
  )
}

async function saveNow(
  doc: ReturnType<typeof useCanvasDoc>,
  notify: (m: string, t?: 'ok' | 'warn' | 'bad') => void,
) {
  await doc.save({ note: 'manual' })
  notify('已保存')
}

export default function CanvasPage() {
  const { id: projectId = '' } = useParams()
  return (
    <ReactFlowProvider>
      <CanvasInner projectId={projectId} />
    </ReactFlowProvider>
  )
}
