import { describe, expect, it } from 'vitest'
import { DEFAULT_RATE, loadSettings, pickVoice, rankVoices, sentences } from './speak.ts'
import { joinLines } from './useReadAloud.ts'

const voice = (name: string, lang = 'en-US') => ({ name, lang, localService: true })

describe('the tutor voice', () => {
  it('prefers a natural English voice over novelty and other languages', () => {
    const voices = [voice('Thomas', 'fr-FR'), voice('Zarvox'), voice('Fred'), voice('Daniel', 'en-GB'), voice('Samantha (Enhanced)')]
    expect(pickVoice(voices)).toBe(4)
  })

  it('takes any English voice when none is labelled natural, and none without English', () => {
    expect(pickVoice([voice('Anna', 'de-DE'), voice('Karen', 'en-AU')])).toBe(1)
    expect(pickVoice([voice('Anna', 'de-DE')])).toBe(-1)
  })
})

describe('the voices offered', () => {
  it('leave out the robotic and novelty voices and put the natural ones first', () => {
    const names = rankVoices([voice('Eddy (English (United States))'), voice('Daniel', 'en-GB'), voice('Google US English'), voice('Ava (Premium)'), voice('Grandma (English (United States))'), voice('Samantha')]).map((v) => v.name)
    expect(names).toEqual(['Ava (Premium)', 'Google US English', 'Samantha', 'Daniel'])
  })
})

describe('voice settings', () => {
  const store = (value: string | null) => ({ getItem: () => value, setItem: () => undefined })

  it('start off, at a calm speed, with the best voice', () => {
    expect(loadSettings(store(null))).toEqual({ on: false, voice: null, rate: DEFAULT_RATE })
    expect(DEFAULT_RATE).toBeLessThan(1)
  })

  it('read the first version, which kept only on or off', () => {
    expect(loadSettings(store('on'))).toEqual({ on: true, voice: null, rate: DEFAULT_RATE })
  })

  it('keep the speed within bounds and survive junk', () => {
    expect(loadSettings(store(JSON.stringify({ on: true, voice: 'Samantha', rate: 5 })))).toEqual({ on: true, voice: 'Samantha', rate: 1.2 })
    expect(loadSettings(store('{not json'))).toEqual({ on: false, voice: null, rate: DEFAULT_RATE })
  })
})

describe('reading a sentence at a time', () => {
  it('splits at sentence ends but not inside numbers or abbreviations', () => {
    expect(sentences('In this model it is 17.5 mm long. That trunk is short, e.g. under 2 cm! Why? Because it divides.')).toEqual([
      'In this model it is 17.5 mm long.',
      'That trunk is short, e.g. under 2 cm! Why?',
      'Because it divides.',
    ])
  })
})

describe('the words read from a card', () => {
  it('end each line with a stop so the voice pauses, and drop empty ones', () => {
    expect(joinLines(['Name the artery', '', '  Which artery is highlighted?  ', 'Right coronary artery'])).toBe(
      'Name the artery. Which artery is highlighted? Right coronary artery.',
    )
  })

  it('keep the punctuation a line already has and squeeze its spaces', () => {
    expect(joinLines(['Correct:', 'It runs   down the\tgroove.'])).toBe('Correct: It runs down the groove.')
  })
})
