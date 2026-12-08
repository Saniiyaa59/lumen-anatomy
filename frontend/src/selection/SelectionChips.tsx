import { displayName } from '../registry.ts'
import { noteEditor } from '../structureNotes/editor.ts'
import NoteCard, { NoteIcon } from '../structureNotes/NoteCard.tsx'
import { useOpenNote, useStructureNotes } from '../structureNotes/useStructureNotes.ts'
import { selectionStore } from './store.ts'
import { useSelection } from './useSelection.ts'

interface SelectionChipsProps {
  /** Whether the student's own notes can be opened. Off while a question is open, when a note could give the answer away. */
  notesAllowed: boolean
}

/**
 * The selected structures as removable chips, in click order. Each chip opens
 * the student's note on its structure, and the note on screen is drawn here;
 * see structureNotes/editor.ts.
 */
export default function SelectionChips({ notesAllowed }: SelectionChipsProps) {
  const { selected } = useSelection()
  const notes = useStructureNotes()
  const open = useOpenNote()
  const unsaved = open !== null && open.draft !== (notes[open.id]?.text ?? '')

  return (
    <>
      {selected.length === 0 ? (
        <p className="selection-hint">Click a structure to select it. Shift- or ⌘-click to add more.</p>
      ) : (
        <ul className="chips" aria-label="Selected structures">
          {selected.map((id, index) => {
            const name = displayName(id)
            const isOpen = open?.id === id
            const noteLabel = notes[id] ? `Your note on ${name}` : `Add a note on ${name}`
            // Another note can't be opened over one with unsaved changes.
            const blocked = unsaved && !isOpen
            return (
              <li className="chip" key={id}>
                <span className="chip-order">{index + 1}</span>
                {name}
                {notesAllowed && (
                  <button
                    type="button"
                    className="chip-note"
                    data-has-note={Boolean(notes[id])}
                    aria-expanded={isOpen}
                    aria-label={noteLabel}
                    title={blocked && open ? `Save or cancel your note on ${displayName(open.id)} first` : noteLabel}
                    disabled={blocked}
                    onClick={() => {
                      if (!isOpen) noteEditor.show(id, true)
                      else if (!unsaved) noteEditor.close()
                    }}
                  >
                    <NoteIcon />
                  </button>
                )}
                <button type="button" className="chip-remove" aria-label={`Remove ${name}`} onClick={() => selectionStore.remove(id)}>
                  ×
                </button>
              </li>
            )
          })}
          {selected.length === 1 && <li className="selection-hint">Shift- or ⌘-click to add more</li>}
        </ul>
      )}
      {notesAllowed && open && <NoteCard key={open.id} note={open} />}
    </>
  )
}
