import { useState } from 'react'
import { displayName } from '../registry.ts'
import { noteEditor, type OpenNote } from './editor.ts'
import { MAX_NOTE_LENGTH } from './store.ts'
import { useStructureNotes } from './useStructureNotes.ts'

/** A small page: the mark for a student's note, on a chip and in the structure list. The same one floats on the model (viewer/noteMarks.ts). */
export function NoteIcon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6 3h9l4 4v14H6z" />
      <path d="M9.5 11h6M9.5 15h6" />
    </svg>
  )
}

interface NoteCardProps {
  /** The note on screen; see editor.ts. */
  note: OpenNote
}

/**
 * The student's note on one structure. Nothing is kept until Save; Cancel
 * closes the card and leaves the note as it was. A saved note can be deleted,
 * after the card asks once whether to; saving an emptied note removes it too.
 * Give it the structure's ID as its `key`, so the cursor goes into a note the
 * student asked to write.
 */
export default function NoteCard({ note }: NoteCardProps) {
  const saved = useStructureNotes()[note.id]
  const name = displayName(note.id)
  const changed = note.draft !== (saved?.text ?? '')
  /** True once Delete has been pressed, while the card asks whether to go through with it. */
  const [deleting, setDeleting] = useState(false)

  return (
    <section className="note-card" aria-label={`Your note on ${name}`}>
      <header className="note-card-header">
        <h2 title={name}>Note on {name}</h2>
        {saved && !deleting && (
          <button type="button" className="note-card-delete" onClick={() => setDeleting(true)}>
            Delete
          </button>
        )}
      </header>
      <textarea
        className="note-card-text"
        aria-label={`Your note on ${name}`}
        placeholder="Write what you want to remember about this structure."
        rows={5}
        maxLength={MAX_NOTE_LENGTH}
        autoFocus={note.focus}
        value={note.draft}
        // Start writing after what is already there, not before it.
        onFocus={(event) => event.currentTarget.setSelectionRange(note.draft.length, note.draft.length)}
        onChange={(event) => noteEditor.type(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && changed) noteEditor.save()
          // Esc must not throw away what was typed; Cancel is there for that.
          else if (event.key === 'Escape' && !changed) noteEditor.close()
        }}
      />
      {deleting ? (
        <div className="note-card-foot" role="alert">
          <p>Delete this note?</p>
          <button type="button" className="note-card-button" onClick={() => setDeleting(false)}>
            Keep
          </button>
          <button type="button" className="note-card-button note-card-danger" onClick={() => noteEditor.remove()}>
            Delete
          </button>
        </div>
      ) : (
        <div className="note-card-foot">
          <p>{changed ? 'Not saved yet' : saved ? 'Saved in this browser' : 'No note yet'}</p>
          <button type="button" className="note-card-button" onClick={() => noteEditor.close()}>
            Cancel
          </button>
          <button type="button" className="note-card-button note-card-save" disabled={!changed} title="Save (Ctrl+Enter)" onClick={() => noteEditor.save()}>
            Save
          </button>
        </div>
      )}
    </section>
  )
}
