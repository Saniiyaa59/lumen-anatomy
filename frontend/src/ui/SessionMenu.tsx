import { useEffect, useRef } from "react";
import { historyStore, useHistory } from "../session/history.ts";
import { playerStore, usePlayer } from "../session/player.ts";

const DAY = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const TIME = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

/** "2:40 PM" for today, "Nov 14" for earlier days. */
function when(startedAt: number): string {
  const date = new Date(startedAt);
  return date.toDateString() === new Date().toDateString() ? TIME.format(date) : DAY.format(date);
}

interface SessionMenuProps {
  onClose: () => void;
}

/**
 * The menu under the top bar's "Lumen" button: start a new session, and reopen past ones.
 *
 * It closes when something in it is chosen, on Escape, and on a click anywhere
 * else. The history is kept in this browser only (see session/history.ts).
 */
export default function SessionMenu({ onClose }: SessionMenuProps) {
  const entries = useHistory();
  const { runId } = usePlayer();
  const menu = useRef<HTMLElement>(null);

  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Element | null;
      // The button that opened the menu closes it itself; closing here too would open it again.
      if (target && (menu.current?.contains(target) || target.closest("[aria-controls='sessions']"))) return;
      onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);

  // A new session begins at the start screen, where the student says what they need.
  const newSession = () => {
    playerStore.close();
    onClose();
  };
  const open = (id: string) => {
    historyStore.open(id);
    onClose();
  };

  return (
    <nav className="menu" id="sessions" aria-label="Sessions" ref={menu}>
      <button type="button" className="menu-new" onClick={newSession}>
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
          <path d="M12 5v14M5 12h14" />
        </svg>
        <span>New session</span>
      </button>

      <h2>History</h2>
      {entries.length === 0 ? (
        <p className="menu-empty">Sessions you start will be listed here.</p>
      ) : (
        <ul className="menu-list">
          {entries.map((entry) => (
            <li key={entry.runId} data-current={entry.runId === runId}>
              <button type="button" className="menu-entry" aria-current={entry.runId === runId ? "page" : undefined} onClick={() => open(entry.runId)}>
                <span className="menu-entry-title">{entry.request}</span>
                <span className="menu-entry-when">{when(entry.startedAt)}</span>
              </button>
              <button type="button" className="menu-remove" aria-label={`Remove ${entry.request} from the history`} title="Remove" onClick={() => historyStore.remove(entry.runId)}>
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="menu-note">Kept in this browser only.</p>
    </nav>
  );
}
