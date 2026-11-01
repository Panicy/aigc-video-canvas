import { api } from '@/api/client'
import type { FullParseResult } from '@/api/types'

/**
 * 全本解析草稿的本地缓存 + 批量建集。
 *
 * 流程：粘贴全文 → 解析预览 → 「先建前 3 集试读」→ 阅读页滚读 →
 * 满意了回来看板点「生成完整剧本」续写剩余集。草稿不落库，
 * 靠 localStorage 在「导入面板 ↔ 阅读页」之间传递。
 */

const draftKey = (projectId: string) => `aidrama.parse-draft.${projectId}`

export type ParseDraft = {
  /** 剧名（用户可能在预览里改过） */
  title: string
  /** 全剧梗概 */
  logline: string
  /** 目标时长（秒） */
  targetS: number
  /** 道具勾选态：name → 是否落库 */
  propPicked: Record<string, boolean>
  /** 已创建的集号（草稿内 episode_no，从 1 连续编） */
  createdNos: number[]
  /** 建草稿时项目已有的集数（草稿第 1 集落成第 base+1 集） */
  base: number
  /** 逐集草稿（full_to_dict 的 episodes 段） */
  episodes: FullParseResult['episodes']
  /** 全剧汇总 cast（预览里补录过 desc 的） */
  cast: FullParseResult['cast']
  savedAt: number
}

export function loadDraft(projectId: string): ParseDraft | null {
  try {
    const raw = localStorage.getItem(draftKey(projectId))
    if (!raw) return null
    const d = JSON.parse(raw) as ParseDraft
    if (!d?.episodes?.length) return null
    return d
  } catch {
    return null
  }
}

export function saveDraft(projectId: string, draft: ParseDraft): void {
  try {
    localStorage.setItem(draftKey(projectId), JSON.stringify(draft))
  } catch {
    /* 隐私模式/超额：续写条不显示而已，不影响已建集 */
  }
}

export function clearDraft(projectId: string): void {
  try {
    localStorage.removeItem(draftKey(projectId))
  } catch {
    /* ignore */
  }
}

/** 把草稿里 [from, to] 集（含）组装成 from-parse-batch 的 payload。
 *  offset：项目已有集数（草稿第 1 集落成第 offset+1 集）。 */
export function buildBatch(
  draft: ParseDraft,
  from: number,
  to: number,
  offset = 0
): { episodes: Record<string, unknown>[] } {
  const castDesc = new Map(draft.cast.map((c) => [c.name, c.desc || '']))
  const episodes = draft.episodes
    .filter((e) => e.episode_no >= from && e.episode_no <= to)
    .map((e) => ({
      episode_no: offset + e.episode_no,
      logline: e.logline || '',
      parsed: {
        title: e.title,
        cast: e.cast.map((c) => ({ ...c, desc: c.desc || castDesc.get(c.name) || '' })),
        props: e.props.map((p) => ({
          ...p,
          confirmed: draft.propPicked[p.name] ?? p.confidence === 'high',
        })),
        scenes: e.scenes,
      },
    }))
  return { episodes }
}

export type BatchResult = {
  created: number
  total: number
  items: { ok: boolean; episode_no: number; error?: string }[]
}

/** 批量创建草稿 [from, to] 集（offset=项目已有集数）；返回新建的集号与失败信息。 */
export async function createEpisodesRange(
  projectId: string,
  draft: ParseDraft,
  from: number,
  to: number,
  offset = 0
): Promise<{ okNos: number[]; failed: string[] }> {
  const payload = buildBatch(draft, from, to, offset)
  const r = await api.post<BatchResult>(
    `/projects/${projectId}/episodes/from-parse-batch`,
    { ...payload, target_duration_s: draft.targetS }
  )
  const okNos = r.items.filter((i) => i.ok).map((i) => i.episode_no)
  const failed = r.items.filter((i) => !i.ok).map((i) => `第 ${i.episode_no} 集：${i.error}`)
  return { okNos, failed }
}
