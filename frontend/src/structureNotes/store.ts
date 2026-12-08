import type { KeyValueStorage } from '../session/history.ts'

/** What the student wrote about one structure. */
export interface StructureNote {
  text: string
  /** When it was last changed, in milliseconds (`Date.now()`). */
  updatedAt: number
}

/** The student's notes by structure ID. A structure without a note has no entry. */
export type StructureNotes = Readonly<Record<string, StructureNote>>

const STORAGE_KEY = 'lumen.notes.v1'
/** A longer note is cut off here. */
export const MAX_NOTE_LENGTH = 2000

/**
 * The student's own notes, one per structure, kept in this browser only.
 *
 * These are not the captions a session pins to the model (viewer/notes.ts) nor
 * the lecture notes a student uploads: they are what the student types about a
 * selected structure. Like the session history, this stands in for real
 * storage; the tutor does not see them.
 */
export class StructureNoteStore {
  private notes: StructureNotes
  private readonly listeners = new Set<() => void>()
  private readonly storage: KeyValueStorage | null
  private readonly now: () => number

  constructor(storage: KeyValueStorage | null, now: () => number = Date.now) {
    this.storage = storage
    this.now = now
    this.notes = this.load()
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  readonly getNotes = (): StructureNotes => this.notes

  /** Save the note on a structure. Text that is empty or only spaces removes the note. */
  write(structureId: string, text: string): void {
    const kept = text.slice(0, MAX_NOTE_LENGTH)
    const current = this.notes[structureId]
    if (kept.trim() === '') {
      if (current) this.save(Object.fromEntries(Object.entries(this.notes).filter(([id]) => id !== structureId)))
    } else if (current?.text !== kept) {
      this.save({ ...this.notes, [structureId]: { text: kept, updatedAt: this.now() } })
    }
  }

  private save(notes: StructureNotes): void {
    this.notes = notes
    try {
      this.storage?.setItem(STORAGE_KEY, JSON.stringify(notes))
    } catch {
      // Storage is full or blocked: the notes still hold until the page is closed.
    }
    this.listeners.forEach((listener) => listener())
  }

  /** Read saved notes, dropping any that are damaged. */
  private load(): StructureNotes {
    try {
      const saved: unknown = JSON.parse(this.storage?.getItem(STORAGE_KEY) ?? '{}')
      if (typeof saved !== 'object' || saved === null || Array.isArray(saved)) return {}
      return Object.fromEntries(
        Object.entries(saved).filter(
          ([, note]) => typeof note?.text === 'string' && note.text.trim() !== '' && typeof note.updatedAt === 'number',
        ),
      )
    } catch {
      return {}
    }
  }
}

function browserStorage(): KeyValueStorage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export const structureNoteStore = new StructureNoteStore(typeof window === 'undefined' ? null : browserStorage())
