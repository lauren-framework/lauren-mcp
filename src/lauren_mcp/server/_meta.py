"""Metadata dataclasses attached to MCP-decorated classes and methods."""

from __future__ import annotations

import inspect as _inspect
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from lauren_mcp._types import ToolAnnotations

from ._dialect import SchemaPolicy

if TYPE_CHECKING:
    from collections.abc import Mapping

    from lauren_mcp._server._envelope import CachePolicy
    from lauren_mcp._types import ResourceAnnotations
    from lauren_mcp.server._presentation import PresentationHint


def _hint() -> PresentationHint:
    """Default :class:`PresentationHint`, imported lazily to avoid a cycle."""
    from lauren_mcp.server._presentation import PresentationHint

    return PresentationHint()


# Attribute names used to store metadata on decorated objects
MCP_SERVER_META = "__mcp_server_meta__"
MCP_TOOL_META = "__mcp_tool_meta__"
MCP_RESOURCE_META = "__mcp_resource_meta__"
MCP_PROMPT_META = "__mcp_prompt_meta__"
MCP_LIFESPAN_META = "__mcp_lifespan_meta__"
MCP_COMPLETION_META = "__mcp_completion_meta__"

#: Sentinel for "no default value supplied" in :class:`HeaderParamSpec`.
_HEADER_NO_DEFAULT = _inspect.Parameter.empty


@dataclass
class HeaderParamSpec:
    """Describes a single ``Header[T]`` parameter on an ``@mcp_tool`` method."""

    header_name: str  # already converted from param_name (underscores → hyphens)
    coerce_to: type  # T from Header[T]
    default: Any  # inspect.Parameter.empty when no default supplied
    is_optional: bool  # True when Optional[Header[T]]
    pipe_chain: list[Any] = field(default_factory=list)


@dataclass
class McpServerMeta:
    """Metadata attached to a class decorated with ``@mcp_server``."""

    path: str
    transport: str  # "ws" | "sse" | "streamable" | "both" | "all"
    #: Freshness advertised on modern-era list results: one policy for every
    #: list method, or a mapping of list method to policy.  ``None`` = ttl 0.
    cache: CachePolicy | Mapping[str, CachePolicy] | None = None
    #: Startup schema check: ``"off"`` | ``"warn"`` | ``"strict"``; ``None`` = env/default.
    schema_validation: str | None = None


@dataclass
class McpToolMeta:
    """Metadata attached to a method decorated with ``@mcp_tool``."""

    name: str
    description: str
    input_schema: dict[str, Any]
    method_name: str
    context_param_name: str | None = None
    reads_context: bool = False
    annotations: ToolAnnotations | None = None
    output_schema: dict[str, Any] | None = None
    timeout: float | None = None
    tags: frozenset[str] = field(default_factory=frozenset)
    meta: dict[str, Any] = field(default_factory=dict)
    #: Per-tool presentation: summary, description cap, verbatim.
    presentation: PresentationHint = field(default_factory=lambda: _hint())
    param_descriptions: dict[str, str] = field(default_factory=dict)
    structured_output: bool | None = None
    #: Schema spelling policy this tool was built with (``None`` = default/env).
    schema_policy: SchemaPolicy | None = None
    title: str | None = None
    #: Optional sized icons (spec: `Tool extends BaseMetadata, Icons`).
    icons: list[dict[str, Any]] | None = None
    #: The tool MAY run as a task.  A task is created only when the peer asks for one
    #: with ``params.task`` *and* negotiated task support for ``tools/call``.
    task: bool = False
    #: The tool MUST run as a task (advertised as ``execution.taskSupport == "required"``).
    #: Implies :attr:`task`; set it via ``@mcp_tool(task_required=True)``.
    task_required: bool = False
    # --- Feature: pipe chains / FieldDescriptor validation ---
    #: Per-parameter pipe chains collected at decoration time.
    pipe_chains: dict[str, list[Any]] = field(default_factory=dict)
    # --- Feature: BackgroundTasks injection ---
    #: BackgroundTasks parameter name (or comma-separated names), or None.
    bg_tasks_param: str | None = None
    # --- Feature: Depends[callable] ---
    #: param_name → provider callable (the X in Depends[X])
    depends_params: dict[str, Any] = field(default_factory=dict)
    # --- Feature: Header[T] ---
    #: param_name → HeaderParamSpec
    header_params: dict[str, HeaderParamSpec] = field(default_factory=dict)
    # --- Feature: State[T] ---
    #: param_name → T (the class to instantiate)
    state_params: dict[str, type] = field(default_factory=dict)
    # --- Backward-compat aliases ---
    #: Alias for bg_tasks_param; accepted by constructor for compat with older tests.
    bg_param_name: str | None = None
    #: Per-parameter FieldDescriptor / _ParamSpec specs (older API).
    #: In the merged code, validation is embedded in pipe_chains; this field is
    #: kept for backward compatibility with tests that construct McpToolMeta directly.
    param_specs: dict[str, Any] = field(default_factory=dict)
    # --- Feature: per-method Lauren decorator metadata ---
    #: Guard classes from @use_guards on this method. Executed before method call.
    guards: tuple[type, ...] = field(default_factory=tuple)
    #: Interceptor classes from @use_interceptors on this method.
    #: These wrap the method call in an interceptor chain.
    interceptors: tuple[type, ...] = field(default_factory=tuple)
    #: Exception handler classes from @use_exception_handlers on this method.
    #: Used to map exceptions to isError result blocks.
    exception_handlers: tuple[Any, ...] = field(default_factory=tuple)
    #: Per-tool metadata from @set_metadata on this method.
    #: Merged into McpToolContext.metadata at call time (method wins over class).
    tool_metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Sync bg_param_name ↔ bg_tasks_param so both APIs work.
        if self.bg_param_name is not None and self.bg_tasks_param is None:
            self.bg_tasks_param = self.bg_param_name
        elif self.bg_tasks_param is not None and self.bg_param_name is None:
            self.bg_param_name = self.bg_tasks_param
        # A task-required tool is a task-capable tool: keep the gate in one place.
        if self.task_required:
            self.task = True


@dataclass
class McpResourceMeta:
    """Metadata attached to a method decorated with ``@mcp_resource``."""

    uri_template: str
    name: str
    description: str | None
    mime_type: str | None
    method_name: str
    query_params: list[str] = field(default_factory=list)
    param_type_hints: dict[str, Any] = field(default_factory=dict)
    annotations: ResourceAnnotations | None = None
    title: str | None = None
    #: Size of the resource's contents in bytes, advertised in ``resources/list``.
    #: ``None`` omits the field.
    size: int | None = None
    # --- Feature: pipe chains / FieldDescriptor validation ---
    pipe_chains: dict[str, list[Any]] = field(default_factory=dict)
    # --- Feature: BackgroundTasks injection ---
    bg_tasks_param: str | None = None
    # --- Feature: Depends[callable] ---
    depends_params: dict[str, Any] = field(default_factory=dict)
    # --- Feature: Header[T] ---
    header_params: dict[str, HeaderParamSpec] = field(default_factory=dict)
    # --- Feature: State[T] ---
    state_params: dict[str, type] = field(default_factory=dict)
    # --- Feature: per-method Lauren decorator metadata ---
    #: Guard classes from @use_guards on this method.
    guards: tuple[type, ...] = field(default_factory=tuple)
    #: Interceptor classes from @use_interceptors on this method.
    interceptors: tuple[type, ...] = field(default_factory=tuple)
    #: Exception handler classes from @use_exception_handlers on this method.
    exception_handlers: tuple[Any, ...] = field(default_factory=tuple)
    #: Per-resource metadata from @set_metadata on this method.
    tool_metadata: dict[str, Any] = field(default_factory=dict)
    # --- Feature: McpToolContext injection (also enables MRTR) ---
    #: True when the method takes a ``McpToolContext`` parameter.
    reads_context: bool = False
    #: The ``McpToolContext`` parameter's name, when :attr:`reads_context`.
    context_param_name: str | None = None


@dataclass
class McpPromptMeta:
    """Metadata attached to a method decorated with ``@mcp_prompt``."""

    name: str
    description: str | None
    arguments: list[dict[str, Any]]  # [{name, description, required}]
    method_name: str
    title: str | None = None
    # --- Feature: per-method Lauren decorator metadata ---
    #: Guard classes from @use_guards on this method.
    guards: tuple[type, ...] = field(default_factory=tuple)
    #: Interceptor classes from @use_interceptors on this method.
    interceptors: tuple[type, ...] = field(default_factory=tuple)
    #: Exception handler classes from @use_exception_handlers on this method.
    exception_handlers: tuple[Any, ...] = field(default_factory=tuple)
    #: Per-prompt metadata from @set_metadata on this method.
    tool_metadata: dict[str, Any] = field(default_factory=dict)
    # --- Feature: McpToolContext injection (also enables MRTR) ---
    #: True when the method takes a ``McpToolContext`` parameter.
    reads_context: bool = False
    #: The ``McpToolContext`` parameter's name, when :attr:`reads_context`.
    context_param_name: str | None = None


@dataclass
class McpLifespanMeta:
    """Metadata attached to a method decorated with ``@mcp_lifespan``."""

    method_name: str


@dataclass
class McpCompletionMeta:
    """Metadata attached to a method decorated with ``@mcp_completion``."""

    ref_type: str  # "ref/prompt" or "ref/resource"
    target_name: str  # prompt name or resource URI template
    argument_name: str  # the argument this function completes
    method_name: str  # the method to call on the server instance
