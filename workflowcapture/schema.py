"""Validated v1 workflow definitions."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

try:
    import re._constants as _re_const  # type: ignore[import-not-found]
    import re._parser as _re_parser  # type: ignore[import-not-found]
except ImportError:
    import sre_constants as _re_const
    import sre_parse as _re_parser

Scalar = str | int | float | bool

MAX_STRING_LENGTH = 100_000
MAX_EVIDENCE_LENGTH = 4096
MAX_PATTERN_LENGTH = 512
INTERACTIVE_ACTION_KINDS = frozenset({"click", "fill", "select"})

# Shared sensitive field/query-key definition for recorder and compiler scrubbing.
SENSITIVE_KEY_PATTERN = (
    r"(?:pass(?:word|wd)?|secret|token|csrf|xsrf|auth(?:orization)?|"
    r"api[_-]?key|private[_-]?key|credit|card|cvv|cvc|ssn|totp|"
    r"bearer|session|credential|pincode|otpcode|cc[_-]?(?:csc|cvv|cvc|num(?:ber)?|exp)|"
    r"(?<![A-Za-z0-9])(?:pin|otp|sid|code)(?![A-Za-z0-9]))"
)
SENSITIVE_KEY_RE = re.compile(SENSITIVE_KEY_PATTERN, re.IGNORECASE)

EvidenceItem = Annotated[str, Field(min_length=1, max_length=MAX_EVIDENCE_LENGTH)]
IdentifierItem = Annotated[str, Field(min_length=1, max_length=256)]
ActionIdRef = Annotated[str, Field(min_length=1, max_length=128)]

_REPEAT_OPS = tuple(
    op for op in (
        _re_const.MAX_REPEAT,
        _re_const.MIN_REPEAT,
        getattr(_re_const, "POSSESSIVE_REPEAT", None),
    )
    if op is not None
)
_GROUPREF_OPS = tuple(
    op for op in (
        _re_const.GROUPREF,
        _re_const.GROUPREF_EXISTS,
        getattr(_re_const, "GROUPREF_IGNORE", None),
    )
    if op is not None
)
_MAX_FINITE_REPEAT = 1000
_MAX_AST_DEPTH = 16
_MAX_BRANCHES = 32


class _CharDomain:
    """Approximate character domain of a regex element for overlap checks."""

    def __init__(self, *, any_char: bool = False, ranges: list[tuple[int, int]] | None = None) -> None:
        self.any_char = any_char
        self.ranges = ranges or []

    def overlaps(self, other: "_CharDomain") -> bool:
        if self.any_char or other.any_char:
            return True
        for lo_a, hi_a in self.ranges:
            for lo_b, hi_b in other.ranges:
                if lo_a <= hi_b and lo_b <= hi_a:
                    return True
        return False

    @classmethod
    def union(cls, items: list["_CharDomain"]) -> "_CharDomain":
        if any(item.any_char for item in items):
            return cls(any_char=True)
        ranges: list[tuple[int, int]] = []
        for item in items:
            ranges.extend(item.ranges)
        return cls(ranges=ranges)


def _category_domain(category: Any) -> _CharDomain:
    if category == _re_const.CATEGORY_DIGIT:
        return _CharDomain(ranges=[(48, 57)])
    if category == _re_const.CATEGORY_SPACE:
        return _CharDomain(ranges=[(9, 13), (32, 32)])
    if category == _re_const.CATEGORY_WORD:
        return _CharDomain(ranges=[(48, 57), (65, 90), (95, 95), (97, 122)])
    return _CharDomain(any_char=True)


def _in_domain(items: list[tuple[Any, Any]]) -> _CharDomain:
    if items and items[0][0] == _re_const.NEGATE:
        return _CharDomain(any_char=True)
    parts: list[_CharDomain] = []
    for op, av in items:
        if op == _re_const.LITERAL:
            parts.append(_CharDomain(ranges=[(av, av)]))
        elif op == _re_const.RANGE:
            parts.append(_CharDomain(ranges=[(av[0], av[1])]))
        elif op == _re_const.CATEGORY:
            parts.append(_category_domain(av))
        else:
            return _CharDomain(any_char=True)
    return _CharDomain.union(parts)


def _element_domain(op: Any, av: Any) -> _CharDomain | None:
    if op == _re_const.AT:
        return None
    if op == _re_const.LITERAL:
        return _CharDomain(ranges=[(av, av)])
    if op in (_re_const.ANY, _re_const.NOT_LITERAL):
        return _CharDomain(any_char=True)
    if op == _re_const.IN:
        return _in_domain(av)
    if op == _re_const.CATEGORY:
        return _category_domain(av)
    if op in _REPEAT_OPS:
        return _subpattern_domain(av[2])
    if op == _re_const.SUBPATTERN:
        return _subpattern_domain(av[-1])
    if op == _re_const.BRANCH:
        parts = [_subpattern_domain(branch) for branch in av[1]]
        non_empty = [part for part in parts if part is not None]
        return _CharDomain.union(non_empty) if non_empty else None
    return _CharDomain(any_char=True)


def _subpattern_domain(sub: Any) -> _CharDomain | None:
    parts: list[_CharDomain] = []
    for op, av in sub:
        dom = _element_domain(op, av)
        if dom is not None:
            parts.append(dom)
    return _CharDomain.union(parts) if parts else None


def _leading_domain(sub: Any) -> _CharDomain | None:
    for op, av in sub:
        if op == _re_const.AT:
            continue
        return _element_domain(op, av)
    return None


def _can_match_empty(sub: Any) -> bool:
    for op, av in sub:
        if op == _re_const.AT:
            continue
        if op in _REPEAT_OPS:
            if av[0] == 0 or _can_match_empty(av[2]):
                continue
            return False
        if op == _re_const.SUBPATTERN:
            if _can_match_empty(av[-1]):
                continue
            return False
        if op == _re_const.BRANCH:
            if any(_can_match_empty(branch) for branch in av[1]):
                continue
            return False
        return False
    return True


def _has_variable_repeat(sub: Any) -> bool:
    for op, av in sub:
        if op in _REPEAT_OPS and (av[1] == _re_const.MAXREPEAT or av[0] != av[1]):
            return True
        if op == _re_const.SUBPATTERN and _has_variable_repeat(av[-1]):
            return True
        if op == _re_const.BRANCH and any(_has_variable_repeat(branch) for branch in av[1]):
            return True
    return False


def _validate_ast(sub: Any, *, in_loop: bool, depth: int, repeat_product: int) -> None:
    if depth > _MAX_AST_DEPTH:
        raise ValueError("parameter pattern nesting is too deep")
    active_variable: list[_CharDomain] = []
    for op, av in sub:
        if op in _GROUPREF_OPS:
            raise ValueError("backreferences are not allowed in parameter pattern")
        if op in (_re_const.ASSERT, _re_const.ASSERT_NOT):
            if in_loop:
                raise ValueError("lookarounds are not allowed inside repeated parameter patterns")
            _validate_ast(av[1], in_loop=False, depth=depth + 1, repeat_product=repeat_product)
            continue
        if op == _re_const.SUBPATTERN:
            _validate_ast(av[-1], in_loop=in_loop, depth=depth + 1, repeat_product=repeat_product)
            dom = _subpattern_domain(av[-1])
            if _has_variable_repeat(av[-1]) or _can_match_empty(av[-1]):
                check_dom = dom or _CharDomain(any_char=True)
                if _has_variable_repeat(av[-1]) and any(prev.overlaps(check_dom) for prev in active_variable):
                    raise ValueError("overlapping consecutive quantifiers are not allowed in parameter pattern")
                active_variable.append(check_dom)
            elif dom is not None:
                active_variable = [d for d in active_variable if d.overlaps(dom)]
            continue
        if op == _re_const.BRANCH:
            branches = av[1]
            if len(branches) > _MAX_BRANCHES:
                raise ValueError("too many branches in parameter pattern")
            if in_loop:
                seen_leads: list[_CharDomain] = []
                for branch in branches:
                    if _can_match_empty(branch):
                        raise ValueError("empty or nullable alternation inside repeat is not allowed")
                    lead = _leading_domain(branch)
                    if lead is None or any(lead.overlaps(prev) for prev in seen_leads):
                        raise ValueError("overlapping alternation inside repeat is not allowed")
                    seen_leads.append(lead)
            for branch in branches:
                _validate_ast(branch, in_loop=in_loop, depth=depth + 1, repeat_product=repeat_product)
            dom = _element_domain(op, av)
            if dom is not None:
                if any(_can_match_empty(branch) for branch in branches):
                    active_variable.append(dom)
                else:
                    active_variable = [d for d in active_variable if d.overlaps(dom)]
            continue
        if op in _REPEAT_OPS:
            min_count, max_count, body = av
            is_unbounded = max_count == _re_const.MAXREPEAT
            if not is_unbounded and max_count > _MAX_FINITE_REPEAT:
                raise ValueError("repetition bound in parameter pattern is too large")
            can_repeat = is_unbounded or max_count > 1
            is_variable = is_unbounded or min_count != max_count
            if in_loop and is_variable:
                raise ValueError("nested quantifiers are not allowed in parameter pattern")
            next_product = repeat_product
            if can_repeat and not is_unbounded:
                next_product = repeat_product * max_count
                if next_product > _MAX_FINITE_REPEAT:
                    raise ValueError("nested repetition bound in parameter pattern is too large")
            if can_repeat and _can_match_empty(body):
                raise ValueError("repeatable subpattern cannot match empty string")
            _validate_ast(
                body,
                in_loop=in_loop or can_repeat,
                depth=depth + 1,
                repeat_product=next_product,
            )
            dom = _subpattern_domain(body) or _CharDomain(any_char=True)
            if is_variable:
                if any(prev.overlaps(dom) for prev in active_variable):
                    raise ValueError("overlapping consecutive quantifiers are not allowed in parameter pattern")
                active_variable.append(dom)
                if min_count > 0:
                    # Mandatory repeats still allow preceding overlapping quantifiers to shift boundaries.
                    pass
            elif min_count > 0:
                active_variable = [d for d in active_variable if d.overlaps(dom)]
            continue
        dom = _element_domain(op, av)
        if dom is not None:
            active_variable = [d for d in active_variable if d.overlaps(dom)]


def _validate_safe_pattern(pattern: str) -> None:
    try:
        parsed = _re_parser.parse(pattern)
        re.compile(pattern)
    except re.error as exc:
        raise ValueError("invalid parameter pattern") from exc
    _validate_ast(parsed, in_loop=False, depth=1, repeat_product=1)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class Selector(StrictModel):
    kind: Literal["role", "label", "text", "css"]
    value: str = Field(min_length=1, max_length=4096)
    role: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def role_rules(self) -> "Selector":
        if self.kind == "role" and self.role is None:
            raise ValueError("role selectors require role")
        if self.kind != "role" and self.role is not None:
            raise ValueError("role is only valid for role selectors")
        return self


class Parameter(StrictModel):
    type: Literal["string", "integer", "number", "boolean"]
    required: bool
    default: Scalar | None = None
    min_length: int | None = Field(default=None, ge=0, le=MAX_STRING_LENGTH)
    max_length: int | None = Field(default=None, ge=0, le=MAX_STRING_LENGTH)
    pattern: str | None = Field(default=None, max_length=MAX_PATTERN_LENGTH)
    choices: list[Scalar] | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_parameter(self) -> "Parameter":
        if self.min_length is not None and self.max_length is not None and self.min_length > self.max_length:
            raise ValueError("min_length cannot exceed max_length")
        if self.type != "string" and any(v is not None for v in (self.min_length, self.max_length, self.pattern)):
            raise ValueError("length and pattern constraints require a string parameter")
        if self.pattern is not None:
            _validate_safe_pattern(self.pattern)
        if self.default is not None:
            self.validate_value(self.default, "default")
        if self.choices is not None:
            for choice in self.choices:
                self.validate_value(choice, "choice")
        return self

    def validate_value(self, value: Any, label: str) -> Any:
        expected = {"string": str, "integer": int, "number": (int, float), "boolean": bool}[self.type]
        if self.type == "integer" and isinstance(value, bool):
            raise ValueError(f"{label} must be an integer")
        if not isinstance(value, expected) or (self.type == "number" and isinstance(value, bool)):
            raise ValueError(f"{label} must have type {self.type}")
        if self.type == "number" and isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{label} must be finite")
        if self.type == "string":
            if len(value) > MAX_STRING_LENGTH:
                raise ValueError(f"{label} exceeds maximum string length")
            if self.min_length is not None and len(value) < self.min_length:
                raise ValueError(f"{label} is shorter than min_length")
            if self.max_length is not None and len(value) > self.max_length:
                raise ValueError(f"{label} exceeds max_length")
            if self.pattern is not None and re.fullmatch(self.pattern, value) is None:
                raise ValueError(f"{label} does not match pattern")
        if self.choices is not None and value not in self.choices:
            raise ValueError(f"{label} is not an allowed choice")
        return value


class Condition(StrictModel):
    kind: Literal["visible", "text_equals", "url_equals", "variable_equals"]
    selectors: list[Selector] | None = Field(default=None, max_length=100)
    value: Scalar | None = None
    variable: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def condition_shape(self) -> "Condition":
        if isinstance(self.value, str) and len(self.value) > 100_000:
            raise ValueError("condition value is too long")
        if self.kind == "visible":
            if not self.selectors:
                raise ValueError("visible requires selectors")
        elif self.kind == "variable_equals":
            if not self.variable or self.value is None:
                raise ValueError("variable_equals requires variable and value")
        elif self.kind in {"text_equals", "url_equals"}:
            if self.value is None or (self.kind == "text_equals" and not self.selectors):
                raise ValueError(f"{self.kind} requires value and selectors")
        if self.kind != "variable_equals" and self.variable is not None:
            raise ValueError("variable is only valid for variable_equals")
        return self


class Action(StrictModel):
    id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_-]*$")
    kind: Literal["navigate", "click", "fill", "select", "read_text", "extract", "wait", "assert", "assign", "branch"]
    selectors: list[Selector] | None = Field(default=None, max_length=100)
    value: Scalar | None = None
    url: str | None = Field(default=None, min_length=1, max_length=8192)
    output: str | None = Field(default=None, min_length=1, max_length=256)
    depends_on: list[ActionIdRef] = Field(default_factory=list, max_length=100)
    timeout_ms: int | None = Field(default=None, ge=1, le=300_000)
    retries: int = Field(default=0, ge=0, le=5)
    condition: Condition | None = None
    postcondition: Condition | None = None
    then: str | None = Field(default=None, min_length=1, max_length=128)
    otherwise: str | None = Field(default=None, min_length=1, max_length=128)
    side_effect: bool = Field(
        default=False,
        description="Explicit classification for interactive actions (click, fill, select); omitted values default to true.",
    )
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def default_interactive_side_effect(cls, data: Any) -> Any:
        # Missing classification on interactive actions must fail safe as a write needing review.
        if isinstance(data, Mapping) and data.get("kind") in INTERACTIVE_ACTION_KINDS:
            if "side_effect" not in data or data["side_effect"] is None:
                updated = dict(data)
                updated["side_effect"] = True
                return updated
        return data

    @model_validator(mode="after")
    def action_shape(self) -> "Action":
        if isinstance(self.value, str) and len(self.value) > 100_000:
            raise ValueError("action value is too long")
        if self.kind == "navigate" and not self.url:
            raise ValueError("navigate requires url")
        if self.kind in {"click", "fill", "select", "read_text", "extract"} and not self.selectors:
            raise ValueError(f"{self.kind} requires selectors")
        if self.kind in {"fill", "select", "assign"} and self.value is None:
            raise ValueError(f"{self.kind} requires value")
        if self.kind == "branch" and self.condition is None:
            raise ValueError("branch requires condition")
        if self.kind in {"assert", "wait"} and self.condition is None:
            raise ValueError(f"{self.kind} requires condition")
        if self.kind in {"read_text", "extract", "assign"} and not self.output:
            raise ValueError(f"{self.kind} requires output")
        if self.kind == "branch" and (self.then is None or self.otherwise is None):
            raise ValueError("branch requires then and otherwise targets")
        if self.side_effect and self.retries:
            raise ValueError("side effects cannot be retried")
        return self


class Workflow(StrictModel):
    version: Literal["1"]
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    objective: str = Field(min_length=1, max_length=10_000)
    parameters: dict[str, Parameter] = Field(default_factory=dict, max_length=256)
    outputs: list[IdentifierItem] = Field(default_factory=list, max_length=256)
    actions: list[Action] = Field(min_length=1, max_length=1000)
    preconditions: list[Condition] = Field(default_factory=list, max_length=100)
    postconditions: list[Condition] = Field(default_factory=list, max_length=100)
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=100)
    risk: Literal["read", "write"]
    review_required: bool

    @model_validator(mode="after")
    def validate_graph(self) -> "Workflow":
        ids = [action.id for action in self.actions]
        if len(ids) != len(set(ids)):
            raise ValueError("action ids must be unique")
        positions = {name: index for index, name in enumerate(ids)}
        known = set(self.parameters)
        if len(self.parameters) > 256 or any(
            len(n) > 128 or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n) for n in self.parameters
        ):
            raise ValueError("invalid parameter name")
        if self.risk == "write" and not self.review_required:
            raise ValueError("write side effects require review")
        for action in self.actions:
            for dep in action.depends_on:
                if dep not in positions or positions[dep] >= positions[action.id]:
                    raise ValueError("dependencies must reference earlier actions")
            for target in (action.then, action.otherwise):
                if target is not None and (target not in positions or positions[target] <= positions[action.id]):
                    raise ValueError("branch targets must reference later actions")
            if action.side_effect and self.risk != "write":
                raise ValueError("side effects require write risk")
            for value in (action.value, action.url):
                if isinstance(value, str):
                    for ref in re.findall(r"\$\{([^}]+)\}", value):
                        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ref) or ref not in known:
                            raise ValueError(f"reference {ref!r} is not declared before use")
                    if re.search(r"\$\{[^}]*$|\$\{[^}]*\}[^$]*\$", value):
                        raise ValueError("malformed reference")
            for condition in [action.condition, action.postcondition]:
                if condition and condition.variable and condition.variable not in known:
                    raise ValueError(f"reference {condition.variable!r} is not declared before use")
            if action.output:
                if action.output in known:
                    raise ValueError("outputs must not duplicate names")
                known.add(action.output)
        for condition in [*self.preconditions, *self.postconditions]:
            if condition.variable and condition.variable not in known:
                raise ValueError(f"reference {condition.variable!r} is not declared")
        if not set(self.outputs).issubset(known):
            raise ValueError("workflow outputs must reference parameters or action outputs")
        return self

    def bind_inputs(self, inputs: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(inputs, dict):
            raise ValueError("inputs must be a dictionary")
        extra = set(inputs) - set(self.parameters)
        if extra:
            raise ValueError(f"unknown inputs: {', '.join(sorted(extra))}")
        bound: dict[str, Any] = {}
        for name, parameter in self.parameters.items():
            if name in inputs:
                bound[name] = parameter.validate_value(inputs[name], name)
            elif parameter.default is not None:
                bound[name] = parameter.default
            elif parameter.required:
                raise ValueError(f"missing required input: {name}")
        return bound
