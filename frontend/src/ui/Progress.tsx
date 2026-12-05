import { playerStore, usePlayer } from "../session/player.ts";

/**
 * Where the session has got to, over the bottom-left of the 3D view: one dot
 * for each part of the plan. A dot for a part already seen goes back to it.
 * Nothing is shown outside a session, or while exploring with no plan.
 */
export default function Progress() {
  const { session, index, reached } = usePlayer();
  const total = session?.plan.length ?? 0;
  if (!session || total === 0) return null;
  const atSummary = index >= total;

  return (
    <nav className="progress" aria-label="Progress through the session">
      <ol>
        {session.plan.map((item, step) => {
          const state = step === index ? "current" : step < index ? "done" : "ahead";
          // Only parts the student has already been sent can be gone back to.
          const seen = step !== index && step <= reached && step < session.parts.length;
          return (
            <li key={item.part_id}>
              {seen ? (
                <button
                  type="button"
                  className="progress-dot"
                  data-state={state}
                  title={`Part ${step + 1}: ${item.title}`}
                  aria-label={`Go to part ${step + 1}: ${item.title}`}
                  onClick={() => playerStore.goTo(step)}
                />
              ) : (
                <span className="progress-dot" data-state={state} title={`Part ${step + 1}: ${item.title}`} aria-current={step === index ? "step" : undefined} />
              )}
            </li>
          );
        })}
      </ol>
      <span>{atSummary ? "Summary" : `Part ${index + 1} of ${total}`}</span>
    </nav>
  );
}
