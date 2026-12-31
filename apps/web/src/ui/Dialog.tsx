import { useEffect, useId, useRef, type ReactNode } from 'react'

/** A modal built on the native dialog element, which handles focus, Escape and the backdrop. */
export function Dialog({
  title,
  onClose,
  children,
  actions,
  className,
}: {
  title: string
  onClose: () => void
  children?: ReactNode
  actions?: ReactNode
  className?: string
}) {
  const element = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const dialog = element.current
    if (dialog && !dialog.open) dialog.showModal()
    return () => dialog?.close()
  }, [])
  return (
    <dialog
      ref={element}
      className={['dialog', className].filter(Boolean).join(' ')}
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.target === element.current) onClose()
      }}
    >
      <div className="dialog-content">
        <h2 id={titleId}>{title}</h2>
        {children}
        {actions && <div className="button-row dialog-actions">{actions}</div>}
      </div>
    </dialog>
  )
}
