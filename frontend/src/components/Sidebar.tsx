import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'

import { api } from '@/api/client'
import type { Project } from '@/api/types'
import { useAuth } from '@/features/auth/AuthContext'

/** 与 liblib 一致的 1.5px 线性图标 */
function Icon({ name, className = 'h-4 w-4' }: { name: string; className?: string }) {
  const paths: Record<string, string> = {
    home: 'M3 10.2 12 3l9 7.2M5.5 8.6V20h13V8.6',
    folder: 'M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2.5h9A1.5 1.5 0 0 1 21 10v7.5A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5Z',
    board: 'M4 5h16v11H4zM9 20h6M12 16v4',
    image: 'M4 5h16v14H4zM4 15l4.5-4.5 4 4L16 11l4 4',
    clapper:
      'M4 9.5h16V18a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18V9.5ZM4 9.5 6.2 5.4l2.9.8M12.7 5.7l2.9.8M18.4 6.5 16.8 9.4',
    grid: 'M4 4h6.5v6.5H4zM13.5 4H20v6.5h-6.5zM4 13.5h6.5V20H4zM13.5 13.5H20V20h-6.5z',
    chat:
      'M20 11.8c0 3.6-3.6 6.4-8 6.4-1 0-2-.1-2.9-.4L5 19.5l1.1-3.1A6.1 6.1 0 0 1 4 11.8C4 8.2 7.6 5.4 12 5.4s8 2.8 8 6.4Z',
    bolt: 'M13 2 4.5 13.5H11l-1 8.5L19.5 10H13V2Z',
    gear: 'M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4ZM19.4 12a7.4 7.4 0 0 0-.1-1.2l1.9-1.4-2-3.4-2.2.9a7.5 7.5 0 0 0-2-1.2L14.6 3H9.4l-.4 2.3a7.5 7.5 0 0 0-2 1.2l-2.2-.9-2 3.4 1.9 1.4a7.4 7.4 0 0 0 0 2.4L2.8 15.4l2 3.4 2.2-.9a7.5 7.5 0 0 0 2 1.2l.4 2.3h5.2l.4-2.3a7.5 7.5 0 0 0 2-1.2l2.2.9 2-3.4-1.9-1.4c.04-.4.06-.8.06-1.2Z',
    plus: 'M12 5v14M5 12h14',
    clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM12 7.5V12l3 2',
    shield:
      'M12 3l7 3v5c0 4.4-3 8.2-7 10-4-1.8-7-5.6-7-10V6l7-3ZM9 12l2 2 4-4',
  }
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden
    >
      <path d={paths[name] ?? paths.home} />
    </svg>
  )
}

function NavItem({
  to,
  icon,
  label,
  active,
  trailing,
}: {
  to: string
  icon: string
  label: string
  active: boolean
  trailing?: string
}) {
  return (
    <Link
      to={to}
      className={`flex h-7 items-center gap-2 rounded-md px-2 text-[12.5px] transition-colors ${
        active
          ? 'bg-white/[0.08] font-medium text-ink'
          : 'text-ink-dim hover:bg-white/[0.06] hover:text-ink'
      }`}
    >
      <Icon name={icon} className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{label}</span>
      {trailing && (
        <span className="ml-auto rounded bg-white/10 px-1 py-px text-[9px] text-ink-dim">
          {trailing}
        </span>
      )}
    </Link>
  )
}

function Group({ title }: { title: string }) {
  return (
    <div className="mb-0.5 mt-4 px-2 text-[10px] text-ink-faint">{title}</div>
  )
}

export default function Sidebar() {
  const { user } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const [projects, setProjects] = useState<Project[]>([])

  useEffect(() => {
    let alive = true
    api
      .get<{ items: Project[] }>('/projects')
      .then((d) => {
        if (alive) setProjects(d.items.slice(0, 5))
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [location.pathname])

  const onProjects = location.pathname === '/'
  const projectId = location.pathname.match(/^\/projects\/([^/]+)/)?.[1]
  const recent = projects.filter((p) => p.id !== projectId)

  return (
    <aside className="flex h-full w-44 shrink-0 flex-col overflow-hidden border-r border-border-soft bg-[#121212]">
      {/* 品牌 */}
      <Link to="/" className="flex h-12 shrink-0 items-center gap-2 px-3">
        <span className="flex h-6 w-6 items-center justify-center rounded-md bg-gradient-to-br from-[#04caf6] to-[#0b7bd6] text-[12px] font-semibold text-black">
          漫
        </span>
        <span className="text-[13.5px] font-semibold tracking-tight">漫剧工坊</span>
        <span className="rounded bg-white/10 px-1 py-px text-[9px] text-ink-dim">v0.1</span>
      </Link>

      <nav className="flex-1 overflow-y-auto px-1.5 pb-3">
        {/* 项目域全屏（画布工作台，不带侧栏）；此菜单只在全局页出现 */}
        <NavItem to="/" icon="home" label="首页" active={onProjects} />
        <NavItem to="/?new=1" icon="plus" label="新建项目" active={false} />

        {recent.length > 0 && (
          <>
            <Group title="最近项目" />
            {recent.map((p) => (
              <button
                key={p.id}
                onClick={() => navigate(`/projects/${p.id}/canvas`)}
                className="flex h-7 w-full items-center gap-2 rounded-md px-2 text-left text-[12.5px] text-ink-dim transition-colors hover:bg-white/[0.06] hover:text-ink"
              >
                <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-white/25" />
                <span className="truncate">{p.name}</span>
              </button>
            ))}
          </>
        )}

        <div className="mx-2 my-3 border-t border-white/[0.06]" />
        <NavItem
          to="/rule-core"
          icon="shield"
          label="规则内核"
          active={location.pathname === '/rule-core'}
        />
        {user?.role === 'admin' && (
          <NavItem to="/admin" icon="gear" label="后台设置" active={location.pathname === '/admin'} />
        )}
      </nav>

      {/* 底部：仅版本记录（积分/会员在顶栏，与 liblib 一致） */}
      <div className="shrink-0 border-t border-border-soft px-3 py-2.5">
        <div className="flex items-center gap-1.5 text-[11px] text-ink-faint">
          <Icon name="clock" className="h-3.5 w-3.5" />
          <span>版本更新记录</span>
          <span className="ml-auto rounded bg-white/10 px-1 py-px text-[9px] text-ink-dim">v0.1.0</span>
        </div>
      </div>
    </aside>
  )
}
