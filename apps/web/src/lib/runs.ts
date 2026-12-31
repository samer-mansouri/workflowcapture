import { orderedParameters } from './describe'
import { millisecondsBetween } from './format'
import { REDACTED, isSensitiveName } from './sensitive'
import type { Action, Definition, Execution, ExecutionEvent } from './types'

export type RunStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'uncertain'

export const RUN_STATUSES: RunStatus[] = ['queued', 'running', 'succeeded', 'uncertain', 'failed']

export const STATUS_LABELS: Record<string, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
  uncertain: 'Uncertain',
}

export function isFinished(status: string): boolean {
  return status !== 'queued' && status !== 'running'
}

/**
 * - `current` is inferred: the worker reports a step once it finishes, so the step after the
 *   last report is the one in progress. It is only inferred when the workflow has no branches.
 * - `unknown` means the run stopped without reporting this step, so it may or may not have happened.
 */
export type StepState = 'done' | 'current' | 'pending' | 'skipped' | 'failed' | 'uncertain' | 'unknown' | 'not_run'

export type StepProgress = {
  action: Action
  state: StepState
  error: string | null
  finishedAt: string | null
  durationMs: number | null
  recoveries: ExecutionEvent[]
}

export type RunProgress = {
  steps: StepProgress[]
  /** The final check, or null when the workflow does not define one. */
  confirmation: StepState | null
  completed: number
}

export function sortedEvents(execution: Execution): ExecutionEvent[] {
  return [...(execution.events || [])].sort((a, b) => a.seq - b.seq)
}

export function deriveProgress(execution: Execution, definition: Definition): RunProgress {
  const events = sortedEvents(execution)
  const actions = definition.actions || []
  const finished = isFinished(execution.status)
  const hasBranch = actions.some((action) => action.kind === 'branch')

  const outcome = new Map<string, ExecutionEvent>()
  const recoveries = new Map<string, ExecutionEvent[]>()
  let finalCheckFailed = false
  for (const event of events) {
    if (!event.action_id) continue
    if (event.event_type === 'recovery') {
      if (event.status === 'uncertain') continue
      recoveries.set(event.action_id, [...(recoveries.get(event.action_id) || []), event])
      continue
    }
    if (event.event_type !== 'action' || event.status === 'started') continue
    if (event.status === 'failed' && outcome.get(event.action_id)?.status === 'succeeded') {
      // The step itself finished; the worker attributes a failed final check to the last step.
      finalCheckFailed = true
      continue
    }
    outcome.set(event.action_id, event)
  }

  let lastReported = -1
  let failedStep = false
  actions.forEach((action, index) => {
    const event = outcome.get(action.id)
    if (!event) return
    lastReported = index
    if (event.status === 'failed') failedStep = true
  })

  let previousTime = events.find((event) => event.event_type === 'execution' && event.status === 'running')?.created_at
  const steps = actions.map((action, index): StepProgress => {
    const event = outcome.get(action.id)
    const base = { action, error: event?.error || null, recoveries: recoveries.get(action.id) || [] }
    if (event) {
      const durationMs = millisecondsBetween(previousTime, event.created_at)
      previousTime = event.created_at
      const state: StepState =
        event.status === 'succeeded'
          ? 'done'
          : event.status === 'skipped'
            ? 'skipped'
            : execution.status === 'uncertain'
              ? 'uncertain'
              : 'failed'
      return { ...base, state, finishedAt: event.created_at, durationMs }
    }
    let state: StepState
    if (index < lastReported) state = 'skipped'
    else if (!finished) {
      state = execution.status === 'running' && !hasBranch && index === lastReported + 1 ? 'current' : 'pending'
    } else if (execution.status === 'uncertain' && !failedStep) state = 'unknown'
    else if (execution.status === 'succeeded') state = 'skipped'
    else state = 'not_run'
    return { ...base, state, finishedAt: null, durationMs: null }
  })

  const allReported = actions.length > 0 && lastReported === actions.length - 1 && !failedStep
  let confirmation: StepState | null = null
  if ((definition.postconditions || []).length > 0) {
    if (execution.status === 'succeeded') confirmation = 'done'
    else if (!finished) confirmation = execution.status === 'running' && allReported ? 'current' : 'pending'
    else if (execution.status === 'uncertain') confirmation = failedStep ? 'not_run' : allReported ? 'uncertain' : 'unknown'
    else confirmation = finalCheckFailed ? 'failed' : 'not_run'
  }
  return { steps, confirmation, completed: steps.filter((step) => step.state === 'done').length }
}

export function runDuration(execution: Execution): number | null {
  const started = (execution.events || []).find(
    (event) => event.event_type === 'execution' && event.status === 'running',
  )?.created_at
  return millisecondsBetween(started || execution.created_at, execution.finished_at)
}

export function wasRepaired(execution: Execution): boolean {
  return (execution.events || []).some((event) => event.event_type === 'recovery' && event.status === 'repaired')
}

/** Inputs in workflow order, with secrets removed even if a server ever returned them. */
export function visibleInputs(
  execution: Execution,
  definition?: Definition,
): Array<{ name: string; value: unknown; hidden: boolean }> {
  const order = definition ? orderedParameters(definition).map(([name]) => name) : []
  const names = [
    ...order.filter((name) => name in execution.inputs),
    ...Object.keys(execution.inputs).filter((name) => !order.includes(name)),
  ]
  return names.map((name) => {
    const value = execution.inputs[name]
    const hidden = value === REDACTED || isSensitiveName(name)
    return { name, value: hidden ? null : value, hidden }
  })
}

/** A value that helps a person recognise a run, such as the customer name it was given. */
export function runSubject(execution: Execution, definition?: Definition): string | null {
  const candidates = visibleInputs(execution, definition).filter(
    (item) => !item.hidden && typeof item.value === 'string' && item.value.trim() && !/user|login|sign_?in/i.test(item.name),
  )
  const preferred =
    candidates.find((item) => /(?:^|_)(?:name|title|subject|label)$/i.test(item.name)) ||
    candidates.find((item) => /name|title|subject|reference|email/i.test(item.name))
  return preferred ? String(preferred.value) : null
}

export type Outcome = { title: string; explanation: string; nextStep?: string }

export function explainOutcome(execution: Execution, definition?: Definition): Outcome {
  const writes = definition ? definition.actions.some((action) => action.side_effect) : true
  switch (execution.status) {
    case 'queued':
      return { title: 'Waiting for the worker', explanation: 'The run starts as soon as the worker is free.' }
    case 'running':
      return {
        title: 'Running',
        explanation: 'The worker is carrying out the steps in its own browser. This page updates by itself.',
      }
    case 'succeeded':
      return {
        title: writes ? 'Succeeded, and the save was confirmed' : 'Succeeded',
        explanation: writes
          ? 'After the last step the application showed the evidence this workflow asks for.'
          : 'Every step finished.',
      }
    case 'failed':
      return {
        title: 'Failed',
        explanation: writes
          ? 'The run stopped before it reached a step that saves data.'
          : 'The run stopped before it finished.',
        nextStep: 'Fix the cause shown on the step that failed, then run it again.',
      }
    case 'uncertain':
      return {
        title: 'Uncertain: the save may or may not have happened',
        explanation:
          'WorkflowCapture could not confirm the result, so it does not report success and will not try again by itself.',
        nextStep:
          'Look for the record in the application before running this again. Running it twice could create a duplicate.',
      }
    default:
      return { title: execution.status, explanation: '' }
  }
}
