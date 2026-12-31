import { STATUS_LABELS } from '../lib/runs'
import { Icon, type IconName } from './Icon'

const GLYPHS: Record<string, IconName> = { succeeded: 'check', failed: 'cross', uncertain: 'question' }

/** Run outcome. Each status differs in shape and text as well as colour. */
export function StatusBadge({ status }: { status: string }) {
  const known = status in STATUS_LABELS
  const glyph = GLYPHS[status]
  return (
    <span className={`status status-${known ? status : 'queued'}`} data-status={status}>
      <span className="status-glyph" aria-hidden="true">
        {glyph && <Icon name={glyph} size={12} />}
      </span>
      {STATUS_LABELS[status] || status}
    </span>
  )
}

/** Whether a workflow changes data, stated in words instead of a risk code. */
export function WriteLabel({ writes }: { writes: boolean }) {
  return (
    <span className={writes ? 'write-label writes' : 'write-label'}>
      <Icon name={writes ? 'save' : 'read'} size={14} />
      {writes ? 'Saves data' : 'Reads only'}
    </span>
  )
}
