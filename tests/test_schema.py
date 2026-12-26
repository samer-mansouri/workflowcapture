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
