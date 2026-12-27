"""Validated v1 workflow definitions."""

from __future__ import annotations

import math
import re
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode

import re2
from pydantic import BaseModel, ConfigDict, Field, model_validator

Scalar = str | int | float | bool

MAX_STRING_LENGTH = 100_000
MAX_EVIDENCE_LENGTH = 4096
MAX_PATTERN_LENGTH = 512
INTERACTIVE_ACTION_KINDS = frozenset({"click", "fill", "select"})

# Shared sensitive field/query-key definition for recorder and compiler scrubbing.
# Scoped to authentication and payment meanings so benign business fields such as
# "Country code", "#customer_code", "product-code", "#zip_code", "Session date",
# "Business card", and "Author" remain recordable.
SENSITIVE_KEY_PATTERN = (
    r"(?:pass(?:word|wd)?|secret|token|csrf|xsrf|"
    r"(?<![A-Za-z0-9])o?auth(?:n|z|enticat(?:e|ion)|oriz(?:e|ation)|[_-]?(?:code|token|key|secret|header))?(?![A-Za-z0-9])|"
    r"api[_-]?key|private[_-]?key|cvv|cvc|ssn|totp|bearer|credential|pincode|otpcode|"
    r"cc[_-]?(?:csc|cvv|cvc|num(?:ber)?|exp)|"
    r"session[_ -]?(?:id|token|key)(?![A-Za-z0-9])|"
    r"card[_ -]?(?:num(?:ber)?|holder|exp(?:ir(?:y|ation))?|cvv|cvc|csc)|"
    r"card[_ -]?no(?![A-Za-z0-9])|(?:credit|debit|payment)[_ -]?card|"
    r"(?:verification|security|one[_ -]?time|otp|2fa|two[_ -]?factor|cvc|cvv)[_ -]?code(?![A-Za-z0-9])|"
    r"(?<![A-Za-z0-9])(?:auth(?:orization)?|pin)[_ -]?code(?![A-Za-z0-9])|"
    r"(?<![A-Za-z0-9])(?:pin|otp|sid)(?![A-Za-z0-9]))"
)
SENSITIVE_KEY_RE = re.compile(SENSITIVE_KEY_PATTERN, re.IGNORECASE)
# Bare "code" is only scrubbed when it is an exact URL query parameter name.
SENSITIVE_QUERY_KEY_RE = re.compile(r"^(?:code)$|" + SENSITIVE_KEY_PATTERN, re.IGNORECASE)
SENSITIVE_VALUE_RE = re.compile(
    r"(?:bearer\s+[A-Za-z0-9._~+/-]+=*|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)


def sanitize_fragment(fragment: str) -> str:
    """Preserve hash-routed SPA paths while stripping sensitive keys, segments, or tokens."""
    if not fragment:
        return ""
    if SENSITIVE_VALUE_RE.search(fragment):
        return ""

    def _clean_query_pairs(raw_query: str) -> str:
        kept = [
            (key, val)
            for key, val in parse_qsl(raw_query, keep_blank_values=True)
            if not SENSITIVE_QUERY_KEY_RE.search(key)
            and not SENSITIVE_VALUE_RE.search(val)
            and not SENSITIVE_KEY_RE.search(val)
        ]
        return urlencode(kept)

    def _clean_path(raw_path: str) -> str:
        if not raw_path:
            return ""
        segments = raw_path.split("/")
        cleaned: list[str] = []
        skip_next = False
        for seg in segments:
            if skip_next:
                skip_next = False
                if seg:
                    continue
            if seg and (SENSITIVE_KEY_RE.search(seg) or SENSITIVE_VALUE_RE.search(seg)):
                skip_next = True
                continue
            cleaned.append(seg)
        result = "/".join(cleaned)
        if result in {"/", "//"} and raw_path not in {"/", "//"}:
            return ""
        return result

    if "?" in fragment:
        path_part, _, query_part = fragment.partition("?")
        clean_path = _clean_path(path_part)
        clean_query = _clean_query_pairs(query_part)
        if clean_path and clean_query:
            return f"{clean_path}?{clean_query}"
        if clean_query:
            return f"?{clean_query}"
        return clean_path
    if "=" in fragment and ("/" not in fragment.split("=", 1)[0] or "&" in fragment):
        return _clean_query_pairs(fragment)
    return _clean_path(fragment)

EvidenceItem = Annotated[str, Field(min_length=1, max_length=MAX_EVIDENCE_LENGTH)]
IdentifierItem = Annotated[str, Field(min_length=1, max_length=256)]
ActionIdRef = Annotated[str, Field(min_length=1, max_length=128)]

_RE2_OPTIONS = re2.Options()
_RE2_OPTIONS.log_errors = False
_WORD = r"\p{L}\p{M}\p{N}_"


def _unicode_words(pattern: str) -> str:
    """Rewrite ``\\w`` so accented and non-Latin business text matches, as in Python ``re``."""
    out: list[str] = []
    in_class = False
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\" and index + 1 < len(pattern):
            escaped = pattern[index + 1]
            index += 2
            if escaped == "w":
                out.append(_WORD if in_class else f"[{_WORD}]")
            elif escaped == "W" and not in_class:
                out.append(f"[^{_WORD}]")
            else:
                out.append(char + escaped)
            continue
        if char == "[" and not in_class:
            in_class = True
            out.append(char)
            index += 1
            # A leading "]" (optionally after "^") is a literal member of the class.
            if pattern[index:index + 1] == "^":
                out.append("^")
                index += 1
            if pattern[index:index + 1] == "]":
                out.append("\\]")
                index += 1
            continue
        if char == "]" and in_class:
            in_class = False
        out.append(char)
        index += 1
    return "".join(out)


def _compile_parameter_pattern(pattern: str) -> Any:
    """Compile a parameter regex using RE2 for guaranteed linear-time matching.

    RE2 vs Python ``re`` differences:
    - ``\\d`` and ``\\s`` (and their negations) match ASCII character classes in RE2
      rather than full Unicode categories. ``\\w`` is rewritten to cover Unicode
      letters, marks and digits; ``\\W`` inside a character class stays ASCII.
    - ``^`` and ``$`` anchor the full input string under ``fullmatch``; RE2 uses ``\\z``
      for end-of-text (rejecting Python's ``\\Z``) and rejects backreferences and
      lookarounds because they are not regular-language constructs.
    """
    try:
        return re2.compile(_unicode_words(pattern), options=_RE2_OPTIONS)
    except re2.error as exc:
        raw = exc.args[0] if exc.args else str(exc)
        detail = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        raise ValueError(f"unsupported or invalid parameter pattern: {detail}") from exc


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
            _compile_parameter_pattern(self.pattern)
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
            if self.pattern is not None and _compile_parameter_pattern(self.pattern).fullmatch(value) is None:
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
    side_effect: bool = False
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=100)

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
            if action.kind in INTERACTIVE_ACTION_KINDS and "side_effect" not in action.model_fields_set:
                if self.risk != "write" or not self.review_required:
                    raise ValueError("interactive actions without explicit side_effect require write risk and review")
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
