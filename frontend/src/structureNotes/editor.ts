import { selectionStore, type SelectionStore } from '../selection/store.ts'
import { structureNoteStore, type StructureNoteStore } from './store.ts'

/** The note on screen. */
export interface OpenNote {
  /** The structure it is on. */
  readonly id: string
  /** Whether the student asked to write it; then the cursor goes into it. */
  readonly focus: boolean
  /** What is in its box, which is not kept until the student saves. */
  readonly draft: string
}

/**
 * Which of the student's notes is on screen, and what is typed in it.
 *
 * Lives outside React, like the selection, because three places bring a note
 * up: the icon floating on the model, a chip, and the structures panel.
 *
 * A note comes up only when one of those asks for it, never because its
 * structure was selected: a click on the model is a way of looking, and a
 * note opening on every one got in the way. A note whose structure is no
 * longer selected does go away, unless it has unsaved changes: that one stays
 * whatever is selected, and no other note can take its place, so a click on
 * the model can't lose what was typed.
 */
export class NoteEditor {
  private open: OpenNote | null = null
  private readonly listeners = new Set<() => void>()
  private readonly notes: StructureNoteStore
  private readonly selection: SelectionStore

  constructor(notes: StructureNoteStore, selection: SelectionStore) {
    this.notes = notes
    this.selection = selection
    selection.subscribe(this.followSelection)
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  readonly getOpen = (): OpenNote | null => this.open

  /** True while the note on screen differs from what is saved. */
  hasUnsaved(): boolean {
    return this.open !== null && this.open.draft !== this.savedText(this.open.id)
  }

  /** Bring up the note on a structure. Does nothing while another note has unsaved changes. */
  show(structureId: string, focus: boolean): void {
    if (this.open?.id === structureId || this.hasUnsaved()) return
    this.update({ id: structureId, focus, draft: this.savedText(structureId) })
  }

  /** Change what is in the box of the note on screen. */
  type(text: string): void {
    if (this.open && this.open.draft !== text) this.update({ ...this.open, draft: text })
  }

  /** Keep what is in the box as the structure's note, and take the note off screen. */
  save(): void {
    if (!this.open) return
    this.notes.write(this.open.id, this.open.draft)
    this.update(null)
  }

  /** Delete the structure's saved note, along with anything typed since, and take the note off screen. */
  remove(): void {
    if (!this.open) return
    this.notes.write(this.open.id, '')
    this.update(null)
  }

  /** Take the note off screen, leaving the saved note as it was. */
  close(): void {
    if (this.open) this.update(null)
  }

  private savedText(structureId: string): string {
    return this.notes.getNotes()[structureId]?.text ?? ''
  }

  /** Take away a note whose structure is no longer selected, unless that would lose what was typed. */
  private readonly followSelection = () => {
    if (this.open && !this.hasUnsaved() && !this.selection.getState().selected.includes(this.open.id)) this.update(null)
  }

  private update(open: OpenNote | null): void {
    this.open = open
    this.listeners.forEach((listener) => listener())
  }
}

export const noteEditor = new NoteEditor(structureNoteStore, selectionStore)
