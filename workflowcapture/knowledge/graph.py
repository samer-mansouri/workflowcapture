"""Persist workflow capabilities and their evidence in Neo4j."""

import base64
import hashlib
import json
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from workflowcapture.schema import Workflow


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ServiceHTTPError(RuntimeError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"service returned HTTP {status}")


def request_json(url, *, method="GET", payload=None, headers=None, timeout=15):
    request = Request(
        url,
        data=None if payload is None else json.dumps(payload, allow_nan=False).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
        method=method,
    )
    try:
        with build_opener(_RejectRedirects()).open(request, timeout=timeout) as reply:
            return json.load(reply)
    except HTTPError as error:
        raise ServiceHTTPError(error.code) from None


def capability_rows(workflow: Workflow, project: str, explanations: dict[str, str] | None = None):
    if not project or len(project) > 128:
        raise ValueError("project must be a nonempty identifier of at most 128 characters")
    explanations = explanations or {}
    serialized = workflow.model_dump_json(exclude_none=True)
    revision = hashlib.sha256(f"{project}\0{serialized}".encode()).hexdigest()
    rows = []
    origin = ""
    for position, action in enumerate(workflow.actions):
        if action.kind == "navigate":
            url = urlsplit(action.url or "")
            origin = f"{url.scheme}://{url.netloc}" if url.scheme in {"http", "https"} and url.hostname and not url.username else ""
        selectors = [
            {"key": hashlib.sha256(f"{project}\0{s.kind}\0{s.role}\0{s.value}".encode()).hexdigest(),
             "kind": s.kind, "value": s.value, "role": s.role}
            for s in action.selectors or []
        ]
        semantic_names = [item["value"] for item in selectors if item["kind"] != "css"]
        dependencies = set(action.depends_on)
        if position:
            dependencies.add(workflow.actions[position - 1].id)
        explanation = explanations.get(action.id, "")
        text = " ".join([workflow.name, action.id.replace("_", " "), action.kind, *semantic_names, explanation])
        rows.append({
            "key": f"{revision}:{action.id}", "kind": action.kind, "action_id": action.id,
            "position": position, "origin": origin, "description": text[:2000],
            "evidence": action.evidence[:20], "selectors": selectors,
            "depends": [f"{revision}:{name}" for name in sorted(dependencies)],
        })
    return revision, rows


class Neo4jKnowledge:
    def __init__(self, base_url: str, username: str, password: str):
        self.url = base_url.rstrip("/") + "/db/neo4j/query/v2"
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}"}

    def query(self, statement, **parameters):
        response = request_json(self.url, method="POST",
                                payload={"statement": statement, "parameters": parameters}, headers=self.headers)
        if response.get("errors"):
            codes = ", ".join(str(e.get("code", "unknown")) for e in response["errors"])
            raise RuntimeError(f"Neo4j query failed ({codes})")
        data = response["data"]
        return [dict(zip(data["fields"], row, strict=True)) for row in data["values"]]

    def initialize(self):
        for label in ("WorkflowRevision", "Capability", "ObservedSelector", "Evidence", "Application"):
            self.query(f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.key IS UNIQUE")

    def learn(self, project: str, workflow: Workflow, explanations: dict[str, str] | None = None):
        revision, rows = capability_rows(workflow, project, explanations)
        self.query(
            """
            MERGE (revision:WorkflowRevision {key:$revision})
            SET revision.project=$project, revision.workflow_id=$workflow_id,
                revision.name=$name, revision.version=$version, revision.risk=$risk
            WITH revision
            UNWIND $rows AS row
            MERGE (cap:Capability {key:row.key})
            SET cap.project=$project, cap.action_id=row.action_id, cap.kind=row.kind,
                cap.description=row.description, cap.position=row.position, cap.origin=row.origin
            MERGE (revision)-[:CONTAINS]->(cap)
            FOREACH (item IN CASE WHEN row.origin='' THEN [] ELSE [row.origin] END |
                MERGE (app:Application {key:$project + ':' + item})
                SET app.origin=item, app.project=$project
                MERGE (app)-[:EXPOSES]->(cap))
            FOREACH (evidence IN row.evidence |
                MERGE (item:Evidence {key:row.key + ':' + evidence})
                SET item.reference=evidence
                MERGE (cap)-[:SUPPORTED_BY]->(item))
            FOREACH (selector IN row.selectors |
                MERGE (item:ObservedSelector {key:selector.key})
                SET item.kind=selector.kind, item.value=selector.value, item.role=selector.role
                MERGE (cap)-[:OBSERVED_SELECTOR]->(item))
            WITH collect(row) AS inserted
            UNWIND inserted AS row
            MATCH (cap:Capability {key:row.key})
            FOREACH (dependency IN row.depends |
                MERGE (prerequisite:Capability {key:dependency})
                MERGE (cap)-[:REQUIRES]->(prerequisite))
            RETURN count(cap) AS learned
            """,
            project=project, revision=revision, workflow_id=workflow.id, version=workflow.version,
            name=workflow.name, risk=workflow.risk, rows=rows,
        )
        return revision, rows

    def evidence(self, project: str, seeds: list[str], limit: int = 8, traversal_depth: int = 2):
        if not project or not 1 <= limit <= 20 or len(seeds) > 20:
            raise ValueError("graph retrieval limits exceeded")
        if not 0 <= traversal_depth <= 3:
            raise ValueError("graph traversal depth must be between 0 and 3")
        # The bounded literal keeps the Cypher query portable across Neo4j versions while
        # preventing an unbounded tenant graph walk.
        return self.query(
            f"""
            UNWIND $seeds AS seed_key
            MATCH (revision:WorkflowRevision {{project:$project}})-[:CONTAINS]->
                  (seed:Capability {{key:seed_key, project:$project}})
            MATCH path=(seed)-[:REQUIRES*0..{traversal_depth}]->(cap:Capability)
            WHERE cap.project=$project
            WITH cap, min(length(path)) AS depth, collect(DISTINCT seed.key)[..5] AS seed_keys
            OPTIONAL MATCH (cap)-[:REQUIRES]->(prerequisite:Capability)
            WHERE prerequisite.project=$project
            WITH cap, depth, seed_keys,
                 collect(DISTINCT prerequisite.action_id)[..5] AS prerequisites
            OPTIONAL MATCH (cap)-[:SUPPORTED_BY]->(evidence:Evidence)
            WITH cap, depth, seed_keys, prerequisites,
                 collect(DISTINCT evidence.reference)[..5] AS references
            OPTIONAL MATCH (cap)-[:OBSERVED_SELECTOR]->(selector:ObservedSelector)
            WITH cap, depth, seed_keys, prerequisites, references,
                 collect(DISTINCT selector {{.kind, .value, .role}})[..5] AS selectors
            RETURN cap.key AS key, cap.action_id AS action, cap.description AS description,
                   cap.origin AS origin, cap.project AS project, depth, seed_keys,
                   prerequisites, references, selectors
            ORDER BY depth, key
            LIMIT $limit
            """, project=project, seeds=seeds, limit=limit,
        )
