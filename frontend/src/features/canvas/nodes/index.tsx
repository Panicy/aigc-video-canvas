/** 六类画布节点。图片/视频节点 1:1 复刻 liblib：卡片 + 独立提示词面板。 */

import { type NodeProps } from '@xyflow/react'
import { useMemo, useState } from 'react'

import type { RFNode } from '../useCanvasDoc'
import { useCanvas } from '../CanvasContext'
import { Icon, type IconName } from '../icons'
import { NodeShell, Port } from './NodeShell'
import {
  DropChip,
  MenuItem,
  ModelMenu,
  PromptPanel,
  VideoSettingsMenu,
  resLabel,
  type VideoModel,
} from './PromptPanel'
import type { DataType } from '../types'
import { NODE_WIDTH, imageWidth, subjectAspect } from '../nodePresets'

const MAX_PROMPT = 7000

/** 标题行：小图标 + 文案（liblib 的标题在卡片外） */
function NodeTitle({ icon, children }: { icon: IconName; children: React.ReactNode }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <Icon name={icon} className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
      <span className="truncate text-ink/90">{children}</span>
    </span>
  )
}

/** 媒体预览区比例跟随所选画幅（liblib 行为）；adaptive 兜底 16:9 */
function ratioStyle(r: string): React.CSSProperties {
  if (r === 'adaptive') return { aspectRatio: '16 / 9' }
  const [w, h] = r.split(':').map(Number)
  return w && h ? { aspectRatio: `${w} / ${h}` } : { aspectRatio: '16 / 9' }
}

/** 图片模型展示名 */
const IMAGE_MODEL_LABELS: Record<string, string> = {  'gpt-image-2': 'Lib Image 2',
  'gpt-image-2-2K': 'Lib Image 2 · 2K',
  'gpt-image-2-4K': 'Lib Image 2 · 4K',
  'gpt-image-2.5': 'Lib Image 2.5 Pro',
  'gpt-image-2.5-flare': 'Lib Image 2.5 Flare',
  'gpt-image-2.5-sunburst': 'Lib Image 2.5 Sunburst',
  'mock-image-1': 'Mock Image',
}

function imageModelLabel(m: string): string {
  return IMAGE_MODEL_LABELS[m] ?? m
}

/** 视频模型下拉里的短标签（左下角那个「2.5」） */
function videoModelShort(id: string): string {
  switch (id) {
    case 'seedance-2.5':
      return '2.5'
    case 'seedance-2.5-sample':
      return '2.5 样片'
    case 'seedance-2.0-vip':
      return '2.0'
    case 'kling-4.0':
      return 'Kling 4.0'
    case 'wan-3.0':
      return 'Wan 3.0'
    case 'wan-3.0-prime':
      return 'Wan 3.0P'
    case 'minimax-h3':
      return 'H3'
    default:
      return id
  }
}

/* ---------------- 文本 ---------------- */

export function TextNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  const content = String(data.content ?? '')
  const bound = Boolean(data.episode_id)
  return (
    <>
      <Port type={[]} outputs={['STRING']} />
      <NodeShell
        title={<NodeTitle icon="text">{String(data.title ?? '文本')}</NodeTitle>}
        color="#3b82f6"
        selected={selected}
        hideDot
        width={NODE_WIDTH.text}
        badge={
          data.source === 'episode' ? (
            <span className="rounded bg-white/10 px-1 py-[1px] text-[8px] text-ink-dim">绑分集</span>
          ) : null
        }
        issues={data._issues as string[] | undefined}
      >
        <input
          className="nodrag mb-1 w-full rounded bg-surface px-1.5 py-1 text-[11px] text-ink outline-none focus:bg-white/[0.07]"
          value={String(data.title ?? '')}
          onChange={(e) => ctx.updateNode(id, { title: e.target.value })}
          placeholder="标题"
        />
        <textarea
          className="nodrag nowheel h-52 w-full resize-y rounded bg-surface px-1.5 py-1 font-mono text-[10px] leading-relaxed text-ink-dim outline-none focus:bg-white/[0.07]"
          value={content}
          onChange={(e) => ctx.updateNode(id, { content: e.target.value })}
          placeholder={bound ? '（绑定分集时正文来自剧本，可在此补注）' : '写剧本、分镜描述或任何文本…'}
        />
        <div className="mt-1 flex items-center justify-between text-[9px] text-ink-faint">
          <span>{content.length} 字符</span>
          {data.toonflow_text_path ? (
            <span className="text-warn" title={String(data.toonflow_text_path)}>
              正文需手动补
            </span>
          ) : null}
        </div>
      </NodeShell>
    </>
  )
}

/* ---------------- 素材 ---------------- */

export function AssetNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  const mk = String(data.media_kind ?? 'image')
  const url = data.thumb_url || data.url
  const outs: DataType[] = [mk === 'video' ? 'VIDEO' : mk === 'audio' ? 'AUDIO' : mk === 'image' ? 'IMAGE' : 'FILE']

  return (
    <>
      <Port type={[]} outputs={outs} />
      <NodeShell
        title={String(data.name || '素材')}
        color="#10b981"
        selected={selected}
        width={220}
        badge={
          data.anchor_code ? (
            <span className="rounded bg-ok/20 px-1 py-[1px] font-mono text-[8px] text-ok">
              {String(data.anchor_code)}
            </span>
          ) : null
        }
        issues={data._issues as string[] | undefined}
        toolbar={
          <button
            className="nodrag text-[9px] text-ink-faint hover:text-ink"
            onClick={() => ctx.refreshNode(id)}
            title="刷新素材状态"
          >
            ↻
          </button>
        }
      >
        {mk === 'image' && url ? (
          <img src={String(url)} alt="" className="w-full rounded" draggable={false} />
        ) : mk === 'video' && url ? (
          <video src={String(url)} className="w-full rounded" controls preload="metadata" />
        ) : mk === 'audio' && url ? (
          <audio src={String(url)} className="w-full" controls preload="metadata" />
        ) : (
          <div className="rounded bg-white/[0.04] py-6 text-center text-[10px] text-ink-faint">
            {data.asset_id ? '素材加载中…' : '未绑定素材'}
          </div>
        )}
        <input
          className="nodrag mt-1 w-full rounded bg-surface px-1.5 py-1 font-mono text-[9px] text-ink-dim outline-none"
          value={String(data.anchor_code ?? '')}
          onChange={(e) => ctx.updateNode(id, { anchor_code: e.target.value })}
          placeholder="@CHR-001"
        />
      </NodeShell>
    </>
  )
}

/* ---------------- 图片生成 ---------------- */

export function ImageNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  const [busy, setBusy] = useState(false)
  const prompt = String(data.prompt ?? '')
  const status = String(data.status ?? 'idle')
  const upstream = ctx.incoming(id)
  const refs = upstream.filter((n) => n.type === 'asset')
  const points = ctx.priceOf({ type: 'image', data: data as Record<string, unknown> })
  const aspects = ctx.meta?.image.aspects ?? ['1:1', '9:16', '16:9']
  const models = ctx.meta?.image.models ?? ['gpt-image-2.5']
  const model = String(data.model ?? 'gpt-image-2.5')
  const aspect = String(data.aspect_ratio ?? subjectAspect(data.subject_kind as string))
  const quality = String(data.quality ?? '标准画质')
  const tier = String(data.tier ?? '2K')
  const count = String(data.count ?? '1张')
  const running = ['queued', 'submitted', 'running'].includes(status)

  const run = async () => {
    setBusy(true)
    try {
      await ctx.runImage(id)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div style={{ width: imageWidth(data as Record<string, unknown>) }}>
      {/* 端口只圈住卡片，故包一层 relative */}
      <div className="relative">
        <Port type={['STRING', 'IMAGE']} outputs={['IMAGE']} />
        <NodeShell
          title={
            // 剧本铺出来的设定图（角色/场景/道具）自带 title，别一律写「图片」
            <NodeTitle icon="image">{String(data.title ?? '图片')}</NodeTitle>
          }
          color="#8b5cf6"
          selected={selected}
          hideDot
          status={status}
          width={imageWidth(data as Record<string, unknown>)}
          badge={
            refs.length > 0 ? (
              <span className="rounded bg-surface px-1 py-[1px] text-[8px] text-ink-dim">
                {refs.length} 参考
              </span>
            ) : null
          }
          issues={data._issues as string[] | undefined}
        >
          {/* 媒体预览位（不加 nodrag：整块都能拖着节点走） */}
          <div className="relative mb-2 overflow-hidden rounded-lg bg-[#151515]">
            {data.url ? (
              <img src={String(data.url)} alt="" className="block w-full" draggable={false} />
            ) : status === 'failed' ? (
              <div
                className="flex flex-col items-center justify-center gap-1 px-3 text-center text-[10px] leading-relaxed text-bad"
                style={ratioStyle(aspect)}
              >
                {String(data.error ?? '生成失败')}
              </div>
            ) : running ? (
              <div
                className="flex flex-col items-center justify-center gap-2 text-[10px] text-ink-dim"
                style={ratioStyle(aspect)}
              >
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
                生成中…
              </div>
            ) : (
              <div className="flex items-center justify-center" style={ratioStyle(aspect)}>
                <Icon name="image" className="h-8 w-8 text-white/15" />
              </div>
            )}
          </div>

        </NodeShell>

        {/* 参数弹窗：仅单选时展开；框选多选时收起，避免盖住选框 */}
        {selected && !ctx.multiSelected && (
          <div
            data-node-ui="panel"
            className="absolute left-1/2 top-full z-30 mt-2 w-[560px] -translate-x-1/2 anim-pop"
          >
            <PromptPanel
              status={status}
              value={prompt}
              onChange={(v) => ctx.updateNode(id, { prompt: v })}
              placeholder="可直接文字生图，或上传图片输入文字指令对图片进行编辑，如：将背景改为雪夜"
              points={points}
              submitting={busy}
              onSubmit={run}
              pills={[
                { icon: 'upload', label: '上传', onClick: () => ctx.toast('上传面板即将上线', 'warn') },
                { icon: 'folder', label: '画布参考', onClick: () => ctx.toast(`已连 ${refs.length} 个参考素材`, refs.length ? 'ok' : 'warn') },
                { icon: 'pin', label: '标记', onClick: () => ctx.toast('标记功能即将上线', 'warn') },
                { icon: 'palette', label: '风格', onClick: () => ctx.toast('风格库即将上线', 'warn') },
              ]}
              footer={
                <>
                  <DropChip
                    title="生成模型"
                    label={imageModelLabel(model)}
                    menu={(close) => (
                      <div className="w-[210px]">
                        {models.map((m) => (
                          <MenuItem
                            key={m}
                            icon={<Icon name="chart" className="h-3.5 w-3.5" />}
                            label={imageModelLabel(m)}
                            selected={m === model}
                            onClick={() => {
                              ctx.updateNode(id, { model: m })
                              close()
                            }}
                          />
                        ))}
                      </div>
                    )}
                  />
                  <DropChip
                    title="画幅比例"
                    label={aspect}
                    menu={(close) => (
                      <div className="w-[120px]">
                        {aspects.map((a) => (
                          <MenuItem
                            key={a}
                            label={a}
                            selected={a === aspect}
                            onClick={() => {
                              ctx.updateNode(id, { aspect_ratio: a })
                              close()
                            }}
                          />
                        ))}
                      </div>
                    )}
                  />
                  <DropChip
                    title="画质"
                    label={quality}
                    menu={(close) => (
                      <div className="w-[110px]">
                        {['标准画质', '高清'].map((q) => (
                          <MenuItem
                            key={q}
                            label={q}
                            selected={q === quality}
                            onClick={() => {
                              ctx.updateNode(id, { quality: q })
                              close()
                            }}
                          />
                        ))}
                      </div>
                    )}
                  />
                  <DropChip
                    title="分辨率"
                    label={tier}
                    menu={(close) => (
                      <div className="w-[86px]">
                        {['1K', '2K', '4K'].map((t) => (
                          <MenuItem
                            key={t}
                            label={t}
                            selected={t === tier}
                            onClick={() => {
                              ctx.updateNode(id, { tier: t })
                              close()
                            }}
                          />
                        ))}
                      </div>
                    )}
                  />
                  <DropChip
                    title="生成张数"
                    label={count}
                    menu={(close) => (
                      <div className="w-[86px]">
                        {['1张', '2张', '4张'].map((c) => (
                          <MenuItem
                            key={c}
                            label={c}
                            selected={c === count}
                            onClick={() => {
                              ctx.updateNode(id, { count: c })
                              close()
                            }}
                          />
                        ))}
                      </div>
                    )}
                  />
                </>
              }
            />
          </div>
        )}
      </div>
    </div>
  )
}

/* ---------------- 视频生成 ---------------- */

export function VideoNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  const [busy, setBusy] = useState(false)

  const prompt = String(data.prompt ?? '')
  const status = String(data.status ?? 'idle')
  const res = String(data.resolution ?? '768P')
  const ratio = String(data.ratio ?? 'adaptive')
  const dur = Number(data.duration ?? 10)
  const running = ['queued', 'submitted', 'running'].includes(status)
  const points = ctx.priceOf({ type: 'video', data: data as Record<string, unknown> })
  const libModel = String(data.lib_model ?? 'seedance-2.5')
  const longVideo = Boolean(data.long_video)
  const muteAudio = Boolean(data.mute_audio)
  const compliance = data.compliance === undefined ? true : Boolean(data.compliance)

  const upstream = ctx.incoming(id)
  const assets = upstream.filter((n) => n.type === 'asset')
  const refs = assets.filter((n) => String(n.data.anchor_code ?? '').trim())
  const preset = useMemo(
    () => ctx.presets.find((p) => prompt.startsWith(p.label)),
    [ctx.presets, prompt],
  )

  const insert = (text: string) => {
    const next = prompt ? `${prompt}${prompt.endsWith('\n') ? '' : '\n'}${text}` : text
    ctx.updateNode(id, { prompt: next })
  }

  const applyPreset = (label: string) => {
    const lines = prompt.split('\n')
    const idx = lines.findIndex((l) => ctx.presets.some((p) => l.startsWith(p.label)))
    if (idx >= 0) lines[idx] = label
    else lines.unshift(label)
    ctx.updateNode(id, { prompt: lines.join('\n') })
  }

  const run = async () => {
    setBusy(true)
    try {
      await ctx.runVideo(id)
    } finally {
      setBusy(false)
    }
  }

  const tooLong = prompt.length > MAX_PROMPT

  const pickModel = (m: VideoModel) => {
    ctx.updateNode(id, { lib_model: m.id, lib_model_name: m.name, model: m.backend })
  }

  return (
    <div style={{ width: NODE_WIDTH.video }}>
      <div className="relative">
        <Port type={['STRING', 'IMAGE', 'VIDEO', 'AUDIO']} outputs={['VIDEO']} />
        <NodeShell
          title={
            <NodeTitle icon="video">
              视频{data.segment_no ? ` · 段${data.segment_no}` : ''}
            </NodeTitle>
          }
          color="#f59e0b"
          selected={selected}
          hideDot
          status={status}
          width={NODE_WIDTH.video}
          issues={data._issues as string[] | undefined}
          toolbar={
            <button
              className="nodrag text-[9px] text-ink-faint hover:text-ink"
              onClick={() => ctx.refreshNode(id)}
              title="从绑定的段刷新"
            >
              ↻
            </button>
          }
        >
          {/* 媒体预览位（容器可拖节点；视频控件本身 nodrag 以便操作） */}
          <div className="relative mb-2 overflow-hidden rounded-lg bg-[#151515]">
            {data.url ? (
              <video
                src={String(data.url)}
                className="nodrag block w-full"
                controls
                preload="metadata"
              />
            ) : status === 'failed' ? (
              <div
                className="flex flex-col items-center justify-center gap-1 px-3 text-center text-[10px] leading-relaxed text-bad"
                style={ratioStyle(ratio)}
              >
                {String(data.error ?? '生成失败')}
              </div>
            ) : running ? (
              <div
                className="flex flex-col items-center justify-center gap-2 text-[10px] text-ink-dim"
                style={ratioStyle(ratio)}
              >
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-[#f59e0b] border-t-transparent" />
                生成中…（约 1~5 分钟）
              </div>
            ) : (
              <div className="flex items-center justify-center" style={ratioStyle(ratio)}>
                <Icon name="play" className="h-8 w-8 text-white/15" />
              </div>
            )}
          </div>

        </NodeShell>

        {/* 参数弹窗：仅单选时展开；框选多选时收起，避免盖住选框 */}
        {selected && !ctx.multiSelected && (
          <div
            data-node-ui="panel"
            className="absolute left-1/2 top-full z-30 mt-2 w-[620px] -translate-x-1/2 anim-pop"
          >
            <PromptPanel
              status={status}
              value={prompt}
              onChange={(v) => ctx.updateNode(id, { prompt: v })}
              placeholder="描述你想要生成的画面内容，@引用素材"
        points={points}
        submitting={busy}
        onSubmit={run}
        pills={[
          { icon: 'upload', label: '上传', onClick: () => ctx.toast('上传面板即将上线', 'warn') },
          { icon: 'folder', label: '画布参考', onClick: () => ctx.toast(`已连 ${assets.length} 个上游素材`, assets.length ? 'ok' : 'warn') },
          { icon: 'role', label: '角色库', onClick: () => ctx.toast('角色库即将上线', 'warn') },
          { icon: 'effect', label: '特效', onClick: () => ctx.toast('特效库即将上线', 'warn') },
          { icon: 'camera', label: '运镜', onClick: () => ctx.toast('运镜库即将上线', 'warn') },
        ]}
        footer={
          <>
            <DropChip
              title="生成模型"
              label={videoModelShort(libModel)}
              menu={(close) => (
                <ModelMenu value={libModel} onPick={(m) => { pickModel(m); close() }} />
              )}
            />
            <button
              className={`nodrag flex h-7 items-center gap-1 rounded-lg px-2 text-[11px] transition-colors ${
                longVideo
                  ? 'bg-accent/15 text-accent'
                  : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
              }`}
              onClick={() => ctx.updateNode(id, { long_video: !longVideo })}
              title="超长视频模式"
            >
              <Icon name="infinity" className="h-3.5 w-3.5" />
              超长视频
            </button>
            <DropChip
              title="视频参数"
              active
              label={`${ratio === 'adaptive' ? 'Auto' : ratio} · ${resLabel(res)} · ${dur}s · 1个`}
              width={336}
              menu={() => (
                <VideoSettingsMenu
                  ratio={ratio}
                  resolution={res}
                  duration={dur}
                  muteAudio={muteAudio}
                  compliance={compliance}
                  resolutions={ctx.meta?.video.resolutions}
                  onRatio={(v) => ctx.updateNode(id, { ratio: v })}
                  onResolution={(v) => ctx.updateNode(id, { resolution: v })}
                  onDuration={(v) => ctx.updateNode(id, { duration: v })}
                  onMute={(v) => ctx.updateNode(id, { mute_audio: v })}
                  onCompliance={(v) => ctx.updateNode(id, { compliance: v })}
                />
              )}
            />
            {ctx.presets.length > 0 && (
              <DropChip
                title="机位预设"
                label={preset ? preset.label : '机位'}
                icon="camera"
                menu={(close) => (
                  <div className="max-h-44 w-[180px] overflow-auto">
                    {ctx.presets.map((p) => (
                      <MenuItem
                        key={p.key}
                        label={p.label}
                        selected={Boolean(preset && p.key === preset.key)}
                        onClick={() => {
                          applyPreset(p.label)
                          close()
                        }}
                      />
                    ))}
                  </div>
                )}
              />
            )}
            {refs.length > 0 && (
              <div className="flex min-w-0 gap-1 overflow-x-auto">
                {refs.slice(0, 3).map((r) => (
                  <button
                    key={r.id}
                    className="nodrag shrink-0 rounded bg-ok/15 px-1 py-[3px] font-mono text-[8px] text-ok hover:bg-ok/25"
                    onClick={() => insert(String(r.data.anchor_code))}
                    title={`插入 ${String(r.data.anchor_code)}`}
                  >
                    {String(r.data.anchor_code)}
                  </button>
                ))}
              </div>
            )}
          </>
        }
      />
          </div>
        )}
      </div>
      {tooLong && (
        <p className="mt-1 px-1 text-[9px] text-bad">
          提示词超长（{prompt.length}/{MAX_PROMPT}），请精简后再生成
        </p>
      )}
    </div>
  )
}

/* ---------------- 合成（占位） ---------------- */

export function ComposeNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  const clips = ctx.incoming(id).filter((n) => n.type === 'video' || n.type === 'asset')
  return (
    <>
      <Port type={['VIDEO', 'AUDIO']} outputs={['VIDEO']} />
      <NodeShell title="合成 · 拼接" color="#ec4899" selected={selected} width={240}>
        <div className="rounded bg-white/[0.04] py-3 text-center text-[10px] text-ink-faint">
          {clips.length > 0 ? `已连 ${clips.length} 段` : '把视频节点连进来'}
        </div>
        <div className="mt-1.5 text-[9px] leading-relaxed text-ink-faint">
          ffmpeg 拼接与 BGM 在 P7 上线。当前可作为剪辑顺序的可视化占位。
        </div>
        <input
          className="nodrag mt-1 w-full rounded bg-surface px-1.5 py-1 text-[9px] text-ink-dim outline-none"
          value={String(data.bgm_asset_id ?? '')}
          onChange={(e) => ctx.updateNode(id, { bgm_asset_id: e.target.value })}
          placeholder="BGM 资产 ID（可留空）"
        />
      </NodeShell>
    </>
  )
}

/* ---------------- Agent（占位） ---------------- */

export function AgentNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  return (
    <>
      <Port type={['STRING']} outputs={['STRING']} />
      <NodeShell title="Agent" color="#14b8a6" selected={selected} width={260}>
        <textarea
          className="nodrag nowheel h-16 w-full resize-y rounded bg-surface px-1.5 py-1 text-[10px] text-ink outline-none"
          value={String(data.prompt ?? '')}
          onChange={(e) => ctx.updateNode(id, { prompt: e.target.value })}
          placeholder="让 Agent 在这一步做什么"
        />
        <div className="mt-1 text-[9px] leading-relaxed text-ink-faint">
          画布内联 Agent 待接入。当前请用项目页的「与 Agent 对话」。
        </div>
      </NodeShell>
    </>
  )
}

/* ---------------- 未识别 ---------------- */

export function UnknownNode({ id, data, selected }: NodeProps<RFNode>) {
  const ctx = useCanvas()
  return (
    <>
      <Port type={[]} outputs={[]} />
      <NodeShell
        title={`未识别 · ${String(data.original_type ?? '')}`}
        color="#6b7280"
        selected={selected}
        width={220}
        issues={data._issues as string[] | undefined}
      >
        <div className="space-y-1 text-[9px] leading-relaxed text-ink-faint">
          <p>这个节点类型平台还不支持，但已原样保留：</p>
          <pre className="max-h-24 overflow-auto rounded bg-surface p-1 font-mono text-[8px] text-ink-dim">
            {JSON.stringify(data.original_data ?? {}, null, 1).slice(0, 400)}
          </pre>
          <button
            className="nodrag rounded border border-bad/40 px-1.5 py-[2px] text-[9px] text-bad"
            onClick={() => ctx.removeNode(id)}
          >
            删除该节点
          </button>
        </div>
      </NodeShell>
    </>
  )
}

export const nodeTypes = {
  text: TextNode,
  asset: AssetNode,
  image: ImageNode,
  video: VideoNode,
  compose: ComposeNode,
  agent: AgentNode,
  unknown: UnknownNode,
}
