"""Test data and comparison rules for the customer onboarding acceptance scenario."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any, Mapping

_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

USERNAME = "username"
PASSWORD_PARAMETER = "account_password"


@dataclass(frozen=True)
class Field:
    """A form control and the REST attribute that proves it was stored."""

    key: str
    css: str
    rest: str


FIELDS = (
    Field("name", "#name", "name"),
    Field("alias", "#name_alias_input", "name_alias"),
    Field("address", "#address", "address"),
    Field("zip", "#zipcode", "zip"),
    Field("town", "#town", "town"),
    Field("phone", "#phone", "phone"),
    Field("email", "#email", "email"),
    Field("website", "#url", "url"),
)

DEMONSTRATION = {
    "name": "Harbor Lane Optics",
    "alias": "Harbor Optics",
    "address": "12 Harbor Lane",
    "zip": "02110",
    "town": "Boston",
    "phone": "+16175550110",
    "email": "contact@harborlane.example.test",
    "website": "https://harborlane.example.test",
}

RECORDS = (
    {
        "name": "Juniper Creek Foods",
        "alias": "Juniper Foods",
        "address": "48 Orchard Street",
        "zip": "97205",
        "town": "Portland",
        "phone": "+15035550121",
        "email": "office@junipercreek.example.test",
        "website": "https://junipercreek.example.test",
    },
    {
        "name": "Atelier Beauséjour",
        "alias": "Beauséjour",
        "address": "7 rue de l'Église",
        "zip": "75011",
        "town": "Paris",
        "phone": "+33155550122",
        "email": "bonjour@beausejour.example.test",
        "website": "https://beausejour.example.test",
    },
    {
        "name": "Northwind & Sons Logistics",
        "alias": "Northwind",
        "address": "Unit 9, Dockside Road",
        "zip": "M17 1AB",
        "town": "Manchester",
        "phone": "+441615550123",
        "email": "dispatch@northwind.example.test",
        "website": "https://northwind.example.test",
    },
    {
        "name": "Kestrel Data GmbH",
        "alias": "Kestrel",
        "address": "Lindenallee 31",
        "zip": "10115",
        "town": "Berlin",
        "phone": "+49305550124",
        "email": "kontakt@kestrel.example.test",
        "website": "https://kestrel.example.test",
    },
    {
        "name": "Sidi Marine Services",
        "alias": "Sidi Marine",
        "address": "3 Avenue de la Marsa",
        "zip": "2070",
        "town": "La Marsa",
        "phone": "+21671555125",
        "email": "info@sidimarine.example.test",
        "website": "https://sidimarine.example.test",
    },
)


def tagged(values: Mapping[str, str], tag: str) -> dict[str, str]:
    """Make the identifying values unique so that a run never collides with an earlier one."""
    result = dict(values)
    result["name"] = f"{values['name']} {tag}"
    local, _, domain = values["email"].partition("@")
    result["email"] = f"{local}.{tag.lower()}@{domain}"
    return result


def parameter_fields(definition: Mapping[str, Any]) -> dict[str, str]:
    """Map each compiled parameter to the form field that it fills.

    The compiler chooses parameter names, so the mapping follows the recorded selectors.
    """
    by_css = {field.css: field.key for field in FIELDS} | {"#username": USERNAME}
    mapping: dict[str, str] = {}
    for action in definition["actions"]:
        if action["kind"] != "fill" or not isinstance(action.get("value"), str):
            continue
        reference = _REFERENCE.fullmatch(action["value"])
        if reference is None:
            continue
        for selector in action.get("selectors") or []:
            if selector["kind"] == "css" and selector["value"] in by_css:
                mapping[reference.group(1)] = by_css[selector["value"]]
    return mapping


def add_password_step(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Add the sign-in secret that recordings deliberately omit."""
    workflow = copy.deepcopy(dict(definition))
    position = next(
        index
        for index, action in enumerate(workflow["actions"])
        if action["kind"] == "fill" and any(s["value"] == "#username" for s in action["selectors"])
    )
    workflow["parameters"][PASSWORD_PARAMETER] = {"type": "string", "required": True, "min_length": 1}
    workflow["actions"].insert(position + 1, {
        "id": "fill_account_password",
        "kind": "fill",
        "selectors": [{"kind": "css", "value": "#password"}],
        "value": f"${{{PASSWORD_PARAMETER}}}",
        "side_effect": False,
    })
    return workflow


def with_short_waits(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Give every step less time, so that a run which is meant to fail does so quickly."""
    workflow = copy.deepcopy(dict(definition))
    for action in workflow["actions"]:
        action["timeout_ms"] = 5000
    return workflow


def _with_broken_click(definition: Mapping[str, Any], *, side_effect: bool) -> dict[str, Any]:
    workflow = with_short_waits(definition)
    action = next(
        a for a in reversed(workflow["actions"]) if a["kind"] == "click" and a["side_effect"] is side_effect
    )
    action["selectors"] = [{"kind": "css", "value": "#control-removed-from-page"}]
    return workflow


def with_missing_save_button(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Point the final write at a control that does not exist; it must never be guessed."""
    return _with_broken_click(definition, side_effect=True)


def with_stale_navigation(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Point the last non-writing click at a control that does not exist; it may be repaired."""
    return _with_broken_click(definition, side_effect=False)


def with_undeclared_reference(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Reference a parameter that the workflow never declares."""
    workflow = copy.deepcopy(dict(definition))
    action = next(a for a in workflow["actions"] if a["kind"] == "fill")
    action["value"] = "${undeclared_parameter}"
    return workflow


def field_mismatches(expected: Mapping[str, str], stored: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Compare submitted values with the application's own record."""
    return {
        field.key: {"expected": expected[field.key], "stored": stored.get(field.rest)}
        for field in FIELDS
        if stored.get(field.rest) != expected[field.key]
    }


def record_changes(
    before: Mapping[str, Mapping[str, Any]], after: Mapping[str, Mapping[str, Any]]
) -> dict[str, list[str]]:
    """Describe how the application's customer records differ between two snapshots."""
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "modified": sorted(key for key in before.keys() & after.keys() if before[key] != after[key]),
    }
