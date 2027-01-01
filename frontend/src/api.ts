import { learnerId } from './learner.ts'
import type { SessionOptions } from './session/options.ts'
import type { Answer } from './session/format.ts'

const API_BASE = import.meta.env.VITE_API_BASE ?? 'http://localhost:8000'

export interface HealthResponse {
  status: string
}

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE}/api/health`)
  if (!response.ok) {
    throw new Error(`Health check failed: ${response.status}`)
  }
  return response.json()
}

/** Where the backend gets study sessions from: its built-in sample, or the agent that calls Claude. */
export async function getTutorSource(): Promise<'sample' | 'agent'> {
  const response = await fetch(`${API_BASE}/api/tutor`)
  if (!response.ok) throw new Error(`Tutor check failed: ${response.status}`)
  const reply = (await response.json()) as { source?: string }
  return reply.source === 'agent' ? 'agent' : 'sample'
}

/** A case or question the student got wrong in an earlier session, as the backend remembers it (backend/app/learners.py). */
export interface RememberedMiss {
  when: number
  session_id: string
  part_id: string
  request: string
  title: string
  question: string
  /** Each wrong pick or click, in words, in order. */
  picked: string[]
  /** The answer, in words. */
  right: string
  solved: boolean
  kind: 'click_case' | 'multiple_choice'
}

export interface LearnerMemory {
  sessions: number
  misses: RememberedMiss[]
  topics: { name: string; status: 'solid' | 'shaky'; when: number }[]
}

/** What the tutor remembers about this browser's student, or null when there is no id or the backend can't say. */
export async function getLearnerMemory(): Promise<LearnerMemory | null> {
  const learner = learnerId()
  if (!learner) return null
  try {
    const response = await fetch(`${API_BASE}/api/learners/${encodeURIComponent(learner)}`)
    if (!response.ok) return null
    const reply = (await response.json()) as Partial<LearnerMemory>
    return { sessions: reply.sessions ?? 0, misses: reply.misses ?? [], topics: reply.topics ?? [] }
  } catch {
    return null
  }
}

/** A request to the backend that failed, with a message fit to show the student. */
export class ApiError extends Error {
  /** The HTTP status, or null when the backend could not be reached at all. */
  readonly status: number | null

  constructor(message: string, status: number | null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function post(path: string, body?: unknown): Promise<unknown> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError("The backend can't be reached. Check that it is running.", null)
  }
  if (!response.ok) {
    // FastAPI puts the reason in `detail`: a sentence for our own errors, a list for a malformed body.
    const detail: unknown = await response
      .json()
      .then((reply: { detail?: unknown }) => reply.detail)
      .catch(() => undefined)
    throw new ApiError(typeof detail === 'string' ? detail : `The backend refused the request (${response.status}).`, response.status)
  }
  return response.json()
}

/** A PDF of the student's notes, base64-encoded. */
export interface NotesUpload {
  filename: string
  data: string
}

// Study sessions; see docs/session_format.md. Replies are returned unchecked:
// the caller checks them against the format and the loaded model.

/**
 * `progressKey` is any string the browser makes up, to ask with getProgress what the tutor is doing before the session has an id.
 * `selected` is what the student had selected on the model when they asked, so the tutor knows what "this" means.
 */
export function startSession(
  request: string,
  notes: NotesUpload | null,
  progressKey?: string,
  options?: SessionOptions,
  selected: readonly string[] = [],
): Promise<unknown> {
  const learner = learnerId()
  return post('/api/sessions', {
    request,
    notes,
    ...(options ?? {}),
    ...(progressKey ? { progress_key: progressKey } : {}),
    ...(learner ? { learner_id: learner } : {}),
    ...(selected.length > 0 ? { selected } : {}),
  })
}

/** One piece of work the tutor has under way, for the student to read while they wait. */
export interface Working {
  stage: string
  doing: string
  detail: string | null
  seconds: number
}

/** What the tutor is doing now, by session id or by the key sent when starting. Nothing on any failure: it is only a nicety. */
export async function getProgress(key: string): Promise<Working[]> {
  try {
    const response = await fetch(`${API_BASE}/api/sessions/progress/${encodeURIComponent(key)}`)
    if (!response.ok) return []
    const reply = (await response.json()) as { working?: Working[] }
    return Array.isArray(reply.working) ? reply.working : []
  } catch {
    return []
  }
}

export function replyToTutor(sessionId: string, text: string): Promise<unknown> {
  return post(`/api/sessions/${sessionId}/reply`, { text })
}

/** Something the student says mid-session, with what they have selected and the part on screen. */
export interface ChatMessage {
  text: string
  selected: readonly string[]
  part_id: string | null
  /** The step of the code animation on screen, counted from 0, when the question is asked from it. */
  step?: number
}

export function chat(sessionId: string, message: ChatMessage): Promise<unknown> {
  return post(`/api/sessions/${sessionId}/chat`, message)
}

/**
 * The session's next part. `have` is how many of its parts are already on screen, so one that never arrived is sent again.
 * An animation takes minutes to build, longer than a host keeps a silent request open, so the backend
 * answers `pending` every so often and is asked again.
 */
export async function nextPart(sessionId: string, have: number): Promise<unknown> {
  for (;;) {
    const reply = await post(`/api/sessions/${sessionId}/next`, { have, poll: true })
    if ((reply as { pending?: boolean } | null)?.pending !== true) return reply
  }
}

/** Tell the backend that a part's animation stopped, and why. It answers with the part rewritten, or refuses if nothing can be done. */
export function repairPart(sessionId: string, partId: string, error: string): Promise<unknown> {
  return post(`/api/sessions/${sessionId}/parts/${encodeURIComponent(partId)}/repair`, { error: error.slice(0, 2000) })
}

export function sendAnswer(sessionId: string, answer: Answer): Promise<unknown> {
  return post(`/api/sessions/${sessionId}/answers`, answer)
}

export function finishSession(sessionId: string): Promise<unknown> {
  return post(`/api/sessions/${sessionId}/finish`)
}
