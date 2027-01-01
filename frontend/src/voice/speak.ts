/**
 * The tutor's voice: read what it says aloud.
 *
 * Two engines. "kokoro", the default, is a neural voice made on the backend
 * (backend/app/speech.py, /api/speech/speak) and played here as audio: it sounds human.
 * "browser" is the browser's own speechSynthesis: instant and offline, but only as good
 * as the voices installed on the computer. If the backend can't speak, the browser
 * voice reads instead.
 *
 * Whether it is on, which engine and voice, and how fast are kept for next time. What
 * to read is chosen by useReadAloud in voice/useReadAloud.ts, from the elements marked
 * data-speak.
 *
 * Text is read a sentence at a time: the pause between sentences sounds less like a
 * machine than one long run, Chrome stops long utterances after ~15 s, and with Kokoro
 * the first sentence can play while the next is being made.
 */
import { useSyncExternalStore } from 'react'
import type { KeyValueStorage } from '../session/history.ts'

const STORAGE_KEY = 'lumen.voice.v1'
const API_BASE = import.meta.env.VITE_API_BASE ?? 'http://localhost:8000'

export const DEFAULT_RATE = 0.9
export const MIN_RATE = 0.7
export const MAX_RATE = 1.2

export type VoiceEngine = 'kokoro' | 'browser'

export interface VoiceSettings {
  /** Read the tutor aloud. */
  on: boolean
  engine: VoiceEngine
  /** The chosen browser voice's name; null picks the best one there is. */
  voice: string | null
  /** The chosen Kokoro voice's id; null is the backend's default. */
  kokoroVoice: string | null
  /** 1 is the browser voice's normal speed; Kokoro is read a little faster (kokoroSpeed). */
  rate: number
}

export interface KokoroVoice {
  id: string
  label: string
}

export interface VoiceState extends VoiceSettings {
  /** Something is being read right now. */
  speaking: boolean
  /** Kokoro's voices, once the backend has said; null until then, empty if it can't speak. */
  kokoro: KokoroVoice[] | null
  /** Kokoro failed just now, so the browser voice read instead. */
  kokoroFailed: boolean
  /** The backend can turn speech into text, so the microphone is worth showing. */
  microphone: boolean
}

type VoiceInfo = Pick<SpeechSynthesisVoice, 'name' | 'lang'>

function browserStorage(): KeyValueStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    return null
  }
}

/** Whether the browser has its own speech; Kokoro needs only audio playback. */
export function canSpeak(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window
}

const clampRate = (rate: number) => Math.min(MAX_RATE, Math.max(MIN_RATE, Math.round(rate * 20) / 20))

/**
 * Kokoro's speed for the speed slider. Its normal pace is already calm, so the slider's
 * default (0.9, chosen for the browser voices) is Kokoro's 1.
 */
export function kokoroSpeed(rate: number): number {
  return Math.round((rate + (1 - DEFAULT_RATE)) * 100) / 100
}

/** The settings kept last time. Reads the earlier versions' plain "on"/"off" and missing engine too. */
export function loadSettings(storage: KeyValueStorage | null = browserStorage()): VoiceSettings {
  const fallback: VoiceSettings = { on: false, engine: 'kokoro', voice: null, kokoroVoice: null, rate: DEFAULT_RATE }
  try {
    const kept = storage?.getItem(STORAGE_KEY) ?? null
    if (kept === null) return fallback
    if (kept === 'on' || kept === 'off') return { ...fallback, on: kept === 'on' }
    const parsed = JSON.parse(kept) as Partial<VoiceSettings>
    return {
      on: parsed.on === true,
      engine: parsed.engine === 'browser' ? 'browser' : 'kokoro',
      voice: typeof parsed.voice === 'string' ? parsed.voice : null,
      kokoroVoice: typeof parsed.kokoroVoice === 'string' ? parsed.kokoroVoice : null,
      rate: typeof parsed.rate === 'number' && Number.isFinite(parsed.rate) ? clampRate(parsed.rate) : DEFAULT_RATE,
    }
  } catch {
    return fallback
  }
}

/** Joke and novelty voices, and the old Eloquence ones (Eddy, Flo, Grandma…), which sound most like a robot. */
const ROBOTIC =
  /bad news|good news|bahh|bells|boing|bubbles|cellos|jester|organ|superstar|trinoids|whisper|wobble|zarvox|albert|fred|junior|ralph|kathy|eddy|flo\b|grandma|grandpa|reed|rocko|sandy|shelley|compact|eloquence/i

/** How natural a voice sounds, roughly: higher is better; below zero isn't offered. */
export function voiceScore(voice: VoiceInfo): number {
  if (!voice.lang.toLowerCase().startsWith('en') || ROBOTIC.test(voice.name)) return -1
  return (
    (/natural|neural|premium|enhanced|siri/i.test(voice.name) ? 10 : 0) + // macOS Premium/Enhanced downloads, Edge's neural voices
    (/^google/i.test(voice.name) ? 6 : 0) + // Chrome's online voices
    (/samantha|aaron|nicky|ava|zoe|evan|allison|tom|susan|noelle|nathan|joelle|serena|daniel|karen|moira|tessa|aria|jenny|guy/i.test(voice.name) ? 3 : 0) +
    (voice.lang.toLowerCase() === 'en-us' ? 1 : 0)
  )
}

/** The voices worth offering, best first. */
export function rankVoices<V extends VoiceInfo>(voices: readonly V[]): V[] {
  return voices
    .filter((voice) => voiceScore(voice) >= 0)
    .sort((a, b) => voiceScore(b) - voiceScore(a) || a.name.localeCompare(b.name))
}

/** The best voice there is, as its index in the list; -1 if there's no English one. */
export function pickVoice(voices: readonly VoiceInfo[]): number {
  const best = rankVoices(voices)[0]
  return best ? voices.indexOf(best) : -1
}

/**
 * Split text into sentences, keeping each one's punctuation; short pieces join the one before.
 * Only a space after the stop and a capital or number next ends a sentence, so "2.5 mm" and "e.g. the" stay whole.
 */
export function sentences(text: string): string[] {
  const parts = text.split(/(?<=[.!?]["')\]]*)\s+(?=["'(]?[A-Z0-9])/)
  const joined: string[] = []
  for (const part of parts.map((piece) => piece.trim()).filter(Boolean)) {
    if (joined.length > 0 && part.length < 12) joined[joined.length - 1] += ` ${part}`
    else joined.push(part)
  }
  return joined
}

let state: VoiceState = { ...(typeof window !== 'undefined' ? loadSettings() : loadSettings(null)), speaking: false, kokoro: null, kokoroFailed: false, microphone: false }
const listeners = new Set<() => void>()
// Each speak() bumps this, so the sentences of something cut off don't go on to the next.
let reading = 0

function set(changed: Partial<VoiceState>): void {
  state = { ...state, ...changed }
  listeners.forEach((listener) => listener())
}

function keep(storage = browserStorage()): void {
  try {
    const { on, engine, voice, kokoroVoice, rate } = state
    storage?.setItem(STORAGE_KEY, JSON.stringify({ on, engine, voice, kokoroVoice, rate }))
  } catch {
    // Not kept; it still works for this page.
  }
}

/** The voices on offer, best first. The list can be empty until the browser has loaded it. */
export function availableVoices(): SpeechSynthesisVoice[] {
  return canSpeak() ? rankVoices(window.speechSynthesis.getVoices()) : []
}

function chosenVoice(): SpeechSynthesisVoice | null {
  const voices = window.speechSynthesis.getVoices()
  return voices.find((voice) => voice.name === state.voice) ?? voices[pickVoice(voices)] ?? null
}

let kokoroAsked: Promise<void> | null = null

/** Ask the backend once which Kokoro voices it has, and whether it can hear; neither if it can't be reached. */
export function loadKokoroVoices(): Promise<void> {
  kokoroAsked ??= fetch(`${API_BASE}/api/speech/voices`)
    .then((response) => (response.ok ? (response.json() as Promise<{ available: boolean; voices: KokoroVoice[]; microphone?: boolean }>) : null))
    .then((reply) => set({ kokoro: reply?.available ? reply.voices : [], microphone: reply?.microphone === true }))
    .catch(() => {
      set({ kokoro: [] })
      kokoroAsked = null // ask again next time; the backend may be starting
    })
  return kokoroAsked
}

/** The engine that will read: Kokoro unless the student chose the browser, or the backend has no Kokoro. */
export function activeEngine(current: VoiceState = state): VoiceEngine {
  if (current.engine === 'browser') return canSpeak() ? 'browser' : 'kokoro'
  return current.kokoro !== null && current.kokoro.length === 0 && canSpeak() ? 'browser' : 'kokoro'
}

/** The audio element playing now, so it can be stopped. */
let playing: HTMLAudioElement | null = null

function stopAudio(): void {
  if (!playing) return
  playing.pause()
  URL.revokeObjectURL(playing.src)
  playing = null
}

async function fetchClip(sentence: string, run: number): Promise<Blob> {
  const response = await fetch(`${API_BASE}/api/speech/speak`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: sentence, voice: state.kokoroVoice ?? undefined, speed: kokoroSpeed(state.rate) }),
  })
  if (run !== reading) throw new Error('cut off')
  if (!response.ok) throw new Error(`speech failed (${response.status})`)
  return response.blob()
}

function playClip(clip: Blob, run: number): Promise<void> {
  return new Promise((resolve, reject) => {
    if (run !== reading) return resolve()
    stopAudio()
    const audio = new Audio(URL.createObjectURL(clip))
    playing = audio
    audio.onended = () => {
      if (playing === audio) stopAudio()
      resolve()
    }
    audio.onerror = () => reject(new Error('audio could not play'))
    audio.play().catch(reject)
  })
}

/** Kokoro, a sentence at a time, each one fetched while the one before plays. Falls back to the browser voice for what is left. */
async function speakWithKokoro(queue: string[], run: number): Promise<void> {
  let next: Promise<Blob> | null = queue.length > 0 ? fetchClip(queue[0], run) : null
  for (let i = 0; i < queue.length && next; i++) {
    let clip: Blob
    try {
      clip = await next
    } catch {
      if (run !== reading) return
      set({ kokoroFailed: true })
      speakWithBrowser(queue.slice(i), run)
      return
    }
    next = i + 1 < queue.length ? fetchClip(queue[i + 1], run) : null
    next?.catch(() => undefined) // handled when awaited; keeps an early failure from being reported as unhandled
    try {
      await playClip(clip, run)
    } catch {
      if (run !== reading) return
      set({ kokoroFailed: true })
      speakWithBrowser(queue.slice(i), run)
      return
    }
    if (run !== reading) return
  }
  if (run === reading) set({ speaking: false, kokoroFailed: false })
}

function speakWithBrowser(queue: string[], run: number): void {
  if (!canSpeak()) {
    set({ speaking: false })
    return
  }
  const synth = window.speechSynthesis
  const voice = chosenVoice()
  const next = () => {
    const sentence = queue.shift()
    if (run !== reading) return
    if (sentence === undefined) {
      set({ speaking: false })
      return
    }
    const utterance = new SpeechSynthesisUtterance(sentence)
    if (voice) utterance.voice = voice
    utterance.lang = voice?.lang ?? 'en-US'
    utterance.rate = state.rate
    utterance.onend = next
    utterance.onerror = () => run === reading && set({ speaking: false })
    synth.speak(utterance)
  }
  next()
}

/** Read the text aloud a sentence at a time, cutting off whatever was being read. */
export function speak(text: string): void {
  if (typeof window === 'undefined' || text.trim() === '') return
  stopSpeaking()
  const run = reading
  const queue = sentences(text)
  set({ speaking: true })
  if (activeEngine() === 'kokoro') void speakWithKokoro(queue, run)
  else speakWithBrowser(queue, run)
}

/** Stop reading. */
export function stopSpeaking(): void {
  reading++
  stopAudio()
  if (canSpeak()) window.speechSynthesis.cancel()
  if (state.speaking) set({ speaking: false })
}

export const voiceStore = {
  get: (): VoiceState => state,
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
  setOn(on: boolean): void {
    if (!on) stopSpeaking()
    set({ on })
    keep()
  },
  /** A browser voice by name, or null for the best one. */
  setVoice(voice: string | null): void {
    set({ engine: 'browser', voice })
    keep()
  },
  /** A Kokoro voice by id, or null for the backend's default. */
  setKokoroVoice(kokoroVoice: string | null): void {
    set({ engine: 'kokoro', kokoroVoice, kokoroFailed: false })
    keep()
  },
  setRate(rate: number): void {
    set({ rate: clampRate(rate) })
    keep()
  },
}

export function useVoice(): VoiceState {
  return useSyncExternalStore(voiceStore.subscribe, voiceStore.get)
}
