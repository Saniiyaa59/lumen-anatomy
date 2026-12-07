/**
 * The tutor's voice: read what it says aloud with the browser's own speech (speechSynthesis).
 *
 * Whether it is on, which voice and how fast are kept for next time. What to read is
 * chosen by useReadAloud in voice/useReadAloud.ts, from the elements marked data-speak.
 *
 * Text is read a sentence at a time: the pause between sentences sounds less like a
 * machine than one long breathless run, and Chrome stops long utterances after ~15 s.
 */
import { useSyncExternalStore } from 'react'
import type { KeyValueStorage } from '../session/history.ts'

const STORAGE_KEY = 'lumen.voice.v1'

export const DEFAULT_RATE = 0.9
export const MIN_RATE = 0.7
export const MAX_RATE = 1.2

export interface VoiceSettings {
  /** Read the tutor aloud. */
  on: boolean
  /** The chosen voice's name; null picks the best one there is. */
  voice: string | null
  /** 1 is the voice's normal speed. */
  rate: number
}

export interface VoiceState extends VoiceSettings {
  /** Something is being read right now. */
  speaking: boolean
}

type VoiceInfo = Pick<SpeechSynthesisVoice, 'name' | 'lang'>

function browserStorage(): KeyValueStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    return null
  }
}

export function canSpeak(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window
}

const clampRate = (rate: number) => Math.min(MAX_RATE, Math.max(MIN_RATE, Math.round(rate * 20) / 20))

/** The settings kept last time. Reads the first version's plain "on"/"off" too. */
export function loadSettings(storage: KeyValueStorage | null = browserStorage()): VoiceSettings {
  const fallback: VoiceSettings = { on: false, voice: null, rate: DEFAULT_RATE }
  try {
    const kept = storage?.getItem(STORAGE_KEY) ?? null
    if (kept === null) return fallback
    if (kept === 'on' || kept === 'off') return { ...fallback, on: kept === 'on' }
    const parsed = JSON.parse(kept) as Partial<VoiceSettings>
    return {
      on: parsed.on === true,
      voice: typeof parsed.voice === 'string' ? parsed.voice : null,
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

let state: VoiceState = { ...(canSpeak() ? loadSettings() : { on: false, voice: null, rate: DEFAULT_RATE }), speaking: false }
const listeners = new Set<() => void>()
// Each speak() bumps this, so the sentences of something cut off don't go on to the next.
let reading = 0

function set(changed: Partial<VoiceState>): void {
  state = { ...state, ...changed }
  listeners.forEach((listener) => listener())
}

function keep(storage = browserStorage()): void {
  try {
    storage?.setItem(STORAGE_KEY, JSON.stringify({ on: state.on, voice: state.voice, rate: state.rate }))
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

/** Read the text aloud a sentence at a time, cutting off whatever was being read. */
export function speak(text: string): void {
  if (!canSpeak() || text.trim() === '') return
  const synth = window.speechSynthesis
  synth.cancel()
  const run = ++reading
  const voice = chosenVoice()
  const queue = sentences(text)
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
  set({ speaking: true })
  next()
}

/** Stop reading. */
export function stopSpeaking(): void {
  if (!canSpeak()) return
  reading++
  window.speechSynthesis.cancel()
  set({ speaking: false })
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
  setVoice(voice: string | null): void {
    set({ voice })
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
