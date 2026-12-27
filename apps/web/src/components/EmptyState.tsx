import type { ReactNode } from 'react'

export function EmptyState({ title, text, action }: { title: string; text: string; action: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-icon">◌</div>
      <h2>{title}</h2>
      <p className="muted">{text}</p>
      {action}
    </div>
  )
}

export function ErrorBox({ text }: { text: string }) {
  return (
    <div className="error" role="alert">
      {text}
    </div>
  )
}
