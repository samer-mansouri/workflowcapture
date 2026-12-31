import type { ReactNode } from 'react'
import { describeAction, describeCondition, formatSelector, stepCategory } from '../lib/describe'
import { formatDuration } from '../lib/format'
import { STATUS_LABELS, isFinished, type RunProgress, type StepProgress, type StepState } from '../lib/runs'
import type { Action, Condition, Definition } from '../lib/types'
import { Icon, type IconName } from './Icon'
import { Sentence } from './Prose'

const STATE_GLYPHS: Partial<Record<StepState, IconName>> = {
  done: 'check',
  failed: 'cross',
  uncertain: 'question',
  unknown: 'question',
  skipped: 'minus',
}

export const STATE_LABELS: Record<StepState, string> = {
  done: 'Done',
  current: 'In progress',
  pending: 'Waiting',
  skipped: 'Skipped',
  failed: 'Failed',
  uncertain: 'Not confirmed',
  unknown: 'Not known',
  not_run: 'Not run',
}

function StepDetails({ action, position }: { action: Action; position: (id: string) => number }) {
  const selectors = action.selectors || []
  return (
    <dl className="step-details">
      <div>
        <dt>Step ID</dt>
        <dd>
          <code>{action.id}</code>
        </dd>
      </div>
      {action.url && (
        <div>
          <dt>Address</dt>
          <dd>
            <code>{action.url}</code>
          </dd>
        </div>
      )}
      {selectors.length > 0 && (
        <div>
          <dt>Finds the element by</dt>
          <dd>
            <ol className="selector-list">
              {selectors.map((selector, index) => (
                <li key={index}>
                  <code>{formatSelector(selector)}</code>
                </li>
              ))}
            </ol>
          </dd>
        </div>
      )}
      {action.condition && !['wait', 'assert', 'branch'].includes(action.kind) && (
        <div>
          <dt>Runs only if</dt>
          <dd>
            <Sentence fragments={describeCondition(action.condition)} />
          </dd>
        </div>
      )}
      {action.kind === 'branch' && (
        <div>
          <dt>Continues at</dt>
          <dd>
            Step {position(action.then || '')} if true, otherwise step {position(action.otherwise || '')}
          </dd>
        </div>
      )}
      {action.postcondition && (
        <div>
          <dt>Then checks that</dt>
          <dd>
            <Sentence fragments={describeCondition(action.postcondition)} />
          </dd>
        </div>
      )}
      {(action.evidence || []).length > 0 && (
        <div>
          <dt>Recorded in</dt>
          <dd>{(action.evidence || []).join(', ')}</dd>
        </div>
      )}
      {(action.timeout_ms || (action.retries ?? 0) > 0) && (
        <div>
          <dt>Limits</dt>
          <dd>
            {[
              action.timeout_ms ? `${formatDuration(action.timeout_ms)} at most` : '',
              action.retries ? `retried up to ${action.retries} times` : '',
            ]
              .filter(Boolean)
              .join(', ')}
          </dd>
        </div>
      )}
    </dl>
  )
}

function ConfirmationText({ conditions }: { conditions: Condition[] }) {
  return (
    <>
      Confirm that{' '}
      {conditions.map((condition, index) => (
        <span key={index}>
          {index > 0 && ', and that '}
          <Sentence fragments={describeCondition(condition)} />
        </span>
      ))}
    </>
  )
}

/**
 * The path of a workflow, from first step to final check. With `progress` it shows a run: the line
 * is solid as far as the run got and broken from the point where it stopped.
 */
export function StepTrack({
  definition,
  progress,
  renderExtra,
}: {
  definition: Definition
  progress?: RunProgress
  renderExtra?: (step: StepProgress) => ReactNode
}) {
  const actions = definition.actions || []
  const position = (id: string) => actions.findIndex((action) => action.id === id) + 1
  const conditions = definition.postconditions || []
  return (
    <ol className={progress ? 'track track-run' : 'track'}>
      {(definition.preconditions || []).length > 0 && (
        <li className="track-step track-check" data-state={progress ? 'done' : undefined}>
          <span className="track-number" />
          <span className="track-node">
            <Icon name="check" size={14} />
          </span>
          <div className="track-body">
            <div className="track-title">
              Before starting, check that{' '}
              {(definition.preconditions || []).map((condition, index) => (
                <span key={index}>
                  {index > 0 && ', and that '}
                  <Sentence fragments={describeCondition(condition)} />
                </span>
              ))}
            </div>
          </div>
        </li>
      )}
      {actions.map((action, index) => {
        const step = progress?.steps[index]
        const state = step?.state
        const glyph = state ? STATE_GLYPHS[state] : action.side_effect ? 'save' : stepCategory(action.kind)
        const extra = step && renderExtra?.(step)
        return (
          <li
            key={`${action.id}-${index}`}
            className={action.side_effect ? 'track-step track-write' : 'track-step'}
            data-state={state}
            aria-current={state === 'current' ? 'step' : undefined}
          >
            <span className="track-number">{index + 1}</span>
            <span className="track-node">{glyph && <Icon name={glyph} size={14} />}</span>
            <div className="track-body">
              <details>
                <summary>
                  <span className="track-text">
                    <span className="track-title">
                      <Sentence fragments={describeAction(action)} />
                    </span>
                    {action.side_effect && <span className="track-flag"> Saves data</span>}
                  </span>
                  {state && (
                    <span className="track-state">
                      {state === 'done' && step?.durationMs != null ? (
                        <>
                          <span className="visually-hidden">Done in </span>
                          {formatDuration(step.durationMs)}
                        </>
                      ) : (
                        STATE_LABELS[state]
                      )}
                    </span>
                  )}
                </summary>
                <StepDetails action={action} position={position} />
              </details>
              {extra}
            </div>
          </li>
        )
      })}
      {conditions.length > 0 && (
        <li
          className="track-step track-check"
          data-state={progress?.confirmation || undefined}
          data-confirmation="true"
          aria-current={progress?.confirmation === 'current' ? 'step' : undefined}
        >
          <span className="track-number" />
          <span className="track-node">
            <Icon name={(progress?.confirmation && STATE_GLYPHS[progress.confirmation]) || 'check'} size={14} />
          </span>
          <div className="track-body">
            <div className="track-title track-static">
              <span className="track-text">
                <ConfirmationText conditions={conditions} />
              </span>
              {progress?.confirmation && (
                <span className="track-state">
                  {progress.confirmation === 'done' ? 'Confirmed' : STATE_LABELS[progress.confirmation]}
                </span>
              )}
            </div>
          </div>
        </li>
      )}
    </ol>
  )
}

/** The same track in one line, for lists. The last block is the outcome and the only coloured part. */
export function StepStrip({ progress, status }: { progress: RunProgress; status: string }) {
  const total = progress.steps.length
  const finished = isFinished(status)
  return (
    <span
      className="strip"
      role="img"
      aria-label={`${progress.completed} of ${total} steps done${finished ? `, ${STATUS_LABELS[status] || status}` : ''}`}
      title={`${progress.completed} of ${total} steps done`}
    >
      {progress.steps.map((step, index) => (
        <span
          key={index}
          className="strip-step"
          data-state={step.state}
          data-repaired={step.recoveries.some((event) => event.status === 'repaired') || undefined}
        />
      ))}
      <span className="strip-end" data-status={status} />
    </span>
  )
}

/** One mark per recent run, oldest first. */
export function RunHistory({ statuses }: { statuses: string[] }) {
  const counts = new Map<string, number>()
  statuses.forEach((status) => counts.set(status, (counts.get(status) || 0) + 1))
  const summary = Array.from(counts, ([status, count]) => `${count} ${(STATUS_LABELS[status] || status).toLowerCase()}`)
  return (
    <span className="history" role="img" aria-label={`Recent runs: ${summary.join(', ')}`} title={summary.join(', ')}>
      {statuses.map((status, index) => (
        <span key={index} className="strip-end" data-status={status} />
      ))}
    </span>
  )
}
