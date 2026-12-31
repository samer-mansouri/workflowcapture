import { createContext, useContext, useMemo, type ReactNode } from 'react'
import { apiList } from './api'
import { useResource, useSession, type Resource } from './session'
import type { Definition, Workflow } from './types'

type WorkflowStore = Resource<Workflow[]> & {
  definitionFor: (id: string, version: number) => Definition | undefined
}

const WorkflowsContext = createContext<WorkflowStore | null>(null)

/** Every saved version in the project. Lists use it to name runs and draw their progress. */
export function WorkflowsProvider({ children }: { children: ReactNode }) {
  const { credentials } = useSession()
  const resource = useResource(`workflows:${credentials.projectId}`, (signal) =>
    apiList<Workflow>('/v1/workflows', credentials, { signal }),
  )
  const index = useMemo(
    () => new Map((resource.data || []).map((item) => [`${item.id}@${item.version}`, item.definition])),
    [resource.data],
  )
  const value = useMemo(
    () => ({ ...resource, definitionFor: (id: string, version: number) => index.get(`${id}@${version}`) }),
    [resource, index],
  )
  return <WorkflowsContext.Provider value={value}>{children}</WorkflowsContext.Provider>
}

export function useWorkflows(): WorkflowStore {
  const store = useContext(WorkflowsContext)
  if (!store) throw new Error('useWorkflows requires a WorkflowsProvider')
  return store
}
