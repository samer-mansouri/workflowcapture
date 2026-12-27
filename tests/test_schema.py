import pytest
from pydantic import ValidationError

from workflowcapture.schema import Action, Parameter, Selector, Workflow


def workflow(*actions, parameters=None, risk="read", review_required=False):
    return Workflow(
        version="1", id="demo", name="Demo", objective="test",
        parameters=parameters or {}, actions=list(actions), risk=risk,
        review_required=review_required,
    )


def test_selector_and_action_require_browser_inputs():
    with pytest.raises(ValidationError):
        Selector(kind="role", value="Save")
    with pytest.raises(ValidationError):
        Action(id="click", kind="click")
    with pytest.raises(ValidationError):
        Action(id="navigate", kind="navigate")


def test_parameter_binding_defaults_and_constraints():
    parameter = Parameter(type="string", required=True, min_length=2, max_length=4)
    wf = workflow(Action(id="go", kind="navigate", url="https://example.test"),
                  parameters={"name": parameter})
    assert wf.bind_inputs({"name": "Ada"}) == {"name": "Ada"}
    with pytest.raises(ValueError):
        wf.bind_inputs({"name": "A"})
    with pytest.raises(ValueError):
        wf.bind_inputs({"other": "Ada"})


def test_dependencies_and_branch_targets_are_forward_only():
    with pytest.raises(ValidationError):
        workflow(Action(id="later", kind="wait", selectors=[Selector(kind="text", value="x")],
                        depends_on=["missing"]),
                 Action(id="first", kind="navigate", url="https://example.test"))
    with pytest.raises(ValidationError):
        workflow(Action(id="branch", kind="branch", condition={"kind": "visible",
                        "selectors": [{"kind": "text", "value": "x"}],
                        "then": "branch", "otherwise": "end"}),
                 Action(id="end", kind="wait", selectors=[Selector(kind="text", value="x")]))


def test_side_effects_need_write_review_and_no_retries():
    with pytest.raises(ValidationError):
        Action(id="save", kind="click", selectors=[Selector(kind="text", value="Save")],
               side_effect=True, retries=1)
    with pytest.raises(ValidationError):
        workflow(Action(id="save", kind="click", selectors=[Selector(kind="text", value="Save")],
                        side_effect=True), risk="read")
    workflow(Action(id="save", kind="click", selectors=[Selector(kind="text", value="Save")],
                    side_effect=True), risk="write", review_required=True)


def test_numeric_and_boolean_condition_values():
    from workflowcapture.schema import Action, Condition

    assert Action(id="set_quantity", kind="assign", value=5, output="quantity").value == 5
    assert Condition(kind="variable_equals", value=False, variable="enabled").value is False


def test_url_template_validation_matching_and_derivation():
    from pydantic import ValidationError

    from workflowcapture.schema import Condition, derive_url_template, match_url_template

    with pytest.raises(ValidationError):
        Condition(kind="url_template", value="")
    with pytest.raises(ValidationError):
        Condition(kind="url_template", value="/relative/only")

    cond = Condition(kind="url_template", value="https://example.test/items?id=*&mode=view#tab/1")
    assert cond.kind == "url_template"

    # Origin, path, query keys, stable values, and hash route must match; wildcards match any non-empty value.
    assert match_url_template("https://example.test/items?mode=view&id=99#tab/1", cond.value)
    assert not match_url_template("https://other.test/items?id=99&mode=view#tab/1", cond.value)
    assert not match_url_template("https://example.test/other?id=99&mode=view#tab/1", cond.value)
    assert not match_url_template("https://example.test/items?id=99&mode=edit#tab/1", cond.value)
    assert not match_url_template("https://example.test/items?id=99#tab/1", cond.value)
    assert not match_url_template("https://example.test/items?id=99&mode=view&extra=1#tab/1", cond.value)
    assert not match_url_template("https://example.test/items?id=99&mode=view#tab/2", cond.value)

    # Derive query template (distinguishes form query keys from resulting ID keys).
    tpl_query = derive_url_template(
        "http://127.0.0.1:18681/societe/card.php?id=__ID__&socid=51",
        "http://127.0.0.1:18681/societe/card.php?action=create&type=c",
    )
    assert tpl_query == "http://127.0.0.1:18681/societe/card.php?id=*&socid=*"
    assert not match_url_template("http://127.0.0.1:18681/societe/card.php?action=create&type=c", tpl_query)
    assert not match_url_template("http://127.0.0.1:18681/societe/card.php", tpl_query)
    assert match_url_template("http://127.0.0.1:18681/societe/card.php?id=__ID__&socid=88", tpl_query)

    # Derive hash-routed SPA template.
    tpl_hash = derive_url_template(
        "http://127.0.0.1:18682/#Account/view/6b312429a9573fa69",
        "http://127.0.0.1:18682/#Account/create",
    )
    assert tpl_hash == "http://127.0.0.1:18682/#Account/view/*"
    assert not match_url_template("http://127.0.0.1:18682/#Account/create", tpl_hash)
    assert match_url_template("http://127.0.0.1:18682/#Account/view/abc123def456", tpl_hash)

    # Disambiguate /items/new -> /items/42 with {int}, while rejecting indistinguishable /items/42 -> /items/42.
    tpl_int = derive_url_template("https://example.test/items/42", "https://example.test/items/new")
    assert tpl_int == "https://example.test/items/{int}"
    assert not match_url_template("https://example.test/items/new", tpl_int)
    assert match_url_template("https://example.test/items/105", tpl_int)

    assert derive_url_template(
        "http://127.0.0.1:18682/#Account/view/6b3122cfe692b69bb",
        "http://127.0.0.1:18682/#Account/view/6b3122cfe692b69bb",
    ) is None
