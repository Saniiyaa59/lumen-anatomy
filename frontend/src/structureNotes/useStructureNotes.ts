import { useSyncExternalStore } from 'react'
import { noteEditor, type OpenNote } from './editor.ts'
import { structureNoteStore, type StructureNotes } from './store.ts'

export function useStructureNotes(): StructureNotes {
  return useSyncExternalStore(structureNoteStore.subscribe, structureNoteStore.getNotes)
}

/** The note on screen, or null. */
export function useOpenNote(): OpenNote | null {
  return useSyncExternalStore(noteEditor.subscribe, noteEditor.getOpen)
}
