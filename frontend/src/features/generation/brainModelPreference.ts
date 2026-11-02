export const BRAIN_MODEL_CHANGED_EVENT = 'aidrama:brain-model-changed'

export type BrainModelChangedDetail = {
  projectId: string
  model: string
  source: 'generation' | 'agent'
}

export function brainModelPreferenceKey(projectId: string): string {
  return `aidrama:llm-model:${projectId}`
}

export function readBrainModelPreference(projectId: string): string {
  if (!projectId) return ''
  return window.localStorage.getItem(brainModelPreferenceKey(projectId)) || ''
}

/**
 * 项目只保留一份“大脑模型”偏好。自定义事件负责同步同一页面里的剧本工作台和智能体，
 * localStorage 负责刷新后继续沿用。
 */
export function saveBrainModelPreference(
  projectId: string,
  model: string,
  source: BrainModelChangedDetail['source'],
): void {
  if (!projectId || !model) return
  window.localStorage.setItem(brainModelPreferenceKey(projectId), model)
  window.dispatchEvent(
    new CustomEvent<BrainModelChangedDetail>(BRAIN_MODEL_CHANGED_EVENT, {
      detail: { projectId, model, source },
    }),
  )
}
