import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'

import Sidebar from '@/components/Sidebar'
import { AuthProvider, useAuth } from '@/features/auth/AuthContext'
import LoginPage from '@/features/auth/LoginPage'
import AdminPage from '@/features/admin/AdminPage'
import AgentPage from '@/features/agent/AgentPage'
import AssetsPage from '@/features/assets/AssetsPage'
import CanvasPage from '@/features/canvas/CanvasPage'
import DirectorPage from '@/features/director/DirectorPage'
import ProjectListPage from '@/features/projects/ProjectListPage'
import RuleCorePage from '@/features/rules/RuleCorePage'

function Splash() {
  return (
    <div className="flex min-h-full items-center justify-center">
      <div className="flex items-center gap-2 text-sm text-ink-dim">
        <span className="h-3 w-3 animate-pulse rounded-full bg-accent" />
        正在唤醒…
      </div>
    </div>
  )
}

/** 未登录一律落到登录页；登录后回跳。 */
function Guard({ children }: { children: ReactNode }) {
  const { user, booting } = useAuth()
  if (booting) return <Splash />
  if (!user) return <LoginPage />
  return <>{children}</>
}

/** 左侧栏 + 内容区。项目域（画布工作台 + 其弹窗页）全屏，不占侧栏。 */
function Shell() {
  const { pathname } = useLocation()
  const fullBleed = pathname.startsWith('/projects/')
  const showPromo = pathname === '/'

  if (fullBleed) {
    return (
      <div className="relative h-screen bg-canvas">
        <Outlet />
      </div>
    )
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-canvas">
      {showPromo && (
        <div className="flex h-9 shrink-0 items-center justify-center gap-2 border-b border-white/[0.06] bg-[linear-gradient(90deg,rgba(4,202,246,0.10),rgba(4,202,246,0.02)_45%,rgba(255,255,255,0.02))] px-4 text-[12px]">
          <span className="hidden font-mono text-[10px] text-accent/80 sm:block">V7.4.26</span>
          <span className="text-ink-dim">
            规则内核已结构化：<span className="text-ink">七道前置锁 + 机位铁律</span> 全程校验
          </span>
          <span className="text-ink-faint">·</span>
          <span className="hidden text-ink-dim md:inline">
            也可以在 WorkBuddy 对话里直接驱动
          </span>
        </div>
      )}
      <div className="flex min-h-0 flex-1">
        <Sidebar />
        <div className="min-w-0 flex-1 overflow-y-auto">
          <Outlet />
        </div>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route
            element={
              <Guard>
                <Shell />
              </Guard>
            }
          >
            <Route path="/" element={<ProjectListPage />} />
            {/* 项目只有一个页面：画布。概览与锁/剧本/资产/智能体都在画布上以弹窗打开 */}
            <Route path="/projects/:id" element={<CanvasPage />} />
            <Route path="/projects/:id/canvas" element={<CanvasPage />} />
            {/* 剧本页自带「阅读 / 编辑 / 分镜」三视图；原 /director 保留为同一个页面 */}
            <Route path="/projects/:id/script" element={<DirectorPage />} />
            <Route path="/projects/:id/director" element={<DirectorPage />} />
            <Route path="/projects/:id/assets" element={<AssetsPage />} />
            <Route path="/projects/:id/agent" element={<AgentPage />} />
            <Route path="/rule-core" element={<RuleCorePage />} />
            <Route path="/admin" element={<AdminPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  )
}
