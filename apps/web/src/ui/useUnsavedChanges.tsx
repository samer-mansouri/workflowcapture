import { useEffect, useState, type ReactNode } from 'react'
import { setNavigationGuard } from '../lib/router'
import { Button } from './Button'
import { Dialog } from './Dialog'

/** Ask before unsaved work is lost, both inside the application and when the tab closes. */
export function useUnsavedChanges(unsaved: boolean, description: string): ReactNode {
  const [proceed, setProceed] = useState<(() => void) | null>(null)
  useEffect(() => {
    if (!unsaved) return
    setNavigationGuard((next) => setProceed(() => next))
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => {
      setNavigationGuard(null)
      window.removeEventListener('beforeunload', warn)
    }
  }, [unsaved])
  if (!proceed) return null
  return (
    <Dialog
      title="Leave without saving?"
      onClose={() => setProceed(null)}
      actions={
        <>
          <Button onClick={() => setProceed(null)}>Keep editing</Button>
          <Button
            variant="danger"
            onClick={() => {
              const next = proceed
              setProceed(null)
              next()
            }}
          >
            Leave and discard
          </Button>
        </>
      }
    >
      <p>{description}</p>
    </Dialog>
  )
}
