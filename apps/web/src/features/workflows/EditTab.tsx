import { useState } from 'react'
import { apiJson, errorInfo, type ErrorInfo } from '../../lib/api'
import { sameDefinition, summarizeChanges } from '../../lib/diff'
import { locateErrors } from '../../lib/edit'
import { navigate, paths } from '../../lib/router'
import { useNotify, useSession } from '../../lib/session'
import type { Workflow } from '../../lib/types'
import { useWorkflows } from '../../lib/workflows'
import { Button } from '../../ui/Button'
import { RequestError } from '../../ui/Feedback'
import { useUnsavedChanges } from '../../ui/useUnsavedChanges'
import { DefinitionEditor } from './DefinitionEditor'
import { savedMessage } from './savedMessage'

/** Edits stay a draft until saved. Runs always use a saved version, so a draft can never be run by accident. */
export function EditTab({
  workflow,
  nextVersion,
  onSaved,
}: {
  workflow: Workflow
  nextVersion: number
  onSaved: () => Promise<void>
}) {
  const { credentials } = useSession()
  const notify = useNotify()
  const workflows = useWorkflows()
  const [draft, setDraft] = useState(workflow.definition)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const [resets, setResets] = useState(0)
  const changed = !sameDefinition(draft, workflow.definition)
  const leaveDialog = useUnsavedChanges(
    changed,
    `Your changes to ${workflow.definition.name} have not been saved as a version.`,
  )

  async function save() {
    setBusy(true)
    setError(null)
    try {
      const saved = await apiJson<Workflow>(`/v1/workflows/${encodeURIComponent(workflow.id)}/versions`, credentials, {
        method: 'POST',
        body: JSON.stringify({ workflow: draft }),
      })
      notify(savedMessage(saved))
      await Promise.all([onSaved(), workflows.reload()])
      navigate(paths.workflow(workflow.id), { force: true })
    } catch (cause) {
      setError(locateErrors(errorInfo(cause), draft))
      setBusy(false)
    }
  }

  return (
    <>
      {leaveDialog}
      <DefinitionEditor key={resets} definition={draft} onChange={setDraft} lockId />
      <div className="save-bar">
        {error && (
          <div className="save-error">
            <RequestError error={error} title="This version was not saved" />
          </div>
        )}
        <Button variant="primary" busy={busy} disabled={!changed} onClick={() => void save()}>
          {busy ? 'Saving…' : `Save as version ${nextVersion}`}
        </Button>
        {changed && (
          <Button
            variant="quiet"
            disabled={busy}
            onClick={() => {
              setDraft(workflow.definition)
              setError(null)
              setResets(resets + 1)
            }}
          >
            Discard changes
          </Button>
        )}
        <span className="muted">{changed ? summarizeChanges(workflow.definition, draft) : 'No changes yet'}</span>
      </div>
    </>
  )
}
