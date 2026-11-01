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
type VoiceAction = 'upload' | 'generate_audio' | 'adopt_audio' | 'adopt_video' | null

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

async function audioBufferToVoiceWav(source: ArrayBuffer, name: string): Promise<File> {
  const context = new AudioContext()
  try {
    const decoded = await context.decodeAudioData(source.slice(0))
    const sampleRate = decoded.sampleRate
    const channels = Array.from({ length: decoded.numberOfChannels }, (_, index) => decoded.getChannelData(index))
    const mono = new Float32Array(decoded.length)
    for (let frame = 0; frame < decoded.length; frame += 1) {
      mono[frame] = channels.reduce((sum, channel) => sum + (channel[frame] ?? 0), 0) / channels.length
    }
    const windowSize = Math.max(1, Math.floor(sampleRate * 0.02))
    const threshold = 0.008
    const active = (start: number) => {
      let energy = 0
      const end = Math.min(mono.length, start + windowSize)
      for (let index = start; index < end; index += 1) energy += mono[index] * mono[index]
      return Math.sqrt(energy / Math.max(1, end - start)) >= threshold
    }
    let activeStart = 0
    let activeEnd = mono.length
    for (let start = 0; start < mono.length; start += windowSize) {
      if (active(start)) { activeStart = start; break }
    }
    for (let start = Math.max(0, mono.length - windowSize); start > 0; start -= windowSize) {
      if (active(start)) { activeEnd = Math.min(mono.length, start + windowSize); break }
    }
    const padding = Math.floor(sampleRate * 0.15)
    activeStart = Math.max(0, activeStart - padding)
    activeEnd = Math.min(mono.length, activeEnd + padding)
    const frameCount = Math.min(activeEnd - activeStart, Math.floor(sampleRate * 15))
    if (frameCount < sampleRate * 0.5) throw new Error('有效单人对白不足 0.5 秒，不能创建人物音色')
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
    let peak = 0
    for (let frame = 0; frame < frameCount; frame += 1) peak = Math.max(peak, Math.abs(mono[activeStart + frame] ?? 0))
    const gain = peak > 0.01 ? Math.min(3, 0.92 / peak) : 1
    for (let frame = 0; frame < frameCount; frame += 1) {
      let sample = (mono[activeStart + frame] ?? 0) * gain
      sample = Math.max(-1, Math.min(1, sample))
      view.setInt16(44 + frame * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true)
    }
    return new File([wav], `${name}音色样片.wav`, { type: 'audio/wav' })
  } finally {
    await context.close()
  }
}

async function extractVoiceWav(videoUrl: string, name: string): Promise<File> {
  const response = await fetch(videoUrl)
  if (!response.ok) throw new Error(`样片读取失败（${response.status}）`)
  return audioBufferToVoiceWav(await response.arrayBuffer(), name)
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
  const [busyAction, setBusyAction] = useState<VoiceAction>(null)
  const busy = busyAction !== null
  const [error, setError] = useState<string | null>(null)
  const [generatedAudio, setGeneratedAudio] = useState<Asset | null>(null)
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
  const cloned = Boolean(assigned?.meta?.custom_voice_id)
  const savedAudioAudition = useMemo(
    () => voiceAssets.find((asset) => asset.role === 'voice_audition' && asset.target_kind === 'voice_audio' && asset.target_id === sid),
    [sid, voiceAssets],
  )
  const audioAudition = generatedAudio ?? savedAudioAudition ?? null

  const clearBindings = async (keep = '') => {
    for (const asset of voiceAssets.filter((item) => item.id !== keep && item.role === 'voice' && (item.target_id === sid || item.anchor_code === anchor))) {
      await api.patch(`/assets/${asset.id}/target`, { target_kind: '', target_id: '', role: 'voice', anchor_code: '' })
    }
  }

  const bind = async (assetId: string) => {
    setBusyAction('upload'); setError(null)
    try {
      await clearBindings(assetId)
      if (assetId) await api.patch(`/assets/${assetId}/target`, { target_kind: 'character_voice', target_id: sid, role: 'voice', anchor_code: anchor })
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}音色绑定失败`)) } finally { setBusyAction(null) }
  }

  const cloneVoice = async (file: File) => {
    const form = new FormData()
    form.append('file', file)
    form.append('name', `${name} · 人物音色`)
    form.append('character_name', name)
    form.append('anchor_code', anchor)
    form.append('target_id', sid)
    const asset = await api.upload<Asset>(`/projects/${projectId}/voices/clone`, form)
    await clearBindings(asset.id)
    return asset
  }

  const upload = async (file?: File) => {
    if (!file) return
    setBusyAction('upload'); setError(null)
    try {
      const wav = await audioBufferToVoiceWav(await file.arrayBuffer(), name)
      await cloneVoice(wav)
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}自定义音色创建失败`)) } finally { setBusyAction(null) }
  }

  const generateAudio = async () => {
    setBusyAction('generate_audio'); setError(null)
    try {
      const asset = await api.post<Asset>(`/projects/${projectId}/voices/auditions`, {
        character_name: name,
        anchor_code: anchor,
        target_id: sid,
        text: sampleLine,
        gender: voiceGender,
        voice_style: [assetProfile.tone, fingerprint.label].filter(Boolean).join('，'),
      })
      setGeneratedAudio(asset)
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}试音音频生成失败`)) } finally { setBusyAction(null) }
  }

  const adoptAudio = async () => {
    if (!audioAudition?.url) return
    setBusyAction('adopt_audio'); setError(null)
    try {
      const file = await extractVoiceWav(audioAudition.url, name)
      await cloneVoice(file)
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}音频固定失败`)) } finally { setBusyAction(null) }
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

  const adoptVideo = async () => {
    if (!auditionUrl) return
    setBusyAction('adopt_video'); setError(null)
    try {
      const file = await extractVoiceWav(auditionUrl, name)
      await cloneVoice(file)
      await onChanged()
    } catch (cause) { setError(errorText(cause, `${name}样片音色创建失败`)) } finally { setBusyAction(null) }
  }

  return (
    <div className="mt-2 rounded-lg border border-border-soft bg-canvas/55 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-medium text-ink">固定人物音色</span>
        <span className={`tag ${assigned ? 'text-ok' : 'text-warn'}`}>{cloned ? '已固定 · 后续自动复用' : assigned ? '仅参考音频' : '尚未固定'}</span>
        {assigned && <span className="truncate text-[9px] text-ink-faint">{assigned.name}</span>}
      </div>
      {assigned?.url && <audio src={assigned.url} controls preload="metadata" className="mt-2 h-7 w-full" />}
      <p className="mt-2 truncate text-[9px] text-ink-faint" title={sampleLine}>试音台词：{sampleLine}</p>

      <div className="mt-2 grid gap-2 lg:grid-cols-3">
        <div className="rounded-md border border-border-soft bg-surface/45 p-2">
          <div className="flex items-center gap-1.5"><span className="font-mono text-[9px] text-accent">1</span><span className="text-[10px] font-medium text-ink">上传音频</span></div>
          <p className="mt-1 text-[8px] leading-relaxed text-ink-faint">已有干净单人对白时使用，支持 MP3、WAV、M4A。</p>
          <label className="mt-2 block cursor-pointer rounded border border-border px-2 py-1.5 text-center text-[9px] text-ink-dim hover:border-accent/50 hover:text-accent">
            {busyAction === 'upload' ? '正在固定音色…' : '选择音频并固定'}
            <input type="file" accept="audio/mpeg,audio/wav,audio/mp4,.mp3,.wav,.m4a" className="hidden" disabled={busy} onChange={(event) => { void upload(event.target.files?.[0]); event.currentTarget.value = '' }} />
          </label>
        </div>

        <div className="rounded-md border border-border-soft bg-surface/45 p-2">
          <div className="flex items-center gap-1.5"><span className="font-mono text-[9px] text-accent">2</span><span className="text-[10px] font-medium text-ink">生成音频文件</span></div>
          <p className="mt-1 text-[8px] leading-relaxed text-ink-faint">系统按人物性别和声音画像自动匹配音色，先试听再固定。</p>
          <button type="button" className="mt-2 w-full rounded border border-border px-2 py-1.5 text-[9px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50" disabled={busy} onClick={() => void generateAudio()}>
            {busyAction === 'generate_audio' ? '正在生成音频…' : audioAudition ? '重新生成音频' : '生成试音音频'}
          </button>
          {audioAudition?.url && (
            <>
              <audio src={audioAudition.url} controls preload="metadata" className="mt-2 h-7 w-full" />
              <button type="button" className="mt-1.5 w-full rounded bg-accent/15 px-2 py-1 text-[9px] font-medium text-accent hover:bg-accent/25 disabled:opacity-50" disabled={busy} onClick={() => void adoptAudio()}>
                {busyAction === 'adopt_audio' ? '正在固定…' : '采用并固定此音色'}
              </button>
            </>
          )}
        </div>

        <div className="rounded-md border border-border-soft bg-surface/45 p-2">
          <div className="flex items-center gap-1.5"><span className="font-mono text-[9px] text-accent">3</span><span className="text-[10px] font-medium text-ink">生成视频后提取</span></div>
          <p className="mt-1 text-[8px] leading-relaxed text-ink-faint">需要连同人物表演一起判断时使用，满意后提取视频音轨。</p>
          <button type="button" className="mt-2 w-full rounded border border-border px-2 py-1.5 text-[9px] text-ink-dim hover:border-accent/50 hover:text-accent disabled:opacity-50" disabled={busy || !visualAsset?.id || running || submitting} onClick={() => void generate()}>
            {submitting ? '视频提交中…' : running ? `${generationStatusLabel(task)} ${task?.progress ?? 0}%` : auditionUrl ? '重新生成试音视频' : '生成试音视频'}
          </button>
          {!visualAsset?.id && <p className="mt-1 text-[8px] text-warn">需要先生成角色设定图</p>}
          {staleAudition && <p className="mt-1 text-[8px] text-warn">旧样片已停用，请重新生成。</p>}
          {auditionUrl && (
            <>
              <video src={auditionUrl} controls preload="metadata" className="mt-2 max-h-44 w-full rounded bg-black object-contain" />
              <button type="button" className="mt-1.5 w-full rounded bg-accent/15 px-2 py-1 text-[9px] font-medium text-accent hover:bg-accent/25 disabled:opacity-50" disabled={busy} onClick={() => void adoptVideo()}>
                {busyAction === 'adopt_video' ? '正在提取并固定…' : '提取并固定此音色'}
              </button>
            </>
          )}
        </div>
      </div>

      <details className="mt-2 rounded border border-border-soft px-2 py-1.5">
        <summary className="cursor-pointer text-[9px] text-ink-faint">音色画像与已保存音色</summary>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <select className="field-sm text-[9px]" value={voiceGender} onChange={(event) => setVoiceGender(event.target.value as VoiceGender)}>
            <option value="female">女声 · {AGE_LABELS[detectedAgeLabel] || detectedAgeLabel}</option>
            <option value="male">男声 · {AGE_LABELS[detectedAgeLabel] || detectedAgeLabel}</option>
            <option value="neutral">按设定识别 · {AGE_LABELS[detectedAgeLabel] || detectedAgeLabel}</option>
          </select>
          <select className="field-sm min-w-[150px] flex-1 text-[9px]" value={assigned?.id || ''} disabled={busy} onChange={(event) => void bind(event.target.value)}>
            <option value="">未绑定音色</option>
            {voiceAssets.filter((asset) => asset.role === 'voice').map((asset) => <option key={asset.id} value={asset.id}>{asset.name}</option>)}
          </select>
        </div>
        <p className="mt-1.5 text-[8px] leading-relaxed text-ink-faint">声音指纹 {fingerprint.code}：{fingerprint.label}</p>
        {assetProfile.tone && <p className="mt-1 truncate text-[8px] text-ink-faint" title={assetProfile.tone}>设定标签：{assetProfile.tone}</p>}
      </details>
      <p className="mt-2 text-[8px] leading-relaxed text-ink-faint">三种方式最终都会固定为同一个人物音色；后续分段对白自动复用。</p>
      {error && <p className="mt-2 whitespace-pre-line text-[10px] text-bad">{error}</p>}
    </div>
  )
}
