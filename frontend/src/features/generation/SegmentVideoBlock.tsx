/** 段成片：把一段分镜打包成 H3 视频任务的入口。 */

import { useEffect, useMemo, useState } from 'react'

import { api } from '@/api/client'
import type { Asset, Scene, Segment, Shot } from '@/api/types'

import { isActive } from './useGeneration'
import type { useGeneration } from './useGeneration'

function defaultPrompt(seg: Segment, shots: Shot[], scene?: Scene): string {
  const lines: string[] = []
  if (scene) {
    const loc = [scene.location, scene.time_of_day, scene.int_ext].filter(Boolean).join('·')
    if (loc) lines.push(`场景：${loc}`)
  }
  shots
    .slice()
    .sort((a, b) => a.shot_no - b.shot_no)
    .forEach((s) => {
      const move = `${s.shot_size}·${s.camera_view}·${s.camera_move}`
      const act = s.action || s.dialogue || ''
      lines.push(`${s.shot_no}. ${move}${act ? `：${act}` : ''}${s.light ? `（${s.light}）` : ''}`)
    })
  const sound = seg.seven_seg_json?.sound_design
  if (sound) lines.push(`音效：${sound}`)
  lines.push('写实电影质感，竖屏构图，无字幕、无水印')
  return lines.join('\n')
}

export default function SegmentVideoBlock({
  seg,
  shots,
  scene,
  gen,
}: {
  seg: Segment
  shots: Shot[]
  scene?: Scene
  gen: ReturnType<typeof useGeneration>
}) {
  const task = gen.byTarget[seg.id]
  const running = isActive(task)
  const failed = task?.status === 'failed' || task?.status === 'cancelled'
  const busy = gen.busy[`vid-${seg.id}`]

  const defaultDuration = Math.min(30, Math.max(4, Math.round(seg.target_duration_s) || 5))

  const [open, setOpen] = useState(false)
  const [prompt, setPrompt] = useState(() => defaultPrompt(seg, shots, scene))
  const [resolution, setResolution] = useState(seg.resolution || '480P')
  const [duration, setDuration] = useState(defaultDuration)
  const [ratio, setRatio] = useState(seg.ratio || '9:16')
  const [renderUrl, setRenderUrl] = useState<string | null>(null)

  // 段成片已存在但不在最近任务列表里时，单独取一次签名地址
  useEffect(() => {
    setRenderUrl(null)
    if (!seg.render_asset_id) return
    void api
      .get<Asset>(`/assets/${seg.render_asset_id}`)
      .then((a) => setRenderUrl(a.url))
      .catch(() => undefined)
  }, [seg.render_asset_id])

  const firstFrameAssetId = useMemo(
    () => shots.slice().sort((a, b) => a.shot_no - b.shot_no).find((s) => s.keyframe_asset_id)?.keyframe_asset_id ?? null,
    [shots],
  )

  const pps = gen.currentVideoModel?.points_per_second?.[resolution] ?? 0
  const cost = pps * duration
  const videoReady = gen.configured.compshare === true
  const url = task?.asset_url ?? renderUrl

  const submit = (force = false) =>
    void gen.submitVideo(
      {
        prompt,
        segmentId: seg.id,
        resolution,
        duration,
        ratio,
        firstFrameAssetId,
        force,
      },
      `vid-${seg.id}`,
    )

  return (
    <div className="mt-2 rounded-lg border border-border-soft bg-canvas">
      <div className="flex flex-wrap items-center gap-2 px-2 py-1.5">
        <span className="text-[10px] font-medium text-ink">段成片</span>
        {seg.render_asset_id && (
          <span className="rounded border border-ok/40 bg-ok/10 px-1.5 py-0.5 text-[9px] text-ok">
            已生成
          </span>
        )}
        {running && (
          <span className="flex items-center gap-1 text-[10px] text-accent">
            <span className="h-2.5 w-2.5 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
            生成中 {task?.progress ?? 0}%
          </span>
        )}
        {failed && (
          <span className="max-w-[46ch] truncate text-[10px] text-bad" title={task?.error_message ?? ''}>
            失败：{task?.error_message ?? '未知原因'}
          </span>
        )}
        {failed && (
          <button
            onClick={() => submit(true)}
            disabled={busy}
            className="rounded border border-bad/40 px-1.5 py-0.5 text-[10px] text-bad hover:bg-bad/10"
          >
            重试
          </button>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {gen.currentVideoModel && (
            <span className="text-[9px] text-ink-faint">
              {gen.currentVideoModel.label} · {pps} 点/秒
            </span>
          )}
          <button
            onClick={() => setOpen((v) => !v)}
            className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent"
          >
            {open ? '收起' : url ? '重新生成' : '生成视频'}
          </button>
        </div>
      </div>

      {url && (
        <div className="border-t border-border-soft p-2">
          <video src={url} controls className="max-h-64 w-full rounded bg-black" />
        </div>
      )}

      {open && (
        <div className="space-y-2 border-t border-border-soft p-2">
          {!videoReady && (
            <div className="rounded border border-warn/40 bg-warn/10 px-2 py-1 text-[10px] text-warn">
              还没配 CompShare Key，提交会被拒。到「管理 → 供应商密钥」填一下即可。
            </div>
          )}

          <label className="block">
            <span className="mb-1 block text-[10px] text-ink-faint">
              视频提示词（H3 建议 350~500 词写满 15s；这里按镜头自动拼）
            </span>
            <textarea
              className="field-sm h-28 w-full resize-y font-mono leading-relaxed"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </label>

          <div className="flex flex-wrap items-center gap-2 text-[10px] text-ink-faint">
            <label className="flex items-center gap-1">
              分辨率
              <select
                className="field-sm !w-24 shrink-0"
                value={resolution}
                onChange={(e) => setResolution(e.target.value)}
              >
                {(gen.currentVideoModel?.resolutions ?? ['480P']).map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1">
              时长
              <input
                type="number"
                min={4}
                max={30}
                className="field-sm !w-16 shrink-0 text-center font-mono"
                value={duration}
                onChange={(e) =>
                  setDuration(Math.min(30, Math.max(4, Number(e.target.value) || 4)))
                }
              />
              s
            </label>
            <label className="flex items-center gap-1">
              画幅
              <select
                className="field-sm !w-24 shrink-0"
                value={ratio}
                onChange={(e) => setRatio(e.target.value)}
              >
                {(gen.currentVideoModel?.ratios ?? ['9:16']).map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
            <span className={`font-mono ${cost > 0 ? 'text-ink' : 'text-ink-faint'}`}>
              预计 {cost} 点
            </span>
            {firstFrameAssetId ? (
              <span className="text-ok">· 首帧用镜1的图</span>
            ) : (
              <span className="text-ink-faint">· 无首帧图，纯文生视频</span>
            )}
            <button
              onClick={() => submit(Boolean(url))}
              disabled={busy || running}
              className="btn-primary ml-auto py-1 text-[11px] disabled:opacity-50"
            >
              {busy ? '提交中…' : running ? '生成中…' : url ? '重新生成' : '生成段视频'}
            </button>
          </div>

          {duration !== Math.round(seg.target_duration_s) && (
            <p className="text-[10px] text-warn">
              段目标 {seg.target_duration_s}s，这里填了 {duration}s —— 不一致会导致成片对不上，
              但对不上时会记入任务参数便于排查。
            </p>
          )}
        </div>
      )}
    </div>
  )
}
