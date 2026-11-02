/**
 * 新建项目：四步向导（选起点 → 定基本盘 → 七道锁 → 确认）。
 *
 * 为什么把七道锁搬进创建流程：
 * 1. 锁是硬门（老漫剧规范）：未锁完不能进剧本层，之前用户建完还要去「概览与锁」补一遍；
 * 2. 建完项目智能体要立刻开写剧本，锁不全它会被拒 —— 必须在创建时锁死；
 * 3. 技能由后端自动绑定，用户不需要知道「绑定」这回事。
 */

import { useEffect, useMemo, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { FullParseResult, Project, WorkflowTemplate } from '@/api/types'
import { createEpisodesRange, type ParseDraft } from '@/features/director/parseDraft'

const RATIOS: { value: string; label: string; box: string }[] = [
  { value: '9:16', label: '9:16 竖屏', box: 'h-7 w-[15px]' },
  { value: '16:9', label: '16:9 横屏', box: 'h-[16px] w-7' },
  { value: '21:9', label: '21:9 宽幕', box: 'h-[13px] w-8' },
]

const SEGMENTS = [4, 5, 8, 10, 15]
const TARGETS = [15, 60, 90, 180]
/** 计划集数快捷档：单集 → 短剧标配 → 长篇；框不住的直接手输 */
const EPISODES = [1, 3, 6, 12, 24, 40, 60, 100]

const FALLBACK_TEMPLATES: WorkflowTemplate[] = [
  { key: 'storyboard', label: '竖屏短剧三段链', hint: '剧本 → 分镜图 → H3 视频', desc: '', node_count: 3 },
  { key: 'image2video', label: '图生视频', hint: '一张首帧 → 一段视频', desc: '', node_count: 2 },
  { key: 'character', label: '角色设定链', hint: '文字人设 → 三视图 → 定妆照', desc: '', node_count: 3 },
  { key: 'blank', label: '空白画布', hint: '什么也不铺，从零开始', desc: '', node_count: 0 },
  { key: 'agent', label: '让智能体搭', hint: '说一句需求，它把节点铺好', desc: '', node_count: 0 },
]

/** 从一句话想法里抠出项目名：取第一句，去掉标点与序号，最多 16 字 */
function deriveName(idea: string): string {
  const first = idea.trim().split(/[\n。！？!?；;]/)[0] ?? ''
  return first.replace(/^[#\s\-*·]+/, '').slice(0, 16).trim()
}

/** 从想法里抠集数：「40 集」「共40集」「40 集竖屏」都认；抠不到返回 null */
function deriveEpisodes(idea: string): number | null {
  const m = idea.match(/(\d{1,3})\s*集/)
  if (!m) return null
  const n = Number(m[1])
  return n >= 1 && n <= 999 ? n : null
}

const STEPS = ['选起点', '基本盘', '七道锁', '确认']

const UPLOAD_DEFAULT_LOCKS = {
  track: 'domestic',
  source: 'original',
  model_version: 'minimax-h3',
  aspect_ratio: '9:16',
  delivery: 'both',
  splice_mode: 'last_frame_hold',
  style_lock: 'recommend',
}

type ContentStart = 'idea' | 'upload' | 'blank'
type UploadedParse = FullParseResult & {
  source_file: { name: string; chars: number; bytes: number }
}

type Opt = { value: string; label: string; note?: string }

/** 七道锁的选项（与后端 app/domain/locks.py 一一对应） */
const LOCK_GROUPS: {
  key: string
  code: string
  title: string
  desc: string
  options: Opt[]
}[] = [
  {
    key: 'lock_track',
    code: '〇·0',
    title: '赛道',
    desc: '未确认不进入剧本层',
    options: [
      { value: 'domestic', label: '国内剧' },
      { value: 'overseas', label: '海外剧' },
      { value: 'narrative', label: '解说叙事' },
      { value: 'other', label: '其他' },
    ],
  },
  {
    key: 'lock_source',
    code: '〇·1',
    title: '素材来源',
    desc: '原创直接进剧本链',
    options: [
      { value: 'original', label: '原创' },
      { value: 'adaptation', label: '改编' },
      { value: 'benchmark', label: '对标爆款' },
      { value: 'hotspot', label: '热点速成' },
    ],
  },
  {
    key: 'lock_model_version',
    code: 'A',
    title: '模型版本',
    desc: '决定投喂格式与单段上限',
    options: [
      { value: 'minimax-h3', label: 'MiniMax H3', note: '单段 4~15s' },
      { value: 'seedance-2.5', label: 'Seedance 2.5', note: '单段上限 30s' },
      { value: 'seedance-2.0', label: 'Seedance 2.0', note: '单段上限 15s' },
    ],
  },
  {
    key: 'lock_delivery',
    code: 'C',
    title: '交付形态',
    desc: 'md 是唯一真相',
    options: [
      { value: 'both', label: '两者都交付' },
      { value: 'board', label: '只要看板' },
      { value: 'md', label: '只要 markdown' },
    ],
  },
  {
    key: 'lock_splice_mode',
    code: 'D',
    title: '段缝衔接',
    desc: '多段任务必锁',
    options: [
      { value: 'last_frame_hold', label: '末帧定格承接' },
      { value: 'hard_cut', label: '换机位硬切' },
      { value: 'empty_shot', label: '空镜过渡' },
      { value: 'creative', label: '技巧型转场' },
    ],
  },
  {
    key: 'lock_style_lock',
    code: 'I',
    title: '画风',
    desc: '选定即冻结',
    options: [
      { value: 'recommend', label: '按题材推荐', note: '写实照片风' },
      { value: 'custom', label: '我自己描述' },
    ],
  },
]

export default function NewProjectDialog({
  onClose,
  onCreated,
  initialTemplate = 'storyboard',
  initialIdea = '',
}: {
  onClose: () => void
  onCreated: (p: Project, meta: { idea: string; importedEpisodes: number }) => void
  initialTemplate?: string
  initialIdea?: string
}) {
  const [step, setStep] = useState(0)
  const [contentStart, setContentStart] = useState<ContentStart>('idea')
  const [scriptFile, setScriptFile] = useState<File | null>(null)
  const [scriptParse, setScriptParse] = useState<UploadedParse | null>(null)
  const [fileParsing, setFileParsing] = useState(false)
  const [createdProject, setCreatedProject] = useState<Project | null>(null)
  const [templates, setTemplates] = useState<WorkflowTemplate[]>(FALLBACK_TEMPLATES)
  const [template, setTemplate] = useState(initialTemplate)
  const [idea, setIdea] = useState(initialIdea)
  const [name, setName] = useState('')
  const [ratio, setRatio] = useState('')
  const [segment, setSegment] = useState(5)
  const [target, setTarget] = useState(90)
  const [episodeCount, setEpisodeCount] = useState(3)
  /** 用户手动改过集数后，就不再被想法文本的自动识别覆盖 */
  const [episodeTouched, setEpisodeTouched] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // 七道锁的选择值（画幅单独用 ratio 存）
  const [locks, setLocks] = useState<Record<string, string>>({
    lock_track: '',
    lock_source: '',
    lock_model_version: '',
    lock_delivery: '',
    lock_splice_mode: '',
    lock_style_lock: '',
  })

  useEffect(() => {
    void api
      .get<{ items: WorkflowTemplate[] }>('/workflow-templates')
      .then((d) => d.items.length && setTemplates(d.items))
      .catch(() => {
        /* 后端没起来时用内置兜底，不让建项目这件事卡在第一步 */
      })
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, busy])

  const picked = templates.find((t) => t.key === template) ?? templates[0]
  const visibleSteps = contentStart === 'idea' ? STEPS : ['选起点']
  const segments = Math.max(1, Math.ceil(target / segment))
  const modelCap = locks.lock_model_version === 'seedance-2.5' ? 30 : 15
  const multi = Boolean(locks.lock_model_version) && target / modelCap > 1

  /** 想法文本变了就试着抠集数；用户手动设过就不抢 */
  const onIdea = (v: string) => {
    setIdea(v)
    if (episodeTouched) return
    const n = deriveEpisodes(v)
    if (n !== null) setEpisodeCount(n)
  }

  const selectScriptFile = async (file?: File) => {
    if (!file) return
    setFileParsing(true)
    setError(null)
    setScriptFile(file)
    setScriptParse(null)
    try {
      const form = new FormData()
      form.append('file', file)
      const parsed = await api.upload<UploadedParse>('/script-file-parse', form)
      setScriptParse(parsed)
      setEpisodeCount(parsed.episodes.length)
      setEpisodeTouched(true)
      if (!name.trim()) {
        const filename = file.name.replace(/\.(txt|md|markdown|fountain|docx)$/i, '').trim()
        setName((parsed.title || filename || '未命名项目').slice(0, 128))
      }
      if (!idea.trim() && parsed.logline) setIdea(parsed.logline)
    } catch (err) {
      setError(err instanceof ApiError ? `${err.message}${err.hint ? ` · ${err.hint}` : ''}` : '剧本文件解析失败')
    } finally {
      setFileParsing(false)
    }
  }

  const canNext = useMemo(() => {
    if (step === 0) {
      return Boolean(template) && (contentStart !== 'upload' || Boolean(scriptParse && name.trim()))
    }
    if (step === 1) return name.trim().length > 0
    if (step === 2) {
      const baseReady = Boolean(
        locks.lock_track &&
          locks.lock_source &&
          locks.lock_model_version &&
          ratio &&
          locks.lock_delivery &&
          locks.lock_style_lock,
      )
      return baseReady && (!multi || Boolean(locks.lock_splice_mode))
    }
    return true
  }, [step, template, name, locks, ratio, multi, contentStart, scriptParse])

  const goNext = () => {
    if (step === 0) {
      if (contentStart !== 'idea') {
        void submit()
        return
      }
      if (!name.trim()) {
        const guess = deriveName(idea)
        setName(guess || '未命名项目')
      }
      setStep(1)
      return
    }
    if (step < 3) {
      setStep((s) => s + 1)
      return
    }
    void submit()
  }

  const submit = async () => {
    if (contentStart === 'upload' && !name.trim()) {
      setError('项目名不能为空')
      return
    }
    setBusy(true)
    setError(null)
    try {
      let created = createdProject
      if (!created) {
        created = await api.post<Project>('/projects', {
          name: name.trim() || '未命名项目',
          description: contentStart === 'blank' ? '' : idea.trim(),
          target_duration_s: contentStart === 'blank' ? 0 : target,
          episode_count: contentStart === 'blank' ? 0 : episodeCount,
          template: contentStart === 'upload' ? 'storyboard' : template,
          aspect_ratio: contentStart === 'idea' ? ratio : '',
          segment_duration: contentStart === 'idea' ? segment : 5,
          initial_content: contentStart === 'idea' ? 'generate' : contentStart,
          ...(contentStart === 'idea' ? locks : {}),
        })
        setCreatedProject(created)
      }

      let importedEpisodes = 0
      if (contentStart === 'upload') {
        if (!scriptParse || !scriptFile) throw new Error('请先选择并解析剧本文件')
        await api.put(`/projects/${created.id}/locks`, { locks: UPLOAD_DEFAULT_LOCKS })
        const propPicked = Object.fromEntries(
          scriptParse.props.map((prop) => [prop.name, prop.confidence === 'high']),
        )
        const draft: ParseDraft = {
          title: scriptParse.title,
          logline: scriptParse.logline || '',
          targetS: target,
          propPicked,
          createdNos: [],
          base: 0,
          episodes: scriptParse.episodes,
          cast: scriptParse.cast,
          savedAt: Date.now(),
        }
        const result = await createEpisodesRange(created.id, draft, 1, scriptParse.episodes.length)
        if (result.failed.length) {
          throw new Error(`项目已创建，但有分集导入失败：${result.failed.slice(0, 3).join('；')}`)
        }
        importedEpisodes = result.okNos.length
        // 规则解析只负责忠实落正文；人物 / 母场景 / 关键道具随后由
        // 漫剧老李 sd-asset-engine 在后台做三清单语义拆解。
        void api.post(`/projects/${created.id}/asset-analysis`, {}).catch(() => {
          /* 项目与正文已经创建成功；资产页可手动重试，不让模型配置阻断导入。 */
        })
      }
      onCreated(created, { idea: idea.trim(), importedEpisodes })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : err instanceof Error ? err.message : '创建失败')
      setBusy(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 px-4 py-6"
      onClick={() => !busy && onClose()}
    >
      <div
        className="flex max-h-full w-full max-w-[720px] flex-col overflow-hidden rounded-2xl bg-[#141414] shadow-[0_30px_90px_rgba(0,0,0,0.7)] anim-pop"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头：步骤条 */}
        <div className="flex shrink-0 items-center gap-3 px-5 pb-1 pt-4">
          <div className="flex items-center gap-1.5">
            {visibleSteps.map((s, i) => (
              <button
                key={s}
                onClick={() => i < step && !busy && setStep(i)}
                disabled={i > step || busy}
                className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11.5px] transition-colors ${
                  i === step
                    ? 'bg-white/[0.1] text-ink'
                    : i < step
                      ? 'text-ink-dim hover:bg-white/[0.06] hover:text-ink'
                      : 'text-ink-faint'
                }`}
              >
                <span
                  className={`flex h-4 w-4 items-center justify-center rounded-full text-[9px] font-mono ${
                    i === step
                      ? 'bg-accent text-black'
                      : i < step
                        ? 'bg-white/[0.16] text-ink'
                        : 'bg-white/[0.06] text-ink-faint'
                  }`}
                >
                  {i < step ? '✓' : i + 1}
                </span>
                {s}
              </button>
            ))}
          </div>
          <button
            className="ml-auto flex h-7 w-7 items-center justify-center rounded-full text-ink-dim transition-colors hover:bg-white/[0.08] hover:text-ink"
            onClick={onClose}
            disabled={busy}
            title="关闭"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" className="h-4 w-4">
              <path d="m6 6 12 12M18 6 6 18" />
            </svg>
          </button>
        </div>

        {/* 体 */}
        <div className="min-h-[352px] flex-1 overflow-y-auto px-5 pb-2 pt-3">
          {step === 0 && (
            <div className="anim-fade">
              <h2 className="text-[15px] font-medium">从哪个起点开始？</h2>
              <p className="mt-1 text-[11.5px] leading-relaxed text-ink-dim">
                从想法建立完整基本盘、导入现成剧本，或直接打开一张空白画布。
              </p>

              <div className="mt-4 grid gap-2 sm:grid-cols-3">
                <button
                  type="button"
                  onClick={() => { setContentStart('idea'); setTemplate('storyboard') }}
                  className={`rounded-xl px-3.5 py-3 text-left transition-colors ${
                    contentStart === 'idea'
                      ? 'bg-accent/[0.1] ring-1 ring-inset ring-accent/60'
                      : 'bg-white/[0.04] hover:bg-white/[0.07]'
                  }`}
                >
                  <span className="block text-[12.5px] text-ink">基本盘创建</span>
                  <span className="mt-1 block text-[10.5px] leading-relaxed text-ink-faint">
                    设置集数、时长和生产锁，从想法生成大纲
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => { setContentStart('upload'); setTemplate('storyboard') }}
                  className={`rounded-xl px-3.5 py-3 text-left transition-colors ${
                    contentStart === 'upload'
                      ? 'bg-accent/[0.1] ring-1 ring-inset ring-accent/60'
                      : 'bg-white/[0.04] hover:bg-white/[0.07]'
                  }`}
                >
                  <span className="block text-[12.5px] text-ink">上传剧本</span>
                  <span className="mt-1 block text-[10.5px] leading-relaxed text-ink-faint">
                    解析分集、人物和场次后直接导入
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => { setContentStart('blank'); setTemplate('blank') }}
                  className={`rounded-xl px-3.5 py-3 text-left transition-colors ${
                    contentStart === 'blank'
                      ? 'bg-accent/[0.1] ring-1 ring-inset ring-accent/60'
                      : 'bg-white/[0.04] hover:bg-white/[0.07]'
                  }`}
                >
                  <span className="block text-[12.5px] text-ink">空白项目</span>
                  <span className="mt-1 block text-[10.5px] leading-relaxed text-ink-faint">
                    不设基本盘，直接进入空白画布
                  </span>
                </button>
              </div>

              {contentStart === 'upload' && (
                <div className="mt-2.5 space-y-2">
                  <label className="grid cursor-pointer grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 rounded-xl border border-dashed border-accent/35 bg-accent/[0.04] px-3.5 py-3 transition-colors hover:border-accent/60">
                    <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent/10 text-accent">↑</span>
                    <span className="min-w-0">
                      <span className="block truncate text-[11.5px] text-ink">
                        {fileParsing ? '正在读取并解析…' : scriptParse ? scriptParse.source_file.name : '选择剧本文件'}
                      </span>
                      <span className="mt-0.5 block text-[10px] text-ink-faint">
                        {scriptParse
                          ? `识别 ${scriptParse.episodes.length} 集 · ${scriptParse.stats.scenes} 场 · ${scriptParse.source_file.chars.toLocaleString()} 字`
                          : 'TXT、Markdown、Fountain、DOCX · 最大 10MB'}
                      </span>
                    </span>
                    <span className="rounded-md border border-border bg-surface px-2.5 py-1.5 text-[10.5px] text-ink-dim">
                      {scriptParse ? '重新选择' : '上传'}
                    </span>
                    <input
                      type="file"
                      accept=".txt,.md,.markdown,.fountain,.docx,text/plain,text/markdown,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                      className="hidden"
                      disabled={fileParsing || busy}
                      onChange={(event) => {
                        void selectScriptFile(event.target.files?.[0])
                        event.currentTarget.value = ''
                      }}
                    />
                  </label>
                  <div className="rounded-lg border border-white/[0.06] bg-white/[0.03] px-3 py-2 text-[10.5px] text-ink-dim">
                    默认生产设置：<span className="text-ink">国内剧 · MiniMax H3 · 9:16 · 末帧承接 · 推荐画风</span>
                    <span className="ml-1 text-ink-faint">进入项目后可修改</span>
                  </div>
                </div>
              )}

              {contentStart !== 'idea' ? (
                <label className="mt-4 block">
                  <span className="mb-1.5 flex items-center gap-2 text-[11.5px] text-ink-dim">
                    项目名
                    <span className="text-[10px] text-ink-faint">
                      {contentStart === 'upload' ? '已按剧本文件自动填写，可修改' : '可不填，创建后再改'}
                    </span>
                  </span>
                  <input
                    className="field"
                    placeholder={contentStart === 'upload' ? '选择文件后自动填写' : '未命名项目'}
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' && !busy) void submit()
                    }}
                  />
                </label>
              ) : (
                <label className="mt-4 block">
                  <span className="mb-1.5 flex items-center gap-2 text-[11.5px] text-ink-dim">
                    {contentStart === 'idea' ? '一句话想法' : '补充说明'}
                    <span className="text-[10px] text-ink-faint">可跳过，之后也能改</span>
                  </span>
                  <textarea
                    className="field"
                    rows={3}
                    placeholder={contentStart === 'idea'
                      ? '例：民国盗墓短剧，40 集竖屏，每集 90 秒，冷调写实'
                      : '例：冷调写实，重点保持人物和场景连续性'}
                    value={idea}
                    onChange={(e) => onIdea(e.target.value)}
                  />
                </label>
              )}
            </div>
          )}

          {step === 1 && (
            <div className="anim-fade">
              <h2 className="text-[15px] font-medium">基本盘</h2>
              <p className="mt-1 text-[11.5px] leading-relaxed text-ink-dim">
                {contentStart === 'upload'
                  ? '集数已从上传文件识别；这里确认项目名与制作时长。'
                  : '设置计划集数与制作时长；创建后按基本盘生成分集大纲。'}
              </p>

              <div className="mt-4 space-y-4">
                <label className="block">
                  <span className="mb-1.5 block text-[11.5px] text-ink-dim">项目名</span>
                  <input
                    className="field"
                    autoFocus
                    placeholder="回魂验骨"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && canNext) goNext()
                    }}
                  />
                </label>

                <div>
                  <span className="mb-1.5 flex items-baseline gap-2 text-[11.5px] text-ink-dim">
                    单段时长
                    <span className="text-[10px] text-ink-faint">H3 单段 4~15s，顶满容易漂脸</span>
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {SEGMENTS.map((s) => (
                      <button
                        key={s}
                        onClick={() => {
                          setSegment(s)
                          if (target < s) setTarget(s)
                        }}
                        className={`h-8 rounded-full px-3.5 font-mono text-[11.5px] transition-colors ${
                          segment === s
                            ? 'bg-accent text-black'
                            : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
                        }`}
                      >
                        {s}s
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <span className="mb-1.5 block text-[11.5px] text-ink-dim">目标成片时长</span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {TARGETS.map((t) => (
                      <button
                        key={t}
                        onClick={() => setTarget(t)}
                        className={`h-8 rounded-full px-3.5 font-mono text-[11.5px] transition-colors ${
                          target === t
                            ? 'bg-accent text-black'
                            : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
                        }`}
                      >
                        {t}s
                      </button>
                    ))}
                    <input
                      className="field h-8 w-[88px] !rounded-full text-center font-mono text-[11.5px]"
                      type="number"
                      min={1}
                      max={7200}
                      value={target}
                      onChange={(e) => setTarget(Math.max(1, Math.min(7200, Number(e.target.value) || 0)))}
                    />
                    <span className="text-[10.5px] text-ink-faint">
                      ≈ {segments} 段{multi ? ' · 多段任务，D 锁必填' : ' · 单段'}
                    </span>
                  </div>
                </div>

                <div>
                  <span className="mb-1.5 flex items-baseline gap-2 text-[11.5px] text-ink-dim">
                    {contentStart === 'upload' ? '识别集数' : '计划集数'}
                    <span className="text-[10px] text-ink-faint">
                      {contentStart === 'upload' ? '由上传剧本确定' : '创建后按此集数生成分集大纲'}
                    </span>
                  </span>
                  {contentStart === 'upload' ? (
                    <div className="flex items-center gap-2 rounded-lg bg-white/[0.04] px-3 py-2">
                      <span className="font-mono text-[12px] text-accent">{episodeCount} 集</span>
                      <span className="truncate text-[10.5px] text-ink-faint">{scriptParse?.source_file.name}</span>
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-1.5">
                      {EPISODES.map((n) => (
                        <button
                          key={n}
                          onClick={() => {
                            setEpisodeCount(n)
                            setEpisodeTouched(true)
                          }}
                          className={`h-8 rounded-full px-3.5 font-mono text-[11.5px] transition-colors ${
                            episodeCount === n
                              ? 'bg-accent text-black'
                              : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
                          }`}
                        >
                          {n} 集
                        </button>
                      ))}
                      <input
                        className="field h-8 w-[76px] !rounded-full text-center font-mono text-[11.5px]"
                        type="number"
                        min={0}
                        max={999}
                        value={episodeCount}
                        onChange={(e) => {
                          setEpisodeCount(Math.max(0, Math.min(999, Number(e.target.value) || 0)))
                          setEpisodeTouched(true)
                        }}
                      />
                      <span className="text-[10.5px] text-ink-faint">
                        {episodeCount > 0 ? `计划 ${episodeCount} 集` : '集数未定'}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="anim-fade">
              <h2 className="text-[15px] font-medium">七道锁</h2>
              <p className="mt-1 text-[11.5px] leading-relaxed text-ink-dim">
                锁是硬门：锁不全不能进入后续生产。这里一次选完，创建后即可拆镜和出图。
              </p>

              <div className="mt-4 space-y-3.5">
                {LOCK_GROUPS.slice(0, 3).map((g) => (
                  <div key={g.key}>
                    <span className="mb-1 flex items-baseline gap-2 text-[11.5px] text-ink-dim">
                      <span className="font-mono text-[9px] text-accent/80">{g.code}</span>
                      {g.title}
                      <span className="text-[10px] text-ink-faint">{g.desc}</span>
                    </span>
                    <div className="flex flex-wrap gap-1.5">
                      {g.options.map((o) => (
                        <button
                          key={o.value}
                          onClick={() => setLocks((p) => ({ ...p, [g.key]: o.value }))}
                          className={`h-8 rounded-full px-3 text-[11.5px] transition-colors ${
                            locks[g.key] === o.value
                              ? 'bg-accent text-black'
                              : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
                          }`}
                          title={o.note}
                        >
                          {o.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}

                <div>
                  <span className="mb-1 flex items-baseline gap-2 text-[11.5px] text-ink-dim">
                    <span className="font-mono text-[9px] text-accent/80">B</span>
                    画幅
                    <span className="text-[10px] text-ink-faint">构图/机位/提示词全按它走</span>
                  </span>
                  <div className="grid grid-cols-3 gap-2">
                    {RATIOS.map((r) => {
                      const on = ratio === r.value
                      return (
                        <button
                          key={r.value}
                          onClick={() => setRatio(r.value)}
                          className={`flex h-[56px] flex-col items-center justify-center gap-1 rounded-xl transition-colors ${
                            on
                              ? 'bg-accent/[0.1] ring-1 ring-inset ring-accent/60'
                              : 'bg-white/[0.04] hover:bg-white/[0.07]'
                          }`}
                        >
                          <span
                            className={`rounded-[3px] ${r.box} ${on ? 'bg-accent/70' : 'bg-white/25'}`}
                          />
                          <span className={`text-[11px] ${on ? 'text-ink' : 'text-ink-dim'}`}>
                            {r.label}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>

                {LOCK_GROUPS.slice(3).map((g) => (
                  <div key={g.key}>
                    <span className="mb-1 flex items-baseline gap-2 text-[11.5px] text-ink-dim">
                      <span className="font-mono text-[9px] text-accent/80">{g.code}</span>
                      {g.title}
                      <span className="text-[10px] text-ink-faint">{g.desc}</span>
                    </span>
                    <div className="flex flex-wrap gap-1.5">
                      {g.options.map((o) => (
                        <button
                          key={o.value}
                          onClick={() => setLocks((p) => ({ ...p, [g.key]: o.value }))}
                          className={`h-8 rounded-full px-3 text-[11.5px] transition-colors ${
                            locks[g.key] === o.value
                              ? 'bg-accent text-black'
                              : 'bg-white/[0.06] text-ink-dim hover:bg-white/[0.1] hover:text-ink'
                          }`}
                          title={o.note}
                        >
                          {o.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="anim-fade">
              <h2 className="text-[15px] font-medium">确认一下</h2>
              <p className="mt-1 text-[11.5px] leading-relaxed text-ink-dim">
                {contentStart === 'upload'
                  ? `创建后直接导入 ${episodeCount} 集剧本，并打开剧本页检查内容。`
                  : `创建后按基本盘生成 ${episodeCount} 集大纲，并打开剧本页查看进度。`}
              </p>

              <div className="mt-4 overflow-hidden rounded-xl bg-white/[0.04]">
                {[
                  ['内容起点', contentStart === 'upload' ? '上传剧本' : '基本盘创建'],
                  ['起点', picked.label],
                  ['项目名', name || '未命名项目'],
                  ['集数', episodeCount > 0 ? `${episodeCount} 集` : '未设定'],
                  ['时长', `${target}s · 每段 ${segment}s ≈ ${segments} 段`],
                  [
                    '赛材',
                    `${LOCK_GROUPS[0].options.find((o) => o.value === locks.lock_track)?.label} / ${
                      LOCK_GROUPS[1].options.find((o) => o.value === locks.lock_source)?.label
                    }`,
                  ],
                  ['模型', LOCK_GROUPS[2].options.find((o) => o.value === locks.lock_model_version)?.label],
                  ['画幅', ratio],
                  [
                    '交付/段缝',
                    `${LOCK_GROUPS[3].options.find((o) => o.value === locks.lock_delivery)?.label} / ${
                      LOCK_GROUPS[4].options.find((o) => o.value === locks.lock_splice_mode)?.label
                    }`,
                  ],
                  ['画风', LOCK_GROUPS[5].options.find((o) => o.value === locks.lock_style_lock)?.label],
                  ['说明', idea.trim() || '—'],
                  ...(contentStart === 'upload' && scriptParse
                    ? [['剧本文件', `${scriptParse.source_file.name} · ${scriptParse.source_file.chars.toLocaleString()} 字`]]
                    : []),
                ].map(([k, v], i) => (
                  <div
                    key={k}
                    className={`flex items-start gap-3 px-3.5 py-2 ${i > 0 ? 'border-t border-white/[0.05]' : ''}`}
                  >
                    <span className="w-16 shrink-0 text-[11px] text-ink-faint">{k}</span>
                    <span className="min-w-0 flex-1 text-[12px] leading-relaxed text-ink">{v}</span>
                  </div>
                ))}
              </div>

              <p className="mt-3 text-[11px] leading-relaxed text-ink-faint">
                七道锁随创建一起提交并冻结；技能（总控 + 编剧 + 资产）由后端自动绑定，无需手动操作。
              </p>
            </div>
          )}

          {error && (
            <div className="mt-3 rounded-lg bg-bad/10 px-3 py-2 text-[11.5px] text-bad">{error}</div>
          )}
        </div>

        {/* 脚 */}
        <div className="flex shrink-0 items-center gap-2 px-5 py-4">
          <span className="text-[10.5px] text-ink-faint">
            {step === 0
              ? contentStart === 'upload'
                ? '文件解析完成后直接创建并导入'
                : contentStart === 'blank'
                  ? '直接创建空白画布'
                  : '从想法建立完整基本盘'
              : step === 1
                ? contentStart === 'upload' ? '集数来自上传文件' : '集数决定生成几集大纲'
                : step === 2
                  ? '锁随创建一起冻结'
                  : '创建后可继续调整'}
          </span>
          <div className="ml-auto flex items-center gap-2">
            {step > 0 && (
              <button
                className="rounded-full px-3.5 py-1.5 text-[12px] text-ink-dim transition-colors hover:bg-white/[0.07] hover:text-ink"
                onClick={() => setStep((s) => s - 1)}
                disabled={busy}
              >
                上一步
              </button>
            )}
            <button
              className="rounded-full bg-white px-4 py-1.5 text-[12.5px] font-medium text-black transition-opacity disabled:opacity-40"
              onClick={goNext}
              disabled={busy || !canNext}
            >
              {busy
                ? contentStart === 'upload' ? '创建并导入中…' : '创建中…'
                : contentStart !== 'idea' && step === 0
                  ? contentStart === 'upload' ? '创建并导入剧本' : '创建空白项目'
                  : step === 3 ? '创建项目' : '下一步'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
