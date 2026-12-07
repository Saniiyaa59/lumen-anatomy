/**
 * Which of the thread's cards to read aloud, and the words to read from one.
 *
 * Anything the tutor says that should be read is marked data-speak="<id>": the part
 * being worked on, the tutor's replies, the feedback on an answer, the summary. After
 * each render, the newest marked element that hasn't been seen is read; failing that,
 * the part being worked on, if it changed (going back to a part reads it again).
 * What appears while the voice is off is marked seen, so turning it on doesn't read
 * out the backlog.
 */
import { useEffect, useRef, type RefObject } from 'react'
import { speak, voiceStore } from './speak.ts'

/** Not read: source pills, hints on how to use the controls, buttons that aren't answers, labels like "3. Question". */
const SKIP = '.source, .thread-kind, .thread-hint, .scene-controls, .thread-link, .thread-option-key, details, svg, input, .thread-score-dots'
/** Read with a pause after each. */
const BLOCKS = 'p, h2, h3, h4, li, .thread-option, .statement, .thread-feedback > strong'

/** Join the lines, ending each with a full stop if it has no punctuation, so the voice pauses between them. */
export function joinLines(lines: readonly string[]): string {
  return lines
    .map((line) => line.replace(/\s+/g, ' ').trim())
    .filter((line) => line !== '')
    .map((line) => (/[.!?:;,]$/.test(line) ? line : `${line}.`))
    .join(' ')
}

/** The words to read from a card. */
export function speechText(element: Element): string {
  const copy = element.cloneNode(true) as Element
  copy.querySelectorAll(SKIP).forEach((node) => node.remove())
  copy.querySelectorAll(BLOCKS).forEach((node) => node.append('\n'))
  return joinLines((copy.textContent ?? '').split('\n'))
}

/** Read the newest thing the tutor says inside the container, when the voice is on. */
export function useReadAloud(container: RefObject<HTMLElement | null>): void {
  const seen = useRef(new Set<string>())
  const current = useRef<string | null>(null)
  useEffect(() => {
    const root = container.current
    if (!root) return
    const marked = [...root.querySelectorAll<HTMLElement>('[data-speak]')]
    const fresh = marked.filter((element) => !seen.current.has(element.dataset.speak!))
    marked.forEach((element) => seen.current.add(element.dataset.speak!))
    const step = root.querySelector<HTMLElement>("[aria-current='step'][data-speak]")
    const stepId = step?.dataset.speak ?? null
    const target = fresh.at(-1) ?? (step && stepId !== current.current ? step : null)
    current.current = stepId
    if (target && voiceStore.get().on) speak(speechText(target))
  })
}

/** Read the part being worked on now, or else the last thing the tutor said: for when the voice is switched on. */
export function readCurrent(container: HTMLElement | null): void {
  if (!container) return
  const target = container.querySelector("[aria-current='step'][data-speak]") ?? [...container.querySelectorAll('[data-speak]')].at(-1)
  if (target) speak(speechText(target))
}
