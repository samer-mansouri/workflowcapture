import type { RawRecordingPayload } from './types'

export type ImportCandidate = { name: string; recording: RawRecordingPayload }

/** Read an extension export, either the bare recording or one wrapped with a name. */
export function parseRecording(text: string): ImportCandidate {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new Error('This is not valid JSON. Export the recording again from the extension.')
  }
  const wrapper = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : null
  const recording = (wrapper?.recording && typeof wrapper.recording === 'object' ? wrapper.recording : wrapper) as
    | Partial<RawRecordingPayload>
    | null
  if (!recording || !Array.isArray(recording.events)) {
    throw new Error('This file is not a recording: it has no list of events.')
  }
  return {
    name: typeof wrapper?.name === 'string' ? wrapper.name : '',
    recording: recording as RawRecordingPayload,
  }
}
