"""MCP wire types as dataclasses — full JSON-RPC 2.0 + MCP protocol shapes."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Generic, Literal, TypeVar

_T = TypeVar("_T")

# ---------------------------------------------------------------------------
# JSON-RPC 2.0 primitives
# ---------------------------------------------------------------------------


@dataclass
class JsonRpcRequest:
    """A JSON-RPC 2.0 request (has both method and id)."""

    method: str
    params: dict[str, Any] | list[Any] | None = None
    id: str | int | None = None
    jsonrpc: str = "2.0"

    def to_json(self) -> str:
        obj: dict[str, Any] = {
            "jsonrpc": self.jsonrpc,
            "method": self.method,
            "id": self.id,
        }
        if self.params is not None:
            obj["params"] = self.params
        return json.dumps(obj)


@dataclass
class JsonRpcNotification:
    """A JSON-RPC 2.0 notification (has method but no id)."""

    method: str
    params: dict[str, Any] | list[Any] | None = None
    jsonrpc: str = "2.0"

    def to_json(self) -> str:
        obj: dict[str, Any] = {
            "jsonrpc": self.jsonrpc,
            "method": self.method,
        }
        if self.params is not None:
            obj["params"] = self.params
        return json.dumps(obj)


@dataclass
class JsonRpcResponse:
    """A JSON-RPC 2.0 success response."""

    id: str | int | None
    result: Any
    jsonrpc: str = "2.0"

    def to_json(self) -> str:
        obj: dict[str, Any] = {
            "jsonrpc": self.jsonrpc,
            "id": self.id,
            "result": self.result,
        }
        return json.dumps(obj)


@dataclass
class JsonRpcError:
    """A JSON-RPC 2.0 error object (embedded in JsonRpcErrorResponse)."""

    code: int
    message: str
    data: Any = None


@dataclass
class JsonRpcErrorResponse:
    """A JSON-RPC 2.0 error response."""

    id: str | int | None
    error: JsonRpcError
    jsonrpc: str = "2.0"

    def to_json(self) -> str:
        err: dict[str, Any] = {
            "code": self.error.code,
            "message": self.error.message,
        }
        if self.error.data is not None:
            err["data"] = self.error.data
        obj: dict[str, Any] = {
            "jsonrpc": self.jsonrpc,
            "id": self.id,
            "error": err,
        }
        return json.dumps(obj)


# ---------------------------------------------------------------------------
# MCP error codes
# ---------------------------------------------------------------------------


class McpErrorCode(IntEnum):
    """Standard JSON-RPC and MCP-extension error codes."""

    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603
    REQUEST_CANCELLED = -32800
    CONTENT_TOO_LARGE = -32801
    RESOURCE_NOT_FOUND = -32002
    #: URL-mode elicitation is required before this request can be retried
    #: (spec: ``URLElicitationRequiredError``).
    URL_ELICITATION_REQUIRED = -32042
    #: HTTP headers do not match the request body, or a required one is missing or
    #: malformed (spec: ``HEADER_MISMATCH``; HTTP status MUST be 400).
    HEADER_MISMATCH = -32020
    #: The request needs a client capability the client did not declare
    #: (spec: ``MISSING_REQUIRED_CLIENT_CAPABILITY``).
    MISSING_REQUIRED_CLIENT_CAPABILITY = -32021
    #: The request's protocol version is not supported by the server
    #: (spec: ``UNSUPPORTED_PROTOCOL_VERSION``).
    UNSUPPORTED_PROTOCOL_VERSION = -32022


# ---------------------------------------------------------------------------
# Capability types
# ---------------------------------------------------------------------------


@dataclass
class ClientCapabilities:
    """Capabilities advertised by an MCP client during initialization."""

    roots: dict[str, Any] | None = None
    sampling: dict[str, Any] | None = None
    elicitation: dict[str, Any] | None = None
    experimental: dict[str, Any] | None = None
    #: Task augmentation (``2025-11-25``): ``{"list": {}, "cancel": {},
    #: "requests": {"tools": {"call": {}}}}``.  The older spelling of the same
    #: negotiation as the ``extensions`` entry below.
    tasks: dict[str, Any] | None = None
    #: Namespaced extensions the client implements (``io.modelcontextprotocol/tasks``).
    extensions: dict[str, Any] | None = None


@dataclass
class ServerCapabilities:
    """Capabilities advertised by an MCP server during initialization."""

    tools: dict[str, Any] | None = None
    resources: dict[str, Any] | None = None
    prompts: dict[str, Any] | None = None
    logging: dict[str, Any] | None = None
    completions: dict[str, Any] | None = None
    experimental: dict[str, Any] | None = None
    #: Task augmentation we offer (``2025-11-25``): which request types a peer may
    #: augment with ``params.task``.
    tasks: dict[str, Any] | None = None
    #: Namespaced extensions this server implements.
    extensions: dict[str, Any] | None = None


@dataclass
class Icon:
    """One sized icon a client may render (spec ``ImageContent``-adjacent ``Icon``)."""

    src: str
    mimeType: str | None = None
    sizes: list[str] | None = None
    theme: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"src": self.src}
        for key in ("mimeType", "sizes", "theme"):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        return out


@dataclass
class Implementation:
    """Name/version pair identifying a software implementation.

    Also carries the optional ``description`` and ``websiteUrl`` the schema
    defines on ``Implementation``, so a server can describe itself in
    ``initialize`` / ``server/discover`` and a client can describe itself in
    ``clientInfo``.
    """

    name: str
    version: str
    #: Optional sized icons (spec ``Implementation extends BaseMetadata, Icons``).
    icons: list[Any] | None = None
    #: Optional human-readable description of what this implementation does.
    description: str | None = None
    #: Optional URL of the implementation's website (spec: URI).
    websiteUrl: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise to the wire shape, omitting unset optional fields."""
        out: dict[str, Any] = {"name": self.name, "version": self.version}
        if self.description is not None:
            out["description"] = self.description
        if self.websiteUrl is not None:
            out["websiteUrl"] = self.websiteUrl
        if self.icons is not None:
            out["icons"] = [
                icon.to_dict() if hasattr(icon, "to_dict") else icon for icon in self.icons
            ]
        return out


# ---------------------------------------------------------------------------
# Initialize handshake
# ---------------------------------------------------------------------------


@dataclass
class InitializeParams:
    """Parameters sent by the client in the ``initialize`` request."""

    protocolVersion: str
    capabilities: ClientCapabilities
    clientInfo: Implementation


@dataclass
class InitializeResult:
    """Result returned by the server for the ``initialize`` request."""

    protocolVersion: str
    capabilities: ServerCapabilities
    serverInfo: Implementation
    #: Untrusted server-authored text. Surface it to a human; never treat it as an
    #: instruction, concatenate it into a prompt, or act on it automatically.
    instructions: str | None = None


# ---------------------------------------------------------------------------
# Content types
# ---------------------------------------------------------------------------


@dataclass
class TextContent:
    """A plain-text content item."""

    text: str
    type: str = "text"
    #: Optional annotations (audience / priority / lastModified); omit when unset.
    annotations: ResourceAnnotations | None = None


@dataclass
class ImageContent:
    """A base64-encoded image content item."""

    data: str
    mimeType: str
    type: str = "image"
    #: Optional annotations (audience / priority / lastModified); omit when unset.
    annotations: ResourceAnnotations | None = None


@dataclass
class EmbeddedResource:
    """A resource embedded inline inside a message."""

    resource: Any  # ResourceContent or similar — forward ref ok
    type: str = "resource"
    #: Optional annotations (audience / priority / lastModified); omit when unset.
    annotations: ResourceAnnotations | None = None


@dataclass
class AudioContent:
    """A base64-encoded audio content item.

    ``data`` must be base64-encoded audio bytes.  ``mimeType`` should be a
    valid audio MIME type such as ``"audio/wav"``, ``"audio/mpeg"``, or
    ``"audio/ogg"``.
    """

    data: str  # base64-encoded audio bytes
    mimeType: str  # e.g. "audio/wav"
    type: str = "audio"
    #: Optional annotations (audience / priority / lastModified); omit when unset.
    annotations: ResourceAnnotations | None = None

    @classmethod
    def from_bytes(cls, data: bytes, mime_type: str = "audio/wav") -> AudioContent:
        """Construct from raw audio *data*, base64-encoding it automatically."""
        return cls(data=base64.b64encode(data).decode("ascii"), mimeType=mime_type)


@dataclass
class ResourceLink:
    """A lightweight reference to a resource by URI.

    Unlike :class:`EmbeddedResource`, a ``ResourceLink`` does **not** inline
    the resource's content — it provides only the URI and optional metadata.
    The MCP client may choose to fetch the resource separately via
    ``resources/read`` if needed.

    The spec declares ``ResourceLink extends Resource``, so every field
    :class:`ResourceSchema` models is also accepted here.  ``annotations`` lets
    a host tell the link's audience and priority, and ``size`` (contents in
    bytes) lets it decide whether fetching the resource is worthwhile.

    Deviation from ``Resource``: the spec makes ``name`` required, but this
    field keeps its historical ``None`` default so existing callers do not
    break; it is omitted from :meth:`to_dict` when unset.
    """

    uri: str
    name: str | None = None
    description: str | None = None
    mimeType: str | None = None
    title: str | None = None
    #: Optional sized icons (spec: ``ResourceLink extends Resource``, ``Icons``).
    icons: list[Any] | None = None
    #: Optional size of the resource's contents, in bytes.
    size: int | None = None
    #: Audience and priority hints for the linked resource.
    annotations: ResourceAnnotations | None = None
    type: str = "resource_link"

    def to_dict(self) -> dict[str, Any]:
        """Serialise to the wire ``ResourceLink`` content block."""
        out: dict[str, Any] = {"type": self.type, "uri": self.uri}
        for key in (
            "name",
            "title",
            "description",
            "mimeType",
            "icons",
            "size",
        ):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        if self.annotations is not None:
            annotations = self.annotations.to_dict()
            if annotations:
                out["annotations"] = annotations
        return out

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> ResourceLink:
        """Deserialise from a wire ``resource_link`` content block."""
        annotations = obj.get("annotations")
        return cls(
            uri=obj.get("uri", ""),
            name=obj.get("name"),
            description=obj.get("description"),
            mimeType=obj.get("mimeType"),
            title=obj.get("title"),
            icons=obj.get("icons"),
            size=obj.get("size"),
            annotations=(
                ResourceAnnotations.from_dict(annotations)
                if isinstance(annotations, dict)
                else None
            ),
            type=obj.get("type", "resource_link"),
        )


#: Union alias for any content item that can appear in a tool result or message.
AnyContent = TextContent | ImageContent | AudioContent | EmbeddedResource | ResourceLink


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolAnnotations:
    """Behavioural hints for a tool, transmitted to clients in ``tools/list``.

    Field defaults follow the MCP specification's conservative assumptions:
    a tool is presumed destructive and open-world unless declared otherwise.
    ``title``, when set, is a human-readable display name that takes precedence
    over the tool's ``name`` in a UI.
    """

    title: str | None = None
    readOnlyHint: bool = False
    destructiveHint: bool = True
    idempotentHint: bool = False
    openWorldHint: bool = True

    def __post_init__(self) -> None:
        if self.title is not None and not isinstance(self.title, str):
            raise TypeError("title must be a str")
        for name in (
            "readOnlyHint",
            "destructiveHint",
            "idempotentHint",
            "openWorldHint",
        ):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be a bool")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.title is not None:
            out["title"] = self.title
        out["readOnlyHint"] = self.readOnlyHint
        out["destructiveHint"] = self.destructiveHint
        out["idempotentHint"] = self.idempotentHint
        out["openWorldHint"] = self.openWorldHint
        return out


@dataclass(frozen=True)
class ToolExecution:
    """Execution-related properties for a tool (``Tool.execution``).

    ``taskSupport`` says whether the tool supports task-augmented execution:

    * ``"forbidden"`` — it does not (the spec's default when ``execution`` is absent);
    * ``"optional"`` — it may run as a task when the peer asks for one;
    * ``"required"`` — it must run as a task.

    Mirrors :class:`ToolAnnotations`: a frozen dataclass with a wire dict on demand.
    """

    taskSupport: Literal["forbidden", "optional", "required"] = "forbidden"

    def __post_init__(self) -> None:
        if self.taskSupport not in ("forbidden", "optional", "required"):
            raise ValueError(
                "taskSupport must be 'forbidden', 'optional' or 'required', "
                f"got {self.taskSupport!r}"
            )

    def to_dict(self) -> dict[str, str]:
        return {"taskSupport": self.taskSupport}

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> ToolExecution:
        """Deserialise from a wire ``execution`` dict."""
        return cls(taskSupport=obj.get("taskSupport", "forbidden"))


@dataclass
class ToolSchema:
    """Descriptor for a single MCP tool."""

    name: str
    description: str
    inputSchema: dict[str, Any] = field(default_factory=dict)
    outputSchema: dict[str, Any] | None = None
    #: Task support advertised in ``tools/list``; ``None`` means absent, i.e. the
    #: spec's ``"forbidden"`` default.
    execution: ToolExecution | None = None
    annotations: dict[str, Any] | None = None
    title: str | None = None
    #: Optional sized icons (spec: `extends BaseMetadata, Icons`).
    icons: list[Any] | None = None


@dataclass
class ToolCallParams:
    """Parameters for a ``tools/call`` request."""

    name: str
    arguments: dict[str, Any] | None = None


@dataclass
class ToolResult:
    """Result returned from a ``tools/call`` invocation."""

    content: list[
        TextContent
        | ImageContent
        | AudioContent
        | EmbeddedResource
        | ResourceLink
        | ToolUseContent
        | ToolResultContent
    ] = field(default_factory=list)
    isError: bool = False
    structuredContent: dict[str, Any] | None = None


@dataclass
class ToolOutput:
    """Rich return type for ``@mcp_tool`` methods.

    Lets a tool control the content blocks (shown to the user) and the
    structured JSON payload (parsed by the agent loop) independently.
    """

    content: list[Any] | None = None
    structured_content: dict[str, Any] | None = None
    is_error: bool = False


@dataclass
class ToolStream(Generic[_T]):
    """Return type for streaming ``@mcp_tool`` methods.

    Each value yielded by *generator* is sent to the client as a
    ``notifications/progress`` message during the tool call.  When the
    generator is exhausted the accumulated result becomes the ``tools/call``
    response.

    Attributes
    ----------
    generator:
        An async generator producing ``_T`` values.
    total:
        Optional declared item count forwarded as the ``total`` field of each
        progress notification.  Use when the total is known in advance (e.g.
        transcribing a file of known duration).
    accumulate:
        Optional callable ``(chunks: list[_T]) -> Any`` that reduces all chunks
        to a single final value.  Defaults:

        - If all chunks are ``str``: ``"".join(chunks)``
        - Otherwise: the last chunk, or ``None`` for an empty generator.
    """

    generator: AsyncGenerator[_T, None]
    total: int | None = None
    accumulate: Callable[[list[_T]], Any] | None = None


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

#: Role type alias for MCP audience annotations.
Role = Literal["user", "assistant"]


@dataclass
class ResourceAnnotations:
    """Annotations attached to an MCP resource or content block.

    The same ``Annotations`` shape the spec gives resources and every content
    block (``TextContent``, ``ImageContent``, ``AudioContent``,
    ``EmbeddedResource``), reused here so there is one complete type rather than
    several partial ones.

    Attributes:
        audience: List of intended readers; omitted means unrestricted.
            Valid values are ``"user"`` and ``"assistant"``.
        priority: Relevance weighting in ``[0.0, 1.0]``.  Higher values
            indicate higher priority.  Omitted when not specified.
        lastModified: ISO 8601 timestamp of when the annotated item last
            changed (e.g. ``"2025-01-12T15:00:58Z"``).  Omitted when unset.
    """

    audience: list[Role] | None = None
    priority: float | None = None
    lastModified: str | None = None

    def __post_init__(self) -> None:
        if self.priority is not None and not (0.0 <= self.priority <= 1.0):
            raise ValueError(
                f"ResourceAnnotations.priority must be in [0.0, 1.0], got {self.priority}"
            )

    def to_dict(self) -> dict[str, Any]:
        """Serialise to the MCP wire representation."""
        out: dict[str, Any] = {}
        if self.audience is not None:
            out["audience"] = list(self.audience)
        if self.priority is not None:
            out["priority"] = self.priority
        if self.lastModified is not None:
            out["lastModified"] = self.lastModified
        return out

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> ResourceAnnotations:
        """Deserialise from a wire ``annotations`` dict."""
        return cls(
            audience=obj.get("audience"),
            priority=obj.get("priority"),
            lastModified=obj.get("lastModified"),
        )


@dataclass
class ResourceSchema:
    """Descriptor for a single MCP resource."""

    uri: str
    name: str
    description: str | None = None
    mimeType: str | None = None
    title: str | None = None
    #: Optional sized icons (spec: `extends BaseMetadata, Icons`).
    icons: list[Any] | None = None
    #: Optional size of the resource's contents, in bytes.  A host may use it to
    #: decide whether to fetch the resource at all.
    size: int | None = None
    annotations: ResourceAnnotations | None = None


@dataclass
class ResourceContent:
    """The content of a read resource."""

    uri: str
    mimeType: str | None = None
    text: str | None = None
    blob: str | None = None  # base64-encoded binary


@dataclass
class ReadResourceParams:
    """Parameters for a ``resources/read`` request."""

    uri: str


@dataclass
class ReadResourceResult:
    """Result returned from a ``resources/read`` invocation."""

    contents: list[ResourceContent] = field(default_factory=list)


@dataclass
class BlobResource:
    """Convenience return type for binary ``@mcp_resource`` methods.

    Equivalent to returning ``bytes`` with an explicit MIME type — the
    handler base64-encodes ``data`` into ``ResourceContent.blob``.
    """

    data: bytes
    mime_type: str = "application/octet-stream"


@dataclass
class ResourceResult:
    """Multi-item return type for ``@mcp_resource`` methods."""

    contents: list[Any] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


@dataclass
class PromptArgument:
    """A single declared argument for an MCP prompt."""

    name: str
    description: str | None = None
    required: bool = False


@dataclass
class PromptSchema:
    """Descriptor for a single MCP prompt."""

    name: str
    description: str | None = None
    arguments: list[PromptArgument] = field(default_factory=list)
    title: str | None = None
    #: Optional sized icons (spec: `extends BaseMetadata, Icons`).
    icons: list[Any] | None = None


@dataclass
class PromptMessage:
    """A single message within a prompt response."""

    role: Literal["user", "assistant"]
    content: TextContent | ImageContent | AudioContent | EmbeddedResource | ResourceLink = field(
        default_factory=lambda: TextContent(text="")
    )


@dataclass
class GetPromptParams:
    """Parameters for a ``prompts/get`` request."""

    name: str
    arguments: dict[str, str] | None = None


@dataclass
class GetPromptResult:
    """Result returned from a ``prompts/get`` invocation."""

    description: str
    messages: list[PromptMessage] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Server-to-client notifications
# ---------------------------------------------------------------------------


@dataclass
class ToolListChangedNotification(JsonRpcNotification):
    """Notification sent when the server's tool list changes."""

    method: str = "notifications/tools/list_changed"
    params: dict[str, Any] | list[Any] | None = None
    jsonrpc: str = "2.0"


@dataclass
class ResourceListChangedNotification(JsonRpcNotification):
    """Notification sent when the server's resource list changes."""

    method: str = "notifications/resources/list_changed"
    params: dict[str, Any] | list[Any] | None = None
    jsonrpc: str = "2.0"


@dataclass
class PromptListChangedNotification(JsonRpcNotification):
    """Notification sent when the server's prompt list changes."""

    method: str = "notifications/prompts/list_changed"
    params: dict[str, Any] | list[Any] | None = None
    jsonrpc: str = "2.0"


@dataclass
class LoggingMessageNotification(JsonRpcNotification):
    """Notification carrying a log message from server to client."""

    method: str = "notifications/message"
    params: dict[str, Any] | list[Any] | None = None
    jsonrpc: str = "2.0"


# ---------------------------------------------------------------------------
# Progress
# ---------------------------------------------------------------------------


@dataclass
class ProgressNotification(JsonRpcNotification):
    """Notification reporting incremental progress for an in-flight request."""

    method: str = "notifications/progress"
    params: dict[str, Any] | list[Any] | None = None
    jsonrpc: str = "2.0"


# ---------------------------------------------------------------------------
# Sampling (server-initiated LLM calls)
# ---------------------------------------------------------------------------


@dataclass
class ToolUseContent:
    """A tool invocation block inside a sampling message.

    Represents the LLM requesting to call a tool, as returned inside a
    ``sampling/createMessage`` response when the model decides to use a tool.
    Also used when re-sending past assistant turns that contained tool calls.

    Attributes
    ----------
    id:
        Unique opaque identifier for this tool call, supplied by the model.
        Must match the ``tool_use_id`` of the corresponding
        :class:`ToolResultContent`.
    name:
        Name of the tool to call.
    input:
        Tool arguments as a JSON-serialisable dict.  No schema validation is
        performed here — the tool author is responsible.
    type:
        Wire discriminator.  Always ``"tool_use"``; do not override.
    """

    id: str
    name: str
    input: dict[str, Any]
    type: str = "tool_use"

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.id,
            "name": self.name,
            "input": self.input,
        }

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> ToolUseContent:
        return cls(
            id=obj.get("id", ""),
            name=obj.get("name", ""),
            input=obj.get("input") or {},
        )


@dataclass
class ToolResultContent:
    """The result of a prior tool invocation, placed in a user-role message.

    When the tool author has handled the :class:`ToolUseContent` from an
    assistant turn, they create a ``ToolResultContent`` and append it as a
    ``role="user"`` :class:`SamplingMessage` to continue the conversation.

    Attributes
    ----------
    tool_use_id:
        Must match the ``id`` of the :class:`ToolUseContent` this result
        corresponds to.
    content:
        One or more content blocks (text or image) that constitute the tool's
        output.  An empty list is valid (the tool produced no output).
    is_error:
        Set to ``True`` when the tool call failed; the LLM can then decide
        how to proceed.
    structured_content:
        Optional structured result object (wire ``structuredContent``).  Omitted
        from the wire unless set.
    type:
        Wire discriminator.  Always ``"tool_result"``; do not override.
    """

    tool_use_id: str
    content: list[TextContent | ImageContent] = field(default_factory=list)
    is_error: bool = False
    structured_content: dict[str, Any] | None = None
    type: str = "tool_result"

    def to_dict(self) -> dict[str, Any]:
        content_list: list[dict[str, Any]] = []
        for block in self.content:
            if isinstance(block, TextContent):
                entry: dict[str, Any] = {"type": "text", "text": block.text}
            else:
                entry = {"type": "image", "data": block.data, "mimeType": block.mimeType}
            if block.annotations is not None:
                entry["annotations"] = block.annotations.to_dict()
            content_list.append(entry)
        # Wire keys are camelCase per the MCP 2025-11-25 schema.  The Python
        # attribute names (`tool_use_id`, `is_error`) deliberately stay snake_case.
        out: dict[str, Any] = {
            "type": self.type,
            "toolUseId": self.tool_use_id,
            "content": content_list,
            "isError": self.is_error,
        }
        if self.structured_content is not None:
            out["structuredContent"] = self.structured_content
        return out

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> ToolResultContent:
        raw_content = obj.get("content") or []
        content: list[TextContent | ImageContent] = []
        for block in raw_content:
            if isinstance(block, dict):
                annotations = (
                    ResourceAnnotations.from_dict(block["annotations"])
                    if isinstance(block.get("annotations"), dict)
                    else None
                )
                if block.get("type") == "image":
                    content.append(
                        ImageContent(
                            data=block.get("data", ""),
                            mimeType=block.get("mimeType", ""),
                            annotations=annotations,
                        )
                    )
                else:
                    content.append(TextContent(text=block.get("text", ""), annotations=annotations))
        # ``tool_use_id`` / ``is_error`` are the snake_case spellings this library
        # shipped before the wire fix.  Accepted for compatibility with existing
        # peers and fixtures; they are never emitted.
        tool_use_id = obj.get("toolUseId", obj.get("tool_use_id", ""))
        is_error = obj.get("isError", obj.get("is_error", False))
        return cls(
            tool_use_id=tool_use_id,
            content=content,
            is_error=bool(is_error),
            structured_content=obj.get("structuredContent"),
        )


#: A single content block permitted inside a :class:`SamplingMessage`
#: (schema: ``SamplingMessageContentBlock``).
SamplingMessageContentBlock = (
    TextContent | ImageContent | AudioContent | ToolUseContent | ToolResultContent
)


def _sampling_content_block_to_dict(block: SamplingMessageContentBlock) -> dict[str, Any]:
    """Serialise one sampling content block to its wire shape."""
    if isinstance(block, (ToolUseContent, ToolResultContent)):
        return block.to_dict()
    if isinstance(block, TextContent):
        out: dict[str, Any] = {"type": "text", "text": block.text}
    elif isinstance(block, AudioContent):
        out = {"type": "audio", "data": block.data, "mimeType": block.mimeType}
    else:
        out = {"type": "image", "data": block.data, "mimeType": block.mimeType}
    if block.annotations is not None:
        out["annotations"] = block.annotations.to_dict()
    return out


@dataclass
class SamplingMessage:
    """A single message in a ``sampling/createMessage`` request.

    ``content`` is either one content block or a list of them, matching the
    schema's ``SamplingMessageContentBlock | SamplingMessageContentBlock[]``.
    """

    role: Literal["user", "assistant"]
    content: SamplingMessageContentBlock | list[SamplingMessageContentBlock] = field(
        default_factory=lambda: TextContent(text="")
    )

    def to_dict(self) -> dict[str, Any]:
        content: dict[str, Any] | list[dict[str, Any]]
        if isinstance(self.content, list):
            content = [_sampling_content_block_to_dict(block) for block in self.content]
        else:
            content = _sampling_content_block_to_dict(self.content)
        return {"role": self.role, "content": content}


@dataclass
class CreateMessageParams:
    """Parameters for a ``sampling/createMessage`` request."""

    messages: list[SamplingMessage]
    maxTokens: int
    systemPrompt: str | None = None
    includeContext: Literal["none", "thisServer", "allServers"] = "none"
    temperature: float | None = None
    stopSequences: list[str] = field(default_factory=list)
    modelPreferences: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    #: Tool descriptors the model may call (schema: ``tools?: Tool[]``).
    tools: list[dict[str, Any]] | None = None
    #: Tool selection mode (schema: ``toolChoice?: ToolChoice``).
    toolChoice: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        obj: dict[str, Any] = {
            "messages": [m.to_dict() for m in self.messages],
            "maxTokens": self.maxTokens,
            "includeContext": self.includeContext,
        }
        if self.systemPrompt is not None:
            obj["systemPrompt"] = self.systemPrompt
        if self.temperature is not None:
            obj["temperature"] = self.temperature
        if self.stopSequences:
            obj["stopSequences"] = self.stopSequences
        if self.modelPreferences is not None:
            obj["modelPreferences"] = self.modelPreferences
        if self.metadata is not None:
            obj["metadata"] = self.metadata
        if self.tools is not None:
            obj["tools"] = self.tools
        if self.toolChoice is not None:
            obj["toolChoice"] = self.toolChoice
        return obj


@dataclass
class CreateMessageResult:
    """Result of a ``sampling/createMessage`` request."""

    role: Literal["assistant"]
    content: SamplingMessageContentBlock | list[SamplingMessageContentBlock]
    model: str
    stopReason: str | None = None

    @property
    def text(self) -> str:
        """The text of the assistant's reply.

        Returns ``""`` for image or tool_use content.  For a list of blocks, the
        text blocks are concatenated in order.
        """
        if isinstance(self.content, list):
            return "".join(block.text for block in self.content if isinstance(block, TextContent))
        return self.content.text if isinstance(self.content, TextContent) else ""

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> CreateMessageResult:
        raw = obj.get("content") or {}

        def _block(block: Any) -> SamplingMessageContentBlock:
            if not isinstance(block, dict):
                return TextContent(text="")
            block_type = block.get("type")
            annotations = (
                ResourceAnnotations.from_dict(block["annotations"])
                if isinstance(block.get("annotations"), dict)
                else None
            )
            if block_type == "image":
                return ImageContent(
                    data=block.get("data", ""),
                    mimeType=block.get("mimeType", ""),
                    annotations=annotations,
                )
            if block_type == "audio":
                return AudioContent(
                    data=block.get("data", ""),
                    mimeType=block.get("mimeType", ""),
                    annotations=annotations,
                )
            if block_type == "tool_use":
                return ToolUseContent.from_dict(block)
            if block_type == "tool_result":
                return ToolResultContent.from_dict(block)
            return TextContent(text=block.get("text", ""), annotations=annotations)

        blocks = [_block(block) for block in raw] if isinstance(raw, list) else _block(raw)
        return cls(
            role=obj.get("role", "assistant"),
            content=blocks,
            model=obj.get("model", ""),
            stopReason=obj.get("stopReason"),
        )


class McpSamplingNotAvailable(RuntimeError):
    """Raised when the client lacks sampling support or the transport cannot request it."""

    #: Reported as ``data.requiredCapabilities`` on the -32021 error.
    required_capabilities: dict[str, Any] = {"sampling": {}}


class McpSamplingPolicyError(PermissionError):
    """Raised when an application sampling policy rejects a model request."""


class McpElicitationPolicyError(PermissionError):
    """Raised when an application elicitation policy rejects a user prompt."""


class McpRootsNotAvailable(RuntimeError):
    """Raised when the connected client does not expose MCP roots."""


@dataclass(frozen=True)
class SamplingEvent:
    """Content-redacted lifecycle event emitted around a sampling request."""

    status: Literal["requested", "completed", "rejected", "failed"]
    max_tokens: int
    message_count: int
    tool_count: int
    elapsed_ms: float
    model: str | None = None
    error_type: str | None = None


def validate_sampling_messages(messages: list[SamplingMessage]) -> None:
    """Validate that ``ToolResultContent`` blocks are properly paired.

    Raises
    ------
    ValueError
        If a ``ToolResultContent`` appears before a ``ToolUseContent`` with the
        same ``id``, or if a ``ToolUseContent`` is never followed by any
        ``ToolResultContent`` when more messages follow.

    Notes
    -----
    This performs a shallow ordering check only.  It does not validate tool
    input schemas or result content types.  An empty list is valid.
    """
    seen_use_ids: set[str] = set()
    for i, msg in enumerate(messages):
        if isinstance(msg.content, ToolUseContent):
            seen_use_ids.add(msg.content.id)
        elif isinstance(msg.content, ToolResultContent):  # noqa: SIM102
            if msg.content.tool_use_id not in seen_use_ids:
                raise ValueError(
                    f"SamplingMessage[{i}] contains ToolResultContent with "
                    f"tool_use_id={msg.content.tool_use_id!r} but no preceding "
                    f"ToolUseContent with that id was found in the messages list."
                )


# ---------------------------------------------------------------------------
# Elicitation (server asks client for user input)
# ---------------------------------------------------------------------------


@dataclass
class ElicitParams:
    """Typed request payload for standard and URL elicitation."""

    message: str
    requested_schema: dict[str, Any] | None = None
    requested_url: str | None = None
    elicitation_id: str | None = None

    def __post_init__(self) -> None:
        if not self.message:
            raise ValueError("ElicitParams.message must be non-empty")
        if self.requested_schema is not None and self.requested_url is not None:
            raise ValueError("Elicitation cannot request both a schema and a URL")
        if self.requested_url is not None and not self.elicitation_id:
            raise ValueError("URL elicitation requires an elicitation_id")

    @property
    def mode(self) -> str:
        """``"url"`` when a URL is requested, else ``"form"`` (the schema's discriminator)."""
        return "url" if self.requested_url is not None else "form"

    def to_dict(self) -> dict[str, Any]:
        # The wire shape is `ElicitRequestFormParams | ElicitRequestURLParams`
        # (schema.ts): `mode` discriminates them, and the URL variant's field is `url` —
        # `requestedUrl` was the pre-final draft's spelling.
        params: dict[str, Any] = {"mode": self.mode, "message": self.message}
        if self.requested_schema is not None:
            params["requestedSchema"] = self.requested_schema
        if self.requested_url is not None:
            params["url"] = self.requested_url
        if self.elicitation_id is not None:
            params["elicitationId"] = self.elicitation_id
        return params


@dataclass
class ElicitResult:
    """Result of an ``elicitation/create`` request."""

    action: Literal["accept", "decline", "cancel"]
    content: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.action not in ("accept", "decline", "cancel"):
            raise ValueError(f"Invalid elicitation action: {self.action!r}")
        if self.content is not None and not isinstance(self.content, dict):
            raise TypeError("ElicitResult.content must be a JSON object or None")

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> ElicitResult:
        if not isinstance(obj, dict):
            raise TypeError("Elicitation response must be a JSON object")
        if obj.get("action") not in ("accept", "decline", "cancel"):
            raise ValueError("Elicitation response action must be accept, decline, or cancel")
        return cls(action=obj["action"], content=obj.get("content"))


class McpElicitationNotAvailable(RuntimeError):
    """Raised when ``ctx.elicit()`` is called but the connected client did not
    advertise the ``elicitation`` capability (or the transport cannot deliver
    server-to-client requests)."""

    #: Reported as ``data.requiredCapabilities`` on the -32021 error.
    required_capabilities: dict[str, Any] = {"elicitation": {}}


@dataclass
class UrlElicitResult:
    """Result of a URL-elicitation ``elicitation/create`` request.

    ``action`` values:

    - ``"accept"`` — the user completed the external URL flow successfully.
    - ``"cancel"`` — the user dismissed the dialog or the flow was aborted.

    Note: URL elicitation has no ``"decline"`` state. The only outcomes are
    completion (``"accept"``) or abandonment (``"cancel"``).
    """

    action: Literal["accept", "cancel"]

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> UrlElicitResult:
        action = obj.get("action", "cancel")
        if action not in ("accept", "cancel"):
            action = "cancel"
        return cls(action=action)


class McpUrlElicitationNotAvailable(RuntimeError):
    """Raised when ``ctx.elicit_url()`` is called but the connected client did not
    advertise URL-mode elicitation (``{"elicitation": {"url": {}}}`` — an empty
    ``{}`` means form mode only), the ``elicitation`` capability is absent, or the
    transport cannot carry server-to-client requests."""

    #: Reported as ``data.requiredCapabilities`` on the -32021 error.
    required_capabilities: dict[str, Any] = {"elicitation": {"url": {}}}


# ---------------------------------------------------------------------------
# Roots (client-exposed filesystem roots)
# ---------------------------------------------------------------------------


@dataclass
class Root:
    """A filesystem root exposed by an MCP client to servers."""

    uri: str
    name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.uri, str) or not self.uri:
            raise ValueError("Root.uri must be a non-empty string")
        if self.name is not None and not isinstance(self.name, str):
            raise TypeError("Root.name must be a string or None")

    def to_dict(self) -> dict[str, Any]:
        obj: dict[str, Any] = {"uri": self.uri}
        if self.name is not None:
            obj["name"] = self.name
        return obj

    @classmethod
    def from_dict(cls, obj: dict[str, Any]) -> Root:
        if not isinstance(obj, dict):
            raise TypeError("Root must be a JSON object")
        return cls(uri=obj.get("uri", ""), name=obj.get("name"))


# ---------------------------------------------------------------------------
# Argument completion
# ---------------------------------------------------------------------------


@dataclass
class CompletionResult:
    """Result of a ``completion/complete`` request."""

    values: list[str]
    total: int | None = None
    has_more: bool = False


# ---------------------------------------------------------------------------
# Parse errors and helpers
# ---------------------------------------------------------------------------


class McpParseError(ValueError):
    """Raised when an incoming MCP message cannot be parsed."""


def parse_message(
    raw: str | bytes,
) -> JsonRpcRequest | JsonRpcNotification | JsonRpcResponse | JsonRpcErrorResponse:
    """Parse a raw JSON string or bytes into the appropriate JSON-RPC type.

    Dispatch rules (per JSON-RPC 2.0 spec):

    * Has both ``method`` **and** ``id``          → :class:`JsonRpcRequest`
    * Has ``method`` but **no** ``id``            → :class:`JsonRpcNotification`
    * Has ``result`` (no ``method``)              → :class:`JsonRpcResponse`
    * Has ``error``  (no ``method``)              → :class:`JsonRpcErrorResponse`

    Raises :class:`McpParseError` on bad JSON, missing ``jsonrpc`` field,
    or a shape that matches none of the above.
    """
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")

    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise McpParseError(f"Invalid JSON: {exc}") from exc

    if not isinstance(obj, dict):
        raise McpParseError(f"Expected a JSON object, got {type(obj).__name__}")

    jsonrpc = obj.get("jsonrpc")
    if jsonrpc != "2.0":
        raise McpParseError(f"Missing or invalid 'jsonrpc' field: {jsonrpc!r} (expected '2.0')")

    has_method = "method" in obj
    has_id = "id" in obj
    has_result = "result" in obj
    has_error = "error" in obj

    if has_method and has_id:
        # JSON-RPC request
        return JsonRpcRequest(
            method=obj["method"],
            params=obj.get("params"),
            id=obj["id"],
            jsonrpc=jsonrpc,
        )

    if has_method and not has_id:
        # JSON-RPC notification
        return JsonRpcNotification(
            method=obj["method"],
            params=obj.get("params"),
            jsonrpc=jsonrpc,
        )

    if has_result and not has_method:
        # JSON-RPC success response
        return JsonRpcResponse(
            id=obj.get("id"),
            result=obj["result"],
            jsonrpc=jsonrpc,
        )

    if has_error and not has_method:
        # JSON-RPC error response
        err_obj = obj.get("error", {})
        if not isinstance(err_obj, dict):
            raise McpParseError(f"'error' field must be an object, got {type(err_obj).__name__}")
        error = JsonRpcError(
            code=err_obj.get("code", McpErrorCode.INTERNAL_ERROR),
            message=err_obj.get("message", ""),
            data=err_obj.get("data"),
        )
        return JsonRpcErrorResponse(
            id=obj.get("id"),
            error=error,
            jsonrpc=jsonrpc,
        )

    raise McpParseError(f"Cannot determine JSON-RPC message type from fields: {list(obj.keys())}")


def build_error_response(
    id: str | int | None,
    code: int | McpErrorCode,
    message: str,
    data: Any = None,
) -> JsonRpcErrorResponse:
    """Construct a :class:`JsonRpcErrorResponse` from primitive parts."""
    return JsonRpcErrorResponse(
        id=id,
        error=JsonRpcError(code=int(code), message=message, data=data),
    )


__all__ = [
    "JsonRpcRequest",
    "JsonRpcNotification",
    "JsonRpcResponse",
    "JsonRpcError",
    "JsonRpcErrorResponse",
    "McpErrorCode",
    "ClientCapabilities",
    "ServerCapabilities",
    "Implementation",
    "InitializeParams",
    "InitializeResult",
    "TextContent",
    "ImageContent",
    "EmbeddedResource",
    "AudioContent",
    "ResourceLink",
    "AnyContent",
    "ToolAnnotations",
    "ToolSchema",
    "ToolCallParams",
    "ToolResult",
    "ToolOutput",
    "ToolStream",
    "Role",
    "ResourceAnnotations",
    "ResourceSchema",
    "ResourceContent",
    "ReadResourceParams",
    "ReadResourceResult",
    "BlobResource",
    "ResourceResult",
    "PromptArgument",
    "PromptSchema",
    "PromptMessage",
    "GetPromptParams",
    "GetPromptResult",
    "ToolListChangedNotification",
    "ResourceListChangedNotification",
    "PromptListChangedNotification",
    "LoggingMessageNotification",
    "ProgressNotification",
    "ToolUseContent",
    "ToolResultContent",
    "SamplingMessage",
    "CreateMessageParams",
    "CreateMessageResult",
    "McpSamplingNotAvailable",
    "McpSamplingPolicyError",
    "SamplingEvent",
    "validate_sampling_messages",
    "ElicitParams",
    "ElicitResult",
    "McpElicitationNotAvailable",
    "McpElicitationPolicyError",
    "McpRootsNotAvailable",
    "UrlElicitResult",
    "McpUrlElicitationNotAvailable",
    "Root",
    "CompletionResult",
    "McpParseError",
    "parse_message",
    "build_error_response",
]
