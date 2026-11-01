/** 技能管理：一键导入本地套装、zip 上传、URL 安装、启停、看文件树。 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { ApiError, api } from '@/api/client'
import type { ImportableSkill, Skill } from '@/api/types'

const SOURCE_LABEL: Record<string, string> = {
  local_dir: '本地目录',
  zip: '上传 zip',
  url: '远端 URL',
}

function kb(n: number): string {
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.round(n / 1024)} KB`
}

function SkillCard({ skill, onChanged }: { skill: Skill; onChanged: () => void }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [detail, setDetail] = useState<Skill | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const toggle = async () => {
    setBusy(true)
    try {
      await api.patch(`/skills/${skill.id}`, { enabled: !skill.enabled })
      onChanged()
    } catch (err) {
      setMsg(err instanceof ApiError ? err.message : '操作失败')
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!window.confirm(`删除技能「${skill.name}」？项目的绑定会一起解除。`)) return
    setBusy(true)
    try {
      await api.delete(`/skills/${skill.id}`)
      onChanged()
    } catch (err) {
      setMsg(err instanceof ApiError ? err.message : '删除失败')
      setBusy(false)
    }
  }

  const expand = async () => {
    const next = !open
    setOpen(next)
    if (next && !detail) {
      try {
        setDetail(await api.get<Skill>(`/skills/${skill.id}`))
      } catch {
        /* 文件树拿不到不影响主体信息 */
      }
    }
  }

  return (
    <div className={`card p-3 ${skill.enabled ? '' : 'opacity-60'}`}>
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-sm font-medium text-ink">{skill.display_name || skill.name}</span>
            <span className="badge font-mono text-[10px]">v{skill.version}</span>
            {skill.enabled ? (
              <span className="rounded bg-ok/15 px-1.5 py-0.5 text-[10px] text-ok">已启用</span>
            ) : (
              <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] text-ink-faint">已停用</span>
            )}
            {skill.warnings.length > 0 && (
              <span className="rounded bg-warn/15 px-1.5 py-0.5 text-[10px] text-warn">
                {skill.warnings.length} 条告警
              </span>
            )}
          </div>
          <p className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-ink-dim">
            {skill.description || '（无描述）'}
          </p>
          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-ink-faint">
            <span className="font-mono">{skill.name}</span>
            <span>{skill.file_count} 文件 · {kb(skill.size_bytes)}</span>
            <span>{skill.stats.references ?? 0} 份参考</span>
            <span>{skill.stats.scripts ?? 0} 个脚本</span>
            <span>{SOURCE_LABEL[skill.source] ?? skill.source}</span>
          </div>
        </div>
        <div className="flex shrink-0 gap-1.5">
          <button className="btn-ghost py-1 text-[11px]" onClick={expand}>
            {open ? '收起' : '文件树'}
          </button>
          <button className="btn-ghost py-1 text-[11px]" onClick={toggle} disabled={busy}>
            {skill.enabled ? '停用' : '启用'}
          </button>
          <button className="btn-ghost py-1 text-[11px] text-bad" onClick={remove} disabled={busy}>
            删除
          </button>
        </div>
      </div>

      {msg && <div className="mt-2 rounded border border-bad/40 bg-bad/10 px-2 py-1 text-[10px] text-bad">{msg}</div>}

      {open && detail && (
        <div className="mt-2 rounded border border-border-soft bg-surface p-2">
          <div className="mb-1 flex items-center justify-between text-[10px] text-ink-faint">
            <span>共 {detail.files_total ?? detail.files?.length ?? 0} 个文件</span>
            <span className="font-mono">{detail.source_ref}</span>
          </div>
          <div className="max-h-48 overflow-auto font-mono text-[10px] leading-relaxed text-ink-dim">
            {(detail.files ?? []).map((f) => (
              <div key={f.path} className="flex justify-between gap-2">
                <span className="truncate">{f.path}</span>
                <span className="shrink-0 text-ink-faint">{kb(f.size)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export default function SkillsTab() {
  const [skills, setSkills] = useState<Skill[]>([])
  const [importable, setImportable] = useState<ImportableSkill[]>([])
  const [roots, setRoots] = useState<string[]>([])
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [url, setUrl] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    try {
      const [list, imp] = await Promise.all([
        api.get<{ items: Skill[] }>('/skills'),
        api.get<{ items: ImportableSkill[]; roots: string[]; note: string }>('/skills/importable'),
      ])
      setSkills(list.items)
      setImportable(imp.items)
      setRoots(imp.roots)
      setNote(imp.note)
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : '加载失败' })
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const installLocal = async (path: string, name: string) => {
    setBusy(name)
    setMsg(null)
    try {
      const r = await api.post<{ message: string }>('/skills/install/local', { path })
      setMsg({ ok: true, text: r.message })
      await load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? `${err.message}${err.hint ? ` · ${err.hint}` : ''}` : '安装失败' })
    } finally {
      setBusy(null)
    }
  }

  const installZip = async (file: File) => {
    setBusy('zip')
    setMsg(null)
    const form = new FormData()
    form.append('file', file)
    try {
      const r = await api.upload<{ message: string }>('/skills/install/zip', form)
      setMsg({ ok: true, text: r.message })
      await load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : '上传失败' })
    } finally {
      setBusy(null)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const installUrl = async () => {
    if (!url.trim()) return
    setBusy('url')
    setMsg(null)
    try {
      const r = await api.post<{ message: string }>('/skills/install/url', { url: url.trim() })
      setMsg({ ok: true, text: r.message })
      setUrl('')
      await load()
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : '安装失败' })
    } finally {
      setBusy(null)
    }
  }

  const installed = new Set(skills.map((s) => s.name))
  const pending = importable.filter((i) => i.ok && !installed.has(i.name))
  const broken = importable.filter((i) => !i.ok)

  return (
    <div className="space-y-3">
      {msg && (
        <div
          className={`rounded border px-3 py-2 text-[11px] ${
            msg.ok ? 'border-ok/40 bg-ok/10 text-ok' : 'border-bad/40 bg-bad/10 text-bad'
          }`}
        >
          {msg.text}
        </div>
      )}

      {/* 安装区 */}
      <div className="card p-3">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-medium text-ink">安装技能</h3>
          <span className="text-[10px] text-ink-faint">兼容 WorkBuddy 的 SKILL.md 格式</span>
        </div>

        <div className="grid gap-2 sm:grid-cols-3">
          <div className="rounded border border-border-soft bg-surface p-2.5">
            <div className="text-[11px] font-medium text-ink">从本地目录</div>
            <p className="mt-1 text-[10px] leading-relaxed text-ink-faint">
              {roots.length > 0 ? (
                <>
                  白名单：<span className="font-mono">{roots.join('、')}</span>
                </>
              ) : (
                note
              )}
            </p>
            {pending.length > 0 && (
              <div className="mt-1.5 text-[10px] text-ink-dim">发现 {pending.length} 个未安装</div>
            )}
          </div>
          <div className="rounded border border-border-soft bg-surface p-2.5">
            <div className="text-[11px] font-medium text-ink">上传 zip</div>
            <p className="mt-1 text-[10px] leading-relaxed text-ink-faint">根目录需含 SKILL.md，上限 100 MB</p>
            <input
              ref={fileRef}
              type="file"
              accept=".zip"
              className="mt-1.5 w-full text-[10px] text-ink-dim file:mr-2 file:rounded file:border-0 file:bg-white/10 file:px-2 file:py-1 file:text-[10px] file:text-ink"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) void installZip(f)
              }}
            />
            {busy === 'zip' && <div className="mt-1 text-[10px] text-ink-dim">上传中…</div>}
          </div>
          <div className="rounded border border-border-soft bg-surface p-2.5">
            <div className="text-[11px] font-medium text-ink">从 URL 安装</div>
            <div className="mt-1.5 flex gap-1">
              <input
                className="field-sm flex-1"
                placeholder="https://.../skill.zip"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && void installUrl()}
              />
              <button className="btn-ghost shrink-0 px-2 py-1 text-[10px]" onClick={installUrl} disabled={busy === 'url'}>
                装
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* 可导入清单 */}
      {pending.length > 0 && (
        <div className="card p-3">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-sm font-medium text-ink">可一键导入（{pending.length}）</h3>
            <button
              className="btn-ghost py-1 text-[10px]"
              onClick={() => pending.forEach((p) => void installLocal(p.path, p.name))}
              disabled={busy !== null}
            >
              全部导入
            </button>
          </div>
          <div className="max-h-64 space-y-1 overflow-auto">
            {pending.map((p) => (
              <div key={p.path} className="flex items-center gap-2 rounded border border-border-soft/60 px-2 py-1">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate text-[11px] text-ink">{p.display_name || p.name}</span>
                    <span className="font-mono text-[9px] text-ink-faint">v{p.version}</span>
                    {(p.references ?? 0) > 0 && (
                      <span className="text-[9px] text-ink-faint">{p.references} 参考</span>
                    )}
                  </div>
                  <p className="truncate text-[9px] text-ink-faint">{p.description}</p>
                </div>
                <button
                  className="btn-ghost shrink-0 px-2 py-0.5 text-[10px]"
                  onClick={() => void installLocal(p.path, p.name)}
                  disabled={busy !== null}
                >
                  {busy === p.name ? '装…' : '安装'}
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {broken.length > 0 && (
        <div className="rounded border border-warn/40 bg-warn/10 px-3 py-2 text-[10px] leading-relaxed text-warn">
          {broken.length} 个目录读不出 SKILL.md：
          {broken.slice(0, 3).map((b) => `${b.name}（${b.error}）`).join('；')}
        </div>
      )}

      {/* 已装 */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-medium text-ink">已安装（{skills.length}）</h3>
          <span className="text-[10px] text-ink-faint">技能正文会进入 Agent 上下文，只装可信来源</span>
        </div>
        {skills.length === 0 && (
          <div className="card p-6 text-center text-xs text-ink-faint">
            还没装任何技能。绑定了技能，Agent 才知道你这套漫剧的规矩。
          </div>
        )}
        {skills.map((s) => (
          <SkillCard key={s.id} skill={s} onChanged={() => void load()} />
        ))}
      </div>
    </div>
  )
}
