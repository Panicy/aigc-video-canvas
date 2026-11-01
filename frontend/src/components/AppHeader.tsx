import { Link, useNavigate } from 'react-router-dom'

import { useAuth } from '@/features/auth/AuthContext'
import { useBalance } from '@/features/billing/useBalance'

export default function AppHeader({ back }: { back?: { to: string; label: string } }) {
  const { user, logout } = useAuth()
  const { balance } = useBalance()
  const navigate = useNavigate()

  const handleLogout = async () => {
    await logout()
    navigate('/', { replace: true })
  }

  return (
    <header className="sticky top-0 z-20 flex h-16 shrink-0 items-center gap-2 border-b border-border-soft bg-canvas/80 px-6 backdrop-blur-xl">
      {back && (
        <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
          <Link
            to={back.to}
            className="flex h-7 items-center gap-1 rounded-md px-1.5 text-ink-dim transition-colors hover:bg-white/[0.06] hover:text-ink"
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="h-4 w-4"
            >
              <path d="M14 6l-6 6 6 6" />
            </svg>
            返回
          </Link>
          <span className="text-ink-faint">/</span>
          <span className="truncate text-ink-dim">{back.label}</span>
        </div>
      )}

      <div className="ml-auto flex items-center gap-2.5">
        <div
          className="hidden items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.05] px-3 py-1 text-[12px] text-ink-dim sm:flex"
          title={
            balance
              ? `可用 ${balance.available} · 冻结 ${balance.frozen} · 累计消耗 ${balance.lifetime_consumed}`
              : '积分'
          }
        >
          <span className="h-1.5 w-1.5 rounded-full bg-accent" />
          <span>积分</span>
          <span className="font-mono text-ink">
            {balance ? balance.available.toLocaleString() : '—'}
          </span>
          {balance && balance.frozen > 0 && (
            <span className="font-mono text-[10px] text-warn">+{balance.frozen}</span>
          )}
        </div>

        {user?.role === 'admin' && (
          <Link
            to="/admin"
            className="hidden h-8 items-center rounded-lg border border-white/10 px-2.5 text-[12px] text-ink-dim transition-colors hover:border-white/20 hover:text-ink sm:flex"
          >
            后台
          </Link>
        )}

        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-full border border-white/10 bg-gradient-to-br from-white/15 to-white/[0.04] text-[12px] font-medium">
            {(user?.display_name || user?.email || '?').slice(0, 1).toUpperCase()}
          </div>
          <div className="hidden leading-tight sm:block">
            <div className="text-[12px] text-ink">{user?.display_name || user?.email}</div>
            <div className="text-[10px] text-ink-faint">
              {user?.role === 'admin' ? '管理员' : '创作者'}
            </div>
          </div>
        </div>

        <button onClick={() => void handleLogout()} className="btn-ghost">
          退出
        </button>
      </div>
    </header>
  )
}
