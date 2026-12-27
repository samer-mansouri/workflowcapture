export type Parameter = { type: string; required: boolean; default?: unknown }

export type Selector = { kind: string; value: string; role?: string }

export type Action = {
  id: string
  kind: string
  url?: string
  value?: unknown
  output?: string
  selectors?: Selector[]
  [key: string]: unknown
}

export type Definition = {
  version: '1'
  id: string
  name: string
  objective: string
  risk: 'read' | 'write'
  review_required: boolean
  actions: Action[]
  parameters?: Record<string, Parameter>
  outputs?: string[]
  evidence?: string[]
  [key: string]: unknown
}

export type Workflow = { id: string; version: number; created_at: string; definition: Definition }

export type Execution = {
  id: string
  workflow_id: string
  workflow_version: number
  status: string
  inputs: Record<string, unknown>
  outputs: Record<string, unknown>
  error?: string | null
  created_at: string
  finished_at?: string | null
}

export type Credentials = { projectId: string; token: string }

export type Screen = 'workflows' | 'record' | 'execution'
