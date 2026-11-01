import { useMemo, useState } from 'react'

import { api, ApiError } from '@/api/client'
import type { Asset } from '@/api/types'
import { generationStatusLabel, isActive } from '@/features/generation/useGeneration'
import type { useGeneration } from '@/features/generation/useGeneration'
import { subjectId } from '@/features/director/subjectImages'

function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return `${error.message}${error.hint ? `\n${error.hint}` : ''}`
  return error instanceof Error ? error.message : fallback
}

function auditionPrompt(name: string, dialogue: string, duration: number): string {
  const safeName = name.replace(/[<>\r\n]/g, '').trim() || 'the character'
  const safeDialogue = dialogue.replace(/<\/?d>/gi, '').replace(/[\r\n]+/g, ' ').trim()
  return `subject_definitions:
<Subject 1> is ${safeName} in <Picture 1>. Preserve the same facial identity, age, hairstyle, body proportions and outfit. The picture is the only visual identity source.
summary:
[reference generation] Create a ${duration}-second clean voice-and-performance audition of <Subject 1>, using <Picture 1> for identity. This clip will be reviewed for acting and its speech audio may later be used as a voice reference.
retention_analysis:
<Subject 1> from <Picture 1> is fully_preserved. Add only restrained facial performance, natural breathing and lip movement. Do not add other people, captions, scene text or identity changes.
detailed_description:
[Shot 1] A stable medium close-up of <Subject 1> against a quiet neutral interior. The character takes a small breath, focuses just off camera, then delivers exactly one line with natural human timing. Keep micro-pauses, breath texture and precise lip sync; avoid announcer cadence, synthetic TTS rhythm, exaggerated mouth movement or theatrical posing. <Subject 1> (S1) says <d>[Chinese] ${safeDialogue}</d>. After the final word, hold a natural silent reaction until the end.
overall_soundscape:
Dry close-miked dialogue from (S1), clean room tone only, no other voices, no echo, no sound effects and no background noise. Prioritize a stable voiceprint, natural breath, articulation and emotional variation.
non_diegetic_music:
none`
}

async function extractVoiceWav(videoUrl: string, name: string): Promise<File> {
  const response = await fetch(videoUrl)
  if (!response.ok) throw new Error(`样片读取失败（${response.status}）`)
  const context = new AudioContext()
  try {
    const decoded = await context.decodeAudioData((await response.arrayBuffer()).slice(0))
    const sampleRate = decoded.sampleRate
    const frameCount = Math.min(decoded.length, Math.floor(sampleRate * 15))
    if (frameCount < sampleRate * 2) throw new Error('样片对白不足 2 秒，不能作为 H3 音色参考')
    const wav = new ArrayBuffer(44 + frameCount * 2)
    const view = new DataView(wav)
    const text = (offset: number, value: string) => {
      for (let index = 0; index < value.length; index += 1) view.setUint8(offset + index, value.charCodeAt(index))
    }
    text(0, 'RIFF'); view.setUint32(4, 36 + frameCount * 2, true); text(8, 'WAVE')
    text(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true)
    view.setUint16(22, 1, true); view.setUint32(24, sampleRate, true); view.setUint32(28, sampleRate * 2, true)
    view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, 'data')
    view.setUint32(40, frameCount * 2, true)
    const channels = Array.from({ length: decoded.numberOfChannels }, (_, index) => decoded.getChannelData(index))
    for (let frame = 0; frame < frameCount; frame += 1) {
      let sample = channels.reduce((sum, channel) => sum + (channel[frame] ?? 0), 0) / channels.length
      sample = Math.max(-1, Math.min(1, sample))
      view.setInt16(44 + frame * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true)
    }
    return new File([wav], `${name}音色样片.wav`, { type: 'audio/wav' })
  } finally {
    await context.close()
  }
}

export default function CharacterVoiceControl({
  projectId,
  name,
  anchor,
  visualAsset,
  voiceAssets,
  sampleLine,
  gen,
  onChanged,
}: {
  projectId: string
  name: string
  anchor: string
  visualAsset?: Asset
  voiceAssets: Asset[]
  sampleLine: string
  gen: ReturnType<typeof useGeneration>
  onChanged: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const sid = subjectId('character', name)
  const assigned = useMemo(
    () => voiceAssets.find((asset) => asset.role === 'voice' && (asset.target_id === sid || asset.anchor_code === anchor)),
    [anchor, sid, voiceAssets],
  )
  const task = gen.tasks.find((item) => item.kind === 'video' && item.target_kind === 'voice_audition' && item.target_id === sid)
  const running = isActive(task)
  const submitting = !!gen.busy[`voice-audition-${sid}`]
  const auditionUrl = task?.status === 'succeeded' ? task.asset_url : null

  const clearBindings = async (keep = '') => {
    for (const asset of voiceAssets.filter((item) => item.id !== keep && item.role === 'voice' && (item.target_id === sid || item.anchor_code === anchor))) {
      await api.patch(`/assets/${asset.id}/target`, { target_kind: '', target_id: '', role: 'voice', anchor_code: '' })
    }
  }

  const bind = async (assetId: string) => {
    setBusy(true); setError(null)
    try {
      await clearBindings(assetId)
      if (assetId) await api.patch(`/assets/${assetId}/target`, { target_kind: 'character_voice', target_id: sid, role: 'voice', anchor_code: anchor })
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}音色绑定失败`)) } finally { setBusy(false) }
  }

  const upload = async (file?: File) => {
    if (!file) return
    setBusy(true); setError(null)
    try {
      await clearBindings()
      const form = new FormData()
      form.append('file', file); form.append('role', 'voice'); form.append('name', `${name}音色 · ${file.name}`)
      form.append('anchor_code', anchor); form.append('target_kind', 'character_voice'); form.append('target_id', sid)
      await api.upload<Asset>(`/projects/${projectId}/assets/upload`, form)
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}音色上传失败`)) } finally { setBusy(false) }
  }

  const generate = async () => {
    if (!visualAsset?.id) { setError('请先生成角色设定图'); return }
    const durations = gen.currentVideoModel?.durations ?? []
    const duration = durations.includes(8) ? 8 : durations.find((value) => value >= 6 && value <= 10) ?? durations[0] ?? 8
    const resolutions = gen.currentVideoModel?.resolutions ?? []
    const ok = await gen.submitVideo({
      prompt: auditionPrompt(name, sampleLine, duration), targetKind: 'voice_audition', targetId: sid,
      resolution: resolutions.includes('480P') ? '480P' : resolutions[0] || '480P', duration, ratio: '9:16',
      referenceAssetIds: [visualAsset.id], force: Boolean(task),
    }, `voice-audition-${sid}`)
    if (!ok) setError('音色样片提交失败，请查看运行日志')
  }

  const adopt = async () => {
    if (!auditionUrl) return
    setBusy(true); setError(null)
    try {
      const file = await extractVoiceWav(auditionUrl, name)
      await clearBindings()
      const form = new FormData()
      form.append('file', file); form.append('role', 'voice'); form.append('name', `${name}音色 · 人物样片`)
      form.append('anchor_code', anchor); form.append('target_kind', 'character_voice'); form.append('target_id', sid)
      await api.upload<Asset>(`/projects/${projectId}/assets/upload`, form)
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}样片音轨提取失败`)) } finally { setBusy(false) }
  }

  return (
    <div className="mt-2 rounded-lg border border-border-soft bg-canvas/55 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-medium text-ink">人物音色</span>
        <span className={`tag ${assigned ? 'text-ok' : 'text-warn'}`}>{assigned ? '已锁定' : '待配置'}</span>
        <select className="field-sm min-w-[130px] flex-1 text-[10px]" value={assigned?.id || ''} disabled={busy} onChange={(event) => void bind(event.target.value)}>
          <option value="">未绑定音色</option>
          {voiceAssets.filter((asset) => asset.role === 'voice').map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
        </select>
        <label className="cursor-pointer rounded border border-border px-2 py-1 text-[10px] text-ink-dim hover:text-accent">
          {busy ? '处理中…' : '上传音频'}
          <input type="file" accept="audio/mpeg,audio/wav,audio/mp4,.mp3,.wav,.m4a" className="hidden" disabled={busy} onChange={(event) => { void upload(event.target.files?.[0]); event.currentTarget.value = '' }} />
        </label>
      </div>
      {assigned?.url && <audio src={assigned.url} controls preload="metadata" className="mt-2 h-7 w-full" />}
      <div className="mt-2 border-t border-border-soft pt-2">
        <p className="truncate text-[10px] text-ink-faint" title={sampleLine}>试音台词：{sampleLine}</p>
        {auditionUrl && <video src={auditionUrl} controls preload="metadata" className="mt-2 max-h-52 w-full rounded bg-black object-contain" />}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button type="button" className="rounded border border-border px-2 py-1 text-[10px] text-ink-dim hover:text-accent disabled:opacity-50" disabled={!visualAsset?.id || running || submitting} onClick={() => void generate()}>
            {submitting ? '样片提交中…' : running ? `${generationStatusLabel(task)} ${task?.progress ?? 0}%` : auditionUrl ? '重新生成试音视频' : '生成 8 秒试音视频'}
          </button>
          {auditionUrl && <button type="button" className="rounded bg-accent/15 px-2 py-1 text-[10px] font-medium text-accent hover:bg-accent/25 disabled:opacity-50" disabled={busy} onClick={() => void adopt()}>{busy ? '提取音轨中…' : '采用此音色'}</button>}
          {!visualAsset?.id && <span className="text-[9px] text-warn">先生成角色设定图</span>}
        </div>
        <p className="mt-1.5 text-[9px] leading-relaxed text-ink-faint">用角色设定图生成带表演短视频，试听满意后提取音轨；后续所有台词镜头自动复用。</p>
      </div>
      {error && <p className="mt-2 whitespace-pre-line text-[10px] text-bad">{error}</p>}
    </div>
  )
}
