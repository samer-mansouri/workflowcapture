export type ParameterType = 'string' | 'integer' | 'number' | 'boolean'

export type Scalar = string | number | boolean

export type Parameter = {
  type: ParameterType
  required: boolean
  default?: Scalar | null
  min_length?: number | null
  max_length?: number | null
  pattern?: string | null
  choices?: Scalar[] | null
}

export type SelectorKind = 'role' | 'label' | 'text' | 'css'

export type Selector = {
  kind: SelectorKind
  value: string
  role?: string | null
}

export type ConditionKind = 'visible' | 'text_equals' | 'url_equals' | 'variable_equals'

export type Condition = {
  kind: ConditionKind
  selectors?: Selector[] | null
  value?: Scalar | null
  variable?: string | null
}

export type ActionKind =
  | 'navigate'
  | 'click'
  | 'fill'
  | 'select'
  | 'read_text'
  | 'extract'
  | 'wait'
  | 'assert'
  | 'assign'
  | 'branch'

export type Action = {
  id: string
  kind: ActionKind | string
  url?: string | null
  value?: Scalar | null
  output?: string | null
  selectors?: Selector[] | null
  depends_on?: string[]
  timeout_ms?: number | null
  retries?: number
  condition?: Condition | null
  postcondition?: Condition | null
  then?: string | null
  otherwise?: string | null
  side_effect?: boolean
  evidence?: string[]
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
  preconditions?: Condition[]
  postconditions?: Condition[]
  evidence?: string[]
  [key: string]: unknown
}

export type KnowledgeStatus = {
  status: 'indexed' | 'skipped' | 'failed'
  revision?: string | null
  error?: string | null
}

export type Workflow = {
  id: string
  version: number
  created_at: string
  definition: Definition
  knowledge?: KnowledgeStatus
}

export type RawRecordingEvent = {
  kind: 'navigate' | 'click' | 'fill' | 'select' | 'observe'
  url: string
  timestamp: number
  selectors?: Selector[]
  value?: string
  context?: Record<string, unknown>
}

export type RawRecordingPayload = {
  version: '1'
  id: string
  events: RawRecordingEvent[]
}

export type RawRecording = {
  id: string
  recording_id: string
  version: string
  name?: string | null
  event_count: number
  size_bytes: number
  recording: RawRecordingPayload
  created_at: string
}

export type CompileRequest = {
  model?: string
  use_retrieval?: boolean
  retrieval_query?: string
  retrieval_limit?: number
}

export type CompileDecision = {
  action_id?: string | null
  explanation: string
  evidence: string[]
}

export type CompileUsage = {
  prompt_tokens?: number
  completion_tokens?: number
  total_tokens?: number
  [key: string]: unknown
}

export type CompileResponse = {
  recording_id: string
  status: 'draft'
  definition: Definition
  parameters: Record<string, Parameter>
  decisions: CompileDecision[]
  warnings: string[]
  usage?: CompileUsage | null
  model: string
  compiled_at: string
}

export type CapabilityProvenance = {
  seed_keys: string[]
  prerequisites: string[]
  references: string[]
  selectors: Selector[]
}

export type CapabilityItem = {
  key: string
  action: string
  description: string
  origin?: string | null
  project: string
  depth: number
  score: number
  vector_score?: number | null
  provenance: CapabilityProvenance
}

export type VectorBaselineItem = {
  id: string | number
  score: number
  payload: {
    key?: string
    project?: string
    model?: string
    origin?: string
    description?: string
    [key: string]: unknown
  }
}

export type CapabilitySearchResponse = {
  query: string
  limit: number
  origin?: string | null
  items: CapabilityItem[]
  vector_baseline: VectorBaselineItem[]
}

export type ExecutionEvent = {
  id: string
  seq: number
  event_type: 'execution' | 'action' | 'recovery' | string
  action_id?: string | null
  kind?: string | null
  status: string
  error?: string | null
  detail?: Record<string, unknown> | null
  created_at: string
}

export type Execution = {
  id: string
  workflow_id: string
  workflow_version: number
  status: string
  inputs: Record<string, unknown>
  outputs: Record<string, unknown>
  error?: string | null
  timeout_seconds?: number
  approved?: boolean
  approved_by?: string | null
  approved_at?: string | null
  created_at: string
  finished_at?: string | null
  events?: ExecutionEvent[]
}

export type AuditEvent = {
  id: string
  actor: string
  action: string
  resource_type: string
  resource_id?: string | null
  detail?: Record<string, unknown> | null
  created_at: string
}

export type Credentials = { projectId: string; token: string }

export type Screen = 'workflows' | 'record' | 'executions' | 'execution' | 'capabilities' | 'audit'
