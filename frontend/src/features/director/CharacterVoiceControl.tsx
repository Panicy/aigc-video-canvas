import { useEffect, useMemo, useState } from 'react'

import { api, ApiError } from '@/api/client'
import type { Asset } from '@/api/types'
import { generationStatusLabel, isActive } from '@/features/generation/useGeneration'
import type { useGeneration } from '@/features/generation/useGeneration'
import { subjectId } from '@/features/director/subjectImages'

function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) return `${error.message}${error.hint ? `\n${error.hint}` : ''}`
  return error instanceof Error ? error.message : fallback
}

export type VoiceGender = 'female' | 'male' | 'neutral'

const AGE_LABELS: Record<string, string> = {
  teenage: '少年',
  'young adult': '青年',
  adult: '成年',
  'middle-aged': '中年',
  elderly: '老年',
}

type VoiceTrait = { prompt: string; label: string }

function voiceFingerprint(name: string, gender: VoiceGender, tone: string): {
  code: string
  prompt: string
  label: string
} {
  const code = subjectId('character', name).slice(0, 6)
  const seed = [...code].reduce((sum, char) => sum + char.charCodeAt(0), 0)
  const choose = (items: VoiceTrait[], offset: number) => items[(seed + offset) % items.length]
  const pitchOptions: Record<VoiceGender, VoiceTrait[]> = {
    female: [
      { prompt: 'a medium-low female pitch', label: '中低女声' },
      { prompt: 'a centered medium female pitch', label: '中音女声' },
      { prompt: 'a lightly raised but non-childlike female pitch', label: '偏高女声' },
    ],
    male: [
      { prompt: 'a low male pitch without forced bass', label: '低男声' },
      { prompt: 'a medium-low male pitch', label: '中低男声' },
      { prompt: 'a centered medium male pitch', label: '中音男声' },
    ],
    neutral: [
      { prompt: 'a medium-low pitch matching the visible identity', label: '中低音' },
      { prompt: 'a centered medium pitch matching the visible identity', label: '中音' },
      { prompt: 'a lightly raised pitch matching the visible identity', label: '偏高音' },
    ],
  }
  const resonance = choose([
    { prompt: 'chest-forward resonance with restrained weight', label: '胸腔共鸣' },
    { prompt: 'balanced oral resonance with a close, intimate presence', label: '口腔共鸣' },
    { prompt: 'slightly rear-throat resonance with a guarded quality', label: '后咽共鸣' },
    { prompt: 'light nasal-edge resonance without caricature', label: '轻鼻腔边缘' },
  ], 11)
  const texture = choose([
    { prompt: 'a clean dry texture', label: '清晰干声' },
    { prompt: 'a fine-grained texture with a slight natural rasp', label: '细颗粒微哑' },
    { prompt: 'a soft breath edge while keeping words clear', label: '轻气声' },
    { prompt: 'a firm matte texture with minimal breathiness', label: '哑光实声' },
  ], 23)
  const pace = choose([
    { prompt: 'measured pacing with deliberate micro-pauses', label: '克制慢速' },
    { prompt: 'steady conversational pacing', label: '稳定中速' },
    { prompt: 'slightly brisk pacing with controlled stops', label: '利落偏快' },
  ], 37)
  const articulation = choose([
    { prompt: 'precise consonants and clean phrase endings', label: '咬字清晰' },
    { prompt: 'clipped phrase endings and compact vowels', label: '短促收尾' },
    { prompt: 'relaxed consonants with connected phrasing', label: '连贯松弛' },
    { prompt: 'firm consonants with restrained emotional leakage', label: '克制硬朗' },
  ], 53)
  let pitch = choose(pitchOptions[gender], 3)
  let finalTexture = texture
  if (/low[- ]?pitched|低沉|低音/i.test(tone)) {
    pitch = gender === 'female'
      ? { prompt: 'a distinctly medium-low female pitch', label: '中低女声' }
      : { prompt: 'a distinctly low male pitch without artificial bass', label: '低男声' }
  }
  if (/husky|hoarse|rasp|沙哑|微哑/i.test(tone)) {
    finalTexture = { prompt: 'a character-specific husky texture with fine natural rasp, never a generic trailer voice', label: '专属微哑颗粒' }
  }
  const traits = [pitch, resonance, finalTexture, pace, articulation]
  return {
    code: `VP-${code}`,
    prompt: traits.map((item) => item.prompt).join(', '),
    label: traits.map((item) => item.label).join(' · '),
  }
}

function voiceIdentity(gender: VoiceGender, ageLabel: string): {
  subject: string
  delivery: string
  exclusion: string
} {
  if (gender === 'female') {
    return {
      subject: `${ageLabel} Chinese woman`,
      delivery: `natural ${ageLabel} Chinese female voice with a clearly feminine vocal identity, conversational chest-to-head resonance, human breath and no announcer cadence`,
      exclusion: 'The audible speaker must be female. Do not use a male voice, masculine timbre, baritone, male narrator or gender-ambiguous synthetic voice.',
    }
  }
  if (gender === 'male') {
    return {
      subject: `${ageLabel} Chinese man`,
      delivery: `natural ${ageLabel} Chinese male voice with a clearly masculine vocal identity, conversational resonance, human breath and no announcer cadence`,
      exclusion: 'The audible speaker must be male. Do not use a female voice, feminine timbre, female narrator or gender-ambiguous synthetic voice.',
    }
  }
  return {
    subject: `${ageLabel} Chinese person`,
    delivery: `natural ${ageLabel} Chinese voice whose gender, age and vocal weight match the visible identity in <Picture 1>, with human breath and no announcer cadence`,
    exclusion: 'Do not fall back to a generic male narrator. The voice must match the visible person in <Picture 1>.',
  }
}

function auditionPrompt(
  name: string,
  dialogue: string,
  duration: number,
  gender: VoiceGender,
  ageLabel: string,
  voiceStyle: string,
  fingerprint: ReturnType<typeof voiceFingerprint>,
): string {
  const safeName = name.replace(/[<>\r\n]/g, '').trim() || 'the character'
  const safeDialogue = dialogue.replace(/<\/?d>/gi, '').replace(/[\r\n]+/g, ' ').trim()
  const voice = voiceIdentity(gender, ageLabel)
  const styleDirection = voiceStyle
    ? ` Follow this character-specific voice direction: ${voiceStyle}.`
    : ''
  return `subject_definitions:
<Subject 1> is ${safeName}, the ${voice.subject} in <Picture 1>. Preserve the same facial identity, visible gender, age, hairstyle, body proportions and outfit. The picture is the only visual identity source. The speaking voice must match this identity. Stable character voice fingerprint ${fingerprint.code}: ${fingerprint.prompt}.
summary:
[reference generation] Create a ${duration}-second clean voice-and-performance audition of <Subject 1>, using <Picture 1> for visual, gender and age identity and ${fingerprint.code} as this character's unique stable voice fingerprint. This clip will be reviewed for acting and its speech audio may later be used as a voice reference. Do not substitute a generic stock male or female voice. ${voice.exclusion}
retention_analysis:
<Subject 1> from <Picture 1> is fully_preserved. The visible gender and age and the complete ${fingerprint.code} voice fingerprint are preserved in the generated voice. Add only restrained facial performance, natural breathing and lip movement. Do not add other people, captions, scene text or identity changes.
detailed_description:
[Shot 1] A stable medium close-up of <Subject 1> against a quiet neutral interior. The character takes a small breath, focuses just off camera, then delivers exactly one line in a ${voice.delivery}. Apply ${fingerprint.code} exactly: ${fingerprint.prompt}.${styleDirection} ${voice.exclusion} Keep micro-pauses, breath texture and precise lip sync; avoid synthetic TTS rhythm, exaggerated mouth movement or theatrical posing. <Subject 1> (S1) says <d>[Chinese] ${safeDialogue}</d>. After the final word, hold a natural silent reaction until the end.
overall_soundscape:
Dry close-miked dialogue from (S1) in the specified ${voice.delivery}, preserving ${fingerprint.code}: ${fingerprint.prompt}.${styleDirection} ${voice.exclusion} Clean room tone only, no other voices, no echo, no sound effects and no background noise. Prioritize this character-specific stable voiceprint, natural breath, articulation and emotional variation.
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
  inferredGender,
  ageLabel,
  gen,
  onChanged,
}: {
  projectId: string
  name: string
  anchor: string
  visualAsset?: Asset
  voiceAssets: Asset[]
  sampleLine: string
  inferredGender: VoiceGender
  ageLabel: string
  gen: ReturnType<typeof useGeneration>
  onChanged: () => Promise<void>
}) {
  const assetProfile = useMemo(() => {
    const prompt = String(visualAsset?.meta?.prompt || '')
    let gender: VoiceGender | null = null
    if (/女性|女人|女孩|少女|\bwoman\b|\bfemale\b/i.test(prompt)) gender = 'female'
    else if (/男性|男人|男孩|少年|\bman\b|\bmale\b/i.test(prompt)) gender = 'male'

    const ageRange = prompt.match(/(\d{1,2})\s*[~～—-]\s*(\d{1,2})\s*岁/)
    const exactAge = prompt.match(/(?:约|年龄[:：]?)?\s*(\d{1,2})\s*岁/)
    const age = ageRange
      ? (Number(ageRange[1]) + Number(ageRange[2])) / 2
      : Number(exactAge?.[1] || 0)
    const detectedAge = age > 0 && age < 18
      ? 'teenage'
      : age >= 18 && age <= 35
        ? 'young adult'
        : age > 35 && age <= 58
          ? 'middle-aged'
          : age > 58
            ? 'elderly'
            : null

    const toneSource = prompt.split('禁止漏标：').pop() || ''
    const tone = toneSource === prompt
      ? ''
      : toneSource.split(/皮肤质感|\n/)[0].trim().replace(/[。；;]+$/, '').slice(0, 160)
    return { gender, ageLabel: detectedAge, tone }
  }, [visualAsset?.meta])
  const detectedGender = assetProfile.gender ?? inferredGender
  const detectedAgeLabel = assetProfile.ageLabel ?? ageLabel
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [voiceGender, setVoiceGender] = useState<VoiceGender>(detectedGender)
  useEffect(() => setVoiceGender(detectedGender), [detectedGender, name])
  const fingerprint = useMemo(
    () => voiceFingerprint(name, voiceGender, assetProfile.tone),
    [assetProfile.tone, name, voiceGender],
  )
  const sid = subjectId('character', name)
  const assigned = useMemo(
    () => voiceAssets.find((asset) => asset.role === 'voice' && (asset.target_id === sid || asset.anchor_code === anchor)),
    [anchor, sid, voiceAssets],
  )
  const task = gen.tasks.find((item) => item.kind === 'video' && item.target_kind === 'voice_audition' && item.target_id === sid)
  const running = isActive(task)
  const submitting = !!gen.busy[`voice-audition-${sid}`]
  const currentVoicePrompt = task?.prompt.includes('Stable character voice fingerprint') === true
  const staleAudition = task?.status === 'succeeded' && !currentVoicePrompt
  const auditionUrl = task?.status === 'succeeded' && currentVoicePrompt ? task.asset_url : null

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
      prompt: auditionPrompt(name, sampleLine, duration, voiceGender, detectedAgeLabel, assetProfile.tone, fingerprint), targetKind: 'voice_audition', targetId: sid,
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
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[10px] text-ink-faint">试音画像</span>
          <select className="field-sm text-[10px]" value={voiceGender} onChange={(event) => setVoiceGender(event.target.value as VoiceGender)}>
            <option value="female">女声 · {AGE_LABELS[detectedAgeLabel] || detectedAgeLabel}</option>
            <option value="male">男声 · {AGE_LABELS[detectedAgeLabel] || detectedAgeLabel}</option>
            <option value="neutral">按设定图识别 · {AGE_LABELS[detectedAgeLabel] || detectedAgeLabel}</option>
          </select>
          <span className="text-[9px] text-ok">{assetProfile.gender ? '来自人物设定图' : '从正文自动判断'}，可手动修正</span>
        </div>
        {assetProfile.tone && <p className="mb-1.5 truncate text-[9px] text-ink-faint" title={assetProfile.tone}>音色标签：{assetProfile.tone}</p>}
        <p className="mb-1.5 text-[9px] leading-relaxed text-ink-faint" title={fingerprint.label}>声音指纹 {fingerprint.code}：{fingerprint.label}</p>
        <p className="truncate text-[10px] text-ink-faint" title={sampleLine}>试音台词：{sampleLine}</p>
        {staleAudition && <p className="mt-1.5 rounded border border-warn/35 bg-warn/5 px-2 py-1.5 text-[9px] text-warn">旧样片没有锁定人物性别与音色，已停用，请按当前画像重新生成。</p>}
        {auditionUrl && <video src={auditionUrl} controls preload="metadata" className="mt-2 max-h-52 w-full rounded bg-black object-contain" />}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button type="button" className="rounded border border-border px-2 py-1 text-[10px] text-ink-dim hover:text-accent disabled:opacity-50" disabled={!visualAsset?.id || running || submitting} onClick={() => void generate()}>
            {submitting ? '样片提交中…' : running ? `${generationStatusLabel(task)} ${task?.progress ?? 0}%` : staleAudition ? '按新画像重新生成' : auditionUrl ? '重新生成试音视频' : '生成 8 秒试音视频'}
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
