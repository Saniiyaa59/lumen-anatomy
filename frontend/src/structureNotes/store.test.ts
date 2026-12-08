import { describe, expect, it, vi } from 'vitest'
import type { KeyValueStorage } from '../session/history.ts'
import { MAX_NOTE_LENGTH, StructureNoteStore } from './store.ts'

const KEY = 'lumen.notes.v1'

/** Browser storage held in a plain object. */
function fakeStorage(initial: Record<string, string> = {}): KeyValueStorage & { data: Record<string, string> } {
  const data = { ...initial }
  return { data, getItem: (key) => data[key] ?? null, setItem: (key, value) => void (data[key] = value) }
}

/** A store whose clock ticks 1, 2, 3… so change times are predictable. */
function makeStore(storage: KeyValueStorage | null = fakeStorage()) {
  let time = 0
  return new StructureNoteStore(storage, () => ++time)
}

describe('StructureNoteStore', () => {
  it('starts with no notes', () => {
    expect(makeStore().getNotes()).toEqual({})
  })

  it('keeps one note per structure, replacing it on a later write', () => {
    const store = makeStore()
    store.write('aorta', 'Leaves the left ventricle')
    store.write('mitral_valve', 'Two cusps')
    store.write('aorta', 'Leaves the left ventricle; arch gives three branches')
    expect(store.getNotes()).toEqual({
      aorta: { text: 'Leaves the left ventricle; arch gives three branches', updatedAt: 3 },
      mitral_valve: { text: 'Two cusps', updatedAt: 2 },
    })
  })

  it('keeps the text as typed, spaces at the ends included', () => {
    const store = makeStore()
    store.write('aorta', ' Arch \n')
    expect(store.getNotes().aorta.text).toBe(' Arch \n')
  })

  it('removes a note when its text is emptied or left as only spaces', () => {
    const store = makeStore()
    store.write('aorta', 'Arch')
    store.write('mitral_valve', 'Two cusps')
    store.write('aorta', '  \n')
    expect(Object.keys(store.getNotes())).toEqual(['mitral_valve'])
    store.write('mitral_valve', '')
    expect(store.getNotes()).toEqual({})
  })

  it('cuts a note off at the longest length allowed', () => {
    const store = makeStore()
    store.write('aorta', 'a'.repeat(MAX_NOTE_LENGTH + 50))
    expect(store.getNotes().aorta.text).toHaveLength(MAX_NOTE_LENGTH)
  })

  it('saves every change, so the notes are there after a reload', () => {
    const storage = fakeStorage()
    const store = makeStore(storage)
    store.write('aorta', 'Arch')
    store.write('mitral_valve', 'Two cusps')
    store.write('mitral_valve', '')
    expect(JSON.parse(storage.data[KEY])).toEqual({ aorta: { text: 'Arch', updatedAt: 1 } })
    expect(makeStore(storage).getNotes()).toEqual({ aorta: { text: 'Arch', updatedAt: 1 } })
  })

  it('drops saved notes that are damaged, and starts empty when nothing saved can be read', () => {
    const saved = { aorta: { text: 'Arch', updatedAt: 5 }, mitral_valve: { text: 7 }, left_atrium: null, apex: { text: ' ', updatedAt: 5 } }
    expect(makeStore(fakeStorage({ [KEY]: JSON.stringify(saved) })).getNotes()).toEqual({ aorta: { text: 'Arch', updatedAt: 5 } })
    expect(makeStore(fakeStorage({ [KEY]: 'not json' })).getNotes()).toEqual({})
    expect(makeStore(fakeStorage({ [KEY]: '["a list"]' })).getNotes()).toEqual({})
  })

  it('still works when the browser keeps nothing or refuses to save', () => {
    const none = makeStore(null)
    none.write('aorta', 'Arch')
    expect(none.getNotes().aorta.text).toBe('Arch')

    const full = makeStore({
      getItem: () => null,
      setItem: () => {
        throw new Error('quota')
      },
    })
    full.write('aorta', 'Arch')
    expect(full.getNotes().aorta.text).toBe('Arch')
  })

  it('notifies subscribers on change only, with a new notes object each time', () => {
    const store = makeStore()
    const listener = vi.fn()
    const unsubscribe = store.subscribe(listener)
    const before = store.getNotes()
    store.write('aorta', '')
    expect(listener).not.toHaveBeenCalled()
    store.write('aorta', 'Arch')
    store.write('aorta', 'Arch')
    expect(listener).toHaveBeenCalledTimes(1)
    expect(store.getNotes()).not.toBe(before)
    expect(store.getNotes()).toBe(store.getNotes())
    unsubscribe()
    store.write('aorta', '')
    expect(listener).toHaveBeenCalledTimes(1)
  })
})
