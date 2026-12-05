import { useCallback, useEffect, useRef, useState } from 'react'
import { getHealth } from './api.ts'
import SelectionChips from './selection/SelectionChips.tsx'
import { selectionStore } from './selection/store.ts'
import { namesHidden as namesGiveAway, usePlayer } from './session/player.ts'
import PositionReadout from './ui/PositionReadout.tsx'
import Progress from './ui/Progress.tsx'
import SessionMenu from './ui/SessionMenu.tsx'
import SessionThread from './ui/SessionThread.tsx'
import SplitHandle from './ui/SplitHandle.tsx'
import StructurePanel from './ui/StructurePanel.tsx'
import Viewer, { type ViewerHandle } from './viewer/Viewer.tsx'

type BackendState = 'checking' | 'ok' | 'down'

/** What is open under the top bar. One at a time: they share the same corner. */
type Popover = 'sessions' | 'structures' | null

const STATUS_LABEL: Record<BackendState, string> = {
  checking: 'Backend: checking…',
  ok: 'Backend: connected',
  down: 'Backend: unreachable',
}

/** Width of the session column, in pixels: where it starts, and how narrow it may get. */
const THREAD_WIDTH = 420
const THREAD_MIN = 340
/** The session column may take at most this share of the window, so the model always keeps room. */
const THREAD_MAX_SHARE = 0.6

const WIDTH_KEY = 'lumen.threadWidth'

/** A small setting kept in this browser. Falls back quietly when storage is blocked. */
function readSetting(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeSetting(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // Not saved; the setting still holds until the page is closed.
  }
}

const threadMax = () => Math.max(THREAD_MIN, Math.round(window.innerWidth * THREAD_MAX_SHARE))

const clampThread = (width: number) => Math.max(THREAD_MIN, Math.min(threadMax(), Math.round(width)))

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || ['INPUT', 'TEXTAREA'].includes(target.tagName))
}

export default function App() {
  const [backend, setBackend] = useState<BackendState>('checking')
  const [showLabels, setShowLabels] = useState(true)
  const [popover, setPopover] = useState<Popover>(null)
  const [threadWidth, setThreadWidth] = useState(() => clampThread(Number(readSetting(WIDTH_KEY)) || THREAD_WIDTH))
  const viewerRef = useRef<ViewerHandle>(null)
  const player = usePlayer()
  const inSession = player.session !== null
  // While a case asks for a place, or a question asks what is highlighted, names on the model would give it away.
  const namesHidden = namesGiveAway(player)

  useEffect(() => {
    let cancelled = false
    getHealth()
      .then(() => !cancelled && setBackend('ok'))
      .catch(() => !cancelled && setBackend('down'))
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !isTyping(event.target)) selectionStore.clear()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  // A narrower window can leave the session column wider than its share allows.
  useEffect(() => {
    const onResize = () => setThreadWidth((width) => clampThread(width))
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // The 3D view learns its new width a frame or two after the layout changes, so
  // the camera is re-aimed at what the session is showing only after that.
  const reframeSoon = () => requestAnimationFrame(() => requestAnimationFrame(() => viewerRef.current?.reframe()))

  const toggle = (which: Exclude<Popover, null>) => setPopover((open) => (open === which ? null : which))
  const closePopover = useCallback(() => setPopover(null), [])

  const resizeThread = useCallback((width: number) => setThreadWidth(clampThread(width)), [])

  // When the border stops moving, remember the width and re-aim the camera.
  const resizeDone = () => {
    setThreadWidth((width) => {
      writeSetting(WIDTH_KEY, String(width))
      return width
    })
    reframeSoon()
  }

  return (
    <div className="app">
      <main className="stage">
        <Viewer showLabels={showLabels && !namesHidden} showNames={!namesHidden} ref={viewerRef} />
        <div className="topbar">
          <button
            type="button"
            className="topbar-brand"
            aria-expanded={popover === 'sessions'}
            aria-controls="sessions"
            title="New session and history"
            onClick={() => toggle('sessions')}
          >
            <svg className="topbar-mark" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 20.5s-7.5-4.6-7.5-10.4A4.1 4.1 0 0 1 12 7.6a4.1 4.1 0 0 1 7.5 2.5c0 5.8-7.5 10.4-7.5 10.4z" />
            </svg>
            Lumen
            <svg className="topbar-chevron" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M6 9l6 6 6-6" />
            </svg>
          </button>
          <span className="topbar-divider" aria-hidden="true" />
          <button
            type="button"
            className="toggle toggle-plain"
            title="Return to the starting view"
            onClick={() => viewerRef.current?.resetView()}
          >
            Recenter
          </button>
          <button
            type="button"
            className="toggle"
            aria-pressed={showLabels}
            onClick={() => setShowLabels((shown) => !shown)}
          >
            <span className="toggle-track" aria-hidden="true" />
            Labels
          </button>
          <button
            type="button"
            className="toggle toggle-plain"
            aria-expanded={popover === 'structures'}
            aria-controls="structures"
            onClick={() => toggle('structures')}
          >
            Structures
          </button>
          <span className="topbar-divider" aria-hidden="true" />
          <div className="status" data-state={backend} title={STATUS_LABEL[backend]}>
            <span className="status-text">{STATUS_LABEL[backend]}</span>
          </div>
        </div>
        {popover === 'sessions' && <SessionMenu onClose={closePopover} />}
        {popover === 'structures' && <StructurePanel onClose={closePopover} />}
        <div className="selection-bar">
          <SelectionChips />
        </div>
        {!inSession && <PositionReadout />}
        <div className="stage-foot">
          <Progress />
          <footer className="disclaimer">Lumen is an educational prototype. It does not give medical advice.</footer>
        </div>
      </main>
      <SplitHandle
        width={threadWidth}
        min={THREAD_MIN}
        max={threadMax()}
        onResize={resizeThread}
        onDone={resizeDone}
        onReset={() => setThreadWidth(clampThread(THREAD_WIDTH))}
      />
      <div className="thread-column" style={{ width: threadWidth }}>
        <SessionThread />
      </div>
    </div>
  )
}
