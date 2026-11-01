/**
 * 段缝衔接面板（尾帧锚定法 · D 锁落地）。
 *
 * 一场戏拆成多段后，段与段之间怎么接 —— 这是漫剧最容易穿帮的地方。
 * 权威规程：short-drama-director `references/segment-splicing.md`。
 *
 * 三步机制：
 *   ① 段末冻结：末镜「0.5 秒收束窗 + 末 1 秒整秒硬定格」（编译期自动加）
 *   ② 截图复用：上一段真实末帧 → 下一段的画面依据（这里做抽帧上传）
 *   ③ 0 级同档承接：末镜终点景别 = 下一段首镜起点景别
 *
 * 抽帧在浏览器端做 —— 服务端没有视频解码库（无 PyAV/cv2/ffmpeg），
 * 用 `<video>` + canvas 取最后一帧，再上传登记为 图SEAM-{段号}。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { api } from '@/api/client'
import type { QcIssue, SeamReport } from '@/api/types'

/** 从视频 URL 抽最后一帧（浏览器端） */
async function grabLastFrame(videoUrl: string): Promise<Blob | null> {
  return new Promise((resolve) => {
    const v = document.createElement('video')
    v.crossOrigin = 'anonymous'
    v.muted = true
    v.playsInline = true
    v.preload = 'auto'
    v.src = videoUrl

    const fail = () => resolve(null)
    const timer = setTimeout(fail, 15000)

    v.onerror = () => {
      clearTimeout(timer)
      fail()
    }
    v.onloadeddata = () => {
      // 定位到最后一帧之前一点，取整帧（末 1 秒是硬定格区，取哪帧都是静止帧）
      const dur = Number.isFinite(v.duration) ? v.duration : 0
      const t = Math.max(0, dur - 0.05)
      v.currentTime = t
    }
    v.onseeked = () => {
      try {
        const c = document.createElement('canvas')
        c.width = v.videoWidth || 1280
        c.height = v.videoHeight || 1920
        const ctx = c.getContext('2d')
        if (!ctx) {
          clearTimeout(timer)
          resolve(null)
          return
        }
        ctx.drawImage(v, 0, 0, c.width, c.height)
        c.toBlob(
          (b) => {
            clearTimeout(timer)
            resolve(b)
          },
          'image/png',
        )
      } catch {
        clearTimeout(timer)
        resolve(null)
      }
    }
  })
}

function issueTone(sev: string): string {
  if (sev === 'fail') return 'border-bad/40 bg-bad/10 text-bad'
  if (sev === 'warn') return 'border-warn/40 bg-warn/10 text-warn'
  return 'border-border bg-surface text-ink-faint'
}

export default function SeamPanel({
  sceneId,
  nextSegmentNo,
  embedded = false,
  onChanged,
}: {
  sceneId: string
  /** 只展示进入该段的衔接约束；段缝属于后一段的入口。 */
  nextSegmentNo?: number
  /** 嵌入生成段工作台时去掉独立卡片外框。 */
  embedded?: boolean
  /** 尾帧登记后通知外层刷新 */
  onChanged?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [report, setReport] = useState<SeamReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [grabbing, setGrabbing] = useState<string | null>(null)
  const videoRef = useRef<HTMLVideoElement | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const d = await api.get<SeamReport>(`/scenes/${sceneId}/seam-report`)
      setReport(d)
    } catch (e) {
      setError(e instanceof Error ? e.message : '段缝报告加载失败')
    } finally {
      setLoading(false)
    }
  }, [sceneId])

  useEffect(() => {
    if (open || nextSegmentNo != null) void load()
  }, [nextSegmentNo, open, load])

  /** 抽上一段的末帧 → 上传登记 */
  const captureSeam = async (seam: SeamReport['seams'][number]) => {
    if (!seam || !report) return
    const seg = report.segments.find((s) => s.segment_no === seam.prev_segment_no)
    if (!seg?.render_asset_id) {
      setError(`段${seam.prev_segment_no} 还没有成片视频，生成后再抽尾帧`)
      return
    }
    setGrabbing(`seg-${seam.prev_segment_no}`)
    setError(null)
    try {
      const asset = await api.get<{ url: string }>(`/assets/${seg.render_asset_id}`)
      const blob = await grabLastFrame(asset.url)
      if (!blob) {
        setError('抽帧失败（视频加载不了或跨域限制）')
        return
      }
      const fd = new FormData()
      fd.append('file', blob, `seam-${seam.prev_segment_no}.png`)
      await api.post(
        `/scenes/${sceneId}/segments/${seg.id}/seam-frame`,
        fd,
      )
      await load()
      onChanged?.()
    } catch (e) {
      setError(e instanceof Error ? e.message : '尾帧登记失败')
    } finally {
      setGrabbing(null)
    }
  }

  const visibleSeams = nextSegmentNo == null
    ? (report?.seams ?? [])
    : (report?.seams.filter((seam) => seam.next_segment_no === nextSegmentNo) ?? [])
  const seamCount = visibleSeams.length
  const issueCount =
    visibleSeams.reduce((n, s) => n + s.issues.length, 0)
  const badCount =
    visibleSeams.filter((s) => !s.gap_ok).length
  const anchorBadCount =
    visibleSeams.filter((s) => s.bg_anchor_ok === false).length
  const currentSeam = visibleSeams[0]

  return (
    <div className={embedded ? 'border-b border-accent/15 bg-black/10' : 'mt-2 rounded-lg border border-border-soft bg-canvas'}>
      <div className={`flex flex-wrap items-center gap-2 px-3 py-2 ${open ? 'border-b border-border-soft' : ''}`}>
        <button
          onClick={() => setOpen((v) => !v)}
          className="flex items-center gap-1.5 text-[11px] font-medium text-ink hover:text-accent"
        >
          <span className="text-[9px] text-ink-faint">{open ? '▼' : '▶'}</span>
          {nextSegmentNo != null ? `承接上一段${currentSeam ? ` · ${currentSeam.prev_segment_no}→${currentSeam.next_segment_no}` : ''}` : '段缝衔接'}
        </button>
        {report && seamCount > 0 && nextSegmentNo == null && (
          <span className="font-mono text-[10px] text-ink-faint">
            {seamCount} 处接缝
          </span>
        )}
        {report && badCount > 0 && (
          <span className="rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-[10px] text-warn">
            {badCount} 处景别落差待修
          </span>
        )}
        {report && anchorBadCount > 0 && (
          <span className="rounded border border-warn/40 bg-warn/10 px-1.5 py-0.5 text-[10px] text-warn" title="背景锚点锁：人相对背景不动 —— 未移动人物的身后背景物须跨段一致">
            {anchorBadCount} 处背景锚点漂移
          </span>
        )}
        {report && issueCount > 0 && (
          <span className="font-mono text-[10px] text-ink-faint">
            {issueCount} 条质检
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {open && report && (
            <span
              className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim"
              title={report.splice_note}
            >
              D 锁 · {report.splice_label}
            </span>
          )}
          {open && (
            <button
              onClick={() => void load()}
              disabled={loading}
              className="rounded border border-border px-1.5 py-0.5 text-[10px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50"
            >
              {loading ? '刷新中…' : '刷新'}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="border-b border-border-soft px-2.5 py-1.5 text-[11px] text-bad">
          {error}
        </div>
      )}

      {!open ? null : !report ? (
        <div className="p-2.5 text-[11px] text-ink-faint">
          {loading ? '段缝报告加载中…' : ''}
        </div>
      ) : seamCount === 0 ? (
        <div className="p-2.5 text-[11px] text-ink-dim">
          这一场只有一段，没有段缝。拆成两段以上才会出现接缝关系。
        </div>
      ) : (
        <div className="space-y-2 p-2.5">
          <p className="text-[10.5px] leading-relaxed text-ink-faint">
            {report.splice_note}
          </p>

          {visibleSeams.map((s) => (
            <div
              key={`${s.prev_segment_no}-${s.next_segment_no}`}
              className="rounded border border-border-soft bg-surface p-2"
            >
              {/* 段缝标题行 */}
              <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                <span className="font-mono text-ink">
                  段缝 {s.prev_segment_no}→{s.next_segment_no}
                </span>
                <span className="text-ink-faint">末镜终点</span>
                <span
                  className={`rounded border px-1.5 py-0.5 ${
                    s.end_size_explicit
                      ? 'border-accent/40 bg-accent/10 text-accent'
                      : 'border-border bg-white/[0.04] text-ink-dim'
                  }`}
                  title={
                    s.end_size_explicit
                      ? '末镜写了明确落档（后拉/拉远…至该景别）→ 下一段必须同档'
                      : '末镜没有明确收束落档 → 容忍 1 级落差'
                  }
                >
                  {s.end_size || '—'}
                </span>
                <span className="text-ink-faint">→ 首镜起点</span>
                <span className="rounded border border-border bg-white/[0.04] px-1.5 py-0.5 text-ink-dim">
                  {s.start_size || '—'}
                </span>
                <span
                  className={`rounded border px-1.5 py-0.5 ${
                    s.gap_ok
                      ? 'border-ok/40 bg-ok/10 text-ok'
                      : 'border-bad/40 bg-bad/10 text-bad'
                  }`}
                  title={
                    s.gap_ok
                      ? '景别落差在允许范围内'
                      : '落差超标：尾帧截图就是下段首帧参考图，档位对不上等于没挂'
                  }
                >
                  落差 {s.gap} 级（要求 ≤{s.gap_required}）
                </span>
                {s.transition && (
                  <span className="rounded border border-ok/40 bg-ok/10 px-1.5 py-0.5 text-ok">
                    有过渡手段
                  </span>
                )}
              </div>

              {/* 尾帧参考状态 */}
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px]">
                <span className="text-ink-faint">尾帧参考</span>
                {s.seam_ready ? (
                  <>
                    {s.seam_thumb_url && (
                      <img
                        src={s.seam_thumb_url}
                        alt="段缝尾帧"
                        className="h-10 w-auto rounded border border-border object-cover"
                      />
                    )}
                    <span className="rounded border border-ok/40 bg-ok/10 px-1.5 py-0.5 text-ok">
                      已登记 图SEAM-{String(s.prev_segment_no).padStart(2, '0')}
                    </span>
                  </>
                ) : (
                  <>
                    <span className="rounded border border-border px-1.5 py-0.5 text-ink-faint">
                      未登记
                    </span>
                    <button
                      onClick={() => void captureSeam(s)}
                      disabled={grabbing === `seg-${s.prev_segment_no}`}
                      className="rounded border border-accent/50 px-1.5 py-0.5 text-accent hover:bg-accent/10 disabled:opacity-50"
                      title="从上一段成片的真实末帧截图，登记为下一段的画面依据"
                    >
                      {grabbing === `seg-${s.prev_segment_no}`
                        ? '抽帧中…'
                        : '抽取段末尾帧'}
                    </button>
                    {!s.prev_render_asset_id && (
                      <span className="text-ink-faint">（这段还没出成片）</span>
                    )}
                  </>
                )}
              </div>

              {/* 新增人物 */}
              {s.newcomers.length > 0 && (
                <div className="mt-1.5 text-[10px] text-warn">
                  新增具名人物：{s.newcomers.join('、')} —— 需在镜行里写进出场交代
                  （画内入画 / 画外先声 / 空镜转场 / 末镜句尾一句）
                </div>
              )}

              {/* 背景锚点锁 */}
              {(Object.keys(s.prev_bg_anchors).length > 0 ||
                Object.keys(s.next_bg_anchors).length > 0) && (
                <div className="mt-1.5">
                  <div className="flex items-center gap-1.5 text-[10px]">
                    <span className="text-ink-faint">背景锚点锁</span>
                    <span
                      className={`rounded border px-1.5 py-0.5 ${
                        s.bg_anchor_ok
                          ? 'border-ok/40 bg-ok/10 text-ok'
                          : 'border-warn/40 bg-warn/10 text-warn'
                      }`}
                      title="未移动人物的身后背景物须跨段一致，否则观众读作「换了地方」"
                    >
                      {s.bg_anchor_ok ? '一致' : '漂移'}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-[9.5px]">
                    {Object.entries(s.prev_bg_anchors).map(([name, bg]) => (
                      <span key={`p-${name}`} className="text-ink-dim">
                        <span className="text-ink">{name}</span> 身后 {bg}
                      </span>
                    ))}
                    {Object.entries(s.next_bg_anchors).map(([name, bg]) => (
                      <span key={`n-${name}`} className="text-ink-dim">
                        <span className="text-ink">{name}</span> 身后 {bg}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* 质检问题 */}
              {s.issues.length > 0 && (
                <div className="mt-1.5 space-y-1">
                  {s.issues.map((iss: QcIssue, k: number) => (
                    <div
                      key={k}
                      className={`rounded border px-2 py-1 text-[10px] ${issueTone(
                        iss.severity,
                      )}`}
                    >
                      <span className="font-mono">{iss.rule}</span>{' '}
                      {iss.message}
                      {iss.hint && (
                        <span className="ml-1 opacity-80">→ {iss.hint}</span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}

          <video ref={videoRef} className="hidden" />
        </div>
      )}
    </div>
  )
}
