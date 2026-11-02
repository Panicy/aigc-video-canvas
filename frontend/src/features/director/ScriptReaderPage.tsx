import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type {
  Asset,
  CastMember,
  Episode,
  Project,
  PropItem,
  Scene,
  SceneSpatialContract,
  ScriptStatus,
  SubjectAnchors,
} from '@/api/types'
import {
  SUBJECT_LABEL,
  SUBJECT_ROLE,
  SubjectImageCell,
  subjectAnchor,
  subjectAspect,
  subjectId,
  subjectPrompt,
  subjectTaskFromAsset,
  type SubjectKind,
} from './subjectImages'
import SceneVideoBlock from '@/features/director/SceneVideoBlock'
import CharacterVoiceControl, { type VoiceGender } from '@/features/director/CharacterVoiceControl'
import { ActivityLogPanel } from '@/features/director/ActivityLogPanel'
import AgentPage from '@/features/agent/AgentPage'
import { generationStatusLabel, isActive } from '@/features/generation/useGeneration'
import { ImageLightbox } from '@/features/generation/ImageParts'
import { useGeneration } from '@/features/generation/useGeneration'

/** 节拍类型 → 展示标签与配色（与 ScriptPanel 编辑器同口径） */
const KIND_LABEL: Record<string, string> = {
  action: '动作',
  dialogue: '台词',
  emotion: '情绪',
}

function fmtSeconds(s: number): string {
  if (!s) return '—'
  return s >= 60 ? `${Math.floor(s / 60)}分${s % 60 ? `${s % 60}秒` : ''}` : `${s}秒`
}

function SceneCard({
  projectId,
  scene,
  index,
  gen,
  parentSceneAsset,
  childSceneAsset,
  siblingSceneNames,
  siblingSceneAssets,
  onPreviewSceneAsset,
  onGenerateSceneAsset,
}: {
  projectId: string
  scene: Scene
  index: number
  gen: ReturnType<typeof useGeneration>
  parentSceneAsset?: Asset
  childSceneAsset?: Asset
  siblingSceneNames?: string[]
  siblingSceneAssets?: Asset[]
  onPreviewSceneAsset?: (asset: Asset, name: string, desc: string) => void
  onGenerateSceneAsset?: (name: string, desc: string, referenceAssetIds?: string[]) => void
}) {
  const beats = scene.beats ?? []
  const sourceDuration = Math.max(0, (scene.source_end_s || 0) - (scene.source_start_s || 0))
  const parentSceneName = scene.asset_location?.trim() || scene.location || `第 ${index + 1} 场`
  const childSceneName = scene.location?.trim() || parentSceneName
  const hasSeparateChildScene = childSceneName !== parentSceneName
  const sceneDesc = scene.asset_description || [scene.int_ext, scene.time_of_day].filter(Boolean).join(' ')
  const childSceneDesc = [
    `所属母场景：${parentSceneName}`,
    scene.asset_zone ? `当前子区域：${scene.asset_zone}` : '',
    sceneDesc,
    scene.dramatic_goal ? `本场戏剧任务：${scene.dramatic_goal}` : '',
  ].filter(Boolean).join('；')
  const confirmedParentAsset = parentSceneAsset && (
    parentSceneAsset.source !== 'generated' || parentSceneAsset.review_status === 'confirmed'
  ) ? parentSceneAsset : undefined
  const confirmedSiblingAssets = (siblingSceneAssets ?? []).filter(
    (asset) => asset.source !== 'generated' || asset.review_status === 'confirmed',
  ).slice(0, 8)
  const parentSceneSid = subjectId('scene', parentSceneName)
  const parentSceneTask = gen.byTarget[parentSceneSid]
  const rebuildingParentScene = Boolean(
    gen.busy[`subject-${parentSceneSid}`] || (parentSceneTask && isActive(parentSceneTask)),
  )
  const parentMasterDesc = [
    sceneDesc,
    `这是“${parentSceneName}”空间母版，负责锁定整体拓扑、公共材质、光线方向与子区连接`,
    siblingSceneNames?.length ? `必须容纳并连接这些子场景：${siblingSceneNames.join('、')}` : '',
    confirmedSiblingAssets.length
      ? `结合 ${confirmedSiblingAssets.length} 张已确认子场景图重建；保留各子场景已锁定的门窗、材质和关键陈设，不把它们改成互不相干的空间`
      : '先按全剧场头与动作建立权威平面拓扑，后续子场景从这张母版继承',
  ].filter(Boolean).join('；')
  const sceneAssetRows = [
    { level: hasSeparateChildScene ? '母场景' : '场景', name: parentSceneName, desc: hasSeparateChildScene ? parentMasterDesc : sceneDesc, asset: parentSceneAsset },
    ...(hasSeparateChildScene
      ? [{ level: '子场景', name: childSceneName, desc: childSceneDesc, asset: childSceneAsset }]
      : []),
  ]

  return (
    <section className="card-flat p-5" data-scene-id={scene.id}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="tag tag-accent">场 {scene.scene_no}</span>
        <h3 className="text-[15px] font-medium">{scene.location || `第 ${index + 1} 场`}</h3>
        <div className="flex flex-wrap gap-1.5">
          {scene.int_ext && <span className="tag">{scene.int_ext}</span>}
          {scene.time_of_day && <span className="tag">{scene.time_of_day}</span>}
          {sourceDuration > 0 && (
            <span
              className="tag font-mono text-accent"
              title={`原剧本场次区间，共 ${sourceDuration} 秒`}
            >
              {scene.source_start_s}—{scene.source_end_s}s
            </span>
          )}
          {(scene.characters ?? []).map((c) => (
            <span key={c} className="tag">
              {c}
            </span>
          ))}
        </div>
        <span className="ml-auto font-mono text-[10px] text-ink-faint">
          {beats.length} 拍{sourceDuration > 0 ? ` · ${sourceDuration}s` : ''}
        </span>
      </div>

      <div className="mb-3 grid gap-2 sm:grid-cols-2">
        {sceneAssetRows.map((row) => {
          const confirmed = Boolean(row.asset && (row.asset.source !== 'generated' || row.asset.review_status === 'confirmed'))
          const sid = subjectId('scene', row.name)
          const task = gen.byTarget[sid]
          const busy = Boolean(gen.busy[`subject-${sid}`] || (task && isActive(task)))
          return (
            <div
              key={`${row.level}-${row.name}`}
              className={`flex min-w-0 items-center gap-2 rounded-lg border px-2.5 py-2 ${
                row.asset
                  ? confirmed
                    ? 'border-ok/25 bg-ok/[0.045]'
                    : 'border-warn/35 bg-warn/[0.055]'
                  : row.level === '子场景'
                    ? 'border-warn/35 bg-warn/[0.035]'
                    : 'border-border-soft bg-canvas/50'
              }`}
            >
              <button
                type="button"
                disabled={!row.asset}
                onClick={() => row.asset && onPreviewSceneAsset?.(row.asset, row.name, row.desc)}
                className="flex min-w-0 flex-1 items-center gap-2 text-left disabled:cursor-default"
                title={row.asset ? `预览${row.level}设定图` : `${row.level}尚未出图`}
              >
                {row.asset?.thumb_url ? (
                  <img src={row.asset.thumb_url} alt={`${row.name} 场景设定图`} className="h-10 w-16 shrink-0 rounded object-cover" />
                ) : (
                  <span className="flex h-10 w-16 shrink-0 items-center justify-center rounded border border-dashed border-border text-[9px] text-ink-faint">无场景图</span>
                )}
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[10px] text-ink-faint">{row.level}</span>
                  <span className="block truncate text-[11px] text-ink">
                    {row.name}{row.level === '子场景' && scene.asset_zone ? ` · ${scene.asset_zone}` : ''}
                  </span>
                </span>
              </button>
              {row.asset ? (
                <span className={`shrink-0 rounded px-2 py-1 text-[9px] ${confirmed ? 'bg-ok/12 text-ok' : 'bg-warn/12 text-warn'}`}>
                  {confirmed ? '已关联' : '待确认'}
                </span>
              ) : (
                <button
                  type="button"
                  className="shrink-0 rounded-md border border-accent/35 px-2 py-1 text-[9px] text-accent transition hover:bg-accent/10 disabled:opacity-50"
                  disabled={busy}
                  onClick={() => onGenerateSceneAsset?.(
                    row.name,
                    row.desc,
                    row.level === '子场景' && confirmedParentAsset
                      ? [confirmedParentAsset.id]
                      : row.level === '母场景'
                        ? confirmedSiblingAssets.map((asset) => asset.id)
                        : [],
                  )}
                >
                  {busy ? '生成中…' : '生成设定图'}
                </button>
              )}
            </div>
          )
        })}
      </div>
      {hasSeparateChildScene && !childSceneAsset && (
        <p className="mb-3 rounded-md border border-warn/25 bg-warn/[0.04] px-2.5 py-2 text-[10px] leading-relaxed text-warn">
          当前只有母场景，不能完整约束本场入口、站位、关键道具与摄影区域；生成子场景后会与母图一起绑定到本场视频。
        </p>
      )}
      {hasSeparateChildScene && parentSceneAsset && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-accent/20 bg-accent/[0.035] px-2.5 py-2 text-[10px] leading-relaxed text-ink-dim">
          <span className="min-w-0 flex-1">
            母场景用于解释全部子区域的连接关系。当前可结合 {confirmedSiblingAssets.length} 张已确认子场景图重建空间母版。
          </span>
          <button
            type="button"
            className="shrink-0 rounded-md border border-accent/35 px-2.5 py-1 text-accent transition hover:bg-accent/10 disabled:opacity-50"
            disabled={rebuildingParentScene}
            onClick={() => onGenerateSceneAsset?.(
              parentSceneName,
              parentMasterDesc,
              confirmedSiblingAssets.map((asset) => asset.id),
            )}
          >
            {rebuildingParentScene
              ? '母图生成中…'
              : confirmedSiblingAssets.length
                ? '结合子场景重建母图'
                : '按子区域重建母图'}
          </button>
        </div>
      )}

      {scene.dramatic_goal && (
        <p className="mb-4 border-l-2 border-accent/40 pl-3 text-[12.5px] leading-relaxed text-ink-dim">
          <span className="text-ink-faint">戏剧目标 </span>
          {scene.dramatic_goal}
        </p>
      )}

      <ol className="space-y-2.5">
        {beats.map((b) => (
          <li key={b.id} className="flex gap-3 text-[13.5px] leading-relaxed">
            <span className="mt-0.5 w-9 shrink-0 font-mono text-[10px] text-ink-faint">
              #{b.beat_no}
            </span>
            <span
              className={`mt-0.5 h-4 shrink-0 rounded px-1.5 text-[10px] leading-4 ${
                b.kind === 'dialogue'
                  ? 'bg-accent/15 text-accent'
                  : b.kind === 'emotion'
                    ? 'bg-warn/15 text-warn'
                    : 'bg-white/[0.07] text-ink-dim'
              }`}
            >
              {KIND_LABEL[b.kind] ?? b.kind}
            </span>
            <div className="min-w-0 flex-1">
              {b.kind === 'dialogue' && b.dialogue ? (
                <p>
                  {(b.characters ?? []).map((c, i) => (
                    <span key={c}>
                      {i > 0 && <span className="text-ink-faint"> / </span>}
                      <span className="font-medium text-accent">{c}</span>
                    </span>
                  ))}
                  <span className="text-ink-faint">：</span>
                  <span className="text-ink">{b.dialogue}</span>
                </p>
              ) : (
                <p className="text-ink-dim">{b.action || b.dialogue || '（空节拍）'}</p>
              )}
              {b.stage_note && (
                <p className="mt-0.5 text-[11.5px] text-ink-faint">〔{b.stage_note}〕</p>
              )}
            </div>
            <span className="mt-0.5 w-10 shrink-0 text-right font-mono text-[10px] text-ink-faint">
              {b.est_seconds ? `${b.est_seconds}s` : ''}
            </span>
          </li>
        ))}
      </ol>

      {/* 成片：这一场的人物 / 场景 / 道具 / 机位 → 七段式 → 视频 */}
      <SceneVideoBlock projectId={projectId} scene={scene} gen={gen} />
    </section>
  )
}

function StorySummaryCard({
  summary,
  draft,
  editing,
  busy,
  onDraftChange,
  onEdit,
  onCancel,
  onSave,
  onGenerate,
}: {
  summary: string
  draft: string
  editing: boolean
  busy: boolean
  onDraftChange: (value: string) => void
  onEdit: () => void
  onCancel: () => void
  onSave: () => void
  onGenerate: () => void
}) {
  return (
    <section
      id="story-summary"
      className="mt-5 scroll-mt-14 rounded-2xl border border-accent/25 bg-accent/[0.055] p-4 sm:p-5"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="tag tag-accent">故事总纲</span>
        <span className="text-[11px] text-ink-faint">先看清全剧因果、转折与结局，再确认分集</span>
        {!editing && (
          <div className="ml-auto flex items-center gap-1">
            {!!summary && (
              <button className="btn-ghost" onClick={onEdit} disabled={busy}>
                编辑
              </button>
            )}
            <button className="btn-secondary" onClick={onGenerate} disabled={busy}>
              {busy ? '生成中…' : summary ? '重新生成' : '智能生成总纲'}
            </button>
          </div>
        )}
      </div>

      {editing ? (
        <>
          <textarea
            className="field mt-3 h-72 w-full resize-y whitespace-pre-wrap text-[12.5px] leading-7"
            value={draft}
            onChange={(event) => onDraftChange(event.target.value)}
            placeholder="写清全剧故事、主角目标、核心冲突、阶段推进、人物关系和结局方向"
          />
          <div className="mt-2 flex justify-end gap-2">
            <button className="btn-ghost" onClick={onCancel}>取消</button>
            <button className="btn-secondary" onClick={onSave} disabled={busy || draft.trim().length < 20}>
              {busy ? '保存中…' : '保存故事总纲'}
            </button>
          </div>
        </>
      ) : summary ? (
        <div className="mt-3 whitespace-pre-wrap text-[12.5px] leading-7 text-ink-dim">{summary}</div>
      ) : (
        <div className="mt-3 rounded-xl border border-dashed border-accent/25 bg-black/10 px-4 py-5 text-[12px] leading-relaxed text-ink-faint">
          现在只有选题和逐集钩子，还看不清整部戏怎样起、怎样转、最后落到哪里。先生成故事总纲，再检查分集大纲是否围绕同一条主线推进。
        </div>
      )}
    </section>
  )
}

/**
 * 说话人名字后面常粘着动作/神态（模型写成「陈血流微笑：……」），
 * 解析器会把整串当人名 —— 于是「陈血流」「陈血流微笑」「陈血流握紧拳头」
 * 在三集里算成三个人，设定总览就成了一堆假名字。这里剥掉尾巴再合并。
 * 只剥「动作词」，且剥完至少留 2 个字，避免把正常名字啃掉。
 */
const _SPEAKER_TAILS = [
  '握紧拳头', '握紧', '笑了一下', '笑了', '笑道', '微笑', '冷笑', '苦笑', '一笑',
  '低声', '小声', '沉声', '轻声', '大声', '厉声', '高声',
  '点头', '摇头', '皱眉', '叹气', '咬牙', '开口', '说道', '问道', '答道',
  '抬头', '低头', '转身', '沉默', '喃喃', '自语',
]

function normalizeCastName(raw: string): string {
  let n = (raw || '').trim()
  for (let i = 0; i < 3; i++) {
    const hit = _SPEAKER_TAILS.find((w) => n.length > w.length + 1 && n.endsWith(w))
    if (!hit) break
    n = n.slice(0, -hit.length)
  }
  return n
}

function ageLabelFromCast(cast: CastMember): string {
  const age = Number((`${cast.desc || ''} ${cast.role || ''}`.match(/(\d{1,2})\s*岁/) || [])[1])
  if (age > 0 && age < 18) return 'teenage'
  if (age >= 18 && age <= 35) return 'young adult'
  if (age > 35 && age <= 58) return 'middle-aged'
  if (age > 58) return 'elderly'
  if (/少年|少女|学生/.test(`${cast.desc || ''} ${cast.role || ''}`)) return 'teenage'
  return 'adult'
}

/** 全剧设定总览：人物 / 场景 / 道具放到一起预览，每个条目都能直接出设定图 */
function SettingsOverview({
  projectId,
  cast,
  scenes,
  props,
  gen,
  assets,
  preparing,
  onGenerate,
  onUpload,
  uploading,
  onPreview,
  onRefresh,
  refreshing,
  onShowPrompt,
  notice,
  onActivityLog,
  voiceAssets,
  characterAnchors,
  voiceSamples,
  voiceProfiles,
  onVoiceAssetsChanged,
  sceneContracts,
  onAnalyzeAssets,
  analyzingAssets,
}: {
  projectId: string
  cast: (CastMember & { mentions: number })[]
  scenes: {
    location: string
    asset_location: string
    zone: string
    int_ext: string
    time_of_day: string
    desc: string
    eps: number[]
    count: number
  }[]
  props: (PropItem & { eps: number[] })[]
  gen: ReturnType<typeof useGeneration>
  /** target_id → 已生成的设定图资产 */
  assets: Record<string, Asset>
  /** 正在按技能模板写提示词的 target_id（写提示词是独立的一步，比出图早） */
  preparing?: string | null
  onGenerate: (kind: SubjectKind, name: string, desc: string) => void
  onUpload: (kind: SubjectKind, name: string, file: File) => void
  uploading?: string | null
  onPreview: (asset: Asset, kind: SubjectKind, name: string, desc: string) => void
  /** 手动重拉：后台写完/智能体改完正文，不想等轮询就点这个 */
  onRefresh?: () => void
  refreshing?: boolean
  /** 只看提示词（不消耗出图额度）：验证是不是按技能模板写的那一版 */
  onShowPrompt?: (kind: SubjectKind, name: string, desc: string) => void
  /** 上一次出图有没有走兜底模板（走兜底要说出来，别让人以为技能没生效） */
  notice?: string | null
  /** 打开运行日志面板（智能体/生图模型调用过程） */
  onActivityLog?: () => void
  voiceAssets: Asset[]
  characterAnchors: Record<string, string>
  voiceSamples: Record<string, string>
  voiceProfiles: Record<string, { gender: VoiceGender; ageLabel: string }>
  onVoiceAssetsChanged: () => Promise<void>
  sceneContracts: Record<string, SceneSpatialContract>
  onAnalyzeAssets?: () => void
  analyzingAssets?: boolean
}) {
  const [tab, setTab] = useState<'cast' | 'scene' | 'prop'>('cast')
  const [selected, setSelected] = useState<Set<string>>(new Set())

  /** 勾选/取消勾选一个设定项 */
  const toggle = (sid: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(sid)) next.delete(sid)
      else next.add(sid)
      return next
    })
  }

  /** 批量生成选中的设定图 */
  const batchGenerate = () => {
    if (selected.size === 0) return
    // 收集当前 tab 下选中的条目
    const items: { kind: SubjectKind; name: string; desc: string }[] = []
    const collect = (kind: SubjectKind, name: string, desc: string) => {
      const sid = subjectId(kind, name)
      if (selected.has(sid)) items.push({ kind, name, desc })
    }
    if (tab === 'cast') cast.forEach((c) => collect('character', c.name, c.desc ?? ''))
    else if (tab === 'scene')
      scenes.forEach((sc) =>
        collect('scene', sc.location, sc.desc || [sc.int_ext, sc.time_of_day].filter(Boolean).join(' ')),
      )
    else props.forEach((p) => collect('prop', p.name, p.desc ?? ''))
    // 逐个触发（串行，避免并发烧额度）
    items.forEach((it, i) => setTimeout(() => onGenerate(it.kind, it.name, it.desc), i * 200))
    // 清空勾选
    setSelected(new Set())
  }

  /** 一个设定项的出图格（缩略图 / 出图按钮 / 忙态） */
  const cell = (
    kind: SubjectKind,
    name: string,
    desc: string,
  ): ReactNode => {
    const sid = subjectId(kind, name)
    const isPreparing = preparing === sid
    // 提交阶段：gen.busy 在 submit 返回后立即清空，但后台任务可能还在跑
    // 完成阶段：检查 byTarget 里的任务状态，queued/submitted/running 都算进行中
    const task = gen.byTarget[sid]
    const isTaskRunning = task && isActive(task)
    const isUploading = uploading === sid
    const isBusy = isPreparing || isUploading || !!gen.busy[`subject-${sid}`] || isTaskRunning
    const busyLabel = isPreparing
      ? '写提示词'
      : isUploading
        ? '上传中'
      : gen.busy[`subject-${sid}`] && !isTaskRunning
        ? '提交中'
        : generationStatusLabel(task)
    return (
      <div className="flex gap-2">
        <input
          type="checkbox"
          checked={selected.has(sid)}
          onChange={() => toggle(sid)}
          className="mt-4 h-3.5 w-3.5 shrink-0 cursor-pointer rounded border-border bg-surface accent-accent"
          title="勾选后可批量出图"
        />
        <div className="space-y-1.5">
          <SubjectImageCell
            kind={kind}
            name={name}
            asset={assets[sid]}
            busy={isBusy}
            busyLabel={busyLabel}
            progress={isTaskRunning ? task.progress ?? 0 : undefined}
            error={gen.errors[`subject-${sid}`]}
            reviewStatus={assets[sid]?.review_status}
            onGenerate={() => onGenerate(kind, name, desc)}
            onPreview={(a) => onPreview(a, kind, name, desc)}
          />
          <label
            className={`inline-flex cursor-pointer items-center rounded-md border border-border px-2 py-1 text-[10px] text-ink-dim transition-colors hover:border-accent/50 hover:text-accent ${isBusy ? 'pointer-events-none opacity-45' : ''}`}
            title={`上传图片并直接绑定为“${name}”的设定资产`}
          >
            {isUploading ? '上传中…' : assets[sid] ? '替换上传' : '上传资产'}
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              disabled={isBusy}
              onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) onUpload(kind, name, file)
                event.currentTarget.value = ''
              }}
            />
          </label>
        </div>
      </div>
    )
  }

  /** 「看提示词」：只调 subject-prompt，不出图也不扣额度 */
  const promptBtn = (kind: SubjectKind, name: string, desc: string): ReactNode =>
    onShowPrompt ? (
      <button
        className="rounded px-1.5 py-0.5 text-[10px] text-ink-faint transition-colors hover:bg-white/[0.06] hover:text-accent"
        onClick={() => onShowPrompt(kind, name, desc)}
        title="按 sd-asset-engine 模板写出提示词给你看，不消耗出图额度"
      >
        提示词
      </button>
    ) : null

  return (
    <section id="settings-overview" className="card mb-8 p-5">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2 className="section-title">设定总览</h2>
        <span className="text-[11px] text-ink-faint">人物 · 场景 · 道具一并预览，可直接出设定图</span>
        {onAnalyzeAssets && (
          <button
            className="btn-secondary ml-auto shrink-0"
            onClick={onAnalyzeAssets}
            disabled={analyzingAssets}
            title="按漫剧老李 sd-asset-engine 重新提取人物、全部场景与题材核心道具"
          >
            {analyzingAssets ? '智能体拆解中…' : '重新拆解三清单'}
          </button>
        )}
        <label className="ml-2 flex items-center gap-1 text-[11px] text-ink-faint">
          生图模型
          <select
            value={gen.model}
            onChange={(e) => gen.setModel(e.target.value)}
            className="rounded border border-border bg-surface px-1.5 py-0.5 text-[11px] text-ink-dim"
            title="选择出图模型（未配 Key 的会标注；mock 兜底随时可切）"
          >
            {/* 全量列出而不是只列已配置的：Key 失效时（401）还得能换模型，
                不然下拉是空的，用户只能去后台改 Key 才能继续 */}
            {gen.models.map((m) => (
              <option key={m.model} value={m.model}>
                {m.label} · {m.points}点
                {gen.configured[m.provider] ? '' : '（未配Key）'}
                {m.provider === 'mock' ? '（占位自测）' : ''}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1 text-[11px] text-ink-faint">
          视频模型
          <select
            value={gen.videoModel}
            onChange={(e) => gen.setVideoModel(e.target.value)}
            className="rounded border border-border bg-surface px-1.5 py-0.5 text-[11px] text-ink-dim"
            title="选择视频模型（未配 Key 的会标注）"
          >
            {gen.videoModels.map((m) => (
              <option key={m.model} value={m.model}>
                {m.label}
                {gen.configured[m.provider] ? '' : '（未配Key）'}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1 text-[11px] text-ink-faint">
          大脑模型
          <select
            value={gen.llmModel}
            onChange={(e) => gen.setLlmModel(e.target.value)}
            className="rounded border border-border bg-surface px-1.5 py-0.5 text-[11px] text-ink-dim"
            title="写剧本 / 出大纲用的大脑模型"
          >
            {gen.llmModels.map((m) => (
              <option key={m.model} value={m.model} disabled={!gen.configured[m.provider]}>
                {m.label}
                {gen.configured[m.provider] ? '' : '（不可用）'}
              </option>
            ))}
          </select>
        </label>
        <div className="ml-auto flex items-center gap-1">
          {onRefresh && (
            <button
              className="mr-1 rounded-full px-2 py-1 text-[11px] text-ink-dim transition-colors hover:bg-white/[0.06] disabled:opacity-50"
              disabled={refreshing}
              title="重新拉取全部剧集正文（后台刚写完、或智能体改了正文时点这个）"
              onClick={onRefresh}
            >
              {refreshing ? '刷新中…' : '刷新'}
            </button>
          )}
          {onActivityLog && (
            <button
              className="mr-1 rounded-full px-2 py-1 text-[11px] text-ink-dim transition-colors hover:bg-white/[0.06]"
              title="查看智能体/生图模型调用过程"
              onClick={onActivityLog}
            >
              运行日志
            </button>
          )}
          {selected.size > 0 && (
            <button
              className="mr-1 rounded-full bg-accent/15 px-2.5 py-1 text-[11px] font-medium text-accent transition-colors hover:bg-accent/25"
              title="批量生成选中的设定图（串行逐张出图）"
              onClick={batchGenerate}
            >
              生成选中({selected.size})
            </button>
          )}
          {(
            [
              ['cast', `人物 ${cast.length}`],
              ['scene', `场景 ${scenes.length}`],
              ['prop', `道具 ${props.length}`],
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              onClick={() => setTab(k)}
              className={`rounded-full px-2.5 py-1 text-[11px] transition-colors ${
                tab === k ? 'bg-accent/15 text-accent' : 'text-ink-dim hover:bg-white/[0.06]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {gen.error && (
        <p className="mb-2 rounded-lg border border-bad/35 bg-bad/[0.08] px-3 py-2 text-[11.5px] leading-relaxed text-bad">
          {gen.error}
        </p>
      )}
      {notice && (
        <p className="mb-2 rounded-lg border border-warn/35 bg-warn/[0.08] px-3 py-2 text-[11.5px] leading-relaxed text-warn">
          {notice}
        </p>
      )}

      {tab === 'cast' && (
        <div className="grid gap-2 @[680px]:grid-cols-2">
          {cast.map((c) => (
            <div key={c.name} className="card-flat flex flex-col gap-2 p-3">
              {cell('character', c.name, c.desc ?? '')}
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-[13px] font-medium">{c.name}</span>
                  {c.role && <span className="tag">{c.role}</span>}
                  <span className="ml-auto font-mono text-[10px] text-ink-faint">
                    出场 {c.mentions} 次
                  </span>
                  {promptBtn('character', c.name, c.desc ?? '')}
                </div>
                {c.desc && (
                  <p className="mt-1 text-[11.5px] leading-relaxed text-ink-dim">{c.desc}</p>
                )}
                <CharacterVoiceControl
                  projectId={projectId}
                  name={c.name}
                  anchor={characterAnchors[c.name] ?? subjectAnchor('character', c.name)}
                  visualAsset={assets[subjectId('character', c.name)]}
                  voiceAssets={voiceAssets}
                  sampleLine={voiceSamples[c.name] || '我知道了。我们现在开始。'}
                  inferredGender={voiceProfiles[c.name]?.gender ?? 'neutral'}
                  ageLabel={voiceProfiles[c.name]?.ageLabel ?? 'adult'}
                  gen={gen}
                  onChanged={onVoiceAssetsChanged}
                />
              </div>
            </div>
          ))}
          {!cast.length && <p className="text-[12px] text-ink-faint">没有识别到人物。</p>}
        </div>
      )}

      {tab === 'scene' && (
        <div className="grid gap-2 @[680px]:grid-cols-2">
          {scenes.map((sc) => {
            const contract = sceneContracts[sc.location]
            return (
            <div key={sc.location} className="card-flat flex flex-col gap-2 p-3">
              {cell('scene', sc.location, sc.desc || [sc.int_ext, sc.time_of_day].filter(Boolean).join(' '))}
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] font-medium">{sc.location}</span>
                  <div className="flex flex-wrap gap-1.5">
                    {sc.int_ext && <span className="tag">{sc.int_ext}</span>}
                    {sc.time_of_day && <span className="tag">{sc.time_of_day}</span>}
                  </div>
                  <span className="ml-auto">
                    {promptBtn('scene', sc.location, sc.desc || [sc.int_ext, sc.time_of_day].filter(Boolean).join(' '))}
                  </span>
                </div>
                {!!sc.asset_location && sc.asset_location !== sc.location && (
                  <p className="mt-1 text-[10.5px] leading-relaxed text-ink-dim">
                    所属空间：{sc.asset_location}{sc.zone ? ` · ${sc.zone}` : ''}
                  </p>
                )}
                {sc.desc && <p className="mt-1 text-[11px] leading-relaxed text-ink-dim">{sc.desc}</p>}
                <div className="mt-1 font-mono text-[10px] text-ink-faint">
                  {sc.count} 场 · 第 {sc.eps.join('/')} 集
                </div>
                <details className="mt-2 rounded-lg border border-accent/20 bg-accent/[0.045] px-2.5 py-2">
                  <summary className="cursor-pointer list-none text-[10.5px] font-medium text-accent">
                    自动空间分析 · {contract?.requirements.length || 0} 条结构约束
                    <span className="ml-2 font-normal text-ink-faint">展开检查正文依据</span>
                  </summary>
                  {contract?.requirements.length ? (
                    <ul className="mt-2 space-y-1.5 text-[10.5px] leading-relaxed text-ink-dim">
                      {contract.requirements.map((item) => <li key={item}>• {item}</li>)}
                    </ul>
                  ) : (
                    <p className="mt-2 text-[10px] leading-relaxed text-ink-faint">未识别到特殊高差或调度动作，系统仍会按场次用途、出入口和基础布局生成统一空间。</p>
                  )}
                  {!!contract?.evidence.length && (
                    <div className="mt-2 border-t border-border-soft pt-2 text-[9.5px] leading-relaxed text-ink-faint">
                      {contract.evidence.slice(0, 4).map((item) => <p key={item}>{item}</p>)}
                    </div>
                  )}
                </details>
              </div>
            </div>
          )})}
          {!scenes.length && <p className="text-[12px] text-ink-faint">没有识别到场景。</p>}
        </div>
      )}

      {tab === 'prop' && (
        <div className="grid gap-2 @[560px]:grid-cols-2 @[880px]:grid-cols-3">
          {props.map((p) => (
            <div key={p.name} className="card-flat flex flex-col gap-2 p-3">
              {cell('prop', p.name, p.desc ?? '')}
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-[13px] font-medium">{p.name}</span>
                  <span className="ml-auto">{promptBtn('prop', p.name, p.desc ?? '')}</span>
                </div>
                {p.desc && (
                  <p className="mt-1 text-[11.5px] leading-relaxed text-ink-dim">{p.desc}</p>
                )}
                <div className="mt-1 font-mono text-[10px] text-ink-faint">
                  第 {p.eps.join('/')} 集
                </div>
              </div>
            </div>
          ))}
          {!props.length && <p className="text-[12px] text-ink-faint">没有识别到道具。</p>}
        </div>
      )}
    </section>
  )
}

/**
 * 剧本阅读页 —— 「一夜滚动」模式。
 *
 * 全本连续渲染：设定总览 → 第 1 集 → 第 2 集 …… 像小说一样一路往下滚，
 * 左侧目录点击跳转、滚动时高亮当前集。顶部落款的解析草稿有剩余集时，
 * 显示「生成完整剧本」续写条（先建前 3 集试读的流程闭环）。
 */
export default function ScriptReaderPage({
  onEdit,
  onImport,
  onAdvanced,
  onAgent,
  active = true,
}: {
  /** 打开剧本编辑器（ScriptPanel，弹层宿主提供） */
  onEdit?: () => void
  /** 打开剧本导入（上传文件或粘贴正文） */
  onImport?: () => void
  /** 打开高级分镜编辑（StoryboardPanel） */
  onAdvanced?: () => void
  /** 打开智能体（没有剧本时让它写） */
  onAgent?: () => void
  /** 页面是否可见：常驻但隐藏时停掉轮询 */
  active?: boolean
}) {
  const { id = '' } = useParams()
  const [project, setProject] = useState<Project | null>(null)
  const [episodes, setEpisodes] = useState<Episode[]>([])
  const [details, setDetails] = useState<Record<string, Episode>>({})
  /** 手动刷新闸门：+1 就强制重拉所有集的详情（设定总览/正文都靠它） */
  const [refreshTick, setRefreshTick] = useState(0)
  const [refreshingAll, setRefreshingAll] = useState(false)
  /** 上传后或手动触发的漫剧老李三清单语义拆解 */
  const [assetAnalyzing, setAssetAnalyzing] = useState(false)
  /** 运行日志面板开关 */
  const [activityOpen, setActivityOpen] = useState(false)
  /** 上次出图的提示词有没有走兜底（走兜底要明说） */
  const [promptNotice, setPromptNotice] = useState<string | null>(null)
  /** 只看提示词的弹层（不消耗出图额度）；里面也能直接点「生成」出图 */
  const [promptView, setPromptView] = useState<{
    kind: SubjectKind
    name: string
    desc: string
    text: string
    source: string
    reason: string
    busy: boolean
  } | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  /** 后端剧本进度：谁还缺、后台是否正在写 */
  const [status, setStatus] = useState<ScriptStatus | null>(null)
  /** 选题：剧本的源头，允许原地改 */
  const [topic, setTopic] = useState('')
  const [editingTopic, setEditingTopic] = useState(false)
  const [storyDraft, setStoryDraft] = useState('')
  const [editingStory, setEditingStory] = useState(false)
  const [storyBusy, setStoryBusy] = useState(false)
  const [stageBusy, setStageBusy] = useState<null | 'topic' | 'outline' | 'write'>(null)
  const [activeNo, setActiveNo] = useState<number | null>(null)
  /** 右侧智能体栏：写剧本时边看边问，不用来回切弹窗 */
  const [agentOpen, setAgentOpen] = useState(true)
  const [continuing, setContinuing] = useState(false)
  const gen = useGeneration(id)

  const scrollRef = useRef<HTMLDivElement>(null)
  const epRefs = useRef<Map<number, HTMLElement>>(new Map())
  /** 已生成的设定图：target_id(稳定 id) → 资产 */
  const [subjectAssets, setSubjectAssets] = useState<Record<string, Asset>>({})
  const [confirmingSubject, setConfirmingSubject] = useState<string | null>(null)
  const [uploadingSubject, setUploadingSubject] = useState<string | null>(null)
  /** 正在按技能模板写提示词的设定项（target_id） */
  const [promptBusy, setPromptBusy] = useState<string | null>(null)
  /** 全剧设定锚点表（@CHR-001 / @SCN-001 / @PRP-001）—— 与七段式同码 */
  const [anchors, setAnchors] = useState<SubjectAnchors | null>(null)
  const [voiceAssets, setVoiceAssets] = useState<Asset[]>([])
  const [sceneContracts, setSceneContracts] = useState<Record<string, SceneSpatialContract>>({})
  /** 设定图大图预览 */
  const [subjectPreview, setSubjectPreview] = useState<{
    asset: Asset
    kind: SubjectKind
    name: string
    desc: string
  } | null>(null)
  /** 已经处理过（取过资产、回写过锚点）的任务，避免轮询时重复请求 */
  const handledTasks = useRef<Set<string>>(new Set())

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true)
    setError(null)
    try {
      const [p, list, st] = await Promise.all([
        api.get<Project>(`/projects/${id}`),
        api.get<{ items: Episode[] }>(`/projects/${id}/episodes`),
        api
          .get<ScriptStatus>(`/projects/${id}/script-status`)
          .catch(() => null),
      ])
      setProject(p)
      setTopic((prev) => (prev ? prev : p.description || ''))
      setStoryDraft((prev) => (editingStory ? prev : p.story_summary || ''))
      if (st) setStatus(st)
      // 静默轮询时内容没变就别换数组引用，否则下面拉详情、拉分镜的 effect 会整轮重跑。
      // 但必须把「会显示出来的字段」都算进"变没变"—— 只比 id 的话，
      // 智能体改了集标题/钩子（id 不变）会被当成没变，页面就永远停在旧大纲上。
      setEpisodes((prev) => {
        const same =
          prev.length === list.items.length &&
          prev.every((e, i) => {
            const n = list.items[i]
            return (
              e.id === n.id &&
              e.title === n.title &&
              e.logline === n.logline &&
              e.status === n.status &&
              e.target_duration_s === n.target_duration_s &&
              // updated_at 必须比：正文被整段重写（集号/标题/状态/时长都没变）时，
              // 只比前面几项会判「没变」，下面拉详情的 effect 就不跑了，
              // 于是正文和设定总览永远停在旧内容上 —— 重写全部正文后必踩
              e.updated_at === n.updated_at
            )
          })
        return same ? prev : list.items
      })
      if (!list.items.length) setDetails({})
    } catch (err) {
      if (!silent) setError(err instanceof ApiError ? err.message : '加载失败')
    } finally {
      if (!silent) setLoading(false)
    }
  }, [id, editingStory])

  useEffect(() => {
    void load()
  }, [load])

  /** 项目创建后会自动启动三清单拆解；进入页面时恢复它的运行态。 */
  useEffect(() => {
    if (!active) return
    let alive = true
    void api
      .get<{ running: boolean }>(`/projects/${id}/asset-analysis-status`)
      .then((result) => {
        if (alive) setAssetAnalyzing(result.running)
      })
      .catch(() => undefined)
    return () => {
      alive = false
    }
  }, [id, active])

  /** 拆解完成后重拉剧集详情、锚点和空间合同，页面直接切到语义三清单。 */
  useEffect(() => {
    if (!assetAnalyzing || !active) return
    let alive = true
    const check = async () => {
      const result = await api
        .get<{ running: boolean }>(`/projects/${id}/asset-analysis-status`)
        .catch(() => null)
      if (!alive || !result || result.running) return
      setAssetAnalyzing(false)
      await load(true)
      setRefreshTick((tick) => tick + 1)
    }
    const timer = window.setInterval(() => void check(), 2500)
    return () => {
      alive = false
      window.clearInterval(timer)
    }
  }, [assetAnalyzing, active, id, load])

  const analyzeAssets = async () => {
    setError(null)
    setAssetAnalyzing(true)
    setActivityOpen(true)
    try {
      await api.post(`/projects/${id}/asset-analysis`, { model: gen.llmModel })
    } catch (err) {
      setAssetAnalyzing(false)
      setError(err instanceof ApiError ? err.message : '资产拆解启动失败')
    }
  }

  /**
   * 大纲/正文都在后台跑：只要「有正文的集数」还没到计划集数，就每 4s 静默拉一次。
   * 注意不能用 episodes.length 判断 —— 大纲集也在 episodes 里，会误以为已经写完了。
   * 而且必须把后端的 running 也算进来：40 集要跑 25 分钟，只按集数判断会在
   * 「已经写了 40 集但还在重写」时提前收工；原来还有 150 次（10 分钟）硬上限，
   * 到点整页冻结，正文和设定总览就停在旧数据上 —— 现在放宽到 60 分钟。
   */
  const plannedCount = project?.episode_count ?? 0
  const stillWriting =
    plannedCount > 0 && ((status?.running ?? false) || (status?.written ?? 0) < plannedCount)
  useEffect(() => {
    if (!stillWriting || !active) return
    let ticks = 0
    const timer = window.setInterval(() => {
      ticks += 1
      if (ticks > 900) {
        window.clearInterval(timer)
        return
      }
      void load(true)
    }, 4000)
    return () => window.clearInterval(timer)
  }, [stillWriting, active, load])

  /** 后台刚跑完（running true → false）再补一次全量刷新，收尾数据不留旧值 */
  const wasRunning = useRef(false)
  useEffect(() => {
    const now = status?.running ?? false
    if (wasRunning.current && !now) {
      void load(true)
      setRefreshTick((t) => t + 1)
    }
    wasRunning.current = now
  }, [status?.running, load])

  /** 从隐藏变回可见时补一次静默刷新（隐藏期间轮询是停的，数据可能已经变了） */
  const prevActive = useRef(active)
  useEffect(() => {
    if (active && !prevActive.current) void load(true)
    prevActive.current = active
  }, [active, load])

  // 每集详情一次性并行拉全（一夜滚动要全本数据）。
  // 单集失败只影响那一集，不能整批丢弃 —— 原来 Promise.all 一失败就一集都拿不到，
  // 设定总览会原地清空。
  useEffect(() => {
    if (!episodes.length) return
    let alive = true
    void Promise.all(
      episodes.map((e) =>
        api
          .get<Episode>(`/episodes/${e.id}`)
          .then((r) => [e.id, r] as const)
          .catch(() => null),
      ),
    ).then((rows) => {
      if (!alive) return
      const ok = rows.filter((r): r is readonly [string, Episode] => r !== null)
      if (!ok.length) {
        setRefreshingAll(false)
        return
      }
      setDetails((prev) => ({ ...prev, ...Object.fromEntries(ok) }))
      setRefreshingAll(false)
    })
    return () => {
      alive = false
    }
  }, [episodes, refreshTick])

  // 拉全剧设定锚点表：设定图的 anchor_code 与七段式里的锚点必须同码
  useEffect(() => {
    let alive = true
    void api
      .get<SubjectAnchors>(`/projects/${id}/subject-anchors`)
      .then((d) => {
        if (alive) setAnchors(d)
      })
      .catch(() => {
        /* 拿不到就退回名字制锚点 */
      })
    return () => {
      alive = false
    }
  }, [id, refreshTick])

  const reloadVoiceAssets = useCallback(async () => {
    const result = await api.get<{ items: Asset[] }>(`/projects/${id}/assets?kind=audio&limit=200`)
    setVoiceAssets(result.items)
  }, [id])

  useEffect(() => {
    void reloadVoiceAssets().catch(() => undefined)
  }, [reloadVoiceAssets])

  useEffect(() => {
    let alive = true
    void api.get<{ items: SceneSpatialContract[] }>(`/projects/${id}/scene-spatial-contracts`)
      .then((result) => {
        if (alive) setSceneContracts(Object.fromEntries(result.items.map((item) => [item.location, item])))
      })
      .catch(() => undefined)
    return () => { alive = false }
  }, [id, refreshTick])

  // 拉已生成的设定图（target_kind=subject），刷新页面不丢图
  useEffect(() => {
    let alive = true
    void api
      .get<{ items: Asset[] }>(`/projects/${id}/assets?target_kind=subject&limit=100`)
      .then((d) => {
        if (!alive) return
        // 按 created_at 倒序返回，第一条就是最新
        const map: Record<string, Asset> = {}
        for (const a of d.items) {
          if (a.target_id && !map[a.target_id]) map[a.target_id] = a
        }
        setSubjectAssets(map)
      })
      .catch(() => {
        /* 没图就算了，不打断阅读 */
      })
    return () => {
      alive = false
    }
  }, [id])

  /** 给角色 / 场景 / 道具生成设定图。传入 presetPrompt 时跳过 LLM 写提示词，直接用已有文本出图 */
  const generateSubject = async (
    kind: SubjectKind,
    name: string,
    desc: string,
    presetPrompt?: string,
    referenceAssetIds: string[] = [],
  ) => {
    const sid = subjectId(kind, name)
    const ratio = subjectAspect(kind)
    // 写提示词要二十来秒，连点会重复烧两次调用
    if (promptBusy === sid) return

    // 弹窗点生成时传了 presetPrompt —— 直接用弹窗里已显示的提示词出图，不再重跑 LLM
    let prompt: string
    if (presetPrompt) {
      prompt = presetPrompt
    } else {
      prompt = subjectPrompt(kind, name, desc)
      setPromptBusy(sid)
      try {
        const r = await api.post<{ prompt: string; source: string; fallback_reason?: string }>(
          `/projects/${id}/subject-prompt`,
          { kind, name, desc, aspect_ratio: ratio },
        )
        if (r?.prompt) prompt = r.prompt
        setPromptNotice(
          r?.source === 'skill-skeleton'
            ? `「${name}」这次模型没按时写完提示词（${r.fallback_reason || '未知原因'}），用的是技能骨架版（四格 + 三件套都在）。想要模型精修版，过会儿再点一次「提示词」。`
            : null,
        )
      } catch {
        setPromptNotice(`「${name}」写提示词失败，先用兜底模板出图。`)
      } finally {
        setPromptBusy(null)
      }
    }

    await gen.submit(
      {
        prompt,
        targetKind: 'subject',
        targetId: sid,
        aspectRatio: ratio,
        referenceAssetIds: referenceAssetIds.slice(0, 8),
        force: true,
      },
      `subject-${sid}`,
    )
  }

  /** 上传现成设定图并直接绑定到当前人物 / 场景 / 道具。 */
  const uploadSubject = async (kind: SubjectKind, name: string, file: File) => {
    const sid = subjectId(kind, name)
    if (uploadingSubject === sid) return
    const anchor = kind === 'character'
      ? anchors?.by_character[name]
      : kind === 'scene'
        ? anchors?.by_scene_view?.[name] ?? anchors?.by_scene[name]
        : anchors?.by_prop[name]
    const form = new FormData()
    form.append('file', file)
    form.append('role', SUBJECT_ROLE[kind])
    form.append('name', `${name} · 上传设定图`)
    form.append('anchor_code', anchor ?? subjectAnchor(kind, name))
    form.append('target_kind', 'subject')
    form.append('target_id', sid)
    setUploadingSubject(sid)
    setError(null)
    try {
      const asset = await api.upload<Asset>(`/projects/${id}/assets/upload`, form)
      setSubjectAssets((prev) => ({ ...prev, [sid]: asset }))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `“${name}”资产上传失败`)
    } finally {
      setUploadingSubject(null)
    }
  }

  /** 设定图大图预览 */
  const previewSubject = (
    asset: Asset,
    kind: SubjectKind,
    name: string,
    desc: string,
  ) => setSubjectPreview({ asset, kind, name, desc })

  /** 只有人工确认后，这张设定图才能进入画布、分镜和 H3 参考链。 */
  const confirmSubject = async (asset: Asset) => {
    if (!asset.target_id || confirmingSubject === asset.id) return
    setConfirmingSubject(asset.id)
    setError(null)
    try {
      const confirmed = await api.post<Asset>(`/assets/${asset.id}/confirm`, {})
      setSubjectAssets((prev) => ({ ...prev, [confirmed.target_id!]: confirmed }))
      setSubjectPreview((prev) =>
        prev && prev.asset.id === confirmed.id ? { ...prev, asset: confirmed } : prev,
      )
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '设定图确认失败')
    } finally {
      setConfirmingSubject(null)
    }
  }

  /** 只看提示词：走同一个 subject-prompt 接口，不花出图额度 */
  const showPrompt = async (kind: SubjectKind, name: string, desc: string) => {
    setPromptView({ kind, name, desc, text: '', source: '', reason: '', busy: true })
    try {
      const r = await api.post<{ prompt: string; source: string; fallback_reason?: string }>(
        `/projects/${id}/subject-prompt`,
        { kind, name, desc, aspect_ratio: subjectAspect(kind) },
      )
      setPromptView({
        kind,
        name,
        desc,
        text: r?.prompt ?? '',
        source: r?.source ?? 'builtin',
        reason: r?.fallback_reason ?? '',
        busy: false,
      })
    } catch (err) {
      setPromptView({
        kind,
        name,
        desc,
        text: err instanceof ApiError ? err.message : '提示词生成失败',
        source: 'error',
        reason: '',
        busy: false,
      })
    }
  }

  // 滚动时高亮当前集：找第一个越过视口上沿的集头
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const onScroll = () => {
      let current: number | null = null
      for (const [no, node] of epRefs.current) {
        if (node.getBoundingClientRect().top <= 120) current = no
      }
      if (current != null) setActiveNo(current)
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => el.removeEventListener('scroll', onScroll)
  }, [episodes.length])

  const jumpTo = (no: number) => {
    const node = epRefs.current.get(no)
    node?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    setActiveNo(no)
  }

  const planned = project?.episode_count ?? 0
  /** 只有大纲的集（有标题和钩子，还没场/节拍） */
  const outlineEps = episodes.filter((e) => e.status === 'outline')
  /** 已有正文的集 */
  const writtenEps = episodes.filter((e) => e.status !== 'outline')
  const written = writtenEps.length

  /**
   * 正文区的渲染序列：按集号顺序，把「只有大纲」的集也插进来占位。
   *
   * 之前只渲染 writtenEps，缺哪一集正文就从哪一集整个消失 ——
   * 读者从第 36 集直接跳到第 38 集，中间那段剧情凭空断了，
   * 而且顶部只写「还差 1 集」，不点进去根本不知道断在哪。
   */
  const readSeq = useMemo(() => {
    const byNo = new Map(episodes.map((e) => [e.episode_no, e]))
    const maxNo = plannedCount > 0 ? plannedCount : Math.max(...episodes.map((e) => e.episode_no), 0)
    const out: { episode: Episode; missing: boolean }[] = []
    for (let no = 1; no <= maxNo; no++) {
      const e = byNo.get(no)
      if (!e) continue
      out.push({ episode: e, missing: e.status === 'outline' })
    }
    return out
  }, [episodes, plannedCount])

  /** 全剧设定聚合：人物 / 场景 / 道具 */
  const overview = useMemo(() => {
    const castMap = new Map<string, CastMember & { mentions: number }>()
    const sceneMap = new Map<
      string,
      {
        location: string
        asset_location: string
        zone: string
        int_ext: string
        time_of_day: string
        desc: string
        eps: number[]
        count: number
      }
    >()
    const propMap = new Map<string, PropItem & { eps: number[] }>()
    for (const e of episodes) {
      const d = details[e.id]
      if (!d) continue
      for (const c of d.cast ?? []) {
        const name = normalizeCastName(c.name)
        if (!name) continue
        const ex = castMap.get(name)
        if (ex) {
          ex.mentions += 1
          if (c.desc && !ex.desc) ex.desc = c.desc
          if (c.role && !ex.role) ex.role = c.role
        } else {
          castMap.set(name, { ...c, name, mentions: 1 })
        }
      }
      for (const p of d.props ?? []) {
        const name = normalizeCastName(p.name)
        const ex = propMap.get(name)
        if (ex) ex.eps.push(e.episode_no)
        else propMap.set(name, { ...p, name, eps: [e.episode_no] })
      }
      for (const sc of d.scenes ?? []) {
        // 占位地点（第 N 场）不进总览
        if (!sc.location || /^第 \d+ 场$/.test(sc.location)) continue
        const location = sc.location.trim()
        const assetLocation = sc.asset_location?.trim() || location
        const zone = sc.asset_zone?.trim()
        const desc = sc.asset_description?.trim()
        const ex = sceneMap.get(location)
        if (ex) {
          ex.count += 1
          if (!ex.eps.includes(e.episode_no)) ex.eps.push(e.episode_no)
          if (desc && !ex.desc) ex.desc = desc
        } else {
          sceneMap.set(location, {
            location,
            asset_location: assetLocation,
            zone,
            int_ext: sc.int_ext,
            time_of_day: sc.time_of_day,
            desc: desc || '',
            eps: [e.episode_no],
            count: 1,
          })
        }
      }
    }
    return {
      cast: [...castMap.values()].sort((a, b) => b.mentions - a.mentions),
      scenes: [...sceneMap.values()].sort((a, b) => a.location.localeCompare(b.location)),
      props: [...propMap.values()].sort((a, b) => a.name.localeCompare(b.name)),
    }
  }, [episodes, details])

  /** 母场景 → 全部子场景与已确认子图。用于从母图生成子图，也用于结合子图重建母版。 */
  const sceneHierarchyByParent = useMemo(() => {
    const result: Record<string, { names: string[]; assets: Asset[] }> = {}
    for (const sceneItem of overview.scenes) {
      const parent = sceneItem.asset_location || sceneItem.location
      if (sceneItem.location === parent) continue
      const entry = result[parent] ??= { names: [], assets: [] }
      if (!entry.names.includes(sceneItem.location)) entry.names.push(sceneItem.location)
      const asset = subjectAssets[subjectId('scene', sceneItem.location)]
      const confirmed = asset && (asset.source !== 'generated' || asset.review_status === 'confirmed')
      if (confirmed && !entry.assets.some((item) => item.id === asset.id)) entry.assets.push(asset)
    }
    for (const entry of Object.values(result)) entry.assets = entry.assets.slice(0, 8)
    return result
  }, [overview.scenes, subjectAssets])

  const voiceSamples = useMemo(() => {
    const samples: Record<string, string> = {}
    const candidates: Record<string, string[]> = {}
    for (const episode of Object.values(details)) {
      for (const scene of episode.scenes ?? []) {
        for (const beat of scene.beats ?? []) {
          if (beat.kind !== 'dialogue' || !beat.dialogue?.trim()) continue
          for (const rawName of beat.characters ?? []) {
            const name = normalizeCastName(rawName)
            const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
            const line = beat.dialogue.trim().replace(new RegExp(`^${escaped}\\s*[:：]\\s*`), '').replace(/^[“\"']|[”\"']$/g, '').trim()
            if (name && line) (candidates[name] ??= []).push(line)
          }
        }
      }
    }
    for (const [name, lines] of Object.entries(candidates)) {
      samples[name] = [...new Set(lines)].sort((left, right) => Math.abs(left.length - 16) - Math.abs(right.length - 16))[0]
    }
    return samples
  }, [details])

  const voiceProfiles = useMemo(() => {
    const profiles: Record<string, { gender: VoiceGender; ageLabel: string }> = {}
    const scriptLines: string[] = []
    for (const episode of Object.values(details)) {
      for (const scene of episode.scenes ?? []) {
        for (const beat of scene.beats ?? []) {
          scriptLines.push([beat.action, beat.stage_note, beat.dialogue].filter(Boolean).join(' '))
        }
      }
    }
    for (const cast of overview.cast) {
      const own = `${cast.role || ''} ${cast.desc || ''}`
      let femaleScore = /女性|女人|女孩|少女|妻子|母亲|姐姐|妹妹|女儿|新娘|她/.test(own) ? 4 : 0
      let maleScore = /男性|男人|男孩|少年|丈夫|父亲|哥哥|弟弟|儿子|新郎|他/.test(own) ? 4 : 0
      const escaped = cast.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      const femaleNear = new RegExp(`(?:${escaped}.{0,32}(?:她|女士|女孩|女人)|(?:她|女士|女孩|女人).{0,32}${escaped})`)
      const maleNear = new RegExp(`(?:${escaped}.{0,32}(?:他|先生|男孩|男人)|(?:他|先生|男孩|男人).{0,32}${escaped})`)
      for (const line of scriptLines) {
        if (!line.includes(cast.name)) continue
        if (femaleNear.test(line)) femaleScore += 1
        if (maleNear.test(line)) maleScore += 1
      }
      profiles[cast.name] = {
        gender: femaleScore > maleScore ? 'female' : maleScore > femaleScore ? 'male' : 'neutral',
        ageLabel: ageLabelFromCast(cast),
      }
    }
    return profiles
  }, [details, overview.cast])

  /** 稳定 id → 设定项类型/名字/锚点（生成完成后回写锚点码要用） */
  const subjectMeta = useMemo(() => {
    const m = new Map<string, { kind: SubjectKind; name: string; anchor: string }>()
    for (const c of overview.cast) {
      m.set(subjectId('character', c.name), {
        kind: 'character',
        name: c.name,
        anchor: anchors?.by_character[c.name] ?? subjectAnchor('character', c.name),
      })
    }
    for (const s of overview.scenes) {
      m.set(subjectId('scene', s.location), {
        kind: 'scene',
        name: s.location,
        anchor: anchors?.by_scene_view?.[s.location] ?? anchors?.by_scene[s.location] ?? subjectAnchor('scene', s.location),
      })
    }
    for (const s of anchors?.scenes ?? []) {
      m.set(subjectId('scene', s.location), {
        kind: 'scene',
        name: s.location,
        anchor: s.anchor,
      })
    }
    for (const p of overview.props) {
      m.set(subjectId('prop', p.name), {
        kind: 'prop',
        name: p.name,
        anchor: anchors?.by_prop[p.name] ?? subjectAnchor('prop', p.name),
      })
    }
    return m
  }, [overview, anchors])

  // 设定图任务跑完 → 取资产 + 回写锚点码（资产库里按角色/场景/道具归类）
  useEffect(() => {
    const done = gen.tasks.filter(
      (t) =>
        t.kind === 'image' &&
        t.target_kind === 'subject' &&
        t.status === 'succeeded' &&
        !!t.asset_id,
    )
    const pending = done.filter((t) => !handledTasks.current.has(t.id))
    if (!pending.length) return
    let alive = true
    void (async () => {
      for (const t of pending) {
        handledTasks.current.add(t.id)
        const a = await api.get<Asset>(`/assets/${t.asset_id}`).catch(() => null)
        if (!a || !alive || !a.target_id) continue
        const meta = subjectMeta.get(a.target_id)
        if (meta) {
          const bound = await api
            .patch<Asset>(`/assets/${a.id}/target`, {
              target_kind: 'subject',
              target_id: a.target_id,
              role: SUBJECT_ROLE[meta.kind],
              anchor_code: meta.anchor,
            })
            .catch(() => null)
          if (bound) {
            setSubjectAssets((prev) => ({ ...prev, [a.target_id!]: bound }))
            continue
          }
        }
        setSubjectAssets((prev) => ({ ...prev, [a.target_id!]: a }))
      }
    })()
    return () => {
      alive = false
    }
  }, [gen.tasks, subjectMeta])

  /** 前端算的不一定准（可能中间缺集），以后端 status 为准 */
  const writtenCount = status?.written ?? writtenEps.length
  const readyCount = status?.ready ?? writtenEps.filter((e) => e.status !== 'needs_revision').length
  const revisionNos = status?.needs_revision ?? writtenEps.filter((e) => e.status === 'needs_revision').map((e) => e.episode_no)
  const writingNow = status?.running === true
  const missingCount = Math.max(0, plannedCount - writtenCount)
  const missingList = status?.missing ?? []
  const currentWritingEpisode = status?.current_episode ?? missingList[0] ?? null
  const queueIndex = status?.queue_index ?? 0
  const queueTotal = status?.queue_total ?? 0
  const failedNos = status?.failed ?? []
  const failedSet = new Set(failedNos)
  const retryingNow = status?.retrying === true
  const estimatedMinutesLow = Math.max(2, Math.ceil(missingCount * 0.6))
  const estimatedMinutesHigh = Math.max(4, Math.ceil(missingCount * 1.2))

  /** 续写：把缺的集交给后端后台写，前端靠轮询接 */
  const continueWriting = async () => {
    if (!project?.story_summary?.trim()) {
      setError('请先生成并确认故事总纲，再补写分集正文。')
      document.getElementById('story-summary')?.scrollIntoView({ behavior: 'smooth' })
      return
    }
    setContinuing(true)
    setError(null)
    try {
      await api.post(`/projects/${id}/write-script`, { model: gen.llmModel })
      await load(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '续写失败')
    } finally {
      setContinuing(false)
    }
  }

  /** 存选题（不动大纲）：改完可以重新出大纲 */
  const saveTopic = async () => {
    setStageBusy('topic')
    setError(null)
    try {
      const p = await api.patch<Project>(`/projects/${id}`, { description: topic })
      setProject(p)
      setEditingTopic(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '保存失败')
    } finally {
      setStageBusy(null)
    }
  }

  const saveStorySummary = async () => {
    setStoryBusy(true)
    setError(null)
    try {
      const p = await api.patch<Project>(`/projects/${id}`, {
        story_summary: storyDraft.trim(),
      })
      setProject(p)
      setStoryDraft(p.story_summary || '')
      setEditingStory(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '故事总纲保存失败')
    } finally {
      setStoryBusy(false)
    }
  }

  const generateStorySummary = async () => {
    setStoryBusy(true)
    setError(null)
    try {
      const p = await api.post<Project>(`/projects/${id}/story-summary`, {
        model: gen.llmModel,
      })
      setProject(p)
      setStoryDraft(p.story_summary || '')
      setEditingStory(false)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '故事总纲生成失败')
    } finally {
      setStoryBusy(false)
    }
  }

  /** 改了选题 → 重新出大纲（先清空旧大纲，已有正文的集不覆盖） */
  const regenOutline = async () => {
    setStageBusy('outline')
    setError(null)
    try {
      if (project && topic !== (project.description || '')) {
        const p = await api.patch<Project>(`/projects/${id}`, { description: topic })
        setProject(p)
      }
      // reset：整批删掉旧大纲再重出，不然模型少给几集时新旧两版会混在一起
      await api.post(`/projects/${id}/outline`, { reset: true, model: gen.llmModel })
      await load(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '重新生成大纲失败')
    } finally {
      setStageBusy(null)
    }
  }

  /** 只清空大纲、不重出：想换选题重来一版时用（有正文的集保留） */
  const clearOutline = async () => {
    const n = outlineEps.length
    if (
      !window.confirm(
        `将移除全部 ${n} 集大纲（${written} 集已有正文，不受影响）。\n清空后再点「重新生成大纲」就是干净的一版。确定清空？`,
      )
    ) {
      return
    }
    setStageBusy('outline')
    setError(null)
    try {
      await api.delete(`/projects/${id}/outline`)
      await load(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '清空大纲失败')
    } finally {
      setStageBusy(null)
    }
  }

  /** 大纲确认了 → 后台逐集独立生成，前端轮询接收结果 */
  const writeAll = async () => {
    if (!project?.story_summary?.trim()) {
      setError('请先生成并确认故事总纲，再补写分集正文。')
      document.getElementById('story-summary')?.scrollIntoView({ behavior: 'smooth' })
      return
    }
    setStageBusy('write')
    setError(null)
    try {
      await api.post(`/projects/${id}/write-script`, { model: gen.llmModel })
      await load(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '生成失败')
    } finally {
      setStageBusy(null)
    }
  }

  /** 只完善后端已标记为待完善的正文；保留原有事件、人物关系和钩子。 */
  const improveInvalid = async () => {
    if (!revisionNos.length) return
    setStageBusy('write')
    setError(null)
    try {
      await api.post(`/projects/${id}/write-script`, {
        operation: 'improve',
        model: gen.llmModel,
      })
      await load(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '完善正文失败')
    } finally {
      setStageBusy(null)
    }
  }

  /** 重写已有正文：按当前目标时长整集覆盖（集号不变，不会多出集） */
  const rewriteAll = async () => {
    const dur = project?.target_duration_s || 90
    const total = plannedCount || written
    const fresh = Math.max(0, total - written)
    if (
      !window.confirm(
        `会重写全部 ${total} 集正文，统一按 ${dur} 秒的标准：\n` +
          `· ${written} 集已有正文 → 覆盖（旧场次/节拍会丢，不可恢复）\n` +
          `· ${fresh} 集还没正文 → 新写\n\n` +
          `集号和标题不变，也不会多出集。确定重写？`,
      )
    ) {
      return
    }
    setStageBusy('write')
    setError(null)
    try {
      await api.post(`/projects/${id}/write-script`, { overwrite: true, model: gen.llmModel })
      await load(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '重写失败')
    } finally {
      setStageBusy(null)
    }
  }

  const storySummaryCard = (
    <StorySummaryCard
      summary={project?.story_summary || ''}
      draft={storyDraft}
      editing={editingStory}
      busy={storyBusy}
      onDraftChange={setStoryDraft}
      onEdit={() => {
        setStoryDraft(project?.story_summary || '')
        setEditingStory(true)
      }}
      onCancel={() => {
        setStoryDraft(project?.story_summary || '')
        setEditingStory(false)
      }}
      onSave={() => void saveStorySummary()}
      onGenerate={() => void generateStorySummary()}
    />
  )

  const subjectPreviewId = subjectPreview
    ? subjectId(subjectPreview.kind, subjectPreview.name)
    : ''
  const subjectPreviewTask = subjectPreviewId ? gen.byTarget[subjectPreviewId] : undefined
  const subjectPreviewRunning = isActive(subjectPreviewTask)
  const subjectPreviewSubmitting = subjectPreviewId
    ? !!gen.busy[`subject-${subjectPreviewId}`]
    : false

  return (
    <div className="absolute inset-0 flex min-h-0">
      {/* 目录 */}
      <aside
        className={`shrink-0 flex-col border-r border-white/[0.07] ${
          agentOpen
            ? 'flex w-[200px] max-[1180px]:hidden'
            : 'flex w-[220px] max-[900px]:hidden'
        }`}
      >
        <div className="border-b border-white/[0.07] px-4 py-3">
          <div className="text-[13px] font-medium">{project?.name || '剧本'}</div>
          <div className="mt-0.5 text-[11px] text-ink-faint">
            {episodes.length} 集 · 正文 {written} 集
            {planned ? ` / 计划 ${planned} 集` : ''}
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          <button
            onClick={() =>
              document
                .getElementById('settings-overview')
                ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
            }
            className="mb-2 w-full rounded-lg px-3 py-2 text-left text-[12.5px] text-ink-dim transition-colors hover:bg-white/[0.05] hover:text-ink"
          >
            ◆ 设定总览（人物/场景/道具）
          </button>
          {/* 目录列全部集：只列有正文的会让「3 条目录 vs 37 条大纲」对不上 */}
          {episodes.map((e) => {
            const hasBody = e.status !== 'outline'
            const on = activeNo === e.episode_no
            const generating = writingNow && currentWritingEpisode === e.episode_no
            const waitingRetry = failedSet.has(e.episode_no)
            // 显示实际估时而不是目标时长：智能体写 25 秒却挂着「目标 90s」，
            // 光看 90s 会以为这一集够了
            const est = details[e.id]?.est_seconds
            const quality = details[e.id]?.quality
            const offTarget = e.status === 'needs_revision' || quality?.ok === false
            return (
              <button
                key={e.id}
                onClick={() => jumpTo(e.episode_no)}
                className={`mb-1 w-full rounded-lg border-l-2 px-3 py-2 text-left transition-colors ${
                  on
                    ? 'bg-white/[0.1] text-ink'
                    : hasBody
                      ? 'text-ink-dim hover:bg-white/[0.05] hover:text-ink'
                      : 'text-ink-faint hover:bg-white/[0.05] hover:text-ink-dim'
                } ${generating ? 'border-accent' : 'border-transparent'}`}
                title={
                  generating
                    ? `${retryingNow ? '正在补跑' : '正在生成'}第 ${e.episode_no} 集正文`
                    : hasBody
                      ? '有正文'
                      : waitingRetry
                        ? writingNow
                          ? '本轮未通过时长门禁，已排到队尾自动补跑'
                          : '两轮均未通过时长门禁，可再次补写'
                        : '只有大纲，还没写正文'
                }
              >
                <div className="flex items-baseline gap-1.5">
                  <span className="shrink-0 font-mono text-[10px] text-ink-faint">
                    {String(e.episode_no).padStart(2, '0')}
                  </span>
                  <span className="truncate text-[12.5px]">{e.title || '未命名'}</span>
                </div>
                <div className="mt-0.5 flex items-center gap-1.5 pl-[22px] font-mono text-[10px] text-ink-faint">
                  {hasBody ? (
                    <span className={offTarget ? 'text-warn/80' : ''}>
                      {est ? `≈${est}s` : e.target_duration_s ? `${e.target_duration_s}s` : '时长未定'}
                      {offTarget && ' ⚠'}
                    </span>
                  ) : (
                    <span className={generating ? 'text-accent' : waitingRetry ? 'text-warn' : 'text-warn/70'}>
                      {generating
                        ? retryingNow
                          ? '补跑中…'
                          : '生成中…'
                        : waitingRetry
                          ? writingNow
                            ? '待自动补跑'
                            : '待重试'
                          : '大纲'}
                    </span>
                  )}
                </div>
              </button>
            )
          })}
          {!episodes.length && !loading && (
            <p className="px-2 py-4 text-[11.5px] leading-relaxed text-ink-faint">
              {outlineEps.length ? (
                <>
                  大纲已出 {outlineEps.length} 集，正文还没开始写。
                  <br />
                  确认大纲后点「生成全部集」。
                </>
              ) : plannedCount > 0 ? (
                <>
                  正在出大纲…
                  <br />
                  共 {plannedCount} 集，一会儿自动出现。
                </>
              ) : (
                <>
                  还没有剧集。
                  <br />
                  锁未齐时不能建集——先回概览把七道锁锁完。
                </>
              )}
            </p>
          )}
        </div>
      </aside>

      {/* 一夜滚动阅读区；外层承载悬浮操作条，避免 40 集大纲把主按钮推到最底部。 */}
      <div className="relative min-h-0 min-w-0 flex-1">
        <div
          ref={scrollRef}
          className={`@container h-full min-h-0 min-w-0 overflow-y-auto ${
            !loading && missingCount > 0 && outlineEps.length > 0 ? 'pb-28' : ''
          }`}
        >
        {!loading && (
          <div className="sticky top-0 z-20 overflow-x-auto border-b border-white/[0.07] bg-canvas/95 px-4 py-2.5 backdrop-blur [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <div className="mx-auto flex w-max min-w-full max-w-4xl items-center gap-1.5">
              <button
                className="btn-ghost shrink-0"
                onClick={() => document.getElementById('story-summary')?.scrollIntoView({ behavior: 'smooth' })}
              >
                1 故事总纲
              </button>
              <span className="text-ink-faint">→</span>
              <button
                className="btn-ghost shrink-0"
                onClick={() => document.getElementById('workflow-outline')?.scrollIntoView({ behavior: 'smooth' })}
              >
                2 分集 <span className="text-ink-faint">{outlineEps.length || episodes.length}</span>
              </button>
              <span className="text-ink-faint">→</span>
              <button
                className="btn-ghost shrink-0"
                onClick={() => document.getElementById('workflow-script')?.scrollIntoView({ behavior: 'smooth' })}
              >
                3 正文 <span className={revisionNos.length ? 'text-warn' : 'text-ink-faint'}>{readyCount}/{plannedCount || '?'}</span>
              </button>
              <span className="text-ink-faint">→</span>
              <button
                className="btn-ghost shrink-0"
                onClick={() => document.getElementById('settings-overview')?.scrollIntoView({ behavior: 'smooth' })}
              >
                4 资产
              </button>
              <span className="text-ink-faint">→</span>
              <button className="btn-ghost shrink-0" disabled={!onAdvanced} onClick={onAdvanced}>
                5 分镜故事板
              </button>
              {onImport && (
                <button className="btn-secondary ml-auto shrink-0" onClick={onImport}>
                  上传剧本
                </button>
              )}
            </div>
          </div>
        )}
        {loading && <div className="p-8 text-sm text-ink-dim">加载中…</div>}
        {error && <div className="m-6 card border-bad/40 p-4 text-sm text-bad">{error}</div>}

        {/* 还没正文：先看选题与大纲，确认了再花钱写正文 */}
        {!loading && !writtenEps.length && (
          <div id="workflow-outline" className="mx-auto max-w-2xl scroll-mt-14 px-4 py-7 @[720px]:px-8 @[720px]:py-8">
            <section className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="tag tag-accent">选题</span>
                <span className="text-[11px] text-ink-faint">
                  剧本的源头，改完可以重出大纲
                </span>
                {!editingTopic && (
                  <button className="btn-ghost ml-auto" onClick={() => setEditingTopic(true)}>
                    修改
                  </button>
                )}
              </div>
              {editingTopic ? (
                <>
                  <textarea
                    className="field mt-3 h-24 w-full resize-none text-[12.5px] leading-relaxed"
                    value={topic}
                    onChange={(e) => setTopic(e.target.value)}
                    placeholder="一句话说清：谁、什么处境、要干什么"
                  />
                  <div className="mt-2 flex justify-end gap-2">
                    <button
                      className="btn-ghost"
                      onClick={() => {
                        setTopic(project?.description || '')
                        setEditingTopic(false)
                      }}
                    >
                      取消
                    </button>
                    <button
                      className="btn-secondary"
                      disabled={stageBusy === 'topic'}
                      onClick={() => void saveTopic()}
                    >
                      {stageBusy === 'topic' ? '保存中…' : '保存选题'}
                    </button>
                  </div>
                </>
              ) : (
                <p className="mt-2 text-[13px] leading-relaxed text-ink-dim">
                  {topic || project?.description || '还没写选题 —— 点「修改」补一句。'}
                </p>
              )}
            </section>

            {storySummaryCard}

            <section className="mt-6">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="section-title">分集大纲</h2>
                <span className="tag">
                  {outlineEps.length} / {plannedCount || '?'} 集
                </span>
                {writingNow && (
                  <span className="flex items-center gap-1.5 text-[11px] text-accent">
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
                    生成中…
                  </span>
                )}
                {outlineEps.length > 0 && (
                  <button
                    className="btn-danger-ghost ml-auto"
                    disabled={stageBusy === 'outline' || writingNow}
                    onClick={() => void clearOutline()}
                    title="只删大纲，已写好的正文不动"
                  >
                    清空大纲
                  </button>
                )}
                <button
                  className={`btn-ghost${outlineEps.length > 0 ? '' : ' ml-auto'}`}
                  disabled={stageBusy === 'outline' || writingNow}
                  onClick={() => void regenOutline()}
                  title="会先清空旧大纲再重出，已有正文的集保留"
                >
                  {stageBusy === 'outline' ? '提交中…' : '重新生成大纲'}
                </button>
              </div>
              <p className="mt-1 text-[11.5px] leading-relaxed text-ink-faint">
                先用大纲把方向对齐，再生成正文 —— 正文费时间，方向错了就白烧。
                「重新生成大纲」会清掉上一版，不会和新一版叠出重复集。
              </p>

              {outlineEps.length > 0 ? (
                <ol className="mt-4 overflow-hidden rounded-2xl border border-white/[0.07]">
                  {outlineEps.map((e, i) => (
                    <li
                      key={e.id}
                      className={`flex gap-3 px-4 py-3 ${i ? 'border-t border-white/[0.05]' : ''}`}
                    >
                      <span className="mt-0.5 w-7 shrink-0 font-mono text-[11px] text-ink-faint">
                        {String(e.episode_no).padStart(2, '0')}
                      </span>
                      <div className="min-w-0">
                        <div className="text-[13px] text-ink">{e.title || `第${e.episode_no}集`}</div>
                        {e.logline && (
                          <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink-dim">
                            {e.logline}
                          </p>
                        )}
                      </div>
                    </li>
                  ))}
                </ol>
              ) : plannedCount <= 0 ? (
                <div className="panel-dashed mt-4 px-6 py-10 text-center">
                  <div className="mb-2 font-mono text-[10.5px] tracking-wider text-ink-faint">
                    未设定集数
                  </div>
                  <p className="section-hint leading-relaxed">项目没设计划集数，先去概览补上。</p>
                </div>
              ) : writingNow ? (
                <div className="panel-dashed mt-4 px-6 py-10 text-center">
                  <div className="mb-2 flex items-center justify-center gap-2">
                    <span className="h-2 w-2 animate-pulse rounded-full bg-accent" />
                    <span className="font-mono text-[10.5px] tracking-wider text-accent">
                      出大纲中
                    </span>
                  </div>
                  <p className="section-hint leading-relaxed">
                    正在为 {plannedCount} 集列钩子，一会儿就出来（不用刷新）。
                  </p>
                </div>
              ) : (
                <div className="panel-dashed mt-4 px-6 py-10 text-center">
                  <div className="mb-2 font-mono text-[10.5px] tracking-wider text-ink-faint">
                    {episodes.length ? '大纲已清空' : '暂无大纲'}
                  </div>
                  <p className="section-hint leading-relaxed">
                    重出一版就会按当前选题重新排 {plannedCount} 集，不会和旧的叠在一起。
                  </p>
                  <button
                    className="btn-secondary mt-3"
                    disabled={stageBusy === 'outline'}
                    onClick={() => void regenOutline()}
                  >
                    {stageBusy === 'outline' ? '提交中…' : `重新生成 ${plannedCount} 集大纲`}
                  </button>
                </div>
              )}

            </section>
          </div>
        )}

        {!!writtenEps.length && (
          <article id="workflow-script" className="mx-auto max-w-4xl scroll-mt-14 px-4 py-6 @[720px]:px-8 @[720px]:py-7">
            {/* 出图报错（供应商没配 key 之类） */}
            {gen.error && (
              <div className="mb-4 card border-bad/40 p-3 text-[12px] text-bad">{gen.error}</div>
            )}
            {/* 剧头 */}
            <header className="mb-6">
              <div className="mb-1.5 flex flex-wrap items-center gap-2">
                <span className="tag tag-accent">全本</span>
                <span className="tag">
                  {written} 集{planned ? ` / 计划 ${planned} 集` : ''}
                </span>
                {/* 缺正文的集明确点出来，别让「39 集 / 计划 40 集」跟下面的正文对不上 */}
                {missingCount > 0 && (
                  <span className="tag text-warn">
                    {failedNos.length > 0
                      ? `待${writingNow ? '补跑' : '重试'}：第 ${failedNos.slice(0, 6).join('、')}${failedNos.length > 6 ? '…' : ''} 集`
                      : `缺正文：第 ${missingList.slice(0, 6).join('、')}${missingCount > 6 ? '…' : ''} 集`}
                  </span>
                )}
                {missingCount > 0 && (
                  <button
                    className="btn-ghost ml-auto"
                    disabled={writingNow || stageBusy === 'outline'}
                    onClick={() => void regenOutline()}
                    title="清空还没写正文的集的大纲，按当前选题重出一版；已写的正文不动"
                  >
                    {stageBusy === 'outline' ? '提交中…' : '重出大纲'}
                  </button>
                )}
                {written > 0 && (
                  <button
                    className={`btn-danger-ghost${missingCount > 0 ? '' : ' ml-auto'}`}
                    disabled={writingNow || stageBusy === 'write'}
                    onClick={() => void rewriteAll()}
                    title={`按 ${project?.target_duration_s || 90} 秒把 ${
                      plannedCount || written
                    } 集正文重写一遍；其中 ${written} 集已有正文会被覆盖`}
                  >
                    {stageBusy === 'write' ? '已提交…' : '批量重写…'}
                  </button>
                )}
                {revisionNos.length > 0 && (
                  <button
                    className="btn-secondary"
                    disabled={writingNow || stageBusy === 'write'}
                    onClick={() => void improveInvalid()}
                    title={`保留剧情与人物关系，只修复第 ${revisionNos.join('、')} 集的时长/结构问题`}
                  >
                    {stageBusy === 'write' ? '完善中…' : `检查并完善 ${revisionNos.length} 集`}
                  </button>
                )}
                {onEdit && (
                  <button
                    className={`btn-ghost${missingCount > 0 || written > 0 ? '' : ' ml-auto'}`}
                    onClick={onEdit}
                  >
                    编辑剧本
                  </button>
                )}
                {onAdvanced && (
                  <button className="btn-ghost" onClick={onAdvanced}>
                    高级分镜编辑
                  </button>
                )}
              </div>
              <h1 className="text-[22px] font-semibold tracking-tight">
                {project?.name || '未命名剧本'}
              </h1>
              {editingTopic ? (
                <div className="mt-2">
                  <textarea
                    className="field h-20 w-full resize-none text-[12.5px] leading-relaxed"
                    value={topic}
                    onChange={(e) => setTopic(e.target.value)}
                    placeholder="一句话说清：谁、什么处境、要干什么"
                  />
                  <div className="mt-2 flex gap-2">
                    <button
                      className="btn-secondary"
                      disabled={stageBusy === 'topic'}
                      onClick={() => void saveTopic()}
                    >
                      {stageBusy === 'topic' ? '保存中…' : '保存选题'}
                    </button>
                    <button
                      className="btn-ghost"
                      onClick={() => {
                        setTopic(project?.description || '')
                        setEditingTopic(false)
                      }}
                    >
                      取消
                    </button>
                  </div>
                </div>
              ) : (
                <div className="mt-2 flex items-start gap-2">
                  <p className="min-w-0 flex-1 text-[13px] leading-relaxed text-ink-dim">
                    {topic || project?.description || '还没写选题'}
                  </p>
                  <button className="btn-ghost shrink-0" onClick={() => setEditingTopic(true)}>
                    改选题
                  </button>
                </div>
              )}
            </header>

            {storySummaryCard}

            {/* 正文还没写完：继续写；写完了：进入下一步（资产 + 分镜） */}
            {missingCount > 0 ? (
              writingNow ? null : <div className="mb-6 flex flex-wrap items-center gap-3 rounded-xl border border-accent/40 bg-accent/10 px-4 py-3">
                <div className="text-[12.5px] leading-relaxed">
                  <span className="font-medium text-accent">
                    {failedNos.length > 0
                      ? `上轮有 ${failedNos.length} 集未通过门禁`
                      : writtenCount > 0
                        ? '正文还没写全'
                        : '还没开始写'}
                  </span>
                  <span className="ml-1.5 text-ink-dim">
                    还差 {missingCount} 集
                    {missingList.length > 0 &&
                      `（第 ${missingList.slice(0, 6).join('、')}${missingCount > 6 ? '…' : ''} 集）`}
                  </span>
                </div>
                <button
                  className="btn-primary ml-auto"
                  disabled={continuing}
                  onClick={() => void continueWriting()}
                >
                  {continuing ? '已提交…' : `继续写（${missingCount} 集）`}
                </button>
              </div>
            ) : revisionNos.length > 0 ? (
              <div className="mb-6 flex flex-wrap items-center gap-3 rounded-xl border border-warn/40 bg-warn/[0.08] px-4 py-3">
                <div className="text-[12.5px] leading-relaxed">
                  <span className="font-medium text-warn">正文已生成，但尚未全部通过验收</span>
                  <span className="ml-1.5 text-ink-dim">
                    第 {revisionNos.slice(0, 8).join('、')}{revisionNos.length > 8 ? '…' : ''} 集需要完善，暂不能生成正式分镜
                  </span>
                </div>
                <button
                  className="btn-secondary ml-auto"
                  disabled={writingNow || stageBusy === 'write'}
                  onClick={() => void improveInvalid()}
                >
                  {stageBusy === 'write' ? '完善中…' : `检查并完善 ${revisionNos.length} 集`}
                </button>
              </div>
            ) : (
              /* 正文齐了才轮到人物/场景/道具设定图与分镜 —— 顺序是定死的 */
              <div className="mb-6 flex flex-wrap items-center gap-3 rounded-xl border border-ok/35 bg-ok/[0.08] px-4 py-3">
                <div className="text-[12.5px] leading-relaxed">
                  <span className="font-medium text-ok">正文已全部写完</span>
                  <span className="ml-1.5 text-ink-dim">
                    下一步生成人物 / 场景 / 道具设定图，再拆分镜
                  </span>
                </div>
                {onAdvanced && (
                  <button className="btn-secondary ml-auto" onClick={onAdvanced}>
                    去生成资产与分镜
                  </button>
                )}
              </div>
            )}

            {/* 设定总览：人物 / 场景 / 道具放到一起，每个都能直接出设定图 */}
            <SettingsOverview
              projectId={id}
              cast={overview.cast}
              scenes={overview.scenes}
              props={overview.props}
              gen={gen}
              assets={subjectAssets}
              preparing={promptBusy}
              onGenerate={(kind, name, desc) => void generateSubject(kind, name, desc)}
              onUpload={(kind, name, file) => void uploadSubject(kind, name, file)}
              uploading={uploadingSubject}
              onPreview={previewSubject}
              onRefresh={() => {
                setRefreshingAll(true)
                void load(true)
                setRefreshTick((t) => t + 1)
              }}
              refreshing={refreshingAll}
              onShowPrompt={(kind, name, desc) => void showPrompt(kind, name, desc)}
              notice={promptNotice}
              onActivityLog={() => setActivityOpen(true)}
              voiceAssets={voiceAssets}
              characterAnchors={anchors?.by_character ?? {}}
              voiceSamples={voiceSamples}
              voiceProfiles={voiceProfiles}
              onVoiceAssetsChanged={reloadVoiceAssets}
              sceneContracts={sceneContracts}
              onAnalyzeAssets={() => void analyzeAssets()}
              analyzingAssets={assetAnalyzing}
            />

            {/* 全本连续滚动：集 → 场 → 节拍 */}
            <div className="space-y-10">
              {readSeq.map(({ episode: e, missing }) => {
                const d = details[e.id]
                // 缺正文的集只留一张紧凑占位卡。目录、正文区、底部进度各司其职，
                // 不再重复渲染大标题 + 告警框 + 整批待写清单。
                if (missing) {
                  const generating = writingNow && currentWritingEpisode === e.episode_no
                  const waitingRetry = failedSet.has(e.episode_no)
                  return (
                    <section
                      key={e.id}
                      ref={(node) => {
                        if (node) epRefs.current.set(e.episode_no, node)
                        else epRefs.current.delete(e.episode_no)
                      }}
                      className="scroll-mt-4 rounded-xl border border-white/[0.07] bg-white/[0.02] px-4 py-3"
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-[11px] text-ink-faint">
                          {String(e.episode_no).padStart(2, '0')}
                        </span>
                        <span className="text-[13px] text-ink-dim">{e.title || '未命名'}</span>
                        <span className={`tag ${generating ? 'text-accent' : 'text-warn'}`}>
                          {generating
                            ? retryingNow
                              ? '补跑中…'
                              : '生成中…'
                            : waitingRetry
                              ? writingNow
                                ? '待自动补跑'
                                : '待重试'
                              : '待写正文'}
                        </span>
                        {!writingNow && (
                          <button className="btn-ghost ml-auto" onClick={() => void continueWriting()}>
                            补写
                          </button>
                        )}
                      </div>
                      {e.logline && (
                        <p className="mt-1.5 pl-8 text-[11.5px] leading-relaxed text-ink-faint">{e.logline}</p>
                      )}
                    </section>
                  )
                }
                return (
                  <section
                    key={e.id}
                    ref={(node) => {
                      if (node) epRefs.current.set(e.episode_no, node)
                      else epRefs.current.delete(e.episode_no)
                    }}
                    className="scroll-mt-4"
                  >
                    {/* 集头（章节式大分隔） */}
                    <header className="mb-4 border-b border-white/[0.09] pb-3">
                      <div className="mb-1.5 flex flex-wrap items-center gap-2">
                        <span className="text-[20px] font-semibold tracking-tight">
                          第 {e.episode_no} 集
                        </span>
                        <span className="text-[15px] text-ink-dim">{e.title || '未命名'}</span>
                        <span className={`tag${e.status === 'needs_revision' ? ' text-warn' : ''}`}>
                          {e.status === 'locked' ? '定稿' : e.status === 'needs_revision' ? '待完善' : '草稿'}
                        </span>
                        {onEdit && (
                          <button className="btn-ghost ml-auto" onClick={onEdit}>
                            编辑本集
                          </button>
                        )}
                      </div>
                      {e.logline && (
                        <p className="mb-2 text-[12.5px] leading-relaxed text-ink-dim">
                          {e.logline}
                        </p>
                      )}
                      <div className="flex flex-wrap gap-1.5">
                        <span className="pill">目标 {fmtSeconds(e.target_duration_s)}</span>
                        <span className="pill">{d?.scenes?.length ?? 0} 场</span>
                        <span className="pill">{d?.beat_total ?? 0} 拍</span>
                        <span className="pill">≈ {fmtSeconds(d?.est_seconds ?? 0)}</span>
                        {d?.quality && (
                          <span className={`pill ${d.quality.ok ? 'text-ok' : 'text-warn'}`}>
                            {d.quality.ok
                              ? `时长合格 ${d.quality.min_seconds}~${d.quality.max_seconds}s`
                              : d.quality.issues[0]?.message || '需要完善'}
                          </span>
                        )}
                      </div>
                    </header>

                    {/* 场次 */}
                    <div className="space-y-4">
                      {(d?.scenes ?? []).map((sc, i) => {
                        const parentSceneName = sc.asset_location?.trim() || sc.location
                        const hierarchy = sceneHierarchyByParent[parentSceneName]
                        return (
                          <SceneCard
                            key={sc.id}
                            projectId={id}
                            scene={sc}
                            index={i}
                            gen={gen}
                            parentSceneAsset={subjectAssets[subjectId('scene', parentSceneName)]}
                            childSceneAsset={subjectAssets[subjectId('scene', sc.location)]}
                            siblingSceneNames={hierarchy?.names ?? []}
                            siblingSceneAssets={hierarchy?.assets ?? []}
                            onPreviewSceneAsset={(asset, name, desc) => previewSubject(asset, 'scene', name, desc)}
                            onGenerateSceneAsset={(name, desc, referenceAssetIds) => void generateSubject(
                              'scene',
                              name,
                              desc,
                              undefined,
                              referenceAssetIds,
                            )}
                          />
                        )
                      })}
                    </div>
                  </section>
                )
              })}
            </div>

            {/* 文末 */}
            <footer className="mt-10 border-t border-white/[0.07] pt-4 text-center text-[11px] text-ink-faint">
              全文完 · 共 {written} 集{planned ? ` / 计划 ${planned} 集` : ''}
            </footer>
          </article>
        )}
        </div>

        {!loading && missingCount > 0 && outlineEps.length > 0 && (
          <div className="pointer-events-none absolute inset-x-3 bottom-3 z-40 flex justify-center sm:inset-x-5 sm:bottom-5">
            <div className="pointer-events-auto flex w-full max-w-3xl flex-wrap items-center gap-2 rounded-2xl border border-accent/45 bg-[#132329]/95 px-3 py-3 shadow-[0_18px_60px_rgba(0,0,0,0.55)] backdrop-blur-xl sm:gap-3 sm:px-4">
              <div className="min-w-[180px] flex-1 text-[12px] leading-relaxed sm:text-[12.5px]">
                <span className="font-medium text-accent">
                  {writingNow
                    ? retryingNow
                      ? '后台正在自动补跑'
                      : '后台正在补写正文'
                    : failedNos.length > 0
                      ? `有 ${failedNos.length} 集等待重试`
                      : writtenCount > 0
                        ? '正文还没写全'
                        : '大纲看好了？'}
                </span>
                <span className="ml-1.5 text-ink-dim">
                  {writingNow
                    ? `${currentWritingEpisode ? `正在生成第 ${currentWritingEpisode} 集` : '正在准备下一集'}${
                        queueTotal ? ` · 队列 ${queueIndex}/${queueTotal}` : ''
                      }${failedNos.length ? ` · ${failedNos.length} 集待补跑` : ''} · 已落库 ${writtenCount}/${plannedCount} 集`
                    : `补写还没正文的 ${missingCount} 集，已有正文自动跳过；每集独立发送，预计约 ${estimatedMinutesLow}~${estimatedMinutesHigh} 分钟`}
                </span>
              </div>
              {!writingNow && (
                <div className="flex shrink-0 items-center gap-1">
                  <button className="btn-ghost" onClick={() => onEdit?.()}>
                    手动写一集
                  </button>
                  {onAgent && (
                    <button className="btn-ghost hidden sm:inline-flex" onClick={onAgent}>
                      智能体改大纲
                    </button>
                  )}
                </div>
              )}
              <button
                className={`${project?.story_summary ? 'btn-primary' : 'btn-secondary'} ml-auto shrink-0`}
                disabled={writingNow || stageBusy === 'write' || storyBusy}
                onClick={() =>
                  project?.story_summary
                    ? void writeAll()
                    : void generateStorySummary()
                }
              >
                {writingNow
                  ? currentWritingEpisode
                    ? `第 ${currentWritingEpisode} 集${retryingNow ? '补跑中' : '生成中'}…`
                    : '生成准备中…'
                  : storyBusy
                    ? '总纲生成中…'
                    : !project?.story_summary
                      ? '先生成故事总纲'
                  : stageBusy === 'write'
                    ? '已提交…'
                    : `补写 ${missingCount} 集正文`}
              </button>
            </div>
          </div>
        )}
      </div>

      {/* 运行日志停靠在智能体旁边，便于一边看执行过程一边继续对话。 */}
      <ActivityLogPanel
        projectId={id}
        open={activityOpen}
        onClose={() => setActivityOpen(false)}
        variant="dock"
      />

      {/* 智能体侧栏：边看剧本边问，不用来回切弹窗。收起时留一条竖排标签 */}
      {agentOpen ? (
        <aside
          data-agent-pane="script"
          className="flex w-[clamp(320px,28vw,380px)] shrink-0 flex-col border-l border-white/[0.07] bg-[#141414] max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-30 max-lg:w-[min(380px,92vw)] max-lg:shadow-[-20px_0_60px_rgba(0,0,0,0.55)]"
        >
          <div className="flex items-center gap-2 border-b border-white/[0.07] px-3 py-2">
            <span className="h-1.5 w-1.5 rounded-full bg-accent" />
            <span className="text-[12px] font-medium">智能体</span>
            <span className="hidden text-[10px] text-ink-faint lg:inline">
              改剧本 / 拆分镜 / 出图
            </span>
            <button
              className={`ml-auto rounded-full px-2 py-1 text-[10px] transition-colors hover:bg-white/[0.08] hover:text-ink ${
                activityOpen ? 'bg-accent/15 text-accent' : 'text-ink-dim'
              }`}
              onClick={() => setActivityOpen((value) => !value)}
              title="查看智能体与生成任务的运行日志"
            >
              {activityOpen ? '收起日志' : '运行日志'}
            </button>
            <button
              className="flex h-6 w-6 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
              onClick={() => setAgentOpen(false)}
              title="收起智能体"
            >
              ›
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-hidden">
            <AgentPage bare onScriptChanged={() => void load(true)} />
          </div>
        </aside>
      ) : (
        <button
          className="flex w-9 shrink-0 flex-col items-center gap-2 border-l border-white/[0.07] py-3 text-[11px] text-ink-dim transition-colors hover:bg-white/[0.04] hover:text-ink"
          onClick={() => setAgentOpen(true)}
          title="展开智能体"
        >
          <span className="text-ink-faint">‹</span>
          <span className="tracking-widest [writing-mode:vertical-rl]">智能体</span>
        </button>
      )}

      {/* 设定图大图预览层（角色 / 场景 / 道具） */}
      {subjectPreview && (
        <ImageLightbox
          task={subjectTaskFromAsset(subjectPreview.asset)}
          onClose={() => setSubjectPreview(null)}
          onRegenerate={() => {
            void generateSubject(
              subjectPreview.kind,
              subjectPreview.name,
              subjectPreview.desc,
            )
          }}
          busy={subjectPreviewSubmitting || subjectPreviewRunning}
          progress={subjectPreviewRunning ? subjectPreviewTask?.progress ?? 0 : undefined}
          statusLabel={
            subjectPreviewSubmitting && !subjectPreviewRunning
              ? '提交中'
              : generationStatusLabel(subjectPreviewTask)
          }
          title={`${SUBJECT_LABEL[subjectPreview.kind]}设定图 · ${subjectPreview.name}`}
          reviewStatus={
            subjectPreview.asset.source === 'generated'
              ? subjectPreview.asset.review_status
              : 'confirmed'
          }
          onConfirm={
            subjectPreview.asset.source === 'generated'
              ? () => void confirmSubject(subjectPreview.asset)
              : undefined
          }
          confirming={confirmingSubject === subjectPreview.asset.id}
        />
      )}

      {/* 提示词预览：验证「是不是按技能模板写的那一版」，不花出图额度 */}
      {promptView && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-6"
          onClick={() => setPromptView(null)}
        >
          <div
            className="card flex max-h-[82vh] w-full max-w-3xl flex-col gap-3 p-5"
            onClick={(ev) => ev.stopPropagation()}
          >
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-[14px] font-semibold">
                {promptView.name} · 设定图提示词
              </h3>
              {promptView.source.startsWith('skill:') ? (
                <span className="tag text-ok">技能模板</span>
              ) : promptView.source === 'skill-skeleton' ? (
                <span className="tag text-warn">技能骨架</span>
              ) : promptView.source === 'error' ? (
                <span className="tag text-danger">生成失败</span>
              ) : null}
              {!promptView.busy && !!promptView.text && (
                <span className="font-mono text-[10px] text-ink-faint">
                  {promptView.text.length} 字
                </span>
              )}
              <button className="btn-ghost ml-auto" onClick={() => setPromptView(null)}>
                关闭
              </button>
            </div>
            {promptView.busy ? (
              <div className="flex items-center gap-2 py-10 text-[12.5px] text-ink-dim">
                <span className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-accent border-t-transparent" />
                正按 sd-asset-engine 模板写，约 1~3 分钟（同一项第二次会秒回）
              </div>
            ) : (
              <>
                {promptView.reason && (
                  <p className="text-[11.5px] leading-relaxed text-warn">
                    模型这次没按时写完（{promptView.reason}），下面是按技能骨架本地填充的版本 ——
                    版式、三件套、禁止项都在，只是细节不如模型精修。过会儿再点一次「提示词」可以重试。
                  </p>
                )}
                <textarea
                  readOnly
                  value={promptView.text}
                  className="h-[46vh] w-full resize-none rounded-lg border border-border bg-black/30 p-3 font-mono text-[11.5px] leading-relaxed text-ink-dim"
                />
                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border/60 pt-3">
                  <span className="text-[11px] leading-relaxed text-ink-faint">
                    点「生成」直接用当前提示词出设定图（不再重新改写提示词），消耗出图额度。
                  </span>
                  <button
                    className="btn-primary ml-auto"
                    disabled={
                      !!gen.busy[`subject-${subjectId(promptView.kind, promptView.name)}`] ||
                      isActive(gen.byTarget[subjectId(promptView.kind, promptView.name)])
                    }
                    onClick={() => {
                      void generateSubject(promptView.kind, promptView.name, promptView.desc, promptView.text)
                      setPromptView(null)
                    }}
                    title="按当前提示词出设定图（消耗出图额度）"
                  >
                    {gen.busy[`subject-${subjectId(promptView.kind, promptView.name)}`] ||
                    isActive(gen.byTarget[subjectId(promptView.kind, promptView.name)])
                      ? '生成中…'
                      : '生成设定图'}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
