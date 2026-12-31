import { paths } from '../../lib/router'
import { PageHeader } from '../../ui/Page'
import { RunExplorer } from './RunExplorer'

export function RunsPage({ query }: { query: URLSearchParams }) {
  return (
    <>
      <PageHeader title="Runs" />
      <RunExplorer query={query} basePath={paths.runs()} />
    </>
  )
}
