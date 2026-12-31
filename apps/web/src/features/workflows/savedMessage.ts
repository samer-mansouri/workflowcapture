import type { Workflow } from '../../lib/types'

/** Saving can succeed while indexing for step search does not, so both results are reported. */
export function savedMessage(saved: Workflow): string {
  const base = `Saved version ${saved.version}.`
  switch (saved.knowledge?.status) {
    case 'indexed':
      return `${base} Its steps can now be found in Step search.`
    case 'failed':
      return `${base} Its steps could not be added to Step search${saved.knowledge.error ? `: ${saved.knowledge.error}` : '.'}`
    case 'skipped':
      return `${base} Step search is not set up on the server, so its steps were not indexed.`
    default:
      return base
  }
}
