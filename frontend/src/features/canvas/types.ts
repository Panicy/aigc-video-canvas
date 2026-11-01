/** 画布文档类型。与后端 `app/domain/canvas_schema.py` 一一对应。 */

export type NodeKind = 'text' | 'asset' | 'image' | 'video' | 'compose' | 'agent' | 'unknown'

export type DataType = 'STRING' | 'IMAGE' | 'VIDEO' | 'AUDIO' | 'FILE'

export type Estimate = {
  points: number
  unit: 'image' | 'second' | 'none'
  per_second?: number
  seconds?: number
}

export type TextData = {
  title: string
  content: string
  source: 'manual' | 'episode'
  episode_id?: string
  toonflow_text_path?: string
}

export type AssetData = {
  asset_id: string | null
  name: string
  anchor_code: string
  media_kind: 'image' | 'video' | 'audio' | 'file'
  url?: string
  thumb_url?: string
}

export type ImageData = {
  prompt: string
  model: string
  aspect_ratio: string
  asset_id: string | null
  task_id: string | null
  status: 'idle' | 'queued' | 'submitted' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  error: string | null
}

export type VideoData = {
  prompt: string
  model: string
  provider: string
  resolution: string
  ratio: string
  duration: number
  segment_id: string | null
  first_frame_asset_id: string | null
  mute_audio: boolean
  asset_id: string | null
  task_id: string | null
  status: 'idle' | 'queued' | 'submitted' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  error: string | null
}

export type ComposeData = {
  clips: string[]
  bgm_asset_id: string | null
  asset_id: string | null
  status: string
}

export type AnyNodeData = TextData &
  AssetData &
  ImageData &
  VideoData &
  ComposeData & {
    /** 规范化时产生的问题，节点上标黄 */
    _issues?: string[]
    original_type?: string
    original_data?: Record<string, unknown>
  }

export type CanvasNode = {
  id: string
  kind: NodeKind
  position: { x: number; y: number }
  data: Partial<AnyNodeData>
  estimate?: Estimate
  width?: number | null
  height?: number | null
}

export type CanvasEdge = {
  id: string
  source: string
  target: string
  sourceHandle: string
  targetHandle: string
  data?: { source_type?: DataType; issues?: string[] }
}

export type CanvasDoc = {
  schema_version: number
  nodes: CanvasNode[]
  edges: CanvasEdge[]
  viewport: { x: number; y: number; zoom: number }
}

export type CanvasSummary = {
  id: string
  project_id: string
  name: string
  head_revision: number
  node_count: number
  edge_count: number
  origin: string
  last_saved_at: string | null
  created_at: string
  updated_at: string
}

export type CanvasDetail = CanvasSummary & {
  doc: CanvasDoc
  prices: Record<string, number>
  issues?: string[]
  report?: {
    source?: string
    nodes_in?: number
    nodes_out?: number
    edges_in?: number
    edges_out?: number
    kinds?: Record<string, number>
    warnings?: string[]
    segments?: number
    nodes?: number
  }
}

export type CanvasVersionRow = {
  revision: number
  node_count: number
  edge_count: number
  note: string
  created_at: string
}

export type CameraPreset = {
  key: string
  label: string
  shot_size: string
  camera_view: string
  camera_move: string
}

export type CanvasMeta = {
  schema_version: number
  node_kinds: {
    kind: NodeKind
    label: string
    inputs: DataType[]
    outputs: DataType[]
    color: string
    defaults: Record<string, unknown>
  }[]
  data_types: DataType[]
  video: {
    resolutions: string[]
    ratios: string[]
    durations: number[]
    models: string[]
  }
  image: { models: string[]; aspects: string[] }
  camera_presets: CameraPreset[]
  camera_enums: {
    shot_size: string[]
    camera_view: string[]
    camera_move: string[]
    rules: string[]
    wide_shots_forbid_90: string[]
  }
}

/** GET /canvases/{id}/stale 的返回：这张画布相对它那一集有没有过期 */
export type CanvasStale = {
  stale: boolean
  applicable: boolean
  reason?: string
  episode_id?: string
  episode_title?: string
  canvas_revision?: number
  segments?: number
  summary?: {
    text_changed: boolean
    text_fields: string[]
    changed: { segment_no: number; fields: string[] }[]
    added: number[]
    removed: number[]
    /** 角色/场景/道具参考图的增删改 */
    settings_added?: string[]
    settings_changed?: { title: string; fields: string[] }[]
    settings_removed?: string[]
    /** 已落库的图片/视频资产节点；源资产不会因为画布删节点而被删除 */
    assets_added?: string[]
    assets_changed?: { name: string; fields: string[] }[]
    assets_removed?: string[]
  }
}
