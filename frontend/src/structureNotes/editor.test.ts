import { describe, expect, it, vi } from 'vitest'
import { SelectionStore } from '../selection/store.ts'
import { NoteEditor } from './editor.ts'
import { StructureNoteStore } from './store.ts'

/** An editor over its own selection and notes, with these notes already saved. */
function setUp(saved: Record<string, string> = {}) {
  const notes = new StructureNoteStore(null)
  for (const [id, text] of Object.entries(saved)) notes.write(id, text)
  const selection = new SelectionStore()
  return { notes, selection, editor: new NoteEditor(notes, selection) }
}

describe('NoteEditor', () => {
  it('starts with no note on screen', () => {
    expect(setUp().editor.getOpen()).toBeNull()
  })

  it('brings up an empty note to write, with the cursor in it', () => {
    const { editor } = setUp()
    editor.show('aorta', true)
    expect(editor.getOpen()).toEqual({ id: 'aorta', focus: true, draft: '' })
    expect(editor.hasUnsaved()).toBe(false)
  })

  it('keeps nothing until the note is saved', () => {
    const { editor, notes } = setUp()
    editor.show('aorta', true)
    editor.type('Arch')
    expect(editor.hasUnsaved()).toBe(true)
    expect(notes.getNotes()).toEqual({})
    editor.save()
    expect(notes.getNotes().aorta.text).toBe('Arch')
    expect(editor.getOpen()).toBeNull()
  })

  it('leaves the saved note as it was on cancel', () => {
    const { editor, notes } = setUp({ aorta: 'Arch' })
    editor.show('aorta', true)
    editor.type('Arch, three branches')
    editor.close()
    expect(notes.getNotes().aorta.text).toBe('Arch')
    expect(editor.getOpen()).toBeNull()
    editor.show('aorta', true)
    expect(editor.getOpen()?.draft).toBe('Arch')
  })

  it('removes a note saved empty', () => {
    const { editor, notes } = setUp({ aorta: 'Arch' })
    editor.show('aorta', true)
    editor.type('')
    editor.save()
    expect(notes.getNotes()).toEqual({})
  })

  it('deletes the saved note, along with anything typed since', () => {
    const { editor, notes } = setUp({ aorta: 'Arch', mitral_valve: 'Two cusps' })
    editor.show('aorta', true)
    editor.type('Arch, three branches')
    editor.remove()
    expect(Object.keys(notes.getNotes())).toEqual(['mitral_valve'])
    expect(editor.getOpen()).toBeNull()
  })

  it('does not bring a note up because its structure was selected', () => {
    const { editor, selection } = setUp({ aorta: 'Arch' })
    selection.click('aorta', false)
    selection.click('mitral_valve', true)
    selection.set(['aorta'])
    expect(editor.getOpen()).toBeNull()
  })

  it('brings up a saved note when asked, with its text', () => {
    const { editor, selection } = setUp({ aorta: 'Arch' })
    selection.click('aorta', false)
    editor.show('aorta', false)
    expect(editor.getOpen()).toEqual({ id: 'aorta', focus: false, draft: 'Arch' })
  })

  it('keeps a note on screen while more structures are selected, and takes it off when its own no longer is', () => {
    const { editor, selection } = setUp({ aorta: 'Arch', mitral_valve: 'Two cusps' })
    selection.click('aorta', false)
    editor.show('aorta', false)
    selection.click('mitral_valve', true)
    expect(editor.getOpen()?.id).toBe('aorta')
    selection.click('mitral_valve', false)
    expect(editor.getOpen()).toBeNull()
  })

  it('keeps a note with unsaved changes whatever is selected, until it is saved or cancelled', () => {
    const { editor, selection, notes } = setUp({ mitral_valve: 'Two cusps' })
    selection.click('aorta', false)
    editor.show('aorta', true)
    editor.type('Arch')
    selection.click('mitral_valve', false)
    expect(editor.getOpen()).toMatchObject({ id: 'aorta', draft: 'Arch' })
    selection.clear()
    expect(editor.getOpen()).toMatchObject({ id: 'aorta', draft: 'Arch' })
    editor.save()
    expect(notes.getNotes().aorta.text).toBe('Arch')
  })

  it('does not put another note over one with unsaved changes', () => {
    const { editor } = setUp({ mitral_valve: 'Two cusps' })
    editor.show('aorta', true)
    editor.type('Arch')
    editor.show('mitral_valve', true)
    expect(editor.getOpen()?.id).toBe('aorta')
    editor.close()
    editor.show('mitral_valve', true)
    expect(editor.getOpen()).toEqual({ id: 'mitral_valve', focus: true, draft: 'Two cusps' })
  })

  it('notifies subscribers on change only, with a new object each time', () => {
    const { editor } = setUp()
    const listener = vi.fn()
    editor.subscribe(listener)
    editor.close()
    editor.type('nothing is open')
    expect(listener).not.toHaveBeenCalled()
    editor.show('aorta', true)
    const first = editor.getOpen()
    editor.show('aorta', true)
    editor.type('Arch')
    editor.type('Arch')
    expect(listener).toHaveBeenCalledTimes(2)
    expect(editor.getOpen()).not.toBe(first)
  })
})
