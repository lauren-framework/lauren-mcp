"""Unit tests for new wire types added in _types.py."""

from __future__ import annotations

import base64
import dataclasses
import typing

import pytest

from lauren_mcp._types import (
    AnyContent,
    AudioContent,
    CompletionResult,
    CreateMessageParams,
    CreateMessageResult,
    ImageContent,
    McpUrlElicitationNotAvailable,
    PromptSchema,
    ResourceAnnotations,
    ResourceLink,
    ResourceSchema,
    Role,
    SamplingMessage,
    TextContent,
    ToolResultContent,
    ToolSchema,
    ToolUseContent,
    UrlElicitResult,
    validate_sampling_messages,
)

# ---------------------------------------------------------------------------
# AudioContent
# ---------------------------------------------------------------------------


def test_audio_content_type_field_default() -> None:
    a = AudioContent(data="AAAA", mimeType="audio/wav")
    assert a.type == "audio"


def test_audio_content_data_and_mime() -> None:
    a = AudioContent(data="dGVzdA==", mimeType="audio/mpeg")
    assert a.data == "dGVzdA=="
    assert a.mimeType == "audio/mpeg"


def test_audio_content_from_bytes() -> None:
    raw = b"\x00\x01\x02\x03"
    a = AudioContent.from_bytes(raw, mime_type="audio/ogg")
    assert a.data == base64.b64encode(raw).decode("ascii")
    assert a.mimeType == "audio/ogg"
    assert a.type == "audio"


def test_audio_content_from_bytes_default_mime() -> None:
    a = AudioContent.from_bytes(b"hello")
    assert a.mimeType == "audio/wav"


def test_audio_content_serializes_to_dict() -> None:
    a = AudioContent(data="dGVzdA==", mimeType="audio/mpeg")
    # AudioContent is a dataclass; verify fields match expected wire shape
    assert a.type == "audio"
    assert a.data == "dGVzdA=="
    assert a.mimeType == "audio/mpeg"


# ---------------------------------------------------------------------------
# ResourceLink
# ---------------------------------------------------------------------------


def test_resource_link_minimal() -> None:
    r = ResourceLink(uri="file:///data/report.pdf")
    assert r.type == "resource_link"
    assert r.name is None
    assert r.description is None
    assert r.mimeType is None


def test_resource_link_full() -> None:
    r = ResourceLink(
        uri="https://example.com/data.csv",
        name="Sales Data",
        description="Q1 sales report",
        mimeType="text/csv",
    )
    assert r.uri == "https://example.com/data.csv"
    assert r.name == "Sales Data"
    assert r.description == "Q1 sales report"
    assert r.mimeType == "text/csv"
    assert r.type == "resource_link"


def test_resource_link_to_dict_minimal_omits_optional_fields() -> None:
    r = ResourceLink(uri="file:///data/report.pdf")
    assert r.to_dict() == {"type": "resource_link", "uri": "file:///data/report.pdf"}


def test_resource_link_to_dict_serialises_size_and_annotations() -> None:
    r = ResourceLink(
        uri="https://example.com/data.csv",
        name="Sales Data",
        title="Q1 Sales",
        size=2048,
        annotations=ResourceAnnotations(audience=["assistant"], priority=0.7),
    )
    assert r.to_dict() == {
        "type": "resource_link",
        "uri": "https://example.com/data.csv",
        "name": "Sales Data",
        "title": "Q1 Sales",
        "size": 2048,
        "annotations": {"audience": ["assistant"], "priority": 0.7},
    }


def test_resource_link_to_dict_empty_annotations_omitted() -> None:
    r = ResourceLink(uri="file:///x", annotations=ResourceAnnotations())
    assert "annotations" not in r.to_dict()


def test_resource_link_size_zero_is_serialised() -> None:
    r = ResourceLink(uri="file:///empty", size=0)
    assert r.to_dict()["size"] == 0


def test_resource_link_from_dict_round_trip() -> None:
    wire = {
        "type": "resource_link",
        "uri": "https://example.com/x",
        "name": "x",
        "title": "X",
        "description": "desc",
        "mimeType": "text/plain",
        "icons": [{"src": "https://example.com/x.png"}],
        "size": 12,
        "annotations": {"audience": ["user"], "priority": 0.4},
    }
    r = ResourceLink.from_dict(wire)
    assert r.size == 12
    assert r.title == "X"
    assert r.icons == [{"src": "https://example.com/x.png"}]
    assert isinstance(r.annotations, ResourceAnnotations)
    assert r.annotations.audience == ["user"]
    assert r.annotations.priority == 0.4
    assert r.to_dict() == wire


def test_resource_link_from_dict_minimal() -> None:
    r = ResourceLink.from_dict({"uri": "file:///x"})
    assert r.type == "resource_link"
    assert r.size is None
    assert r.annotations is None


def test_resource_link_declares_every_resource_schema_field() -> None:
    """``ResourceLink extends Resource``: a child must not model less than its parent.

    Every field ``ResourceSchema`` declares must also be declared by
    ``ResourceLink``.  An earlier bug of exactly this shape left ``ResourceLink``
    without ``size``/``annotations`` while ``ResourceSchema`` had them.
    """

    #: Fields the link deliberately does not mirror.  Empty today — the spec's
    #: only difference is that ``Resource`` makes ``name`` required and the link
    #: keeps it optional for backwards compatibility.  Document a field here
    #: rather than silently dropping it.
    documented_subset: frozenset[str] = frozenset()

    resource_fields = {f.name for f in dataclasses.fields(ResourceSchema)}
    link_fields = {f.name for f in dataclasses.fields(ResourceLink)}
    missing = resource_fields - link_fields - documented_subset
    assert not missing, (
        f"ResourceLink is missing Resource fields: {sorted(missing)}. "
        "ResourceLink extends Resource, so add them (or add to documented_subset "
        "with a comment explaining why)."
    )


def test_resource_link_and_resource_schema_agree_on_field_types() -> None:
    """A shared field must have the same annotation in both types."""

    resource_types = {f.name: f.type for f in dataclasses.fields(ResourceSchema)}
    link_types = {f.name: f.type for f in dataclasses.fields(ResourceLink)}
    for name in resource_types:
        if name == "name":
            # Deliberate: Resource.name is required, ResourceLink.name is not.
            continue
        assert link_types[name] == resource_types[name], (
            f"{name!r} is {link_types[name]!r} on ResourceLink but "
            f"{resource_types[name]!r} on ResourceSchema"
        )


def test_coerce_content_block_serialises_resource_link_fields() -> None:
    from lauren_mcp.server._handlers import _coerce_content_block

    link = ResourceLink(
        uri="https://example.com/x",
        name="x",
        size=64,
        annotations=ResourceAnnotations(audience=["user"]),
    )
    assert _coerce_content_block(link) == {
        "type": "resource_link",
        "uri": "https://example.com/x",
        "name": "x",
        "size": 64,
        "annotations": {"audience": ["user"]},
    }


# ---------------------------------------------------------------------------
# AnyContent union includes new types
# ---------------------------------------------------------------------------


def test_any_content_union_includes_audio_content() -> None:
    args = typing.get_args(AnyContent)
    assert AudioContent in args


def test_any_content_union_includes_resource_link() -> None:
    args = typing.get_args(AnyContent)
    assert ResourceLink in args


# ---------------------------------------------------------------------------
# ToolUseContent
# ---------------------------------------------------------------------------


def test_tool_use_content_type_default() -> None:
    tuc = ToolUseContent(id="c1", name="list_files", input={"path": "/tmp"})
    assert tuc.type == "tool_use"


def test_tool_use_content_to_dict() -> None:
    tuc = ToolUseContent(id="call_1", name="list_files", input={"path": "/tmp"})
    d = tuc.to_dict()
    assert d == {
        "type": "tool_use",
        "id": "call_1",
        "name": "list_files",
        "input": {"path": "/tmp"},
    }


def test_tool_use_content_from_dict() -> None:
    tuc = ToolUseContent.from_dict(
        {
            "type": "tool_use",
            "id": "call_1",
            "name": "list_files",
            "input": {"path": "/tmp"},
        }
    )
    assert tuc.id == "call_1"
    assert tuc.name == "list_files"
    assert tuc.input == {"path": "/tmp"}


def test_tool_use_content_from_dict_empty_input_defaults_to_empty_dict() -> None:
    tuc = ToolUseContent.from_dict({"id": "x", "name": "f"})
    assert tuc.input == {}


# ---------------------------------------------------------------------------
# ToolResultContent
# ---------------------------------------------------------------------------


def test_tool_result_content_type_default() -> None:
    trc = ToolResultContent(tool_use_id="call_1")
    assert trc.type == "tool_result"
    assert trc.is_error is False
    assert trc.content == []


def test_tool_result_content_to_dict_text() -> None:
    trc = ToolResultContent(
        tool_use_id="call_1",
        content=[TextContent(text="result text")],
    )
    d = trc.to_dict()
    # Wire keys are camelCase per the MCP schema; the Python attributes stay snake_case.
    assert d == {
        "type": "tool_result",
        "toolUseId": "call_1",
        "content": [{"type": "text", "text": "result text"}],
        "isError": False,
    }
    assert "tool_use_id" not in d
    assert "is_error" not in d


def test_tool_result_content_to_dict_image() -> None:
    trc = ToolResultContent(
        tool_use_id="call_2",
        content=[ImageContent(data="base64data", mimeType="image/png")],
    )
    d = trc.to_dict()
    assert d["content"][0] == {"type": "image", "data": "base64data", "mimeType": "image/png"}


def test_tool_result_content_to_dict_is_error() -> None:
    trc = ToolResultContent(
        tool_use_id="call_3",
        content=[TextContent(text="Error: not found")],
        is_error=True,
    )
    assert trc.to_dict()["isError"] is True
    assert "is_error" not in trc.to_dict()


def test_tool_result_content_structured_content_emitted_when_set() -> None:
    trc = ToolResultContent(
        tool_use_id="call_4",
        content=[TextContent(text="{}")],
        structured_content={"answer": 42},
    )
    d = trc.to_dict()
    assert d["structuredContent"] == {"answer": 42}
    # Omitted, not null, when unset.
    assert "structuredContent" not in ToolResultContent(tool_use_id="call_4").to_dict()


def test_tool_result_content_from_dict_round_trip() -> None:
    raw = {
        "type": "tool_result",
        "toolUseId": "call_1",
        "content": [{"type": "text", "text": "hello"}],
        "isError": False,
    }
    trc = ToolResultContent.from_dict(raw)
    assert trc.tool_use_id == "call_1"
    assert len(trc.content) == 1
    assert isinstance(trc.content[0], TextContent)
    assert trc.content[0].text == "hello"
    # Round trip preserves the wire shape exactly.
    assert trc.to_dict() == raw


def test_tool_result_content_from_dict_accepts_snake_case() -> None:
    # snake_case is tolerated on input for compatibility, never emitted.
    raw = {
        "type": "tool_result",
        "tool_use_id": "call_1",
        "content": [{"type": "text", "text": "hello"}],
        "is_error": True,
    }
    trc = ToolResultContent.from_dict(raw)
    assert trc.tool_use_id == "call_1"
    assert trc.is_error is True
    emitted = trc.to_dict()
    assert emitted["toolUseId"] == "call_1"
    assert emitted["isError"] is True
    assert "tool_use_id" not in emitted
    assert "is_error" not in emitted


def test_tool_result_content_camel_case_wins_over_snake_case() -> None:
    trc = ToolResultContent.from_dict({"toolUseId": "camel", "tool_use_id": "snake"})
    assert trc.tool_use_id == "camel"


def test_tool_result_content_from_dict_empty_content() -> None:
    trc = ToolResultContent.from_dict({"toolUseId": "x"})
    assert trc.content == []


def test_tool_result_content_nested_in_sampling_message_wire_shape() -> None:
    msg = SamplingMessage(
        role="user",
        content=ToolResultContent(
            tool_use_id="call_9",
            content=[TextContent(text="done")],
            is_error=True,
            structured_content={"ok": False},
        ),
    )
    assert msg.to_dict() == {
        "role": "user",
        "content": {
            "type": "tool_result",
            "toolUseId": "call_9",
            "content": [{"type": "text", "text": "done"}],
            "isError": True,
            "structuredContent": {"ok": False},
        },
    }


# ---------------------------------------------------------------------------
# Wire-key sweep: no to_dict() in _types.py may emit a snake_case key
# ---------------------------------------------------------------------------


def _dummy_value(annotation: object) -> object:
    """Build a minimal valid value for *annotation* so a dataclass can be constructed."""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Union or origin is typing.Literal:
        for arg in args:
            if arg is not type(None):
                return _dummy_value(arg)
        return None
    if origin in (list, set, tuple):
        return []
    if origin is dict:
        return {}
    if annotation is bool:
        return False
    if annotation is int:
        return 1
    if annotation is float:
        return 0.1
    return "x"


def _all_wire_types() -> list[type]:
    """Every dataclass in ``_types.py`` that defines a ``to_dict``."""
    import dataclasses as _dc
    import inspect as _inspect

    from lauren_mcp import _types

    found: list[type] = []
    for name, obj in vars(_types).items():
        if (
            _inspect.isclass(obj)
            and obj.__module__ == _types.__name__
            and _dc.is_dataclass(obj)
            and callable(getattr(obj, "to_dict", None))
        ):
            found.append(obj)
    return found


def test_no_to_dict_emits_underscore_wire_keys() -> None:
    """No wire dict from ``_types.py`` may carry a snake_case key.

    The MCP schema is camelCase throughout; an underscore key is invisible to a
    conforming peer.  This sweeps every type rather than the one instance of the
    bug, so a new type that copies the old pattern fails here too.
    """
    import dataclasses as _dc
    import typing as _typing

    types = _all_wire_types()
    assert types, "no wire dataclasses discovered"
    failures: list[str] = []
    for cls in types:
        hints = _typing.get_type_hints(cls)
        kwargs = {}
        for f in _dc.fields(cls):
            if f.default is not _dc.MISSING or f.default_factory is not _dc.MISSING:
                continue
            annotation = hints.get(f.name)
            kwargs[f.name] = _dummy_value(annotation) if annotation is not None else "x"
        try:
            instance = cls(**kwargs)
        except TypeError as exc:  # pragma: no cover - surfaces a new unconstructable type
            failures.append(f"{cls.__name__}: could not construct ({exc})")
            continue
        wire = instance.to_dict()
        bad = [key for key in wire if "_" in key]
        if bad:
            failures.append(f"{cls.__name__}: {bad}")
    assert not failures, "snake_case wire keys: " + "; ".join(failures)


# ---------------------------------------------------------------------------
# ResourceAnnotations
# ---------------------------------------------------------------------------


def test_resource_annotations_priority_out_of_range_raises() -> None:
    with pytest.raises(ValueError, match="priority"):
        ResourceAnnotations(priority=1.5)


def test_resource_annotations_priority_negative_raises() -> None:
    with pytest.raises(ValueError, match="priority"):
        ResourceAnnotations(priority=-0.1)


def test_resource_annotations_priority_boundary_valid() -> None:
    # 0.0 and 1.0 are valid boundaries
    ra0 = ResourceAnnotations(priority=0.0)
    assert ra0.priority == 0.0
    ra1 = ResourceAnnotations(priority=1.0)
    assert ra1.priority == 1.0


def test_resource_annotations_to_dict_full() -> None:
    ra = ResourceAnnotations(audience=["user"], priority=0.8)
    d = ra.to_dict()
    assert d == {"audience": ["user"], "priority": 0.8}


def test_resource_annotations_to_dict_omits_none_fields() -> None:
    ra = ResourceAnnotations(audience=["user", "assistant"])
    d = ra.to_dict()
    assert d == {"audience": ["user", "assistant"]}
    assert "priority" not in d


def test_resource_annotations_to_dict_all_none_returns_empty() -> None:
    ra = ResourceAnnotations()
    assert ra.to_dict() == {}


def test_resource_annotations_from_dict_round_trip() -> None:
    ra = ResourceAnnotations.from_dict({"audience": ["assistant"], "priority": 0.5})
    assert ra.audience == ["assistant"]
    assert ra.priority == 0.5


# ---------------------------------------------------------------------------
# validate_sampling_messages
# ---------------------------------------------------------------------------


def test_validate_sampling_messages_empty_is_valid() -> None:
    validate_sampling_messages([])  # no exception


def test_validate_sampling_messages_text_only_is_valid() -> None:
    messages = [SamplingMessage(role="user", content=TextContent(text="hi"))]
    validate_sampling_messages(messages)  # no exception


def test_validate_sampling_messages_valid_tool_use_then_result() -> None:
    messages = [
        SamplingMessage(
            role="assistant",
            content=ToolUseContent(id="c1", name="f", input={}),
        ),
        SamplingMessage(
            role="user",
            content=ToolResultContent(tool_use_id="c1", content=[]),
        ),
    ]
    validate_sampling_messages(messages)  # no exception


def test_validate_sampling_messages_valid_multiple_tool_calls() -> None:
    messages = [
        SamplingMessage(role="assistant", content=ToolUseContent(id="c1", name="f", input={})),
        SamplingMessage(role="user", content=ToolResultContent(tool_use_id="c1", content=[])),
        SamplingMessage(role="assistant", content=ToolUseContent(id="c2", name="g", input={})),
        SamplingMessage(role="user", content=ToolResultContent(tool_use_id="c2", content=[])),
    ]
    validate_sampling_messages(messages)  # no exception


def test_validate_sampling_messages_tool_result_before_tool_use_raises() -> None:
    messages = [
        SamplingMessage(
            role="user",
            content=ToolResultContent(tool_use_id="c1", content=[]),
        ),
    ]
    with pytest.raises(ValueError, match="c1"):
        validate_sampling_messages(messages)


def test_validate_sampling_messages_mismatched_id_raises() -> None:
    messages = [
        SamplingMessage(role="assistant", content=ToolUseContent(id="c1", name="f", input={})),
        SamplingMessage(role="user", content=ToolResultContent(tool_use_id="c999", content=[])),
    ]
    with pytest.raises(ValueError, match="c999"):
        validate_sampling_messages(messages)


# ---------------------------------------------------------------------------
# UrlElicitResult
# ---------------------------------------------------------------------------


def test_url_elicit_result_from_dict_accept() -> None:
    r = UrlElicitResult.from_dict({"action": "accept"})
    assert r.action == "accept"


def test_url_elicit_result_from_dict_cancel() -> None:
    r = UrlElicitResult.from_dict({"action": "cancel"})
    assert r.action == "cancel"


def test_url_elicit_result_from_dict_unknown_action_coerced_to_cancel() -> None:
    r = UrlElicitResult.from_dict({"action": "decline"})
    assert r.action == "cancel"


def test_url_elicit_result_from_dict_empty_defaults_to_cancel() -> None:
    r = UrlElicitResult.from_dict({})
    assert r.action == "cancel"


def test_mcp_url_elicitation_not_available_is_runtime_error() -> None:
    exc = McpUrlElicitationNotAvailable("test message")
    assert isinstance(exc, RuntimeError)
    assert str(exc) == "test message"


# ---------------------------------------------------------------------------
# CompletionResult
# ---------------------------------------------------------------------------


def test_completion_result_defaults() -> None:
    cr = CompletionResult(values=["a", "b"])
    assert cr.values == ["a", "b"]
    assert cr.total is None
    assert cr.has_more is False


def test_completion_result_with_all_fields() -> None:
    cr = CompletionResult(values=["x"], total=10, has_more=True)
    assert cr.total == 10
    assert cr.has_more is True


# ---------------------------------------------------------------------------
# title field on ToolSchema, ResourceSchema, PromptSchema
# ---------------------------------------------------------------------------


def test_tool_schema_title_field() -> None:
    ts = ToolSchema(name="find", description="desc", title="Find Items")
    assert ts.title == "Find Items"


def test_tool_schema_title_defaults_to_none() -> None:
    ts = ToolSchema(name="find", description="desc")
    assert ts.title is None


def test_resource_schema_title_field() -> None:
    rs = ResourceSchema(uri="file:///x", name="x", title="My Resource")
    assert rs.title == "My Resource"


def test_resource_schema_title_defaults_to_none() -> None:
    rs = ResourceSchema(uri="file:///x", name="x")
    assert rs.title is None


def test_prompt_schema_title_field() -> None:
    ps = PromptSchema(name="greet", title="Greet User")
    assert ps.title == "Greet User"


def test_prompt_schema_title_defaults_to_none() -> None:
    ps = PromptSchema(name="greet")
    assert ps.title is None


# ---------------------------------------------------------------------------
# All new types importable from lauren_mcp top-level
# ---------------------------------------------------------------------------


def test_all_new_types_importable_from_top_level() -> None:
    import lauren_mcp

    for name in [
        "AudioContent",
        "ResourceLink",
        "ToolUseContent",
        "ToolResultContent",
        "ResourceAnnotations",
        "Role",
        "UrlElicitResult",
        "McpUrlElicitationNotAvailable",
        "CompletionResult",
        "validate_sampling_messages",
    ]:
        assert hasattr(lauren_mcp, name), f"lauren_mcp.{name} not found"


def test_new_types_in_init_all() -> None:
    import lauren_mcp

    for name in [
        "AudioContent",
        "ResourceLink",
        "ToolUseContent",
        "ToolResultContent",
        "ResourceAnnotations",
        "UrlElicitResult",
        "McpUrlElicitationNotAvailable",
        "CompletionResult",
    ]:
        assert name in lauren_mcp.__all__, f"{name!r} not in lauren_mcp.__all__"


# ---------------------------------------------------------------------------
# Role type alias
# ---------------------------------------------------------------------------


def test_role_type_alias_is_literal() -> None:
    # Role is Literal["user", "assistant"] — verify the alias exists and has
    # the expected args
    assert typing.get_args(Role) == ("user", "assistant")


# ---------------------------------------------------------------------------
# SamplingMessage.to_dict with new content types
# ---------------------------------------------------------------------------


def test_sampling_message_tool_use_to_dict() -> None:
    tuc = ToolUseContent(id="c1", name="search", input={"query": "python"})
    msg = SamplingMessage(role="assistant", content=tuc)
    d = msg.to_dict()
    assert d["role"] == "assistant"
    assert d["content"]["type"] == "tool_use"
    assert d["content"]["id"] == "c1"


def test_sampling_message_tool_result_to_dict() -> None:
    trc = ToolResultContent(
        tool_use_id="c1",
        content=[TextContent(text="10 results")],
    )
    msg = SamplingMessage(role="user", content=trc)
    d = msg.to_dict()
    assert d["role"] == "user"
    assert d["content"]["type"] == "tool_result"
    assert d["content"]["toolUseId"] == "c1"


# ---------------------------------------------------------------------------
# ToolExecution (Tool.execution.taskSupport)
# ---------------------------------------------------------------------------


def test_tool_execution_defaults_to_forbidden() -> None:
    from lauren_mcp._types import ToolExecution

    assert ToolExecution().taskSupport == "forbidden"
    assert ToolExecution().to_dict() == {"taskSupport": "forbidden"}


def test_tool_execution_round_trips_from_dict() -> None:
    from lauren_mcp._types import ToolExecution

    assert ToolExecution.from_dict({"taskSupport": "optional"}).taskSupport == "optional"
    # Absent means the spec default.
    assert ToolExecution.from_dict({}).taskSupport == "forbidden"


def test_tool_execution_rejects_unknown_value() -> None:
    from lauren_mcp._types import ToolExecution

    with pytest.raises(ValueError):
        ToolExecution(taskSupport="sometimes")  # type: ignore[arg-type]


def test_tool_schema_execution_defaults_to_none() -> None:
    ts = ToolSchema(name="find", description="desc")
    assert ts.execution is None

def test_sampling_message_single_content_block_unchanged() -> None:
    msg = SamplingMessage(role="user", content=TextContent(text="a"))
    assert msg.to_dict() == {"role": "user", "content": {"type": "text", "text": "a"}}


def test_sampling_message_list_content_to_dict() -> None:
    msg = SamplingMessage(
        role="user",
        content=[
            TextContent(text="a"),
            ImageContent(data="AAAA", mimeType="image/png"),
            AudioContent(data="BBBB", mimeType="audio/wav"),
            ToolUseContent(id="c1", name="f", input={"x": 1}),
            ToolResultContent(tool_use_id="c1", content=[TextContent(text="done")]),
        ],
    )
    d = msg.to_dict()
    assert d["role"] == "user"
    assert d["content"] == [
        {"type": "text", "text": "a"},
        {"type": "image", "data": "AAAA", "mimeType": "image/png"},
        {"type": "audio", "data": "BBBB", "mimeType": "audio/wav"},
        {"type": "tool_use", "id": "c1", "name": "f", "input": {"x": 1}},
        {
            "type": "tool_result",
            "toolUseId": "c1",
            "content": [{"type": "text", "text": "done"}],
            "isError": False,
        },
    ]


def test_sampling_message_empty_list_content_to_dict() -> None:
    msg = SamplingMessage(role="user", content=[])
    assert msg.to_dict() == {"role": "user", "content": []}


# ---------------------------------------------------------------------------
# CreateMessageParams.to_dict
# ---------------------------------------------------------------------------


def _text_msg(text: str) -> SamplingMessage:
    return SamplingMessage(role="user", content=TextContent(text=text))


def test_create_message_params_emits_tools_and_tool_choice() -> None:
    params = CreateMessageParams(
        messages=[_text_msg("hi")],
        maxTokens=10,
        tools=[{"name": "f", "description": "d", "inputSchema": {}}],
        toolChoice={"mode": "required"},
    )
    d = params.to_dict()
    assert d["tools"] == [{"name": "f", "description": "d", "inputSchema": {}}]
    assert d["toolChoice"] == {"mode": "required"}


def test_create_message_params_omits_tools_and_tool_choice_when_none() -> None:
    d = CreateMessageParams(messages=[_text_msg("hi")], maxTokens=10).to_dict()
    assert "tools" not in d
    assert "toolChoice" not in d


def test_create_message_params_without_tools_has_stable_wire_keys() -> None:
    d = CreateMessageParams(messages=[_text_msg("hi")], maxTokens=10).to_dict()
    assert set(d) == {"messages", "maxTokens", "includeContext"}


# ---------------------------------------------------------------------------
# CreateMessageResult content union
# ---------------------------------------------------------------------------


def test_create_message_result_single_content_from_dict() -> None:
    result = CreateMessageResult.from_dict(
        {
            "role": "assistant",
            "content": {"type": "text", "text": "hello"},
            "model": "m",
        }
    )
    assert isinstance(result.content, TextContent)
    assert result.text == "hello"


def test_create_message_result_list_content_from_dict() -> None:
    result = CreateMessageResult.from_dict(
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "a"},
                {"type": "image", "data": "AAAA", "mimeType": "image/png"},
                {"type": "audio", "data": "BBBB", "mimeType": "audio/wav"},
                {"type": "tool_use", "id": "c1", "name": "f", "input": {}},
                {"type": "tool_result", "tool_use_id": "c1", "content": []},
            ],
            "model": "m",
        }
    )
    assert isinstance(result.content, list)
    assert [type(block) for block in result.content] == [
        TextContent,
        ImageContent,
        AudioContent,
        ToolUseContent,
        ToolResultContent,
    ]
    assert result.text == "a"


def test_create_message_result_round_trips_through_sampling_message() -> None:
    original = SamplingMessage(
        role="assistant",
        content=[
            TextContent(text="a"),
            ImageContent(data="AAAA", mimeType="image/png"),
            AudioContent(data="BBBB", mimeType="audio/wav"),
            ToolUseContent(id="c1", name="f", input={"x": 1}),
            ToolResultContent(tool_use_id="c1", content=[TextContent(text="done")]),
        ],
    )
    result = CreateMessageResult.from_dict(
        {"role": "assistant", "content": original.to_dict()["content"], "model": "m"}
    )
    assert isinstance(result.content, list)
    assert SamplingMessage(role="assistant", content=result.content).to_dict() == original.to_dict()
