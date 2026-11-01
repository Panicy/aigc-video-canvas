import { useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { FullParseResult, LockState } from '@/api/types'
import {
  type ParseDraft,
  createEpisodesRange,
  saveDraft,
} from './parseDraft'

/**
 * 粘贴全本剧本 → 规则解析 → 梗概预览 → 「先建前 3 集试读」/「全部创建」。
 *
 * 试读后草稿进 localStorage，剧本阅读页顶部会出现「生成完整剧本」续写条 ——
 * 用户滚完 3 集觉得对路，再一键补剩余集。道具分两档：《》标记的高置信
 * 默认勾选，量词猜的候选默认不勾（误报率高，必须人过一眼）。
 */
export default function ScriptImportPanel({
  projectId,
  locks,
  nextEpisodeNo,
  onImported,
  onClose,
}: {
  projectId: string
  locks: LockState
  nextEpisodeNo: number
  /** 建集完成后回调（传入新建的集号列表） */
  onImported: (episodeNos: number[]) => void
  onClose: () => void
}) {
  const [text, setText] = useState('')
  const [parsing, setParsing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [parsed, setParsed] = useState<FullParseResult | null>(null)
  const [uploading, setUploading] = useState(false)
  const [sourceFile, setSourceFile] = useState<{ name: string; chars: number } | null>(null)
  const [targetS, setTargetS] = useState(locks.target_duration_s || 90)
  const [createdNos, setCreatedNos] = useState<number[]>([])
  const existingLastNo = Math.max(0, nextEpisodeNo - 1)
  const [importMode, setImportMode] = useState<'append' | 'replace'>(existingLastNo ? 'append' : 'replace')
  const base = importMode === 'append' ? existingLastNo : 0
  // 道具勾选态：key=name, value=是否落库
  const [propPicked, setPropPicked] = useState<Record<string, boolean>>({})

  const applyParsed = (data: FullParseResult) => {
    setParsed(data)
    const picked: Record<string, boolean> = {}
    for (const prop of data.props) picked[prop.name] = prop.confidence === 'high'
    setPropPicked(picked)
    setCreatedNos([])
  }

  const runParse = async () => {
    setParsing(true)
    setError(null)
    try {
      const d = await api.post<FullParseResult>(`/projects/${projectId}/script-parse`, { text })
      setSourceFile(null)
      applyParsed(d)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '解析失败')
    } finally {
      setParsing(false)
    }
  }

  const uploadFile = async (file?: File) => {
    if (!file) return
    setUploading(true)
    setError(null)
    try {
      const form = new FormData()
      form.append('file', file)
      const data = await api.upload<FullParseResult & { source_file: { name: string; chars: number } }>(
        `/projects/${projectId}/script-file-parse`,
        form,
      )
      setText('')
      setSourceFile(data.source_file)
      applyParsed(data)
    } catch (err) {
      setError(err instanceof ApiError ? `${err.message}${err.hint ? ` · ${err.hint}` : ''}` : '文件解析失败')
    } finally {
      setUploading(false)
    }
  }

  /** 把当前预览态同步进草稿缓存（阅读页续写条靠它） */
  const syncDraft = (nos: number[]) => {
    if (!parsed) return
    const draft: ParseDraft = {
      title: parsed.title,
      logline: parsed.logline ?? '',
      targetS,
      propPicked,
      createdNos: nos,
      base,
      episodes: parsed.episodes,
      cast: parsed.cast,
      savedAt: Date.now(),
    }
    saveDraft(projectId, draft)
  }

  const createRange = async (from: number, to: number) => {
    if (!parsed) return
    setSaving(true)
    setError(null)
    try {
      const draft: ParseDraft = {
        title: parsed.title,
        logline: parsed.logline ?? '',
        targetS,
        propPicked,
        createdNos,
        base,
        episodes: parsed.episodes,
        cast: parsed.cast,
        savedAt: Date.now(),
      }
      // offset：项目已有集数（草稿第 1 集落成第 base+1 集，避免撞号）
      const { okNos, failed } = await createEpisodesRange(projectId, draft, from, to, base)
      if (failed.length) setError(`部分集失败：${failed.join('；')}`)
      if (okNos.length) {
        const next = [...new Set([...createdNos, ...okNos.map((n) => n - base)])].sort(
          (a, b) => a - b
        )
        setCreatedNos(next)
        syncDraft(next)
        onImported(okNos)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '创建失败')
    } finally {
      setSaving(false)
    }
  }

  if (!parsed) {
    return (
      <div className="card p-4">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-xs font-medium">导入现有剧本</span>
          <button onClick={onClose} className="btn-ghost text-[11px]">
            收起
          </button>
        </div>
        <label className="mb-3 grid cursor-pointer gap-3 rounded-xl border border-dashed border-accent/35 bg-accent/[0.04] px-4 py-3 transition-colors hover:border-accent/60 hover:bg-accent/[0.07] sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:items-center">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent/10 text-lg text-accent">↑</span>
          <span className="min-w-0 flex-1">
            <span className="block text-[12px] font-medium text-ink">
              {uploading ? '正在读取并解析…' : '选择剧本文件'}
            </span>
            <span className="mt-0.5 block text-[10.5px] text-ink-faint">TXT、Markdown、Fountain、DOCX · 最大 10MB</span>
          </span>
          <span className="w-full rounded-md border border-border bg-surface px-3 py-1.5 text-center text-[11px] text-ink-dim sm:w-auto">
            {uploading ? '上传中…' : '上传剧本'}
          </span>
          <input
            type="file"
            accept=".txt,.md,.markdown,.fountain,.docx,text/plain,text/markdown,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            className="hidden"
            disabled={uploading || parsing}
            onChange={(event) => {
              void uploadFile(event.target.files?.[0])
              event.currentTarget.value = ''
            }}
          />
        </label>
        <div className="mb-2 flex items-center gap-2 text-[10px] text-ink-faint">
          <span className="h-px flex-1 bg-border" />
          <span>或粘贴剧本正文</span>
          <span className="h-px flex-1 bg-border" />
        </div>
        <textarea
          className="field h-40 font-mono text-[12px]"
          placeholder={'粘贴全本剧本，按「第N集」自动分集；先给剧情梗概，可只建前 3 集试读。\n\n剧名\n故事梗概：……\n人物小传:\n名字:外貌描述\n\n第一集 标题\n本集梗概:……\n场景一：地点 夜\n角色:台词\n\n第二集 ……'}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <div className="mt-2 flex items-center gap-2">
          <button
            className="btn-primary"
            disabled={parsing || uploading || text.trim().length < 10}
            onClick={() => void runParse()}
          >
            {parsing ? '解析中…' : '解析'}
          </button>
          <span className="text-[10.5px] text-ink-faint">
            上传和粘贴共用同一套规则解析，预览确认前不会写入项目
          </span>
        </div>
        {error && <p className="mt-2 text-[11px] text-bad">{error}</p>}
      </div>
    )
  }

  const s = parsed.stats
  const total = parsed.episodes.length
  const remaining = total - createdNos.length
  return (
    <div className="card p-4">
      <div className="mb-3 flex items-center justify-between">
        <span className="text-xs font-medium">
          解析预览 · {total > 1 ? `共 ${total} 集` : '单集'} · 确认后写入
        </span>
        <button onClick={() => { setParsed(null); setSourceFile(null) }} className="btn-ghost text-[11px]">
          重新导入
        </button>
      </div>

      {sourceFile && (
        <div className="mb-3 flex items-center gap-2 rounded-lg border border-ok/25 bg-ok/[0.06] px-3 py-2 text-[11px]">
          <span className="text-ok">文件已读取</span>
          <span className="min-w-0 truncate text-ink-dim">{sourceFile.name}</span>
          <span className="ml-auto shrink-0 font-mono text-ink-faint">{sourceFile.chars.toLocaleString()} 字</span>
        </div>
      )}

      {existingLastNo > 0 && createdNos.length === 0 && (
        <div className="mb-3 rounded-lg border border-border p-2.5">
          <div className="mb-2 text-[10.5px] text-ink-dim">
            当前项目已有第 1–{existingLastNo} 集，请选择写入位置
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            <button
              type="button"
              onClick={() => setImportMode('append')}
              className={`rounded-lg border px-3 py-2 text-left ${importMode === 'append' ? 'border-accent/55 bg-accent/10' : 'border-border hover:border-white/25'}`}
            >
              <span className="block text-[11.5px] font-medium">追加为新集</span>
              <span className="mt-0.5 block text-[10px] text-ink-faint">从第 {existingLastNo + 1} 集开始，保留已有剧本</span>
            </button>
            <button
              type="button"
              onClick={() => setImportMode('replace')}
              className={`rounded-lg border px-3 py-2 text-left ${importMode === 'replace' ? 'border-warn/55 bg-warn/10' : 'border-border hover:border-white/25'}`}
            >
              <span className="block text-[11.5px] font-medium">覆盖对应集</span>
              <span className="mt-0.5 block text-[10px] text-ink-faint">从第 1 集写入，覆盖同集号的正文</span>
            </button>
          </div>
        </div>
      )}

      {/* 梗概 */}
      <label className="mb-2 block">
        <span className="mb-1 block text-[10px] text-ink-faint">全剧梗概（生成前先过目剧情）</span>
        <textarea
          className="field-sm h-16 resize-none leading-relaxed"
          value={parsed.logline}
          onChange={(e) => setParsed({ ...parsed, logline: e.target.value })}
          placeholder="一句话说清整部剧讲什么"
        />
      </label>

      <div className="mb-3 flex flex-wrap gap-1.5">
        <span className="pill">
          {total} 集 / {s.scenes} 场 / {s.beats} 拍
        </span>
        <span className="pill">≈ {Math.round(s.est_seconds)}s</span>
        <span className="pill">{s.cast} 人物</span>
        <span className="pill">
          道具 {s.props_high} 件认定 + {s.props_candidate} 候选
        </span>
      </div>

      {parsed.warnings.length > 0 && (
        <ul className="mb-3 space-y-1">
          {parsed.warnings.map((w) => (
            <li key={w} className="rounded border border-warn/40 bg-warn/10 px-2 py-1 text-[11px] text-warn">
              {w}
            </li>
          ))}
        </ul>
      )}

      {/* 目标时长 */}
      <label className="mb-3 block">
        <span className="mb-1 block text-[10px] text-ink-faint">每集目标时长（秒）</span>
        <input
          className="field-sm w-28"
          type="number"
          min={1}
          value={targetS}
          onChange={(e) => setTargetS(Math.max(1, Number(e.target.value) || 90))}
        />
      </label>

      {/* 逐集列表 */}
      <div className="mb-3">
        <div className="mb-1.5 text-[11px] font-medium">分集（{total}）</div>
        <div className="max-h-52 space-y-1 overflow-y-auto rounded-lg border border-border p-2">
          {parsed.episodes.map((e) => {
            const done = createdNos.includes(e.episode_no)
            return (
              <div
                key={e.episode_no}
                className={`flex items-baseline gap-2 rounded px-2 py-1 text-[12px] ${
                  done ? 'text-ink-faint' : ''
                }`}
              >
                <span className="w-14 shrink-0 font-mono text-[10px] text-ink-faint">
                  第 {base + e.episode_no} 集
                </span>
                <span className="shrink-0 font-medium">{e.title}</span>
                <span className="min-w-0 flex-1 truncate text-[11px] text-ink-faint">
                  {e.logline || ''}
                </span>
                <span className="shrink-0 font-mono text-[10px] text-ink-faint">
                  {e.stats.scenes}场/{e.stats.beats}拍
                </span>
                {done && <span className="shrink-0 text-[10px] text-ok">已建</span>}
              </div>
            )
          })}
        </div>
      </div>

      {/* 人物（desc 可补录，全剧共享） */}
      {parsed.cast.length > 0 && (
        <div className="mb-3">
          <div className="mb-1.5 text-[11px] font-medium">
            人物（{parsed.cast.length}）—— desc 读自「人物小传」，可补一句外貌，出图质量差一截
          </div>
          <div className="space-y-1.5">
            {parsed.cast.map((c, i) => (
              <div key={c.name} className="flex items-center gap-2">
                <span className="w-20 shrink-0 text-[12px]">{c.name}</span>
                <input
                  className="field-sm flex-1"
                  value={c.desc || ''}
                  placeholder="外貌与服装：年龄、发型、衣色、标志性特征"
                  onChange={(e) => {
                    const cast = [...parsed.cast]
                    cast[i] = { ...c, desc: e.target.value }
                    setParsed({ ...parsed, cast })
                  }}
                />
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 道具（勾选才落库） */}
      {parsed.props.length > 0 && (
        <div className="mb-3">
          <div className="mb-1.5 text-[11px] font-medium">
            道具（勾选才落库；量词猜的候选默认不勾）
          </div>
          <div className="flex flex-wrap gap-1.5">
            {parsed.props.map((p) => (
              <label
                key={p.name}
                className={`flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] transition-colors ${
                  propPicked[p.name]
                    ? 'border-accent/50 bg-accent/10 text-accent'
                    : 'border-border text-ink-dim hover:border-white/25'
                }`}
                title={`${p.source} · 首现场${p.scene_no}`}
              >
                <input
                  type="checkbox"
                  className="h-3 w-3 accent-[#04caf6]"
                  checked={!!propPicked[p.name]}
                  onChange={(e) =>
                    setPropPicked({ ...propPicked, [p.name]: e.target.checked })
                  }
                />
                {p.name}
                {p.confidence === 'candidate' && (
                  <span className="text-[9px] text-ink-faint">候选</span>
                )}
              </label>
            ))}
          </div>
        </div>
      )}

      {/* 操作区 */}
      <div className="flex flex-wrap items-center gap-2">
        {remaining > 0 ? (
          <>
            {createdNos.length === 0 ? (
              <>
                <button
                  className="btn-primary"
                  disabled={saving}
                  onClick={() => void createRange(1, Math.min(3, total))}
                >
                  {saving ? '创建中…' : `先建前 ${Math.min(3, total)} 集试读`}
                </button>
                <button className="btn-secondary" disabled={saving} onClick={() => void createRange(1, total)}>
                  全部 {total} 集一次创建
                </button>
              </>
            ) : (
              <button
                className="btn-primary"
                disabled={saving}
                onClick={() => {
                  // 从第一个没建成的集接着写（容忍中间失败重试），不覆盖已建集
                  const firstMissing =
                    parsed.episodes.find((e) => !createdNos.includes(e.episode_no))?.episode_no ??
                    total + 1
                  return createRange(firstMissing, total)
                }}
              >
                {saving ? '创建中…' : `继续创建剩余 ${remaining} 集`}
              </button>
            )}
            {createdNos.length > 0 && (
              <span className="text-[11px] text-ok">
                已创建 {createdNos.length} 集（第 {createdNos[0]}–{createdNos[createdNos.length - 1]} 集）
              </span>
            )}
          </>
        ) : (
          <span className="text-[11px] text-ok">全部 {total} 集已创建，去剧本页一夜滚读</span>
        )}
        <button className="btn-ghost" onClick={onClose}>
          关闭
        </button>
      </div>
      {error && <p className="mt-2 text-[11px] text-bad">{error}</p>}
    </div>
  )
}
