from __future__ import annotations

import pytest

from benchmarks.acceptance import scenario
from workflowcapture.schema import Workflow


def _fill(name: str, css: str, value: str) -> dict:
    return {
        "id": name, "kind": "fill", "selectors": [{"kind": "css", "value": css}], "value": value, "side_effect": False,
    }


def _click(name: str, css: str, side_effect: bool) -> dict:
    return {"id": name, "kind": "click", "selectors": [{"kind": "css", "value": css}], "side_effect": side_effect}


@pytest.fixture
def definition() -> dict:
    return {
        "version": "1", "id": "onboard", "name": "Onboard", "objective": "Create a customer",
        "risk": "write", "review_required": True,
        "parameters": {name: {"type": "string", "required": True} for name in ("login", "company", "city")},
        "postconditions": [{"kind": "url_template", "value": "http://crm.example.test/card?id=*"}],
        "actions": [
            {"id": "open", "kind": "navigate", "url": "http://crm.example.test/", "side_effect": False},
            _fill("fill_login", "#username", "${login}"),
            _click("sign_in", "#submit", True),
            _click("new_customer", "#new", False),
            _fill("fill_company", "#name", "${company}"),
            _fill("fill_city", "#town", "${city}"),
            _click("save", "#save", True),
        ],
    }


def test_test_data_covers_five_distinct_customers():
    records = [scenario.tagged(record, "T1") for record in scenario.RECORDS]
    assert len(records) >= 5
    for key in ("name", "email"):
        assert len({record[key] for record in records}) == len(records)
    assert all(set(record) == {field.key for field in scenario.FIELDS} for record in records)
    assert all(record["email"].endswith(".example.test") for record in records)


def test_parameters_are_mapped_by_the_field_they_fill(definition):
    assert scenario.parameter_fields(definition) == {"login": "username", "company": "name", "city": "town"}


def test_password_step_follows_the_username_and_keeps_the_original(definition):
    workflow = scenario.add_password_step(definition)
    Workflow.model_validate(workflow)
    assert [action["id"] for action in workflow["actions"]][1:4] == ["fill_login", "fill_account_password", "sign_in"]
    assert scenario.PASSWORD_PARAMETER not in definition["parameters"]


@pytest.mark.parametrize(("change", "broken"), [
    (scenario.with_missing_save_button, "save"),
    (scenario.with_stale_navigation, "new_customer"),
])
def test_broken_variants_change_only_the_intended_step(definition, change, broken):
    workflow = change(definition)
    Workflow.model_validate(workflow)
    changed = [
        after["id"]
        for before, after in zip(definition["actions"], workflow["actions"])
        if before.get("selectors") != after.get("selectors")
    ]
    assert changed == [broken]


def test_undeclared_reference_is_an_invalid_definition(definition):
    with pytest.raises(ValueError):
        Workflow.model_validate(scenario.with_undeclared_reference(definition))


def test_comparison_reports_wrong_fields_and_unrelated_changes():
    expected = scenario.RECORDS[0]
    stored = {field.rest: expected[field.key] for field in scenario.FIELDS}
    assert scenario.field_mismatches(expected, stored) == {}
    assert scenario.field_mismatches(expected, {**stored, "zip": "00000"}) == {
        "zip": {"expected": expected["zip"], "stored": "00000"}
    }
    assert scenario.record_changes({"1": {"a": 1}, "2": {}}, {"1": {"a": 2}, "3": {}}) == {
        "added": ["3"], "removed": ["2"], "modified": ["1"],
    }
