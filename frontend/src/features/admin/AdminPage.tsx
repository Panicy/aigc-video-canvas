/** 管理后台：供应商密钥 / 技能 / 用户充值 / 价目表。 */

import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { AdminUserRow, PriceRow, ProviderInfo } from '@/api/types'
import AppHeader from '@/components/AppHeader'
import { useAuth } from '@/features/auth/AuthContext'
import { notifyBalanceChanged } from '@/features/billing/useBalance'
import SkillsTab from '@/features/admin/SkillsTab'

type Tab = 'providers' | 'skills' | 'users' | 'prices'

const SOURCE_LABEL: Record<string, string> = {
  db: '库内配置',
  env: '来自 .env',
  none: '未配置',
}

function ProviderCard({
  info,
  onSaved,
}: {
  info: ProviderInfo
  onSaved: () => void
}) {
  const [key, setKey] = useState('')
  const [baseUrl, setBaseUrl] = useState(info.base_url)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const save = async (nextKey?: string) => {
    setSaving(true)
    setMsg(null)
    try {
      const body: Record<string, unknown> = { base_url: baseUrl }
      if (nextKey !== undefined) body.api_key = nextKey
      else if (key.trim()) body.api_key = key.trim()
      await api.put(`/admin/providers/${info.provider}`, body)
      setKey('')
      setMsg({ ok: true, text: nextKey === '' ? '已清空，回落到 .env' : '已保存，下一个任务即生效' })
      onSaved()
    } catch (e) {
      setMsg({
        ok: false,
        text: e instanceof ApiError ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}` : '保存失败',
      })
    } finally {
      setSaving(false)
    }
  }

  const test = async () => {
    setMsg(null)
    try {
      const r = await api.post<{ ok: boolean; message: string }>(
        `/admin/providers/${info.provider}/test`,
      )
      setMsg({ ok: r.ok, text: r.message })
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : '测试失败' })
    }
  }

  const isMock = info.provider === 'mock'

  return (
    <div className="card p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-ink">{info.label}</span>
        <span className="rounded border border-border px-1.5 py-0.5 font-mono text-[10px] text-ink-faint">
          {info.provider}
        </span>
        <span
          className={`rounded border px-1.5 py-0.5 text-[10px] ${
            info.kind === 'video'
              ? 'border-accent/40 bg-accent/10 text-accent'
              : 'border-border text-ink-dim'
          }`}
        >
          {info.kind === 'video' ? '视频' : '图片'}
        </span>
        <span
          className={`ml-auto flex items-center gap-1.5 rounded border px-2 py-0.5 text-[10px] ${
            info.configured
              ? 'border-ok/40 bg-ok/10 text-ok'
              : 'border-warn/40 bg-warn/10 text-warn'
          }`}
        >
          <span className={`h-1.5 w-1.5 rounded-full ${info.configured ? 'bg-ok' : 'bg-warn'}`} />
          {info.configured ? '已配置' : '未配置'}
          {info.source !== 'none' && (
            <span className="text-ink-faint">· {SOURCE_LABEL[info.source]}</span>
          )}
        </span>
      </div>

      {!isMock && (
        <div className="space-y-2">
          <label className="block">
            <span className="mb-1 block text-[10px] text-ink-faint">Base URL</span>
            <input
              className="field-sm w-full font-mono"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="https://..."
            />
          </label>

          <label className="block">
            <span className="mb-1 flex items-center gap-2 text-[10px] text-ink-faint">
              API Key
              {info.key_hint && (
                <span className="font-mono text-ink-dim">当前：{info.key_hint}</span>
              )}
            </span>
            <input
              type="password"
              className="field-sm w-full font-mono"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder={info.configured ? '留空表示不改动' : '粘贴密钥，保存后加密落库'}
              autoComplete="new-password"
            />
          </label>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              onClick={() => void save()}
              disabled={saving}
              className="btn-primary py-1 text-xs disabled:opacity-50"
            >
              {saving ? '保存中…' : '保存'}
            </button>
            <button
              onClick={() => void test()}
              className="rounded border border-border px-2 py-1 text-xs text-ink-dim hover:border-accent/50 hover:text-accent"
            >
              测连通性
            </button>
            {info.configured && (
              <button
                onClick={() => void save('')}
                className="rounded border border-border px-2 py-1 text-xs text-ink-faint hover:border-bad/50 hover:text-bad"
              >
                清空
              </button>
            )}
          </div>
        </div>
      )}

      {isMock && <p className="text-[11px] leading-relaxed text-ink-dim">{info.note}</p>}

      {msg && (
        <div
          className={`mt-2 rounded border px-2 py-1 text-[10px] ${
            msg.ok ? 'border-ok/40 bg-ok/10 text-ok' : 'border-bad/40 bg-bad/10 text-bad'
          }`}
        >
          {msg.text}
        </div>
      )}

      {!isMock && (
        <p className="mt-2 text-[10px] leading-relaxed text-ink-faint">
          {info.note}
          {' · '}Key 用 AES-256-GCM 加密存库，接口不回传明文。
        </p>
      )}
    </div>
  )
}

function UsersTab() {
  const [rows, setRows] = useState<AdminUserRow[]>([])
  const [keyword, setKeyword] = useState('')
  const [amount, setAmount] = useState<Record<string, string>>({})
  const [msg, setMsg] = useState<string | null>(null)

  const load = useCallback(async () => {
    const qs = keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''
    const data = await api.get<{ items: AdminUserRow[] }>(`/admin/users${qs}`)
    setRows(data.items)
  }, [keyword])

  useEffect(() => {
    void load()
  }, [load])

  const recharge = async (row: AdminUserRow) => {
    const raw = (amount[row.id] ?? '').trim()
    const points = Number(raw)
    if (!raw || Number.isNaN(points) || points === 0) {
      setMsg('填入非零整数，负数表示扣减')
      return
    }
    try {
      const r = await api.post<{ available: number }>(`/admin/users/${row.id}/recharge`, {
        points,
        note: '管理员手动调整',
      })
      setMsg(`${row.email} 调整 ${points > 0 ? '+' : ''}${points} 点，现可用 ${r.available}`)
      setAmount((p) => ({ ...p, [row.id]: '' }))
      await load()
      notifyBalanceChanged()
    } catch (e) {
      setMsg(e instanceof ApiError ? `${e.message}${e.hint ? ` · ${e.hint}` : ''}` : '充值失败')
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <input
          className="field-sm !h-8 !w-56 shrink-0 !rounded-lg !text-[12px]"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          placeholder="按邮箱或昵称搜索"
        />
        <button
          onClick={() => void load()}
          className="btn-secondary !h-8 !px-3 !text-[12px]"
        >
          搜索
        </button>
        {msg && <span className="text-[11px] text-ink-dim">{msg}</span>}
      </div>

      <div className="card overflow-x-auto p-0">
        <table className="w-full text-[11px]">
          <thead>
            <tr className="border-b border-white/[0.06] text-left text-[10px] text-ink-faint">
              <th className="px-3 py-2">用户</th>
              <th className="px-3 py-2">角色</th>
              <th className="px-3 py-2 text-right">可用</th>
              <th className="px-3 py-2 text-right">冻结</th>
              <th className="px-3 py-2 text-right">累计充</th>
              <th className="px-3 py-2 text-right">累计耗</th>
              <th className="px-3 py-2 text-right">调整</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((u) => (
              <tr key={u.id} className="border-b border-white/[0.04] last:border-0">
                <td className="px-3 py-2">
                  <div className="text-ink">{u.display_name || '—'}</div>
                  <div className="font-mono text-[10px] text-ink-faint">{u.email}</div>
                </td>
                <td className="px-3 py-2">
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] ${
                      u.role === 'admin'
                        ? 'border-white/20 bg-white/[0.08] text-ink'
                        : 'border-white/10 text-ink-dim'
                    }`}
                  >
                    {u.role}
                  </span>
                </td>
                <td className="px-3 py-2 text-right font-mono text-ink">{u.points.available}</td>
                <td className="px-3 py-2 text-right font-mono text-ink-faint">
                  {u.points.frozen || '—'}
                </td>
                <td className="px-3 py-2 text-right font-mono text-ink-faint">
                  {u.points.lifetime_recharged}
                </td>
                <td className="px-3 py-2 text-right font-mono text-ink-faint">
                  {u.points.lifetime_consumed}
                </td>
                <td className="px-3 py-2">
                  <div className="flex items-center justify-end gap-1">
                    <input
                      className="field-sm !w-20 shrink-0 text-right font-mono"
                      value={amount[u.id] ?? ''}
                      onChange={(e) => setAmount((p) => ({ ...p, [u.id]: e.target.value }))}
                      placeholder="点数"
                    />
                    <button
                      onClick={() => void recharge(u)}
                      className="rounded-md bg-white px-2.5 py-1 text-[10px] font-medium text-black hover:bg-white/85"
                    >
                      入账
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function PricesTab() {
  const [rows, setRows] = useState<PriceRow[]>([])
  const [edits, setEdits] = useState<Record<string, string>>({})
  const [msg, setMsg] = useState<string | null>(null)

  const load = useCallback(async () => {
    const data = await api.get<{ items: PriceRow[] }>('/admin/prices')
    setRows(data.items)
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const save = async (row: PriceRow) => {
    const raw = edits[row.code]
    const points = Number(raw)
    if (raw === undefined || Number.isNaN(points) || points < 0) {
      setMsg('填入非负整数')
      return
    }
    try {
      await api.put(`/admin/prices/${encodeURIComponent(row.code)}`, { points })
      setMsg(`${row.code} → ${points} 点`)
      setEdits((p) => {
        const next = { ...p }
        delete next[row.code]
        return next
      })
      await load()
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : '保存失败')
    }
  }

  return (
    <div className="space-y-3">
      {msg && <div className="text-[11px] text-ink-dim">{msg}</div>}
      <div className="card overflow-x-auto p-0">
        <table className="w-full text-[11px]">
          <thead>
            <tr className="border-b border-white/[0.06] text-left text-[10px] text-ink-faint">
              <th className="px-3 py-2">档位</th>
              <th className="px-3 py-2">模型</th>
              <th className="px-3 py-2">类型</th>
              <th className="px-3 py-2">单位</th>
              <th className="px-3 py-2 text-right">单价（点）</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.code} className="border-b border-white/[0.04] last:border-0">
                <td className="px-3 py-1.5 font-mono text-[10px] text-ink-faint">{r.tier}</td>
                <td className="px-3 py-1.5">
                  <div className="text-ink">{r.model}</div>
                  <div className="font-mono text-[9px] text-ink-faint">{r.provider}</div>
                </td>
                <td className="px-3 py-1.5">
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] ${
                      r.kind === 'video'
                        ? 'border-white/20 bg-white/[0.08] text-ink'
                        : 'border-white/10 text-ink-dim'
                    }`}
                  >
                    {r.kind === 'video' ? '视频' : '图片'}
                  </span>
                </td>
                <td className="px-3 py-1.5 text-ink-dim">
                  {r.unit === 'second' ? '每秒' : '每张'}
                </td>
                <td className="px-3 py-1.5 text-right font-mono text-ink">{r.points}</td>
                <td className="px-3 py-1.5">
                  <div className="flex items-center justify-end gap-1">
                    <input
                      className="field-sm !w-20 shrink-0 text-right font-mono"
                      value={edits[r.code] ?? ''}
                      onChange={(e) => setEdits((p) => ({ ...p, [r.code]: e.target.value }))}
                      placeholder={String(r.points)}
                    />
                    <button
                      onClick={() => void save(r)}
                      className="rounded-md bg-white/[0.08] px-2.5 py-1 text-[10px] text-ink hover:bg-white/[0.14]"
                    >
                      改
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[10px] leading-relaxed text-ink-faint">
        视频按「单价 × 实际秒数」结算；供应商回报的实际时长比预估短时会自动退差额。
      </p>
    </div>
  )
}

export default function AdminPage() {
  const { user } = useAuth()
  const [tab, setTab] = useState<Tab>('providers')
  const [providers, setProviders] = useState<ProviderInfo[]>([])
  const [error, setError] = useState<string | null>(null)

  const loadProviders = useCallback(async () => {
    try {
      const data = await api.get<{ items: ProviderInfo[] }>('/admin/providers')
      setProviders(data.items)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [])

  useEffect(() => {
    if (user?.role === 'admin') void loadProviders()
  }, [user, loadProviders])

  if (user && user.role !== 'admin') {
    return (
      <div className="min-h-full">
        <AppHeader />
        <main className="mx-auto max-w-3xl px-5 py-16 text-center">
          <p className="text-sm text-ink-dim">这个页面只有管理员能进</p>
          <Link to="/" className="mt-3 inline-block text-xs text-accent hover:underline">
            ← 回项目列表
          </Link>
        </main>
      </div>
    )
  }

  const tabs: { key: Tab; label: string }[] = [
    { key: 'providers', label: '供应商密钥' },
    { key: 'skills', label: '技能' },
    { key: 'users', label: '用户与充值' },
    { key: 'prices', label: '价目表' },
  ]

  return (
    <div className="min-h-full">
      <AppHeader />
      <main className="mx-auto max-w-[1120px] px-8 py-7">
        <div className="mb-5">
          <h1 className="text-[20px] font-semibold tracking-tight text-ink">管理后台</h1>
          <p className="mt-1 text-[12px] text-ink-faint">密钥改完即时生效，不用重启服务</p>
        </div>

        <div className="mb-5 flex gap-1">
          {tabs.map((t) => (
            <button
              key={t.key}
              onClick={() => setTab(t.key)}
              className={`relative h-9 rounded-lg px-3 text-[13px] transition-colors ${
                tab === t.key
                  ? 'bg-white/[0.08] font-medium text-ink'
                  : 'text-ink-dim hover:bg-white/[0.05] hover:text-ink'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        {error && (
          <div className="mb-3 rounded-lg border border-bad/30 bg-bad/[0.08] px-3 py-2 text-[12px] text-bad">
            {error}
          </div>
        )}

        {tab === 'providers' && (
          <div className="space-y-3">
            {providers.map((p) => (
              <ProviderCard key={p.provider} info={p} onSaved={() => void loadProviders()} />
            ))}
          </div>
        )}
        {tab === 'users' && <UsersTab />}
        {tab === 'prices' && <PricesTab />}
        {tab === 'skills' && <SkillsTab />}
      </main>
    </div>
  )
}
