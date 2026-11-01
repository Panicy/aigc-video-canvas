/** 资产库：统一查看 / 上传 / 归类项目里的图、视频、音频。 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'

import { ApiError, api } from '@/api/client'
import type { Asset, AssetRole, Project, StorageState } from '@/api/types'
import AppHeader from '@/components/AppHeader'

const ROLE_LABEL: Record<AssetRole, string> = {
  character: '角色',
  scene: '场景',
  prop: '道具',
  keyframe: '分镜图',
  segment_video: '段视频',
  voice_audition: '音色样片',
  bgm: '配乐',
  voice: '角色音色',
  dialogue: '分段对白',
  other: '其他',
}

const KIND_TABS = [
  { key: '', label: '全部' },
  { key: 'image', label: '图片' },
  { key: 'video', label: '视频' },
  { key: 'audio', label: '音频' },
] as const

function humanBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

export default function AssetsPage({ projectId: projectIdProp }: { projectId?: string } = {}) {
  // 资产严格按项目隔离：嵌入画布抽屉时由父级显式传入 projectId，避免依赖路由上下文
  const { id: routeProjectId = '' } = useParams()
  const projectId = projectIdProp || routeProjectId
  const [project, setProject] = useState<Project | null>(null)
  const [assets, setAssets] = useState<Asset[]>([])
  const [storage, setStorage] = useState<StorageState | null>(null)
  const [kind, setKind] = useState<string>('')
  const [role, setRole] = useState<string>('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(0)
  const [preview, setPreview] = useState<Asset | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
  const [uploadRole, setUploadRole] = useState<AssetRole>('other')

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams()
      if (kind) qs.set('kind', kind)
      if (role) qs.set('role', role)
      qs.set('limit', '200')
      const [list, st] = await Promise.all([
        api.get<{ items: Asset[] }>(`/projects/${projectId}/assets?${qs.toString()}`),
        api.get<StorageState>(`/projects/${projectId}/storage`),
      ])
      setAssets(list.items)
      setStorage(st)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [projectId, kind, role])

  useEffect(() => {
    void api.get<Project>(`/projects/${projectId}`).then(setProject).catch(() => undefined)
  }, [projectId])

  useEffect(() => {
    void load()
  }, [load])

  // 切项目瞬间先清空上一部剧的资产，避免闪现别的项目的内容
  useEffect(() => {
    setAssets([])
    setStorage(null)
    setProject(null)
    setError(null)
    setPreview(null)
    setKind('')
    setRole('')
    setLoading(true)
  }, [projectId])

  const onFiles = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    setError(null)
    const arr = Array.from(files)
    setUploading(arr.length)
    for (const f of arr) {
      const form = new FormData()
      form.append('file', f)
      form.append('role', uploadRole)
      form.append('name', f.name)
      try {
        await api.upload<Asset>(`/projects/${projectId}/assets/upload`, form)
      } catch (e) {
        setError(
          e instanceof ApiError ? `${f.name}：${e.message}${e.hint ? ` · ${e.hint}` : ''}` : `${f.name} 上传失败`,
        )
        break
      } finally {
        setUploading((n) => n - 1)
      }
    }
    await load()
    if (fileInput.current) fileInput.current.value = ''
  }

  const remove = async (asset: Asset) => {
    if (!window.confirm(`删除「${asset.name}」？文件会先标记删除，稍后统一回收。`)) return
    try {
      await api.delete(`/assets/${asset.id}`)
      setAssets((p) => p.filter((a) => a.id !== asset.id))
      setPreview(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '删除失败')
    }
  }

  const roleCounts = useMemo(() => {
    const map: Record<string, number> = {}
    for (const a of assets) map[a.role] = (map[a.role] ?? 0) + 1
    return map
  }, [assets])

  const usedPct = storage ? Math.min(100, (storage.used_bytes / Math.max(1, storage.quota_bytes)) * 100) : 0

  return (
    <div className="min-h-full">
      <AppHeader />
      <main className="mx-auto max-w-[1400px] px-8 py-7">
        <div className="mb-5 flex flex-wrap items-center gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-[20px] font-semibold tracking-tight text-ink">资产库</h1>
              <span className="rounded bg-white/[0.06] px-1.5 py-0.5 text-[10px] text-ink-faint">
                仅当前项目
              </span>
              {project && <span className="tag">{project.name}</span>}
            </div>
            <p className="mt-1 text-[12px] text-ink-faint">
              角色设定、分镜图、视频片段与音频，都归到这部剧下
            </p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <select
              className="field-sm !h-9 !w-28 shrink-0 !rounded-lg !text-[12px]"
              value={uploadRole}
              onChange={(e) => setUploadRole(e.target.value as AssetRole)}
              title="上传后归到哪一类"
            >
              {(Object.keys(ROLE_LABEL) as AssetRole[]).map((r) => (
                <option key={r} value={r}>
                  {ROLE_LABEL[r]}
                </option>
              ))}
            </select>
            <button
              onClick={() => fileInput.current?.click()}
              disabled={uploading > 0}
              className="btn-primary disabled:opacity-50"
            >
              {uploading > 0 ? `上传中 ${uploading}…` : '+ 上传素材'}
            </button>
            <input
              ref={fileInput}
              type="file"
              multiple
              accept="image/*,video/*,audio/*,.txt"
              className="hidden"
              onChange={(e) => void onFiles(e.target.files)}
            />
          </div>
        </div>

        {storage && (
          <div className="mb-5">
            <div className="mb-1.5 flex items-center justify-between text-[11px] text-ink-faint">
              <span>
                {storage.project_assets} 个资产 · {humanBytes(storage.project_bytes)}
              </span>
              <span>
                存储 {humanBytes(storage.used_bytes)} / {humanBytes(storage.quota_bytes)}
              </span>
            </div>
            <div className="h-1 overflow-hidden rounded-full bg-white/[0.07]">
              <div
                className={`h-full rounded-full ${usedPct > 85 ? 'bg-bad' : usedPct > 60 ? 'bg-warn' : 'bg-accent'}`}
                style={{ width: `${Math.max(1, usedPct)}%` }}
              />
            </div>
          </div>
        )}

        <div className="mb-4 flex flex-wrap items-center gap-2">
          <div className="flex gap-1.5">
            {KIND_TABS.map((t) => (
              <button
                key={t.key}
                onClick={() => setKind(t.key)}
                className={`pill ${kind === t.key ? 'pill-active' : ''}`}
              >
                {t.label}
              </button>
            ))}
          </div>
          <select
            className="field-sm !h-7 !w-28 shrink-0 !rounded-full !px-3 !text-[12px]"
            value={role}
            onChange={(e) => setRole(e.target.value)}
          >
            <option value="">全部角色</option>
            {(Object.keys(ROLE_LABEL) as AssetRole[]).map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
                {roleCounts[r] ? ` (${roleCounts[r]})` : ''}
              </option>
            ))}
          </select>
          <button onClick={() => void load()} className="pill">
            刷新
          </button>
        </div>

        {error && (
          <div className="mb-3 rounded border border-bad/40 bg-bad/10 px-2.5 py-1.5 text-[11px] text-bad">
            {error}
          </div>
        )}

        {loading && <div className="card p-8 text-center text-sm text-ink-dim">加载中…</div>}

        {!loading && assets.length === 0 && (
          <div className="card p-10 text-center">
            <p className="text-sm text-ink-dim">这里还空着</p>
            <p className="mt-1 text-xs text-ink-faint">
              上传角色设定图、场景参考图，或者去剧本页点「出图」生成分镜图
            </p>
          </div>
        )}

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {assets.map((a) => (
            <button
              key={a.id}
              onClick={() => setPreview(a)}
              className="group text-left"
            >
              <div className="relative aspect-[4/3] overflow-hidden rounded-xl border border-white/[0.06] bg-gradient-to-br from-[#1f1f1f] to-[#161616]">
                {a.kind === 'image' && (a.thumb_url || a.url) ? (
                  <img
                    src={a.thumb_url ?? a.url ?? ''}
                    alt={a.name}
                    className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]"
                  />
                ) : (
                  <div className="flex h-full items-center justify-center text-2xl text-ink-faint">
                    {a.kind === 'video' ? '▶' : a.kind === 'audio' ? '♪' : 'T'}
                  </div>
                )}
                <span className="absolute left-1.5 top-1.5 rounded-md bg-black/60 px-1.5 py-0.5 text-[9px] text-white/85 backdrop-blur">
                  {ROLE_LABEL[a.role]}
                </span>
                {a.source === 'generated' && (
                  <span className="absolute right-1.5 top-1.5 rounded-md bg-white/85 px-1.5 py-0.5 text-[9px] font-medium text-black">
                    AI
                  </span>
                )}
              </div>
              <div className="mt-1.5 px-0.5">
                <div className="truncate text-[11px] text-ink" title={a.name}>
                  {a.name || '(未命名)'}
                </div>
                <div className="mt-0.5 flex items-center gap-1.5 text-[9px] text-ink-faint">
                  {a.anchor_code && <span className="font-mono text-accent/80">{a.anchor_code}</span>}
                  <span>{humanBytes(a.bytes)}</span>
                  {a.width && a.height && <span>{a.width}×{a.height}</span>}
                </div>
              </div>
            </button>
          ))}
        </div>
      </main>

      {preview && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-6"
          onClick={() => setPreview(null)}
          role="presentation"
        >
          <div
            className="flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-border bg-canvas"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
          >
            <div className="flex items-center justify-between border-b border-border px-3 py-2">
              <span className="truncate text-xs text-ink">{preview.name || '(未命名)'}</span>
              <button
                onClick={() => setPreview(null)}
                className="rounded px-1.5 text-ink-faint hover:bg-surface-2 hover:text-ink"
              >
                ✕
              </button>
            </div>

            <div className="flex min-h-0 flex-1 items-center justify-center bg-black/40 p-3">
              {preview.kind === 'image' && preview.url ? (
                <img src={preview.url} alt={preview.name} className="max-h-[70vh] max-w-full object-contain" />
              ) : preview.kind === 'video' && preview.url ? (
                <video src={preview.url} controls className="max-h-[70vh] max-w-full" />
              ) : preview.kind === 'audio' && preview.url ? (
                <audio src={preview.url} controls className="w-full" />
              ) : (
                <span className="p-10 text-xs text-ink-faint">该类型不支持预览</span>
              )}
            </div>

            <div className="flex items-center gap-3 border-t border-border px-3 py-2 text-[10px] text-ink-faint">
              <span className="font-mono">{preview.id}</span>
              <span>{ROLE_LABEL[preview.role]}</span>
              <span>{humanBytes(preview.bytes)}</span>
              {preview.anchor_code && <span className="text-accent/80">{preview.anchor_code}</span>}
              <button
                onClick={() => void remove(preview)}
                className="ml-auto rounded border border-bad/40 px-2 py-1 text-bad hover:bg-bad/10"
              >
                删除
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
