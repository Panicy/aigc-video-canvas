/**
 * 场次成片区块（剧本页内嵌）。
 *
 * 一场戏 → 一条视频，中间是「这段视频到底由什么构成」：
 *   关联设定（人物 / 场景 / 道具 + 各自的设定图）
 *   → 镜头表（景别 · 视角 · 运镜 · 秒）
 *   → 七段式投喂稿（编译产物，可展开看全文）
 *   → 视频任务（提交 / 进度 / 播放器）
 *
 * 设定图与投喂稿里的锚点码同码（@CHR-001 / @SCN-001 / @PRP-001），
 * 所以场景设定图能当首帧、人物设定图能当参考图喂给模型。
 */

import { useCallback, useEffect, useMemo, useState } from 'react'

import { api } from '@/api/client'
import type { Asset, SceneVideoPlan } from '@/api/types'

import { isActive } from '@/features/generation/useGeneration'
import type { useGeneration } from '@/features/generation/useGeneration'
import SeamPanel from '@/features/director/SeamPanel'

/** H3 支持的时长档位（catalog 里 minimax-h3 的 durations） */
const DURATIONS = [4, 5, 6, 8, 10, 12, 15]

/** 挑一个不超段目标的最大档位 */
function pickDuration(target: number): number {
  const t = Math.round(target || 0)
  const fit = DURATIONS.filter((d) => d <= Math.max(t, 4))
  return fit.length ? fit[fit.length - 1] : 4
}

function qcTone(status: string): string {
  if (status === 'ok') return 'border-ok/40 bg-ok/10 text-ok'
  if (status === 'fail') return 'border-bad/40 bg-bad/10 text-bad'
  return 'border-warn/40 bg-warn/10 text-warn'
}

/** 锚点 + 缩略图：有关联设定图就显示图，没有就显示锚点码 */
function SubjectChip({
  anchor,
  label,
  asset,
}: {
  anchor: string
  label: string
  asset?: { thumb_url: string | null; url: string | null }
}) {
  return (
    <span className="flex items-center gap-1.5 rounded-md border border-border-soft bg-surface px-1.5 py-1">
      {asset?.thumb_url ? (
        <img
          src={asset.thumb_url}
          alt={`${label} 设定图`}
          className="h-7 w-12 shrink-0 rounded object-cover"
        />
      ) : (
        <span className="flex h-7 w-12 shrink-0 items-center justify-center rounded border border-dashed border-border text-[8px] text-ink-faint">
          无图
        </span>
      )}
      <span className="min-w-0">
        <span className="block truncate text-[11px] text-ink">{label}</span>
        <span className="block font-mono text-[9px] text-accent">{anchor}</span>
      </span>
    </span>
  )
}

export default function SceneVideoBlock({
  sceneId,
  gen,
  onPlanChanged,
}: {
  sceneId: string
  gen: ReturnType<typeof useGeneration>
  /** 拆镜 / 编译完成后通知外层刷新分镜数据 */
  onPlanChanged?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [plan, setPlan] = useState<SceneVideoPlan | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [showPrompt, setShowPrompt] = useState(false)
  const [showStoryboardPrompt, setShowStoryboardPrompt] = useState(false)
  const [segIdx, setSegIdx] = useState(0)
  const [duration, setDuration] = useState(0)
  const [renderUrls, setRenderUrls] = useState<Record<string, string>>({})
  /**
   * 喂图模式 —— 后端硬约束：首尾帧与参考素材不能混用，必须二选一。
   * refs  = 人物/道具设定图当参考图（锁角色一致性，多图）
   * frame = 场景设定图当首帧（承接构图，单图）
   */
  const [feedMode, setFeedMode] = useState<'refs' | 'frame'>('refs')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const d = await api.post<SceneVideoPlan>(`/scenes/${sceneId}/video-plan`)
      setPlan(d)
      setSegIdx((i) => Math.min(i, Math.max(0, d.segments.length - 1)))
    } catch (e) {
      setError(e instanceof Error ? e.message : '方案加载失败')
    } finally {
      setLoading(false)
    }
  }, [sceneId])

  // 收起时不拉 —— 一页几十个场次，全拉会把剧本页拖慢
  useEffect(() => {
    if (open) void load()
  }, [open, load])

  const seg = plan?.segments[segIdx] ?? null

  // 时长默认跟段目标走
  useEffect(() => {
    if (seg) setDuration(pickDuration(seg.target_duration_s))
  }, [seg?.id, seg?.target_duration_s])

  // 已生成但不在最近任务列表里的段成片，单独取签名地址
  useEffect(() => {
    if (!plan) return
    for (const sg of plan.segments) {
      if (!sg.render_asset_id || renderUrls[sg.id]) continue
      void api
        .get<Asset>(`/assets/${sg.render_asset_id}`)
        .then((a) => setRenderUrls((prev) => ({ ...prev, [sg.id]: a.url ?? '' })))
        .catch(() => undefined)
    }
  }, [plan, renderUrls])

  const task = seg
    ? gen.tasks.find((item) => item.kind === 'video' && item.target_kind === 'segment' && item.target_id === seg.id)
    : undefined
  const storyboardTask = seg
    ? gen.tasks.find((item) => item.kind === 'image' && item.target_kind === 'storyboard' && item.target_id === seg.id)
    : undefined
  const running = isActive(task)
  const storyboardRunning = isActive(storyboardTask)
  const busy = seg ? gen.busy[`vid-${seg.id}`] : false
  const storyboardBusy = seg ? gen.busy[`stb-${seg.id}`] : false
  const videoReady = gen.configured.compshare === true
  const videoUrl = task?.asset_url ?? (seg ? renderUrls[seg.id] : undefined) ?? undefined

  const storyboardAssetId = storyboardTask?.asset_id ?? seg?.storyboard?.asset?.asset_id ?? null
  const storyboardUrl =
    storyboardTask?.asset_url ??
    storyboardTask?.thumb_url ??
    seg?.storyboard?.asset?.url ??
    seg?.storyboard?.asset?.thumb_url ??
    null

  /** 首帧必须是单一画面：优先镜1关键帧，不能把多面板故事板整张当首帧。 */
  const firstFrameAssetId = useMemo(() => {
    if (!plan || !seg) return null
    const shotFrame = seg.shots.find((s) => s.keyframe_asset_id)?.keyframe_asset_id
    if (shotFrame) return shotFrame
    return plan.assets[plan.subjects.scene.anchor]?.asset_id ?? null
  }, [plan, seg])

  /** 已锁定的角色、场景、道具资产；生成故事板时先用它们锁定一致性。 */
  const settingAssetIds = useMemo(() => {
    if (!plan || !seg) return []
    const ids: string[] = []
    for (const c of plan.subjects.characters) {
      const a = plan.assets[c.anchor]
      if (a?.asset_id) ids.push(a.asset_id)
    }
    const sceneAsset = plan.assets[plan.subjects.scene.anchor]
    if (sceneAsset?.asset_id) ids.push(sceneAsset.asset_id)
    for (const p of plan.subjects.props) {
      const a = plan.assets[p.anchor]
      if (a?.asset_id) ids.push(a.asset_id)
    }
    return [...new Set(ids)].slice(0, 9)
  }, [plan, seg])

  /** 视频参考图：本段故事板优先，再补角色、场景、道具；H3 总计最多 9 张图。 */
  const referenceAssetIds = useMemo(
    () => [...new Set([...(storyboardAssetId ? [storyboardAssetId] : []), ...settingAssetIds])].slice(0, 9),
    [storyboardAssetId, settingAssetIds],
  )

  /**
   * 最终提交参数 —— 首尾帧与参考素材二选一（后端 422 约束）。
   * refs 模式：一律不传首帧，人物/道具设定图当参考图锁一致性。
   * frame 模式：一律不传参考图，场景设定图（或镜1分镜图）当首帧承接构图。
   */
  const feedArgs = useMemo(() => {
    if (feedMode === 'frame') {
      return {
        firstFrameAssetId: firstFrameAssetId ?? undefined,
        referenceAssetIds: [] as string[],
      }
    }
    return {
      firstFrameAssetId: undefined,
      referenceAssetIds: referenceAssetIds.slice(0, 9),
    }
  }, [feedMode, firstFrameAssetId, referenceAssetIds])

  const submitVideo = (force = false) => {
    if (!plan || !seg) return
    void gen.submitVideo(
      {
        prompt: seg.plan.text,
        segmentId: seg.id,
        resolution: '768P',
        duration,
        ratio: seg.ratio || '9:16',
        firstFrameAssetId: feedArgs.firstFrameAssetId,
        referenceAssetIds: feedArgs.referenceAssetIds,
        force,
      },
      `vid-${seg.id}`,
    )
  }

  const submitStoryboard = (force = false) => {
    if (!seg?.storyboard?.clean_grid_prompt) return
    void gen.submit(
      {
        prompt: seg.storyboard.clean_grid_prompt,
        targetKind: 'storyboard',
        targetId: seg.id,
        aspectRatio: '16:9',
        referenceAssetIds: settingAssetIds,
        force,
      },
      `stb-${seg.id}`,
    )
  }

  const autoStoryboard = async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await api.post<{ agent_session_id?: string }>(
        `/scenes/${sceneId}/auto-storyboard`,
      )
      if (result.agent_session_id) {
        window.dispatchEvent(
          new CustomEvent('aidrama:agent-session-created', {
            detail: { sessionId: result.agent_session_id },
          }),
        )
      }
      setOpen(true)
      await load()
      onPlanChanged?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : '智能体拆镜失败')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="mt-3 rounded-lg border border-border-soft bg-canvas">
      {/* 头部 */}
      <div className="flex flex-wrap items-center gap-2 border-b border-border-soft px-2.5 py-1.5">
        <button
          onClick={() => setOpen((v) => !v)}
          className="flex items-center gap-1.5 text-[11px] font-medium text-ink hover:text-accent"
        >
          <span className="text-[9px] text-ink-faint">{open ? '▼' : '▶'}</span>
          成片
        </button>
        {plan && plan.segments.length > 0 && (
          <span className="font-mono text-[10px] text-ink-faint">
            {plan.segments.length} 段 · {plan.subjects.characters.length} 人物 /{' '}
            {plan.subjects.props.length} 道具
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {open && (
            <>
              <button
                onClick={() => void autoStoryboard()}
                disabled={loading}
                className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50"
                title="启动智能体读取漫剧老李 sd-storyboard-engine，设计分镜、H3 生成段与故事板（已有段则不覆盖）"
              >
                {loading ? '智能体拆镜中…' : '智能体拆镜'}
              </button>
              <button
                onClick={() => void load()}
                disabled={loading}
                className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50"
                title="重新编译七段式"
              >
                编译七段式
              </button>
            </>
          )}
        </div>
      </div>

      {error && <div className="border-b border-border-soft px-2.5 py-1.5 text-[11px] text-bad">{error}</div>}

      {!open ? null : !plan ? (
        <div className="p-2.5 text-[11px] text-ink-faint">{loading ? '成片方案加载中…' : ''}</div>
      ) : plan.segments.length === 0 ? (
        <div className="flex flex-wrap items-center gap-2 p-2.5">
          <span className="text-[11px] text-ink-dim">
            这一场还没拆镜 —— 点「智能体拆镜」，由智能体读取漫剧老李技能并生成镜头、H3 生成段和 CLEAN_GRID 故事板提示词。
          </span>
          <button
            onClick={() => void autoStoryboard()}
            disabled={loading}
            className="btn-primary ml-auto py-1 text-[11px] disabled:opacity-50"
          >
            {loading ? '智能体拆镜中…' : '智能体拆镜'}
          </button>
        </div>
      ) : (
        <div className="space-y-2.5 p-2.5">
          {/* 关联设定：人物 / 场景 / 道具 + 设定图 */}
          <div className="flex flex-wrap gap-1.5">
            {plan.subjects.characters.map((c) => (
              <SubjectChip
                key={c.anchor}
                anchor={c.anchor}
                label={c.name}
                asset={plan.assets[c.anchor]}
              />
            ))}
            <SubjectChip
              anchor={plan.subjects.scene.anchor}
              label={`${plan.subjects.scene.location}${
                plan.subjects.scene.int_ext ? `·${plan.subjects.scene.int_ext}` : ''
              }`}
              asset={plan.assets[plan.subjects.scene.anchor]}
            />
            {plan.subjects.props.map((p) => (
              <SubjectChip
                key={p.anchor}
                anchor={p.anchor}
                label={p.name}
                asset={plan.assets[p.anchor]}
              />
            ))}
          </div>

          {/* 段选择 */}
          {plan.segments.length > 1 && (
            <div className="flex gap-1">
              {plan.segments.map((sg, i) => (
                <button
                  key={sg.id}
                  onClick={() => setSegIdx(i)}
                  className={`rounded px-2 py-0.5 text-[10px] transition-colors ${
                    i === segIdx
                      ? 'bg-accent/15 text-accent'
                      : 'text-ink-dim hover:bg-white/[0.06]'
                  }`}
                >
                  段{sg.segment_no} · {sg.target_duration_s}s
                </button>
              ))}
            </div>
          )}

          {/* 镜头表：机位三要素 */}
          {seg && (
            <div className="overflow-hidden rounded border border-border-soft">
              <div className="flex flex-wrap items-center gap-1.5 border-b border-border-soft bg-surface px-2 py-1 text-[10px] text-ink-faint">
                <span className="font-medium text-ink-dim">镜头表</span>
                <span className={`rounded border px-1.5 py-0.5 ${qcTone(seg.plan.qc_status)}`}>
                  QC {seg.plan.qc_status === 'ok' ? '通过' : seg.plan.qc_status === 'fail' ? '未过' : '提示'}
                </span>
                <span className="font-mono">{seg.shots.length} 镜</span>
                <span className="font-mono">{seg.target_duration_s}s</span>
                <span className="font-mono">稿 {seg.plan.chars} 字</span>
                <span className="font-mono">{seg.ratio}</span>
              </div>
              <div className="divide-y divide-border-soft">
                {seg.shots.map((s) => (
                  <div key={s.shot_no} className="flex items-center gap-2 px-2 py-1 text-[10.5px]">
                    <span className="w-8 shrink-0 font-mono text-ink-faint">镜{s.shot_no}</span>
                    <span className="rounded border border-border bg-white/[0.04] px-1.5 py-0.5 text-[9.5px] text-ink-dim">
                      {s.shot_size}
                    </span>
                    <span className="rounded border border-border bg-white/[0.04] px-1.5 py-0.5 text-[9.5px] text-ink-dim">
                      {s.camera_view}
                    </span>
                    <span className="rounded border border-border bg-white/[0.04] px-1.5 py-0.5 text-[9.5px] text-ink-dim">
                      {s.camera_move}
                    </span>
                    <span className="w-8 shrink-0 font-mono text-ink-faint">{s.duration_s}s</span>
                    <span className="truncate text-ink-dim">
                      {s.anchor_character && (
                        <span className="text-accent">{s.anchor_character} · </span>
                      )}
                      {s.dialogue || s.action}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 故事板图：一生成段一张多面板 CLEAN_GRID，作为视频参考图，不作为首帧。 */}
          {seg?.storyboard && (
            <div className="overflow-hidden rounded border border-border-soft bg-surface/40">
              <div className="flex flex-wrap items-center gap-2 border-b border-border-soft px-2 py-1.5 text-[10px]">
                <span className="font-medium text-ink">故事板图</span>
                <span className="font-mono text-ink-faint">
                  段{seg.segment_no} · {seg.storyboard.panel_count}格 · {seg.storyboard.layout}
                </span>
                <span className="text-ink-faint">动作相位参考，不代表切镜</span>
                <button
                  className="ml-auto rounded border border-border px-1.5 py-0.5 text-ink-dim hover:border-accent/50 hover:text-accent"
                  onClick={() => setShowStoryboardPrompt((value) => !value)}
                >
                  {showStoryboardPrompt ? '收起提示词' : '查看提示词'}
                </button>
                <button
                  className="btn-primary py-1 text-[10px] disabled:opacity-50"
                  disabled={storyboardBusy || storyboardRunning}
                  onClick={() => submitStoryboard(Boolean(storyboardUrl))}
                >
                  {storyboardBusy
                    ? '提交中…'
                    : storyboardRunning
                      ? `生图中 ${storyboardTask?.progress ?? 0}%`
                      : storyboardUrl
                        ? '重新生成故事板'
                        : '生成故事板图'}
                </button>
              </div>
              {showStoryboardPrompt && (
                <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap break-words border-b border-border-soft px-2 py-1.5 font-mono text-[10px] leading-relaxed text-ink-dim">
                  {seg.storyboard.clean_grid_prompt}
                </pre>
              )}
              {storyboardTask?.status === 'failed' && (
                <p className="px-2 py-1.5 text-[10px] text-bad">
                  故事板生成失败：{storyboardTask.error_message ?? '未知原因'}
                </p>
              )}
              {storyboardUrl ? (
                <div className="grid gap-2 p-2 sm:grid-cols-[minmax(0,1fr)_220px]">
                  <img src={storyboardUrl} alt={`第${seg.segment_no}段故事板`} className="max-h-72 w-full rounded object-contain bg-black/30" />
                  <div className="space-y-1 text-[10px] leading-relaxed text-ink-faint">
                    <p>视频“锁角色”模式会优先把这张故事板作为参考图，再补人物、场景和道具设定图。</p>
                    <p>整张多面板图不会作为首帧，避免模型把宫格边框和多画面复制进视频。</p>
                  </div>
                </div>
              ) : (
                <p className="px-2 py-2 text-[10px] text-ink-faint">
                  先生成本段 CLEAN_GRID。生成成功后会自动进入本段的视频参考图列表。
                </p>
              )}
            </div>
          )}

          {/* 段缝衔接（多段才有意义） */}
          {plan.segments.length > 1 && (
            <SeamPanel sceneId={sceneId} onChanged={onPlanChanged} />
          )}

          {/* 质检问题 */}
          {seg && seg.plan.issues.length > 0 && (
            <div className="space-y-1">
              {seg.plan.issues.map((i, k) => (
                <div
                  key={k}
                  className={`rounded border px-2 py-1 text-[10px] ${
                    i.severity === 'fail'
                      ? 'border-bad/40 bg-bad/10 text-bad'
                      : i.severity === 'warn'
                        ? 'border-warn/40 bg-warn/10 text-warn'
                        : 'border-border bg-surface text-ink-faint'
                  }`}
                >
                  <span className="font-mono">{i.rule}</span> {i.message}
                </div>
              ))}
            </div>
          )}

          {/* 七段式投喂稿 */}
          {seg && (
            <div className="rounded border border-border-soft">
              <button
                onClick={() => setShowPrompt((v) => !v)}
                className="flex w-full items-center gap-2 px-2 py-1 text-[10px] text-ink-dim hover:text-ink"
              >
                <span>七段式投喂稿</span>
                <span className="font-mono text-ink-faint">{seg.plan.chars} 字</span>
                <span className="ml-auto">{showPrompt ? '收起' : '展开'}</span>
              </button>
              {showPrompt && (
                <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap break-words border-t border-border-soft px-2 py-1.5 font-mono text-[10px] leading-relaxed text-ink-dim">
                  {seg.plan.text}
                </pre>
              )}
            </div>
          )}

          {/* 视频 */}
          <div className="flex flex-wrap items-center gap-2 text-[10px] text-ink-faint">
            {!videoReady && (
              <span className="rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-warn">
                还没配 CompShare Key，提交会被拒
              </span>
            )}
            <label className="flex items-center gap-1">
              时长
              <select
                className="field-sm !w-16 shrink-0"
                value={duration}
                onChange={(e) => setDuration(Number(e.target.value))}
              >
                {DURATIONS.map((d) => (
                  <option key={d} value={d}>
                    {d}s
                  </option>
                ))}
              </select>
            </label>
            {/* 喂图模式：后端要求首尾帧与参考素材二选一，不能同时传 */}
            <span className="flex items-center gap-1">
              喂图
              <button
                onClick={() => setFeedMode('refs')}
                className={`rounded px-1.5 py-0.5 text-[10px] transition-colors ${
                  feedMode === 'refs'
                    ? 'bg-accent/15 text-accent'
                    : 'border border-border text-ink-dim hover:text-ink'
                }`}
                title="故事板 + 人物/场景/道具设定图作为参考图（最多 9 张）"
              >
                故事板+设定
              </button>
              <button
                onClick={() => setFeedMode('frame')}
                className={`rounded px-1.5 py-0.5 text-[10px] transition-colors ${
                  feedMode === 'frame'
                    ? 'bg-accent/15 text-accent'
                    : 'border border-border text-ink-dim hover:text-ink'
                }`}
                title="场景设定图当首帧（承接构图，单图）"
              >
                承接构图
              </button>
            </span>
            {feedMode === 'frame' ? (
              firstFrameAssetId ? (
                <span className="text-ok">· 首帧用场景设定图</span>
              ) : (
                <span className="text-warn">· 无首帧图（这段没有场景设定图）</span>
              )
            ) : referenceAssetIds.length > 0 ? (
              <span className="text-ok">
                · 参考 {referenceAssetIds.length} 张图{storyboardAssetId ? '（含本段故事板）' : ''}
              </span>
            ) : (
              <span className="text-warn">· 无设定图（人物/道具都没出图）</span>
            )}
            {running && (
              <span className="flex items-center gap-1 text-accent">
                <span className="h-2.5 w-2.5 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
                生成中 {task?.progress ?? 0}%
              </span>
            )}
            {task?.status === 'failed' && (
              <span className="text-bad">失败：{task.error_message ?? '未知原因'}</span>
            )}
            <button
              onClick={() => submitVideo(Boolean(videoUrl))}
              disabled={busy || running || !seg}
              className="btn-primary ml-auto py-1 text-[11px] disabled:opacity-50"
            >
              {busy ? '提交中…' : running ? '生成中…' : videoUrl ? '重新生成视频' : '生成视频'}
            </button>
          </div>

          {seg && duration !== Math.round(seg.target_duration_s) && (
            <p className="text-[10px] text-warn">
              段目标 {seg.target_duration_s}s，H3 档位只能 {DURATIONS.join('/')}s，这里填 {duration}s ——
              对不上会记进任务参数便于排查。
            </p>
          )}

          {gen.error && (
            <p className="rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">
              {gen.error}
            </p>
          )}

          {videoUrl && (
            <video src={videoUrl} controls className="max-h-64 w-full rounded bg-black" />
          )}
        </div>
      )}
    </div>
  )
}
