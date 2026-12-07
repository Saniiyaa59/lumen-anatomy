/**
 * The chat's microphone: record a clip in the browser and turn it into text with the
 * backend's Whisper (backend/app/speech.py).
 */

const API_BASE = import.meta.env.VITE_API_BASE ?? 'http://localhost:8000'

/** A recording in progress: stop it for the clip, or cancel it for nothing. */
export interface Recording {
  stop(): Promise<Blob>
  cancel(): void
}

/** Whether this browser can record at all; it can't on a page that isn't localhost or https. */
export function canRecord(): boolean {
  return typeof window !== 'undefined' && typeof MediaRecorder !== 'undefined' && !!navigator.mediaDevices?.getUserMedia
}

/** Start recording from the microphone. Asks for permission the first time; rejects if it is refused. */
export async function startRecording(): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
  const recorder = new MediaRecorder(stream)
  const chunks: Blob[] = []
  recorder.ondataavailable = (event) => {
    if (event.data.size > 0) chunks.push(event.data)
  }
  const release = () => stream.getTracks().forEach((track) => track.stop())
  recorder.start()
  return {
    stop: () =>
      new Promise<Blob>((resolve) => {
        recorder.onstop = () => {
          release()
          resolve(new Blob(chunks, { type: recorder.mimeType || 'audio/webm' }))
        }
        recorder.stop()
      }),
    cancel: () => {
      recorder.onstop = release
      if (recorder.state !== 'inactive') recorder.stop()
      else release()
    },
  }
}

async function toBase64(blob: Blob): Promise<string> {
  const bytes = new Uint8Array(await blob.arrayBuffer())
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(binary)
}

/** What was said in the clip, from the backend's Whisper; empty if nothing was. */
export async function transcribe(clip: Blob): Promise<string> {
  const response = await fetch(`${API_BASE}/api/speech/transcribe`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ audio: await toBase64(clip), mime: clip.type }),
  })
  if (!response.ok) {
    const reply = (await response.json().catch(() => null)) as { detail?: string } | null
    throw new Error(reply?.detail ?? `transcription failed (${response.status})`)
  }
  return ((await response.json()) as { text: string }).text
}
