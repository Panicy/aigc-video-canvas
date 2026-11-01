import { useState, type FormEvent } from 'react'

import { ApiError } from '@/api/client'
import { useAuth } from '@/features/auth/AuthContext'

type Mode = 'login' | 'register'

export default function LoginPage() {
  const { login, register } = useAuth()
  const [mode, setMode] = useState<Mode>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [hint, setHint] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    setHint(null)
    setBusy(true)
    try {
      if (mode === 'login') await login(email, password)
      else await register(email, password, displayName)
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message)
        setHint(err.hint ?? null)
      } else {
        setError('网络异常，请确认后端已启动')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="relative flex min-h-full items-center justify-center overflow-hidden bg-canvas px-4 py-10">
      {/* 氛围光 + 点阵，贴近 liblib 的克制暗场 */}
      <div className="pointer-events-none absolute inset-0">
        <div className="absolute left-1/2 top-[-18%] h-[420px] w-[720px] -translate-x-1/2 rounded-full bg-[radial-gradient(closest-side,rgba(4,202,246,0.16),transparent)] blur-2xl" />
        <div className="dot-grid absolute inset-0 opacity-[0.35]" />
        <div className="absolute inset-0 bg-gradient-to-b from-transparent via-transparent to-canvas" />
      </div>

      <div className="relative w-full max-w-[380px]">
        <div className="mb-7 text-center">
          <div className="mx-auto mb-4 flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-[#04caf6] to-[#0b7bd6] text-[16px] font-semibold text-black">
            漫
          </div>
          <h1 className="text-[20px] font-semibold tracking-tight">漫剧工坊</h1>
          <p className="mt-1 text-[12px] text-ink-dim">剧本 · 分镜 · 机位 · 出图出片，一条链路</p>
        </div>

        <form onSubmit={submit} className="card p-5">
          <div className="mb-4 flex rounded-lg bg-white/[0.05] p-1 text-[13px]">
            {(['login', 'register'] as Mode[]).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => {
                  setMode(m)
                  setError(null)
                  setHint(null)
                }}
                className={`flex-1 rounded-md py-1.5 transition-colors ${
                  mode === m
                    ? 'bg-white text-black font-medium'
                    : 'text-ink-dim hover:text-ink'
                }`}
              >
                {m === 'login' ? '登录' : '注册'}
              </button>
            ))}
          </div>

          <label className="block">
            <span className="mb-1.5 block text-[12px] text-ink-dim">
              {mode === 'login' ? '账号 / 邮箱' : '邮箱'}
            </span>
            <input
              className="field"
              type={mode === 'login' ? 'text' : 'email'}
              required
              autoComplete="username"
              placeholder={mode === 'login' ? 'admin' : 'you@example.com'}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>

          {mode === 'register' && (
            <label className="mt-3 block">
              <span className="mb-1.5 block text-[12px] text-ink-dim">昵称</span>
              <input
                className="field"
                type="text"
                placeholder="松塔"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
              />
            </label>
          )}

          <label className="mt-3 block">
            <span className="mb-1.5 block text-[12px] text-ink-dim">密码</span>
            <input
              className="field"
              type="password"
              required
              minLength={mode === 'register' ? 8 : 1}
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              placeholder={mode === 'register' ? '至少 8 位，含字母和数字' : '••••••••'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>

          {error && (
            <div className="mt-3 rounded-lg border border-bad/30 bg-bad/[0.1] px-3 py-2 text-[12px] text-bad">
              {error}
              {hint && <div className="mt-1 text-ink-dim">{hint}</div>}
            </div>
          )}

          <button className="btn-primary mt-4 h-9 w-full" type="submit" disabled={busy}>
            {busy ? '处理中…' : mode === 'login' ? '登录' : '创建账号'}
          </button>
        </form>

        <p className="mt-5 text-center text-[11px] leading-relaxed text-ink-faint">
          规则内核：short-drama-director V7.4.26 · 七道前置锁
        </p>
      </div>
    </div>
  )
}
