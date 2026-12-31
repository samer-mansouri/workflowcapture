import { useId, useState, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react'

type Common = { label: ReactNode; hint?: ReactNode; error?: string | null; optional?: boolean; className?: string }

function useDescription(hint: ReactNode, error: string | null | undefined, id?: string) {
  const generated = useId()
  const controlId = id || generated
  const describedBy = [error && `${controlId}-error`, hint && `${controlId}-hint`].filter(Boolean).join(' ')
  return { controlId, describedBy: describedBy || undefined }
}

function FieldFrame({
  id,
  label,
  hint,
  error,
  optional,
  className,
  children,
}: Common & { id: string; children: ReactNode }) {
  return (
    <div className={['field', error && 'field-invalid', className].filter(Boolean).join(' ')}>
      <label htmlFor={id}>
        {label}
        {optional && <span className="field-optional"> (optional)</span>}
      </label>
      {children}
      {error && (
        <div className="field-error" id={`${id}-error`}>
          {error}
        </div>
      )}
      {hint && (
        <div className="field-hint" id={`${id}-hint`}>
          {hint}
        </div>
      )}
    </div>
  )
}

export function TextField({
  label,
  hint,
  error,
  optional,
  className,
  secret = false,
  id,
  ...rest
}: Common & { secret?: boolean } & Omit<InputHTMLAttributes<HTMLInputElement>, 'className'>) {
  const { controlId, describedBy } = useDescription(hint, error, id)
  const [revealed, setRevealed] = useState(false)
  const input = (
    <input
      {...rest}
      id={controlId}
      type={secret && !revealed ? 'password' : rest.type || 'text'}
      autoComplete={secret ? rest.autoComplete || 'off' : rest.autoComplete}
      aria-describedby={describedBy}
      aria-invalid={error ? true : undefined}
    />
  )
  return (
    <FieldFrame id={controlId} label={label} hint={hint} error={error} optional={optional} className={className}>
      {secret ? (
        <div className="secret-input">
          {input}
          <button type="button" aria-pressed={revealed} aria-controls={controlId} onClick={() => setRevealed(!revealed)}>
            {revealed ? 'Hide' : 'Show'}
          </button>
        </div>
      ) : (
        input
      )}
    </FieldFrame>
  )
}

export function SelectField({
  label,
  hint,
  error,
  optional,
  className,
  children,
  id,
  ...rest
}: Common & Omit<SelectHTMLAttributes<HTMLSelectElement>, 'className'>) {
  const { controlId, describedBy } = useDescription(hint, error, id)
  return (
    <FieldFrame id={controlId} label={label} hint={hint} error={error} optional={optional} className={className}>
      <select {...rest} id={controlId} aria-describedby={describedBy} aria-invalid={error ? true : undefined}>
        {children}
      </select>
    </FieldFrame>
  )
}

export function TextAreaField({
  label,
  hint,
  error,
  optional,
  className,
  id,
  ...rest
}: Common & Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'className'>) {
  const { controlId, describedBy } = useDescription(hint, error, id)
  return (
    <FieldFrame id={controlId} label={label} hint={hint} error={error} optional={optional} className={className}>
      <textarea {...rest} id={controlId} aria-describedby={describedBy} aria-invalid={error ? true : undefined} />
    </FieldFrame>
  )
}

export function CheckboxField({
  label,
  hint,
  className,
  id,
  ...rest
}: Omit<Common, 'error' | 'optional'> & Omit<InputHTMLAttributes<HTMLInputElement>, 'className' | 'type'>) {
  const { controlId, describedBy } = useDescription(hint, null, id)
  return (
    <div className={['checkbox-field', className].filter(Boolean).join(' ')}>
      <input {...rest} type="checkbox" id={controlId} aria-describedby={describedBy} />
      <label htmlFor={controlId}>{label}</label>
      {hint && (
        <div className="field-hint" id={`${controlId}-hint`}>
          {hint}
        </div>
      )}
    </div>
  )
}
