/** 领域类型：与后端响应一一对应。 */

export type User = {
  id: string
  email: string
  display_name: string
  role: 'admin' | 'creator' | 'viewer'
  created_at: string
}

export type TokenResponse = {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: User
}

export type ProjectStatus = 'draft' | 'locked' | 'archived'

export type Project = {
  id: string
  name: string
  description: string
  /** 选题与分集大纲之间的全剧因果、阶段推进和结局方向 */
  story_summary: string
  status: ProjectStatus
  lock_version: number
  target_duration_s: number
  /** 计划集数；0 = 未设定 */
  episode_count: number
  /** 建项目时一并铺好的画布；走「让智能体搭」时为空 */
  canvas_id?: string | null
  template?: string | null
  created_at: string
  updated_at: string
}

/** 新建项目的起点模板（GET /workflow-templates） */
export type WorkflowTemplate = {
  key: string
  label: string
  hint: string
  desc: string
  node_count: number
}

/** 剧本产出进度（GET /projects/{id}/script-status） */
export type ScriptStatus = {
  running: boolean
  /** 有大纲的集数（含只有大纲、还没写正文的） */
  outlined: number
  /** 已有正文的集数 */
  written: number
  /** 已通过正文统一验收的集数 */
  ready: number
  /** 有正文但时长/结构仍需完善的集号 */
  needs_revision: number[]
  planned: number
  /** 还缺哪几集正文（后端最多列 20 个） */
  missing: number[]
  /** 正在生成的真实集号；项目存在跳号正文时不能用 written + 1 推算 */
  current_episode: number | null
  queue_index: number
  queue_total: number
  /** 当前集是否正在执行自动补跑 */
  retrying: boolean
  /** 本轮未通过门禁、等待补跑或仍需手动重试的集号 */
  failed: number[]
}

export type PointBalance = {
  available: number
  frozen: number
  lifetime_recharged: number
  lifetime_consumed: number
}

export type LockOption = {
  value: string
  label: string
  note?: string
}

export type LockDefinition = {
  key: string
  code: string
  title: string
  desc: string
  required: boolean
  multi_only?: boolean
  options: LockOption[]
}

export type LockState = {
  project_id: string
  project_status: ProjectStatus
  lock_version: number
  locks_locked_at: string | null
  locks: Record<string, string>
  is_multi_segment: boolean
  segment_max_seconds: number | null
  target_duration_s: number
  required: string[]
  missing: string[]
  ready: boolean
  definitions: LockDefinition[]
}

/** 平台级规则内核（不绑定项目）。 */
export type RuleCore = {
  definitions: LockDefinition[]
  segment_max_seconds: Record<string, number>
  model_labels: Record<string, string>
}

// ---------------- 导演层 ----------------

export type BeatKind = 'action' | 'dialogue' | 'emotion'

export type Beat = {
  id: string
  beat_no: number
  kind: BeatKind
  characters: string[]
  dialogue: string
  action: string
  stage_note: string
  tone: string
  est_seconds: number
}

export type Scene = {
  id: string
  scene_no: number
  location: string
  time_of_day: string
  int_ext: string
  source_start_s: number
  source_end_s: number
  asset_location: string
  asset_zone: string
  asset_description: string
  dramatic_goal: string
  power_geometry: string
  characters: string[]
  status: string
  beats: Beat[]
}

export type CastMember = {
  name: string
  role?: string
  desc?: string
  prompt?: string
}

export type PropItem = {
  name: string
  desc?: string
  prompt?: string
}

/** 剧本解析结果（POST /projects/{id}/script-parse） */
export type ParseResult = {
  title: string
  logline?: string
  cast: (CastMember & { mentions?: number; sample_lines?: string[] })[]
  props: (PropItem & {
    confidence: 'high' | 'candidate'
    source: string
    scene_no: number
    confirmed?: boolean
  })[]
  scenes: (Omit<Scene, 'id' | 'status' | 'beats'> & {
    beats: Omit<Beat, 'id'>[]
  })[]
  warnings: string[]
  stats: {
    scenes: number
    beats: number
    cast: number
    props_high: number
    props_candidate: number
    est_seconds: number
  }
}

/** 全本解析结果：顶层 cast/props 是全剧汇总，episodes 里是逐集草稿 */
export type FullParseResult = ParseResult & {
  mode: 'multi' | 'single'
  episodes: (ParseResult & { episode_no: number; title: string; logline: string })[]
  stats: ParseResult['stats'] & { episodes: number }
}

export type Episode = {
  id: string
  project_id: string
  episode_no: number
  title: string
  logline: string
  target_duration_s: number
  status: string
  created_at: string
  updated_at: string
  scenes?: Scene[]
  cast?: CastMember[]
  props?: PropItem[]
  beat_total?: number
  est_seconds?: number
  quality?: {
    ok: boolean
    status: 'ready' | 'needs_revision'
    est_seconds: number
    target_seconds: number
    min_seconds: number
    max_seconds: number
    scene_count: number
    beat_count: number
    dialogue_chars: number
    issues: { code: string; message: string }[]
  }
}

export type Shot = {
  id: string
  shot_no: number
  beat_start: number
  beat_end: number
  duration_s: number
  shot_size: string
  camera_view: string
  camera_move: string
  anchor_character: string
  action: string
  sound: string
  dialogue: string
  tone: string
  light: string
  keyframe_asset_id: string | null
}

export type Segment = {
  id: string
  scene_id: string
  project_id: string
  segment_no: number
  beat_start: number
  beat_end: number
  target_duration_s: number
  splice_mode: string
  model: string
  resolution: string
  ratio: string
  qc_status: 'ok' | 'warn' | 'fail' | 'stale'
  node_ref: string | null
  render_asset_id: string | null
  seven_seg_json?: {
    sound_design?: string
    blocking?: {
      coordinate?: string
      positions?: string[]
      axis?: string
    }
    characters?: { anchor: string; desc: string }[]
    scenes_assets?: { anchor: string; desc: string }[]
  }
  shots: Shot[]
  shot_count: number
  shot_seconds: number
}

/** 全剧设定锚点表：人物 / 场景 / 道具 的统一锚点码（GET /projects/{id}/subject-anchors） */
export type SubjectAnchors = {
  characters: {
    name: string
    anchor: string
    role: string
    desc: string
    prompt: string
    episodes: number[]
  }[]
  scenes: {
    location: string
    anchor: string
    int_ext: string
    time_of_day: string
    desc: string
    episodes: number[]
  }[]
  scene_views: {
    location: string
    asset_location: string
    zone: string
    anchor: string
    int_ext: string
    time_of_day: string
    desc: string
    episodes: number[]
  }[]
  props: {
    name: string
    anchor: string
    desc: string
    prompt: string
    scene_no: number
    episodes: number[]
  }[]
  by_character: Record<string, string>
  by_scene: Record<string, string>
  by_scene_view: Record<string, string>
  by_prop: Record<string, string>
}

export type SceneSpatialContract = {
  location: string
  requirements: string[]
  evidence: string[]
  context: string[]
  episodes: number[]
  scene_count: number
}

/** 场次成片方案（POST /scenes/{id}/video-plan） */
/** 段缝衔接报告（尾帧锚定法 · D 锁落地） */
export type SeamReport = {
  scene_id: string
  scene_no: number
  splice_mode: string
  splice_label: string
  splice_note: string
  segments: {
    id: string
    segment_no: number
    beat_start: number
    beat_end: number
    target_duration_s: number
    ratio: string
    render_asset_id: string | null
    shot_count: number
    characters: string[]
    /** 背景锚点：人名 → 身后背景物描述（背景锚点锁） */
    bg_anchors: Record<string, string>
    seam_asset_id: string | null
    seam_thumb_url: string | null
  }[]
  seams: {
    prev_segment_no: number
    next_segment_no: number
    /** 末镜收束终点景别 */
    end_size: string
    /** 是否写了明确落档（「后拉…至全景」） */
    end_size_explicit: boolean
    /** 首镜起点景别 */
    start_size: string
    /** 落差级数（0 = 同档） */
    gap: number
    /** 允许的落差（显式收束要求 0 级，未收束容忍 1 级） */
    gap_required: number
    gap_ok: boolean
    /** 有过渡手段（遮挡/甩镜/叠化/黑场）—— 跳档的唯一豁免 */
    transition: boolean
    /** 后段新增的具名人物 */
    newcomers: string[]
    /** 背景锚点：人名 → 身后背景物描述 */
    prev_bg_anchors: Record<string, string>
    next_bg_anchors: Record<string, string>
    /** 背景锚点跨段一致性（S6） */
    bg_anchor_ok: boolean
    /** 尾帧截帧是否已登记 */
    seam_ready: boolean
    seam_asset_id: string | null
    seam_thumb_url: string | null
    prev_render_asset_id: string | null
    issues: QcIssue[]
  }[]
}

export type SceneVideoPlan = {
  scene_id: string
  scene_no: number
  episode_id: string
  segment: {
    id: string
    segment_no: number
    beat_start: number
    beat_end: number
    target_duration_s: number
    ratio: string
    model: string
    resolution: string
    render_asset_id: string | null
  } | null
  /** 还没拆镜时为 true —— 这时 segments 为空，得先「自动拆镜」 */
  need_storyboard?: boolean
  segments: {
    id: string
    segment_no: number
    beat_start: number
    beat_end: number
    target_duration_s: number
    ratio: string
    model: string
    resolution: string
    render_asset_id: string | null
    shots: {
      shot_no: number
      beat_start: number
      beat_end: number
      duration_s: number
      shot_size: string
      camera_view: string
      camera_move: string
      anchor_character: string
      narrative_function: string
      expression: string
      emphasis: string
      state_before: string
      state_after: string
      action: string
      dialogue: string
      tone: string
      keyframe_asset_id: string | null
    }[]
    camera_contract: {
      axis: string
      blocking: string
      shots: {
        shot_no: number
        axis: string
        camera_position: string
        camera_side: string
        screen_direction: string
        background_anchor: string
      }[]
    }
    stage_layout: {
      version: number
      source: 'auto' | 'manual'
      confirmed: boolean
      scene_label: string
      zone_label: string
      axis_label: string
      fixed_anchors: {
        anchor: string
        label: string
        x: number
        y: number
        position_label: string
      }[]
      props: {
        anchor: string
        label: string
        x: number
        y: number
        position_label: string
      }[]
      shots: {
        shot_no: number
        characters: {
          anchor: string
          label: string
          x: number
          y: number
          position_label: string
          facing: number
        }[]
        camera: {
          anchor: string
          label: string
          x: number
          y: number
          position_label: string
          rotation: number
          camera_side: string
          shot_size: string
          camera_view: string
          camera_move: string
          background_anchor: string
        }
      }[]
    } | null
    /** 每个 H3 生成段一张多面板故事板；面板表示动作相位，不表示剪辑点。 */
    storyboard: {
      layout: string
      panel_count: number
      panels: {
        panel_id: string
        phase: string
        shot_no: number
        camera?: string
        description: string
        blocking_and_gaze: string
        asset_refs: string[]
      }[]
      entrance_frame: Record<string, string>
      exit_frame: Record<string, string>
      clean_grid_prompt: string
      asset: {
        asset_id: string
        url: string | null
        thumb_url: string | null
        stale: boolean
        video_safe: boolean
      } | null
    } | null
    p3_checklist: string
    p45_previs_prompt: string
    /** 漫剧老李拆镜路由：文戏 / 打戏 / 玄幻打戏。 */
    storyboard_route: 'drama' | 'combat' | 'fantasy_combat' | string
    plan: {
      text: string
      chars: number
      sections: { code: string; title: string; chars: number; quota: number; over: boolean }[]
      issues: QcIssue[]
      shape_issues: QcIssue[]
      qc_status: string
      /** D 锁：段缝衔接方式 */
      splice_mode?: string
      splice_directive?: {
        mode: string
        label: string
        note: string
        last_shot_suffix: string
        require_camera_change: boolean
        need_empty_shot: boolean
      }
    }
  }[]
  shots: SceneVideoPlan['segments'][number]['shots']
  plan: SceneVideoPlan['segments'][number]['plan'] | null
  subjects: {
    characters: { name: string; anchor: string; desc: string; role: string }[]
    scene: {
      location: string
      asset_location?: string
      asset_zone?: string
      asset_description?: string
      int_ext: string
      time_of_day: string
      anchor: string
      parent_anchor?: string
      view_anchor?: string
    }
    props: { name: string; anchor: string; desc: string }[]
  }
  /** 锚点码 → 已生成的设定图资产 */
  assets: Record<string, { asset_id: string; url: string | null; thumb_url: string | null }>
  /** 锚点码 → 已生成但仍需人工确认的设定图；只展示，不投入视频生成。 */
  pending_assets?: Record<string, { asset_id: string; url: string | null; thumb_url: string | null }>
  limits: { max_segment_seconds: number }
}

export type QcIssue = {
  rule: string
  severity: 'fail' | 'warn' | 'info'
  message: string
  hint: string
}

export type QcResult = {
  segment_id: string
  segment_no: number
  qc_status: 'ok' | 'warn' | 'fail'
  issues: QcIssue[]
  counts: { fail: number; warn: number; info: number }
}

export type BeatCoverage = {
  episode_id: string
  scenes: {
    scene_id: string
    scene_no: number
    location: string
    beat_total: number
    segment_count: number
    missing: number[]
    conflicts: { beat_no: number; claimed_by: string[] }[]
    out_of_range: string[]
    ready: boolean
  }[]
  ready: boolean
}

export type CompileResult = {
  text: string
  chars: number
  unit: string
  budget: { soft: number; hard: number; file_hard: number }
  sections: {
    code: string
    title: string
    chars: number
    quota: number
    over: boolean
  }[]
  issues: QcIssue[]
  shape_issues: QcIssue[]
  qc_status: 'ok' | 'warn' | 'fail'
}

export type CameraEnums = {
  shot_size: string[]
  camera_view: string[]
  camera_move: string[]
  wide_shots_forbid_90: string[]
  rules: string[]
}

// ---------------- 资产与生成 ----------------

export type AssetKind = 'image' | 'video' | 'audio' | 'text'
export type AssetRole =
  | 'character'
  | 'scene'
  | 'prop'
  | 'keyframe'
  | 'segment_video'
  | 'voice_audition'
  | 'bgm'
  | 'voice'
  | 'dialogue'
  | 'other'

export type Asset = {
  id: string
  project_id: string
  kind: AssetKind
  source: 'upload' | 'generated' | 'derived'
  role: AssetRole
  name: string
  mime: string
  ext: string
  bytes: number
  width: number | null
  height: number | null
  duration_ms: number | null
  anchor_code: string | null
  target_kind: string | null
  target_id: string | null
  task_id: string | null
  url: string | null
  thumb_url: string | null
  meta: Record<string, unknown>
  review_status: 'pending' | 'confirmed' | 'superseded' | null
  created_at: string
}

export type GenerationStatus =
  | 'queued'
  | 'submitted'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'

export type GenerationTask = {
  id: string
  project_id: string
  kind: 'image' | 'video'
  provider: string
  model: string
  status: GenerationStatus
  progress: number
  target_kind: string | null
  target_id: string | null
  prompt: string
  params: {
    aspect_ratio?: string
    tier?: string
    has_refs?: boolean
    unit_points?: number
  }
  ref_asset_ids: string[]
  points_estimated: number
  points_reserved: number
  points_settled: number
  asset_id: string | null
  asset_url: string | null
  thumb_url: string | null
  error_code: string | null
  error_message: string | null
  attempt: number
  created_at: string
  finished_at: string | null
}

export type ImageModel = {
  provider: string
  model: string
  label: string
  tier: string
  aspects: string[]
  points: number
  note: string
}

export type LlmModel = {
  provider: string
  model: string
  label: string
  note: string
}

export type ModelCatalog = {
  catalog: {
    image: ImageModel[]
    video: VideoModel[]
    llm: LlmModel[]
    default_model: string
    mock_model: string
    default_video_model: string
    default_llm_model: string
  }
  providers: ProviderInfo[]
}

export type StorageState = {
  project_bytes: number
  project_assets: number
  quota_bytes: number
  used_bytes: number
  free_bytes: number
  used_ratio: number
  disk_free_bytes: number
}

// ---------------- 管理后台 ----------------

export type ProviderInfo = {
  provider: string
  label: string
  kind: string
  base_url: string
  enabled: boolean
  configured: boolean
  key_hint: string
  source: 'db' | 'env' | 'none'
  note: string
  updated_at: string | null
}

export type AdminUserRow = {
  id: string
  email: string
  display_name: string
  role: string
  is_active: boolean
  points: {
    available: number
    frozen: number
    lifetime_recharged: number
    lifetime_consumed: number
  }
  created_at: string
}

export type PriceRow = {
  code: string
  provider: string
  model: string
  kind: 'image' | 'video'
  unit: 'image' | 'second'
  tier: string
  points: number
  enabled: boolean
  note: string
}

export type VideoModel = {
  provider: string
  model: string
  label: string
  resolutions: string[]
  ratios: string[]
  durations: number[]
  points_per_second: Record<string, number>
  note: string
}

// ---------------- 技能 ----------------

export type SkillStats = {
  files?: number
  bytes?: number
  references?: number
  scripts?: number
}

export type Skill = {
  id: string
  name: string
  version: string
  display_name: string
  description: string
  source: 'local_dir' | 'zip' | 'url'
  source_ref: string
  enabled: boolean
  size_bytes: number
  file_count: number
  stats: SkillStats
  references: string[]
  scripts: string[]
  warnings: string[]
  created_at: string
  updated_at: string
  files?: { path: string; size: number; text: boolean }[]
  files_total?: number
}

export type ImportableSkill = {
  name: string
  version?: string
  display_name?: string
  description?: string
  path: string
  ok: boolean
  error?: string
  bytes?: number
  references?: number
}

export type ProjectSkill = {
  skill_id: string
  name: string
  version: string
  display_name: string
  description: string
  enabled: boolean
  priority: number
  stats: SkillStats
  bound_at: string | null
}

// ---------------- Agent ----------------

export type AgentSession = {
  id: string
  title: string
  model: string
  message_count: number
  total_tokens: number
  last_active_at: string | null
  created_at: string
}

export type AgentMessageRow = {
  id: string
  role: 'user' | 'assistant' | 'tool' | 'system'
  content: string
  /** 仅 tool 消息：后端算好的一句话结果 */
  summary?: string | null
  tool_calls: { id: string; function: { name: string; arguments: string } }[] | null
  tool_name: string | null
  tool_call_id: string | null
  tool_status: 'ok' | 'error' | null
  tokens: number
  loaded_files: string[] | null
  created_at: string
}

export type AgentEvent =
  | { type: 'start'; session_id: string; model: string; skills: string[]; context: Record<string, unknown> }
  | { type: 'notice'; level: string; message: string }
  | { type: 'round'; n: number }
  | { type: 'text'; delta: string }
  | { type: 'tool_start'; call_id: string; name: string; args: Record<string, unknown> }
  | { type: 'tool_end'; call_id: string; name: string; ok: boolean; summary: string; canvas_changed?: boolean; script_changed?: boolean; storyboard_changed?: boolean; result?: unknown }
  | { type: 'done'; content: string; rounds: number; tool_calls: number; truncated?: boolean; loaded_files?: string[] }
  | { type: 'error'; code?: string; message: string; hint?: string }

export type ContextPreview = {
  system_prompt: string
  stats: {
    chars: number
    budget: number
    l0_chars: number
    l1_chars: number
    l2_chars: number
    est_tokens: number
    skills: { name: string; chars: number; truncated: boolean }[]
  }
  tools: { name: string; description: string }[]
}

/** 运行日志条目：LLM（大脑）与 image/video（生图模型）的调用过程 */
export type ActivityLogEntry = {
  id?: string
  ts: string
  category: 'llm' | 'image' | 'video'
  action: string
  detail: string
  status: 'info' | 'pending' | 'ok' | 'fail'
  project_id: string | null
  meta: Record<string, unknown>
  source?: 'live' | 'event' | 'task' | 'agent'
}
