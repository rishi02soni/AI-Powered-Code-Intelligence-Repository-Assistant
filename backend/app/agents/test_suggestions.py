"""Generate a functional test for a statically recognized dependency-injected branch."""

import ast
from dataclasses import dataclass

_FIXTURES = {"str": '"fixture"', "int": "42", "bool": "True", "float": "1.5", "bytes": 'b"fixture"'}


@dataclass(frozen=True)
class DelegatedDecision:
    dependency: str
    method: str
    approval: str
    result: str
    exception: str
    forward: dict[str, str]
    args: str
    line: int
    end_line: int


def delegated_decision(function: ast.FunctionDef) -> DelegatedDecision | None:
    body = function.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    if len(body) != 3 or function.args.posonlyargs or function.args.vararg or function.args.kwarg:
        return None

    match body:
        case [
            ast.Assign(
                targets=[ast.Name(id=response_var)],
                value=ast.Call(func=ast.Attribute(value=ast.Name(id=dep), attr=method), args=[], keywords=keywords),
            ) as call,
            ast.If(
                test=ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(value=ast.Name(id=checked_var), attr=approval)),
                body=[ast.Raise(exc=ast.Call(func=ast.Name(id=exception)))],
                orelse=[],
            ),
            ast.Return(value=ast.Attribute(value=ast.Name(id=result_var), attr=result)) as returned,
        ] if response_var == checked_var == result_var:
            pass
        case _:
            return None

    arguments: dict[str, str] = {}
    for parameter in function.args.args + function.args.kwonlyargs:
        if parameter.arg == dep:
            arguments[parameter.arg] = "adapter"
            continue
        annotation = parameter.annotation
        name = annotation.id if isinstance(annotation, ast.Name) else None
        if name not in _FIXTURES:
            return None
        arguments[parameter.arg] = _FIXTURES[name]
    if dep not in arguments:
        return None
    forwarded: dict[str, str] = {}
    for keyword in keywords:
        if keyword.arg is None or not isinstance(keyword.value, ast.Name) or keyword.value.id not in arguments:
            return None
        forwarded[keyword.arg] = arguments[keyword.value.id]

    return DelegatedDecision(
        dependency=dep,
        method=method,
        approval=approval,
        result=result,
        exception=exception,
        forward=forwarded,
        args=", ".join(f"{key}={value}" for key, value in arguments.items()),
        line=call.lineno,
        end_line=returned.lineno,
    )


def pytest_delegation_test(module: str, function: str, decision: DelegatedDecision) -> str:
    forwarded = ", ".join(f"{key}={value}" for key, value in decision.forward.items())
    forwarding_assertion = f"    adapter.{decision.method}.assert_called_once_with({forwarded})"
    return f'''from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from {module} import {decision.exception}, {function}


@pytest.mark.parametrize("approved", [True, False])
def test_{function}_handles_adapter_decision(approved):
    adapter = Mock()
    adapter.{decision.method}.return_value = SimpleNamespace(
        **{{"{decision.approval}": approved, "{decision.result}": "expected-reference"}}
    )

    if approved:
        assert {function}({decision.args}) == "expected-reference"
    else:
        with pytest.raises({decision.exception}):
            {function}({decision.args})
{forwarding_assertion}'''
