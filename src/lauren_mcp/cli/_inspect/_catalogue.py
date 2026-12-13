"""Catalogue rendering: schemas, not names; raw envelopes when asked.

Every value printed here comes from the client library's own schema objects, so a
developer sees exactly what a host sees — including keys this version does not know.
"""

from __future__ import annotations

import json
from typing import Any

#: Bumped only when the document's shape changes; the acceptance test pins it.
SCHEMA_VERSION = 1


#: The full client surface ``inspect`` can drive. Kept here so the command cannot
#: silently lose a method: a test asserts every name in ``_protocol.py`` appears.
SUPPORTED_OPS = (
    "list_tools",
    "list_resources",
    "list_resource_templates",
    "list_prompts",
    "call_tool",
    "read_resource",
    "get_prompt",
    "ping",
    "set_logging_level",
    "subscribe_resource",
    "unsubscribe_resource",
    "complete",
    "discover",
    "call_tool_with_task",
    "list_tasks",
    "get_task",
    "cancel_task",
    "get_task_result",
)


def _tool(tool: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "inputSchema": tool.inputSchema,
    }
    for key, attr in (
        ("outputSchema", "outputSchema"),
        ("execution", "execution"),
        ("annotations", "annotations"),
        ("title", "title"),
    ):
        value = getattr(tool, attr, None)
        if value is not None:
            out[key] = value.to_dict() if hasattr(value, "to_dict") else value
    return out


def _resource(resource: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"uri": resource.uri, "name": resource.name}
    for key in ("description", "mimeType", "title"):
        value = getattr(resource, key, None)
        if value is not None:
            out[key] = value
    return out


def _prompt(prompt: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"name": prompt.name}
    if getattr(prompt, "description", None):
        out["description"] = prompt.description
    arguments = getattr(prompt, "arguments", None)
    if arguments:
        out["arguments"] = [
            {"name": a.name, "required": getattr(a, "required", False)}
            | ({"description": a.description} if getattr(a, "description", None) else {})
            for a in arguments
        ]
    return out


def catalogue_document(
    tools: list[Any],
    resources: list[Any],
    prompts: list[Any],
    templates: list[dict[str, Any]] | None = None,
    *,
    steps: list[dict[str, Any]] | None = None,
    server: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The versioned document emitted by ``--json``."""
    doc: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "server": server or {},
        "tools": [_tool(t) for t in tools],
        "resources": [_resource(r) for r in resources],
        "resourceTemplates": [
            {
                "uriTemplate": t.get("uriTemplate", ""),
                "name": t.get("name", t.get("uriTemplate", "")),
                **({"description": t["description"]} if t.get("description") else {}),
                **({"mimeType": t["mimeType"]} if t.get("mimeType") else {}),
            }
            for t in (templates or [])
        ],
        "prompts": [_prompt(p) for p in prompts],
    }
    if steps is not None:
        doc["steps"] = steps
    return doc


def render_catalogue(doc: dict[str, Any]) -> str:
    """Human-readable rendering of :func:`catalogue_document`."""
    lines: list[str] = []
    tools = doc["tools"]
    lines.append(f"Tools ({len(tools)}):")
    for tool in tools:
        schema = json.dumps(tool["inputSchema"], sort_keys=True)
        lines.append(f"  {tool['name']}: {tool['description']}")
        lines.append(f"    inputSchema: {schema}")
        execution = tool.get("execution")
        if execution:
            lines.append(f"    execution: {json.dumps(execution, sort_keys=True)}")
    templates = doc.get("resourceTemplates") or []
    resources = doc["resources"]
    lines.append(f"\nResources ({len(resources)}):")
    for resource in resources:
        mime = f" [{resource.get('mimeType')}]" if resource.get("mimeType") else ""
        lines.append(f"  {resource['uri']}{mime}: {resource['name']}")
    if templates:
        lines.append(f"\nResource templates ({len(templates)}):")
        for template in templates:
            lines.append(f"  {template['uriTemplate']}: {template['name']}")
    prompts = doc["prompts"]
    lines.append(f"\nPrompts ({len(prompts)}):")
    for prompt in prompts:
        args = ", ".join(a["name"] for a in prompt.get("arguments", []))
        lines.append(f"  {prompt['name']}({args})")
    return "\n".join(lines)
