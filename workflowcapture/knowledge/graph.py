"""Persist workflow capabilities and their evidence in Neo4j."""

import base64
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from workflowcapture.schema import Workflow

_TEMPLATE_REF_RE = re.compile(r"\$\{[^}]+\}")
_LEARN_ORDER_LOCK = threading.Lock()
_LAST_LEARN_ORDER = 0


def _next_learned_order() -> int:
    global _LAST_LEARN_ORDER
    with _LEARN_ORDER_LOCK:
        now = time.time_ns()
        _LAST_LEARN_ORDER = now if now > _LAST_LEARN_ORDER else _LAST_LEARN_ORDER + 1
        return _LAST_LEARN_ORDER


def _navigate_origin(url_value: str | None, current_origin: str) -> str:
    raw = url_value or ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return current_origin if _TEMPLATE_REF_RE.search(raw) else ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    if (
        parsed.scheme in {"http", "https"}
        and parsed.hostname
        and not any(ch in parsed.netloc for ch in ("$", "{", "}", "@", "\\"))
        and not any(ch.isspace() for ch in parsed.netloc)
    ):
        return f"{parsed.scheme}://{parsed.netloc}"
    if _TEMPLATE_REF_RE.search(raw):
        return current_origin
    return ""


def _safe_url(value: str) -> str:
    parsed = urlsplit(value or "")
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or "@" in parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        return ""
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _stable_key(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def _timestamp(value: str | datetime | None) -> str:
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return value


def observation_rows(project: str, observations: list[dict]) -> list[dict]:
    if not project or len(project) > 128 or len(observations) > 1000:
        raise ValueError("observation limits exceeded")
    rows = []
    for item in observations:
        url = _safe_url(str(item.get("url", "")))
        if not url:
            raise ValueError("observations require a safe HTTP URL")
        selector = str(item.get("selector", ""))[:4096]
        kind = str(item.get("kind", "unknown"))[:64]
        text = re.sub(r"\s+", " ", str(item.get("text", ""))).strip()[:2000]
        rows.append({
            "key": _stable_key(project, url, selector, kind), "project": project,
            "url": url, "origin": f"{urlsplit(url).scheme}://{urlsplit(url).netloc}",
            "selector": selector, "kind": kind, "text": text,
            "observed_at": _timestamp(item.get("observed_at")),
            "source": str(item.get("source", "real_observation"))[:128],
            "capability_key": str(item.get("capability_key", ""))[:256],
        })
    return rows


def outcome_row(project: str, run_id: str, *, status: str, workflow_id: str = "",
                action_id: str = "", detail: str = "", evidence: list[str] | None = None,
                observed_at: str | datetime | None = None) -> dict:
    if not project or len(project) > 128 or not run_id or len(run_id) > 256:
        raise ValueError("invalid run identity")
    if status not in {"succeeded", "failed", "blocked", "cancelled", "uncertain"}:
        raise ValueError("invalid run outcome")
    return {
        "key": _stable_key(project, run_id, action_id, status),
        "project": project, "run_id": run_id[:256], "workflow_id": workflow_id[:128],
        "action_id": action_id[:128], "status": status, "detail": detail[:2000],
        "evidence": [str(value)[:4096] for value in (evidence or [])[:20]],
        "observed_at": _timestamp(observed_at),
    }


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
            origin = _navigate_origin(action.url, origin)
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
            "workflow_id": workflow.id,
            "position": position, "origin": origin, "description": text[:2000],
            "side_effect": bool(action.side_effect),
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
        for label in ("WorkflowRevision", "Capability", "ObservedSelector", "Evidence", "Application", "Page", "UIElement", "Run", "RunOutcome"):
            self.query(f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.key IS UNIQUE")

    def learn(
        self,
        project: str,
        workflow: Workflow,
        explanations: dict[str, str] | None = None,
        *,
        workflow_version: int | str | None = None,
    ):
        revision, rows = capability_rows(workflow, project, explanations)
        learned_order = _next_learned_order()
        learned_at = _timestamp(None)
        version = str(workflow.version if workflow_version is None else workflow_version)
        self.query(
            """
            MERGE (revision:WorkflowRevision {key:$revision})
            ON CREATE SET revision.learned_order=$learned_order, revision.learned_at=$learned_at
            SET revision.project=$project, revision.workflow_id=$workflow_id,
                revision.name=$name, revision.version=$version, revision.risk=$risk,
                revision.learned_order=CASE
                    WHEN revision.learned_order IS NULL THEN $learned_order
                    ELSE revision.learned_order
                END,
                revision.learned_at=CASE
                    WHEN revision.learned_at IS NULL THEN $learned_at
                    ELSE revision.learned_at
                END
            WITH revision
            UNWIND $rows AS row
            MERGE (cap:Capability {key:row.key})
            SET cap.project=$project, cap.action_id=row.action_id, cap.kind=row.kind,
                cap.side_effect=row.side_effect,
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
            project=project, revision=revision, workflow_id=workflow.id, version=version,
            name=workflow.name, risk=workflow.risk, rows=rows,
            learned_order=learned_order, learned_at=learned_at,
        )
        return revision, rows

    def observe_pages(self, project: str, observations: list[dict]):
        rows = observation_rows(project, observations)
        self.query(
            """
            UNWIND $rows AS row
            MERGE (page:Page {key:row.project + ':' + row.origin + ':' + row.url})
            SET page.project=row.project, page.url=row.url, page.origin=row.origin,
                page.last_observed_at=row.observed_at
            MERGE (element:UIElement {key:row.key})
            SET element.project=row.project, element.selector=row.selector,
                element.kind=row.kind, element.text=row.text, element.last_observed_at=row.observed_at,
                element.source=row.source
            MERGE (page)-[:CONTAINS]->(element)
            RETURN count(element) AS observed
            """, rows=rows,
        )
        self.query(
            """
            UNWIND $rows AS row
            MATCH (element:UIElement {key:row.key, project:row.project})
            MATCH (cap:Capability {key:row.capability_key, project:row.project})
            MERGE (element)-[:OBSERVED_FOR]->(cap)
            """, rows=[row for row in rows if row["capability_key"]],
        )
        return rows

    def record_outcome(self, project: str, run_id: str, *, status: str, workflow_id: str = "",
                       action_id: str = "", detail: str = "", evidence: list[str] | None = None,
                       observed_at: str | datetime | None = None):
        row = outcome_row(project, run_id, status=status, workflow_id=workflow_id,
                          action_id=action_id, detail=detail, evidence=evidence,
                          observed_at=observed_at)
        self.query(
            """
            UNWIND [$row] AS row
            MERGE (run:Run {key:row.project + ':' + row.run_id})
            SET run.project=row.project, run.run_id=row.run_id, run.workflow_id=row.workflow_id,
                run.last_observed_at=row.observed_at
            MERGE (outcome:RunOutcome {key:row.key})
            SET outcome.project=row.project, outcome.run_id=row.run_id,
                outcome.workflow_id=row.workflow_id, outcome.action_id=row.action_id,
                outcome.status=row.status, outcome.detail=row.detail,
                outcome.evidence=row.evidence, outcome.observed_at=row.observed_at
            MERGE (run)-[:HAS_OUTCOME]->(outcome)
            RETURN outcome.key AS key, outcome.status AS status
            """, row=row,
        )
        return row

    def outcomes(self, project: str, run_id: str, limit: int = 20):
        if not project or not run_id or not 1 <= limit <= 50:
            raise ValueError("outcome retrieval limits exceeded")
        return self.query(
            """
            MATCH (run:Run {key:$project + ':' + $run_id, project:$project})-[:HAS_OUTCOME]->
                  (outcome:RunOutcome {project:$project})
            RETURN outcome.key AS key, outcome.workflow_id AS workflow_id,
                   outcome.action_id AS action_id, outcome.status AS status,
                   outcome.detail AS detail, outcome.evidence AS evidence,
                   outcome.observed_at AS observed_at
            ORDER BY outcome.observed_at DESC, outcome.key
            LIMIT $limit
            """, project=project, run_id=run_id, limit=limit,
        )

    def action_history(self, project: str, workflow_id: str, action_id: str, origin: str, limit: int = 10):
        """Return every stored version of one workflow action, newest first, for selector repair.

        Search results keep only the latest version, which is the broken one when an edit
        introduced the failure.
        """
        if not project or not workflow_id or not action_id or not origin or not 1 <= limit <= 20:
            raise ValueError("action history limits exceeded")
        return self.query(
            """
            MATCH (revision:WorkflowRevision {project:$project, workflow_id:$workflow_id})-[:CONTAINS]->
                  (cap:Capability {project:$project, action_id:$action_id, origin:$origin})
            WITH cap, max(coalesce(revision.learned_order, 0)) AS learned_order
            ORDER BY learned_order DESC, cap.key
            LIMIT $limit
            OPTIONAL MATCH (cap)-[:SUPPORTED_BY]->(evidence:Evidence)
            WITH cap, learned_order, collect(DISTINCT evidence.reference)[..5] AS references
            OPTIONAL MATCH (cap)-[:OBSERVED_SELECTOR]->(selector:ObservedSelector)
            WITH cap, learned_order, references, collect(DISTINCT selector {.kind, .value, .role})[..5] AS selectors
            RETURN cap.key AS key, cap.action_id AS action, cap.kind AS kind,
                   cap.side_effect AS side_effect, cap.description AS description,
                   cap.origin AS origin, cap.project AS project, $workflow_id AS workflow_id,
                   learned_order, references, selectors
            ORDER BY learned_order DESC, key
            """, project=project, workflow_id=workflow_id, action_id=action_id, origin=origin, limit=limit,
        )

    def evidence(self, project: str, seeds: list[str], limit: int = 8, traversal_depth: int = 2):
        if not project or not 1 <= limit <= 20 or len(seeds) > 20:
            raise ValueError("graph retrieval limits exceeded")
        if not 0 <= traversal_depth <= 3:
            raise ValueError("graph traversal depth must be between 0 and 3")
        # The bounded literal keeps the Cypher query portable across Neo4j versions while
        # preventing an unbounded tenant graph walk.
        return self.query(
            f"""
            UNWIND CASE WHEN size($seeds) = 0 THEN [] ELSE range(0, size($seeds) - 1) END AS seed_idx
            WITH $seeds[seed_idx] AS seed_key, seed_idx
            MATCH (revision:WorkflowRevision {{project:$project}})-[:CONTAINS]->
                  (seed:Capability {{key:seed_key, project:$project}})
            MATCH path=(seed)-[:REQUIRES*0..{traversal_depth}]->(cap:Capability)
            WHERE cap.project=$project
            WITH cap, seed, seed_idx, min(length(path)) AS path_depth,
                 collect(CASE WHEN length(path) = 0 THEN '' ELSE type(last(relationships(path))) END) AS path_edges
            WITH cap,
                 min(path_depth) AS depth,
                 min(seed_idx) AS seed_rank,
                 collect(DISTINCT {{seed_key: seed.key, depth: path_depth, edge_type: head(path_edges)}}) AS seed_hits,
                 collect(DISTINCT seed.key)[..5] AS seed_keys
            OPTIONAL MATCH (cap_rev:WorkflowRevision {{project:$project}})-[:CONTAINS]->(cap)
            OPTIONAL MATCH (all_rev:WorkflowRevision)-[:CONTAINS]->(latest_cand:Capability)
            WHERE cap_rev IS NOT NULL
              AND all_rev.project = $project
              AND all_rev.workflow_id = cap_rev.workflow_id
              AND latest_cand.project = $project
              AND latest_cand.action_id = cap.action_id
              AND latest_cand.origin = cap.origin
            WITH cap, cap_rev, depth, seed_rank, seed_hits, seed_keys, all_rev, latest_cand
            ORDER BY CASE WHEN all_rev IS NULL THEN 1 ELSE 0 END,
                     size(CASE WHEN all_rev IS NULL OR all_rev.version IS NULL THEN '' ELSE toString(all_rev.version) END) DESC,
                     CASE WHEN all_rev IS NULL OR all_rev.version IS NULL THEN '' ELSE toString(all_rev.version) END DESC,
                     CASE WHEN all_rev IS NULL OR all_rev.learned_order IS NULL THEN 0 ELSE all_rev.learned_order END DESC,
                     CASE WHEN all_rev IS NULL OR all_rev.learned_at IS NULL THEN '' ELSE all_rev.learned_at END DESC,
                     latest_cand.key DESC
            WITH cap, cap_rev, depth, seed_rank, seed_hits, seed_keys,
                 head(collect(CASE WHEN latest_cand IS NULL THEN cap ELSE latest_cand END)) AS target_cap,
                 head(collect(CASE WHEN all_rev IS NULL THEN cap_rev ELSE all_rev END)) AS target_rev
            WITH target_cap AS cap, target_rev,
                 min(depth) AS depth,
                 min(seed_rank) AS seed_rank,
                 reduce(acc = [], item IN collect(seed_hits) | acc + item) AS seed_hits,
                 reduce(acc = [], item IN collect(seed_keys) | acc + item)[..5] AS seed_keys
            ORDER BY CASE WHEN depth = 0 THEN 0 ELSE 1 END, seed_rank, depth, cap.key
            LIMIT $limit
            OPTIONAL MATCH (cap)-[:REQUIRES]->(prerequisite:Capability)
            WHERE prerequisite.project=$project
            WITH cap, target_rev, depth, seed_rank, seed_hits, seed_keys,
                 collect(DISTINCT prerequisite.action_id)[..5] AS prerequisites
            OPTIONAL MATCH (cap)-[:SUPPORTED_BY]->(evidence:Evidence)
            WITH cap, target_rev, depth, seed_rank, seed_hits, seed_keys, prerequisites,
                 collect(DISTINCT evidence.reference)[..5] AS references
            OPTIONAL MATCH (cap)-[:OBSERVED_SELECTOR]->(selector:ObservedSelector)
            WITH cap, target_rev, depth, seed_rank, seed_hits, seed_keys, prerequisites, references,
                 collect(DISTINCT selector {{.kind, .value, .role}})[..5] AS selectors
            RETURN cap.key AS key, cap.action_id AS action, cap.kind AS kind,
                   cap.side_effect AS side_effect, cap.description AS description,
                   cap.origin AS origin, cap.project AS project, depth, seed_keys, seed_hits,
                   CASE WHEN depth = 0 THEN '' ELSE head([h IN seed_hits WHERE h.depth = depth | h.edge_type]) END AS edge_type,
                   target_rev.workflow_id AS workflow_id,
                   target_rev.version AS workflow_version,
                   target_rev.learned_order AS learned_order,
                   target_rev.learned_at AS learned_at,
                   prerequisites, references, selectors
            ORDER BY depth, key
            """, project=project, seeds=seeds, limit=limit,
        )
