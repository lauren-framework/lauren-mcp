"""A tiny, declarative scenario engine and its stable exit-code contract.

A scenario is JSON: a list of ``steps``, each naming an operation and, optionally,
an ``assert`` expression over the step's result. It exists so a bug report can carry
a reproduction and so CI can check behaviour without a bespoke script.

Exit codes are a contract:

``0``  every assertion held
``1``  an assertion failed (the failing expression is printed)
``2``  the scenario asked for something this tool will not do without an explicit flag
``3``  the target is a local file that would have to be spawned
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ASSERTION_FAILED = 1
EXIT_EXEC_REFUSED = 2
EXIT_TARGET_NEEDS_OPT_IN = 3

#: Keys that would make the tool run anything; refused unless ``--allow-exec``.
_EXEC_KEYS = ("command", "shell", "exec", "spawn")


class ScenarioError(Exception):
    """A scenario is malformed or uses a step this tool does not run."""

    def __init__(self, detail: str, *, exit_code: int = EXIT_EXEC_REFUSED) -> None:
        super().__init__(detail)
        self.exit_code = exit_code


def load_scenario(path: str) -> dict[str, Any]:
    """Read and validate a scenario document."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScenarioError(
            f"cannot read scenario {path}: {exc}", exit_code=EXIT_ASSERTION_FAILED
        ) from exc
    if not isinstance(document, dict) or not isinstance(document.get("steps"), list):
        raise ScenarioError("scenario must be an object with a 'steps' list")
    for step in document["steps"]:
        if not isinstance(step, dict) or not isinstance(step.get("op"), str):
            raise ScenarioError("every step must be an object with an 'op'")
        if any(key in step for key in _EXEC_KEYS):
            raise ScenarioError(
                "scenario step asks to run a command; refuse unless you trust it "
                "(remove the command-bearing key)"
            )
    return document


def _evaluate(expression: str, scope: dict[str, Any]) -> bool:
    """Evaluate a scenario assertion in a restricted namespace."""
    safe = {"__builtins__": {"len": len, "str": str, "int": int, "all": all, "any": any}}
    return bool(eval(expression, safe, scope))  # noqa: S307 - see the docstring


async def run_scenario(
    client: Any,
    document: dict[str, Any],
    *,
    allow_exec: bool = False,
) -> tuple[int, list[dict[str, Any]]]:
    """Run every step; return ``(exit_code, steps)``."""
    if not allow_exec:
        for step in document["steps"]:
            if any(key in step for key in _EXEC_KEYS):
                raise ScenarioError("refused a command-bearing step without --allow-exec")

    results: list[dict[str, Any]] = []
    for step in document["steps"]:
        op = step["op"]
        args = step.get("args") or {}
        if op == "list_tools":
            value: Any = [t.name for t in await client.list_tools()]
        elif op == "list_resources":
            value = [r.uri for r in await client.list_resources()]
        elif op == "list_resource_templates":
            value = [t.get("uriTemplate") for t in await client.list_resource_templates()]
        elif op == "list_prompts":
            value = [p.name for p in await client.list_prompts()]
        elif op == "call_tool":
            value = await client.call_tool(step["name"], args)
        elif op == "read_resource":
            value = await client.read_resource(step["uri"])
        elif op == "get_prompt":
            value = await client.get_prompt(step["name"], args)
        elif op == "ping":
            value = await client.ping()
        elif op == "set_logging_level":
            value = await client.set_logging_level(step["level"])
        elif op == "subscribe_resource":
            value = await client.subscribe_resource(step["uri"])
        elif op == "unsubscribe_resource":
            value = await client.unsubscribe_resource(step["uri"])
        elif op == "call_tool_with_task":
            value = await client.call_tool_with_task(
                step["name"], step.get("args") or {}, ttl=step.get("ttl")
            )
        elif op == "list_tasks":
            value = [t.taskId for t in await client.list_tasks()]
        elif op == "get_task":
            value = (await client.get_task(step["taskId"])).as_wire()
        elif op == "cancel_task":
            value = (await client.cancel_task(step["taskId"])).as_wire()
        elif op == "get_task_result":
            value = await client.get_task_result(step["taskId"])
        elif op == "discover":
            value = await client.discover()
        elif op == "complete":
            value = await client.complete(args["ref"], args["argument"])
        else:
            raise ScenarioError(f"unknown step op {op!r}", exit_code=EXIT_ASSERTION_FAILED)

        record: dict[str, Any] = {"op": op, "result": value}
        if "assert" in step:
            scope = {"result": value, **args}
            ok = _evaluate(step["assert"], scope)
            record["assert"] = step["assert"]
            record["passed"] = ok
            results.append(record)
            if not ok:
                return EXIT_ASSERTION_FAILED, results
            continue
        results.append(record)
    return EXIT_OK, results
