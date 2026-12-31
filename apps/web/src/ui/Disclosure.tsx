import { useState, type ReactNode } from 'react'
import { Icon } from './Icon'

/** Details that most people do not need. The content is only rendered while open. */
export function Disclosure({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="disclosure" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <Icon name="chevron" size={14} />
        {summary}
      </summary>
      {open && <div>{children}</div>}
    </details>
  )
}
