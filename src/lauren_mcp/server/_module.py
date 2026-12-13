"""McpServerModule — Lauren DI module factory for MCP servers."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any, Literal

from lauren import Scope, injectable, module, post_construct, pre_destruct

from lauren_mcp._extensions import TASKS_CAPABILITY, TASKS_EXTENSION, ExtensionRegistry
from lauren_mcp._mcp_version import SUPPORTED
from lauren_mcp._server._auth import resolve_enforcement
from lauren_mcp._server._catalog import McpCatalogManager
from lauren_mcp._server._context import VALID_LOG_LEVELS, LogLevelState
from lauren_mcp._server._discover import (
    SERVER_DISCOVER,
    build_discover_result,
    capabilities_to_dict,
)
from lauren_mcp._server._dispatcher import McpDispatcher, McpInvalidParamsError
from lauren_mcp._server._envelope import CachePolicy, EnvelopePolicy, validate_declared_cache
from lauren_mcp._server._event_store import EventStore
from lauren_mcp._server._handshake import build_initialize_result
from lauren_mcp._server._listen import (
    LISTEN_METHOD,
    ChangeEvent,
    ListenConfig,
    SubscriptionHub,
    list_method_for_notification,
    parse_listen_params,
)
from lauren_mcp._server._meta_envelope import parse_client_capabilities
from lauren_mcp._server._mrtr import SECRET_ENV as MRTR_SECRET_ENV
from lauren_mcp._server._mrtr import MrtrStateCodec
from lauren_mcp._server._registry import McpConnectionRegistry
from lauren_mcp._server._session import SseSessionStore
from lauren_mcp._server._sse import mcp_http_sse_controller
from lauren_mcp._server._streamable import (
    StreamableSessionStore,
    mcp_streamable_http_controller,
)
from lauren_mcp._server._subscriptions import ResourceSubscriptionManager
from lauren_mcp._server._tasks import TaskManager
from lauren_mcp._server._transport_security import TransportSecuritySettings
from lauren_mcp._server._ws import mcp_ws_controller
from lauren_mcp._types import (
    ClientCapabilities,
    Implementation,
    InitializeParams,
    ServerCapabilities,
)

from ._handlers import (
    make_completion_handler,
    make_context_factory,
    make_prompts_get_handler,
    make_prompts_list_handler,
    make_resource_templates_list_handler,
    make_resources_list_handler,
    make_resources_read_handler,
    make_tools_call_handler,
    make_tools_list_handler,
)
from ._meta import (
    MCP_COMPLETION_META,
    MCP_LIFESPAN_META,
    MCP_PROMPT_META,
    MCP_RESOURCE_META,
    MCP_SERVER_META,
    MCP_TOOL_META,
    McpCompletionMeta,
    McpLifespanMeta,
    McpPromptMeta,
    McpResourceMeta,
    McpServerMeta,
    McpToolMeta,
)

#: Transport spellings accepted by :meth:`McpServerModule.for_root`.
_logger = logging.getLogger(__name__)


def _resolve_transport_security(
    value: TransportSecuritySettings | Literal["auto", "warn"] | bool | None,
) -> tuple[TransportSecuritySettings | None, Literal["enforce", "warn"]]:
    """Map the ``for_root(transport_security=...)`` argument to (settings, mode)."""
    if isinstance(value, TransportSecuritySettings):
        return value, "enforce"
    if value is True or value == "auto":
        return TransportSecuritySettings(), "enforce"
    if value == "warn":
        return TransportSecuritySettings(), "warn"
    if value is False or value is None:
        _logger.warning(
            "MCP transport security is DISABLED (transport_security=%r): Host/Origin "
            "are not validated, so the server is exposed to DNS rebinding and "
            "cross-site requests from browsers.",
            value,
        )
        return None, "enforce"
    raise ValueError(
        f"transport_security must be TransportSecuritySettings, 'auto', 'warn', "
        f"True, False or None; got {value!r}"
    )


_TRANSPORTS = ("ws", "sse", "streamable", "both", "all")


class McpServerModule:
    """Namespace for the :meth:`for_root` class factory."""

    @staticmethod
    def for_root(
        server_cls: type,
        *,
        transport: str = "ws",
        server_info: Implementation | None = None,
        capabilities: ServerCapabilities | None = None,
        providers: list[Any] | None = None,
        imports: list[Any] | None = None,
        exports: list[Any] | None = None,
        log_level: str = "debug",
        mounts: list[tuple[type, str]] | None = None,
        proxies: list[tuple[Any, str]] | None = None,
        instrument_otel: bool | None = None,
        otel_semconv: Literal["legacy", "dual", "stable"] | None = None,
        transport_security: TransportSecuritySettings
        | Literal["auto", "warn"]
        | bool
        | None = "auto",
        protocol_eras: frozenset[str] | None = None,
        instructions: str | None = None,
        mrtr_codec: MrtrStateCodec | None = None,
        cache: CachePolicy | Mapping[str, CachePolicy] | None = None,
        advertise_server_info: bool = True,
        oauth_settings: Any | None = None,
        stateless_http: bool = False,
        event_store: EventStore | None = None,
        listen: ListenConfig | None = None,
        toolset_digest_path: str | None = None,
        host_profile: str | None = None,
        presentation_policy: Any | None = None,
    ) -> type:
        """Build a Lauren ``@module`` that wires *server_cls* into the MCP stack.

        Parameters
        ----------
        server_cls:
            A class decorated with ``@mcp_server``.  Must have a
            ``__mcp_server_meta__`` attribute attached by the decorator.
        transport:
            ``"ws"`` — WebSocket only (default).
            ``"sse"`` — legacy HTTP+SSE only (MCP 2024-11-05).
            ``"streamable"`` — Streamable HTTP only (MCP 2025-03-26).
            ``"both"`` — WebSocket + legacy HTTP+SSE.
            ``"all"`` — WebSocket + Streamable HTTP.  (Legacy SSE and
            Streamable HTTP share the ``POST /`` route, so they cannot be
            mounted together on one path.)
        server_info:
            Optional :class:`~lauren_mcp._types.Implementation` describing this
            server; defaults to ``Implementation(name=server_cls.__name__,
            version="1.0.0")``.
        capabilities:
            Optional :class:`~lauren_mcp._types.ServerCapabilities` override.
            When ``None`` the capabilities are inferred from which
            ``@mcp_tool`` / ``@mcp_resource`` / ``@mcp_prompt`` methods the
            class exposes (with ``listChanged: True`` and logging enabled).
        providers:
            Extra Lauren providers to add to the generated module.  Use this
            to make services visible to *server_cls* via constructor injection.
        imports:
            Extra Lauren ``@module`` classes to import into the generated module.
        exports:
            Extra types to export from the generated module.
        log_level:
            Minimum severity for client-bound log notifications emitted via
            ``ctx.log()`` (``"debug"`` | ``"info"`` | ``"warning"`` |
            ``"error"``).  Clients may raise it at runtime with
            ``logging/setLevel``.
        mounts:
            ``[(OtherServerCls, "prefix_"), ...]`` — expose another
            ``@mcp_server`` class's tools / resources / prompts through this
            server, names prefixed to avoid collisions.  Colliding names
            raise :class:`~lauren_mcp.McpToolNameCollision` at startup.
        proxies:
            ``[(client, "prefix_"), ...]`` — connect each
            :class:`~lauren_mcp.McpClientProtocol` at startup and re-export
            the remote server's tools under the prefix.  Calls are forwarded
            over the client; connections close at shutdown.
        protocol_eras:
            Protocol revisions to serve, e.g.
            ``frozenset({"2025-11-25", "2026-07-28"})``.  ``None`` (default)
            serves everything in :data:`~lauren_mcp.SUPPORTED`, i.e. both the
            legacy era (``initialize`` handshake, sessions) and the modern era
            (per-request ``_meta`` revision, no ``initialize``, no
            ``Mcp-Session-Id``).  Listing only legacy revisions turns the
            modern era off.  A revision outside ``SUPPORTED`` (or an empty set)
            raises ``ValueError`` at construction time.
        instructions:
            Optional free-text usage hints returned by both ``initialize`` and
            ``server/discover``.
        mrtr_codec:
            :class:`~lauren_mcp.MrtrStateCodec` that signs the ``requestState`` of
            multi round-trip (``input_required``) results.  ``None`` (default) uses
            a process-wide codec keyed by ``LAUREN_MCP_MRTR_SECRET`` (a random
            per-process secret when unset: set it when running several workers).
        cache:
            Overrides the ``@mcp_server(cache=...)`` declaration: one
            :class:`~lauren_mcp.CachePolicy` for every cacheable method (the four
            list methods and ``resources/read``), or a mapping keyed by method
            name.  ``None`` (default) uses the class's declaration.  Default:
            every cacheable method advertises ``ttlMs`` 0 / ``"private"`` (a
            resource body is per-caller; the fields are still present on the
            wire).  Legacy peers never see these fields.
        advertise_server_info:
            Merge ``_meta["io.modelcontextprotocol/serverInfo"]`` (the same
            ``{name, version}`` ``server/discover`` returns) into every modern
            (``2026-07-28``) result.  The spec marks this a SHOULD, so it is on
            by default; set ``False`` to not advertise the server on every
            response.  A ``_meta`` a handler already set is merged, never
            replaced.  Legacy results are unchanged.
        stateless_http:
            Serve *legacy-era* Streamable HTTP clients without sessions too, for
            deployments that cannot pin a client to one replica (``transport`` must
            be ``"streamable"`` or ``"all"``).  No ``Mcp-Session-Id`` is minted,
            read or required, ``GET`` and ``DELETE`` answer ``405``, and
            server-to-client requests (sampling, elicitation, roots) are
            unavailable.  Modern (``2026-07-28``) requests are sessionless with or
            without this flag.  Set ``LAUREN_MCP_MRTR_SECRET`` (or pass
            ``mrtr_codec``) on every replica so a ``requestState`` minted by one
            replica verifies on another.  Default ``False``: legacy peers get
            sessions, exactly as before.
        event_store:
            An :class:`~lauren_mcp.EventStore` that replays missed events on the
            legacy ``GET`` push channel (``Last-Event-ID``).  Legacy sessions only:
            sessionless traffic never uses it, and it is ignored (with a warning) when
            ``stateless_http=True``.  The in-memory store is per process.
        listen:
            :class:`~lauren_mcp.ListenConfig` bounding the modern-era
            ``subscriptions/listen`` stream (queue size in frames and bytes, drop
            policy, stream cap, idle timeout, keep-alive).  ``None`` (default) is
            ``ListenConfig()``.  The stream is served on Streamable HTTP only; legacy
            peers keep the ``GET`` channel and ``resources/subscribe``.
        instrument_otel:
            ``True``  — always instrument with OpenTelemetry (raises
            ``ImportError`` if ``opentelemetry-api`` is not installed).
            ``False`` — never instrument.
            ``None``  — auto-detect: instrument if ``opentelemetry-api`` is
            installed (default).
        otel_semconv:
            Which attribute dialect the spans emit.  ``"legacy"`` keeps only the
            pre-migration names and span naming; ``"dual"`` emits both dialects
            (the default during the migration window); ``"stable"`` emits the
            canonical ``mcp.*`` names only.  ``None`` resolves from
            ``LAUREN_MCP_OTEL_SEMCONV``, then ``"dual"``.  Ignored when OTel is
            not enabled.
        transport_security:
            ``Host``/``Origin`` (DNS-rebinding / cross-site) validation for the
            WebSocket, SSE and Streamable HTTP endpoints.
            ``"auto"`` (default) — enforce with safe defaults: loopback
            ``Host`` only, any ``Origin`` whose host is loopback, requests
            without ``Origin`` pass.
            A :class:`TransportSecuritySettings` — enforce those settings
            (use ``allowed_hosts`` / ``allowed_origins`` behind a proxy or
            for browser apps).
            ``"warn"`` — evaluate and log what would be rejected, never block.
            ``False`` / ``None`` — **opt out** (logs a warning).
        oauth_settings:
            An :class:`~lauren_mcp.OAuthSettings` (or any object with the same
            attributes) for the Streamable HTTP endpoint: publishes the RFC 8414 /
            RFC 9728 ``.well-known`` documents and, when it carries a ``verifier`` and a
            ``resource_policy``, rejects requests whose bearer token is not bound to
            this server (RFC 8707 audience).  ``None`` (default) enforces nothing.
            Token enforcement covers the Streamable HTTP transport only; combining it
            with a ``ws``/``sse`` transport raises ``ValueError`` rather than leaving
            those endpoints silently open.

        Returns
        -------
        type
            A ``@module`` class ready to be imported by the root application
            module.

        Raises
        ------
        TypeError
            If *server_cls* was not decorated with ``@mcp_server``.
        ValueError
            If *transport* is not one of the accepted spellings.
        """
        # ------------------------------------------------------------------
        # 1. Validate server_cls and transport
        # ------------------------------------------------------------------
        server_meta: McpServerMeta | None = getattr(server_cls, MCP_SERVER_META, None)
        if server_meta is None:
            raise TypeError(
                f"{server_cls!r} is not an MCP server class. "
                "Decorate it with @mcp_server before passing to McpServerModule.for_root()."
            )
        # ``@mcp_server`` only attaches metadata; DI registration happens here.
        from ._decorators import ensure_injectable  # noqa: PLC0415

        ensure_injectable(server_cls)
        effective_transport = transport or server_meta.transport
        if effective_transport not in _TRANSPORTS:
            raise ValueError(
                f"Unknown transport {effective_transport!r}; expected one of {_TRANSPORTS}"
            )
        if effective_transport not in ("streamable", "all"):
            for _opt, _given in (("stateless_http", stateless_http), ("event_store", event_store)):
                if _given:
                    raise ValueError(
                        f"{_opt} applies to Streamable HTTP only; transport "
                        f"{effective_transport!r} does not mount it "
                        "(use transport='streamable' or 'all')"
                    )
        if stateless_http and mrtr_codec is None and not os.environ.get(MRTR_SECRET_ENV):
            _logger.warning(
                "stateless_http=True without %s or mrtr_codec: each process signs "
                "multi round-trip requestState with its own random secret, so a retry that "
                "lands on another replica is rejected (-32602). Set the same secret on "
                "every replica.",
                MRTR_SECRET_ENV,
            )

        # ------------------------------------------------------------------
        # 2. Collect tool / resource / prompt / lifespan / completion metadata
        # ------------------------------------------------------------------
        tools: list[McpToolMeta] = []
        resources: list[McpResourceMeta] = []
        prompts: list[McpPromptMeta] = []
        completions: list[McpCompletionMeta] = []
        lifespan_meta: McpLifespanMeta | None = None

        # Import decorator-reader helper once for the loop below.
        from ._decorators import _read_method_decorators as _rmd  # noqa: PLC0415

        for attr_name in dir(server_cls):
            try:
                attr = getattr(server_cls, attr_name)
            except AttributeError:
                continue

            tool_meta: McpToolMeta | None = getattr(attr, MCP_TOOL_META, None)
            if tool_meta is not None:
                # Re-read all 4 decorator attrs at for_root() time from the
                # fully-decorated method (all outer decorators already applied).
                _deco = _rmd(attr)
                if _deco["guards"] and not tool_meta.guards:
                    tool_meta.guards = _deco["guards"]
                if _deco["interceptors"] and not tool_meta.interceptors:
                    tool_meta.interceptors = _deco["interceptors"]
                if _deco["exception_handlers"] and not tool_meta.exception_handlers:
                    tool_meta.exception_handlers = _deco["exception_handlers"]
                if _deco["tool_metadata"] and not tool_meta.tool_metadata:
                    tool_meta.tool_metadata = _deco["tool_metadata"]
                tools.append(tool_meta)

            resource_meta: McpResourceMeta | None = getattr(attr, MCP_RESOURCE_META, None)
            if resource_meta is not None:
                _deco = _rmd(attr)
                if _deco["guards"] and not resource_meta.guards:
                    resource_meta.guards = _deco["guards"]
                if _deco["interceptors"] and not resource_meta.interceptors:
                    resource_meta.interceptors = _deco["interceptors"]
                if _deco["exception_handlers"] and not resource_meta.exception_handlers:
                    resource_meta.exception_handlers = _deco["exception_handlers"]
                if _deco["tool_metadata"] and not resource_meta.tool_metadata:
                    resource_meta.tool_metadata = _deco["tool_metadata"]
                resources.append(resource_meta)

            prompt_meta: McpPromptMeta | None = getattr(attr, MCP_PROMPT_META, None)
            if prompt_meta is not None:
                _deco = _rmd(attr)
                if _deco["guards"] and not prompt_meta.guards:
                    prompt_meta.guards = _deco["guards"]
                if _deco["interceptors"] and not prompt_meta.interceptors:
                    prompt_meta.interceptors = _deco["interceptors"]
                if _deco["exception_handlers"] and not prompt_meta.exception_handlers:
                    prompt_meta.exception_handlers = _deco["exception_handlers"]
                if _deco["tool_metadata"] and not prompt_meta.tool_metadata:
                    prompt_meta.tool_metadata = _deco["tool_metadata"]
                prompts.append(prompt_meta)

            completion_meta_val: McpCompletionMeta | None = getattr(attr, MCP_COMPLETION_META, None)
            if completion_meta_val is not None:
                completions.append(completion_meta_val)

            ls_meta: McpLifespanMeta | None = getattr(attr, MCP_LIFESPAN_META, None)
            if ls_meta is not None:
                if lifespan_meta is not None:
                    raise TypeError(
                        f"{server_cls.__name__} declares more than one @mcp_lifespan() "
                        "method; merge them into a single generator."
                    )
                lifespan_meta = ls_meta

        # Check the schemas we will advertise against the JSON Schema metaschema
        # (warn by default; ``strict`` refuses to build the module).
        from ._validate import resolve_validation_mode, validate_tool_schemas  # noqa: PLC0415

        validate_tool_schemas(tools, resolve_validation_mode(server_meta.schema_validation))

        # ------------------------------------------------------------------
        # 3. Build ServerCapabilities (auto or caller-supplied)
        # ------------------------------------------------------------------
        if capabilities is None:
            # A host profile may only *subtract*: without one this is exactly the
            # expression existing callers already get.
            from lauren_mcp._hosts import capabilities_for  # noqa: PLC0415

            want_res, want_prom, want_sub = capabilities_for(host_profile)
            resolved_caps = ServerCapabilities(
                tools={"listChanged": True} if tools else None,
                resources=(
                    {"listChanged": True, **({"subscribe": True} if want_sub else {})}
                    if resources and want_res
                    else None
                ),
                prompts={"listChanged": True} if prompts and want_prom else None,
                logging={},
                # ``2025-11-25`` spelling: the request types a peer may augment with
                # ``params.task``.  Declared so a conforming client can negotiate.
                tasks=TASKS_CAPABILITY if any(t.task for t in tools) else None,
                # The ``2026-07-28`` extension spelling, kept for peers that only
                # declare the extension.  Only routable once the client declares it
                # back (see ``ExtensionRegistry``).
                extensions={TASKS_EXTENSION: {}} if any(t.task for t in tools) else None,
            )
        else:
            resolved_caps = capabilities

        # Whether to include completions capability in the initialize response.
        # Stored separately because ServerCapabilities doesn't (yet) have a
        # completions field — avoids touching _types.py.
        _has_completions = bool(completions)

        # ------------------------------------------------------------------
        # 4. Resolve server_info
        # ------------------------------------------------------------------
        resolved_server_info: Implementation = server_info or Implementation(
            name=server_cls.__name__,
            version="1.0.0",
        )

        # ------------------------------------------------------------------
        # 5. Build transport controller(s)
        #
        # All Lauren ``@use_*`` metadata declared on *server_cls* — guards,
        # interceptors, middlewares, encoder, exception_handlers, and user
        # metadata (@set_metadata) — is propagated onto the generated
        # transport controllers via ``propagate_metadata(server_cls)``.
        # ------------------------------------------------------------------
        path: str = server_meta.path

        resolved_ts, ts_mode = _resolve_transport_security(transport_security)
        if resolve_enforcement(oauth_settings) is not None and effective_transport != "streamable":
            raise ValueError(
                "oauth_settings token enforcement covers the Streamable HTTP transport only; "
                f"transport={effective_transport!r} would leave its WebSocket/SSE endpoints "
                "unauthenticated. Use transport='streamable', or enforce tokens in a gateway."
            )
        if resolved_ts is not None:
            _logger.info(
                "MCP transport security on (%s): allowed_hosts=%s allowed_origins=%s "
                "(empty hosts = loopback only)",
                ts_mode,
                resolved_ts.allowed_hosts,
                resolved_ts.allowed_origins,
            )

        # Populated by the registrar after DI construction; the optional digest route
        # reads this singleton lazily per request.
        _catalog_holder: dict[str, McpCatalogManager] = {}
        controllers: list[type] = []
        if effective_transport in ("ws", "both", "all"):
            controllers.append(
                mcp_ws_controller(
                    path,
                    source=server_cls,
                    transport_security=resolved_ts,
                    transport_security_mode=ts_mode,
                )
            )
        if effective_transport in ("sse", "both"):
            controllers.append(
                mcp_http_sse_controller(
                    path,
                    source=server_cls,
                    transport_security=resolved_ts,
                    transport_security_mode=ts_mode,
                )
            )
        if effective_transport in ("streamable", "all"):
            controllers.append(
                mcp_streamable_http_controller(
                    path,
                    source=server_cls,
                    stateless=stateless_http,
                    event_store=event_store,
                    transport_security=resolved_ts,
                    transport_security_mode=ts_mode,
                    oauth_settings=oauth_settings,
                    toolset_digest_path=toolset_digest_path,
                    toolset_digest_getter=lambda: (
                        (
                            _catalog_holder["catalog"].toolset_digest,
                            len(_catalog_holder["catalog"].list_tools()),
                        )
                        if "catalog" in _catalog_holder
                        else None
                    ),
                )
            )

        # ------------------------------------------------------------------
        # 6. Capture all resolved values in closure-friendly locals
        # ------------------------------------------------------------------
        _tools = tools
        _resources = resources
        _prompts = prompts
        _completions = completions
        _lifespan_meta = lifespan_meta
        _resolved_caps = resolved_caps
        _resolved_server_info = resolved_server_info
        _log_level = log_level
        _instructions = instructions
        _instrument_otel = instrument_otel
        _otel_semconv = otel_semconv
        if protocol_eras is None:
            _served = SUPPORTED
        else:
            _served = frozenset(protocol_eras)
            _unknown = _served - SUPPORTED
            if not _served or _unknown:
                raise ValueError(
                    f"protocol_eras must be a non-empty subset of SUPPORTED "
                    f"{sorted(SUPPORTED)}; got unsupported {sorted(_unknown)!r}"
                )
        _declared_cache = cache if cache is not None else server_meta.cache
        # Validate the effective cache declaration (from ``for_root(cache=...)``
        # or ``@mcp_server(cache=...)``) before it reaches the dispatcher.
        validate_declared_cache(_declared_cache)
        if presentation_policy is None:
            presentation_policy = getattr(server_cls, "presentation_policy", None)
        _presentation = presentation_policy
        # Host-deferral profiles arrive with the host-profile work (#110); until then
        # the mode comes from the request hint, the policy, or the env override.
        _host_defers: bool | None = None
        _listen_config = listen if listen is not None else ListenConfig()
        if not isinstance(_listen_config, ListenConfig):
            raise TypeError(f"listen must be a ListenConfig, got {type(listen).__name__}")
        # ``subscriptions/listen`` rides a POST-response stream: only Streamable HTTP has one.
        _listen_served = effective_transport in ("streamable", "all")
        _server_metadata: dict[str, Any] = dict(
            getattr(server_cls, "__lauren_metadata__", None) or {}
        )

        # ------------------------------------------------------------------
        # 7. Build the handler-registrar injectable.
        # ------------------------------------------------------------------
        @injectable(scope=Scope.SINGLETON)
        class _McpHandlerRegistrar:
            """Singleton that wires handler coroutines onto the dispatcher."""

            def __init__(
                self,
                dispatcher: McpDispatcher,
                registry: McpConnectionRegistry,
                catalog: McpCatalogManager,
                subscriptions: ResourceSubscriptionManager,
                hub: SubscriptionHub,
                server_instance: server_cls,  # type: ignore[valid-type]
            ) -> None:
                self._dispatcher = dispatcher
                self._registry = registry
                self._catalog = catalog
                self._subscriptions = subscriptions
                # One registry: the manager a server class holds and the hub the
                # transports read must be the same object.
                subscriptions.use_hub(hub)
                self._hub = hub
                self._server_instance = server_instance
                self._lifespan_gen: Any = None
                self._lifespan_ctx: dict[str, Any] = {}
                self._log_state = LogLevelState(_log_level)
                self._container: Any = None  # populated at @post_construct time via gc
                #: The tasks extension, its registry and its process-local store.
                self._task_manager = TaskManager()
                self._extensions = ExtensionRegistry()

            @post_construct
            async def _register_handlers(self) -> None:
                """Run the lifespan hook and wire all MCP handlers."""
                dispatcher = self._dispatcher
                task_manager = self._task_manager
                extensions = self._extensions
                dispatcher.extensions = extensions
                dispatcher.served_revisions = _served
                dispatcher.envelope = EnvelopePolicy.from_declared(_declared_cache)
                dispatcher.server_info_meta = (
                    {
                        "name": _resolved_server_info.name,
                        "version": _resolved_server_info.version,
                        **(
                            {"description": _resolved_server_info.description}
                            if _resolved_server_info.description is not None
                            else {}
                        ),
                        **(
                            {"websiteUrl": _resolved_server_info.websiteUrl}
                            if _resolved_server_info.websiteUrl is not None
                            else {}
                        ),
                    }
                    if advertise_server_info
                    else None
                )
                srv = self._server_instance
                catalog = self._catalog
                _catalog_holder["catalog"] = catalog
                sub_mgr = self._subscriptions

                # Discover the DI container that created this singleton via gc.
                # This runs once at startup and is O(n) in live objects — acceptable
                # for initialisation cost.  Allows per-tool guards/interceptors to
                # resolve their DI dependencies without any user-side wiring.
                try:
                    import gc  # noqa: PLC0415

                    from lauren import DIContainer  # noqa: PLC0415

                    for _obj in gc.get_objects():
                        if isinstance(_obj, DIContainer) and any(
                            v is self for v in _obj._singletons.values()
                        ):
                            self._container = _obj
                            break
                except Exception:  # noqa: BLE001
                    pass  # Container discovery failed — guards will be skipped

                # --- lifespan ---
                if _lifespan_meta is not None:
                    gen = getattr(srv, _lifespan_meta.method_name)()
                    ctx = await gen.__anext__()
                    if ctx is None:
                        ctx = {}
                    if not isinstance(ctx, dict):
                        raise TypeError(
                            "@mcp_lifespan() generator must yield a dict (or None), "
                            f"got {type(ctx).__name__}"
                        )
                    self._lifespan_gen = gen
                    self._lifespan_ctx = ctx

                # --- catalog seeding (silent: broadcast fn not yet attached) ---
                for t in _tools:
                    catalog.register_tool(t)
                for r in _resources:
                    catalog.register_resource(r)
                for p in _prompts:
                    catalog.register_prompt(p)
                # Seed the digest baseline silently: the first real mutation reports
                # the approved initial set as ``previousToolsetDigest``.
                catalog._last_digest = catalog.toolset_digest
                catalog._emitted_digest = catalog.toolset_digest
                # Two taps off one mutation.  The synchronous one hands the change to
                # ``subscriptions/listen`` streams in the order it happened — no task hop
                # to reorder it against a resource update.  The async one fans out to the
                # legacy transports' connections.  A stream is not in the connection
                # registry, so nothing is delivered twice.
                hub = self._hub
                hub.configure(_listen_config)
                registry = self._registry

                async def _list_changed(method: str, params: dict[str, Any] | None = None) -> None:
                    await registry.broadcast_method(method, params)

                def _list_changed_nowait(method: str, params: dict[str, Any] | None) -> None:
                    hub.publish_nowait(
                        ChangeEvent("list", list_method_for_notification(method), params or {})
                    )

                catalog.set_sync_notify_hook(_list_changed_nowait)
                catalog.set_broadcast_fn(_list_changed)

                # --- initialize ---
                _si = _resolved_server_info
                _sc = _resolved_caps

                async def _initialize_handler(params: dict[str, Any] | None) -> dict[str, Any]:
                    params = params or {}
                    client_caps_raw = params.get("capabilities") or {}
                    client_info_raw = params.get("clientInfo") or {}
                    client_caps = parse_client_capabilities(client_caps_raw) or ClientCapabilities()
                    client_info = Implementation(
                        name=client_info_raw.get("name", "unknown"),
                        version=client_info_raw.get("version", "0.0.0"),
                        description=client_info_raw.get("description"),
                        websiteUrl=client_info_raw.get("websiteUrl"),
                    )
                    init_params = InitializeParams(
                        protocolVersion=params.get("protocolVersion", "2024-11-05"),
                        capabilities=client_caps,
                        clientInfo=client_info,
                    )
                    result = build_initialize_result(init_params, _si, _sc, _served)
                    caps_dict = capabilities_to_dict(
                        result.capabilities, completions=_has_completions
                    )
                    return {
                        "protocolVersion": result.protocolVersion,
                        "capabilities": caps_dict,
                        "serverInfo": result.serverInfo.to_dict(),
                        **({"instructions": _instructions} if _instructions is not None else {}),
                    }

                dispatcher.register("initialize", _initialize_handler)

                # --- server/discover (modern era) ---
                async def _discover_handler(params: dict[str, Any] | None) -> dict[str, Any]:
                    return build_discover_result(
                        server_info=_si,
                        capabilities=_sc,
                        instructions=_instructions,
                        served_revisions=dispatcher.served_revisions,
                        completions=_has_completions,
                        listen=_listen_served,
                    )

                dispatcher.register(SERVER_DISCOVER, _discover_handler)

                # --- logging/setLevel ---
                log_state = self._log_state

                async def _set_level(params: dict[str, Any] | None) -> dict[str, Any]:
                    level = (params or {}).get("level")
                    if level not in VALID_LOG_LEVELS:
                        raise ValueError(f"Invalid log level: {level!r}")
                    log_state.level = level
                    return {}

                dispatcher.register("logging/setLevel", _set_level)

                # --- shared context factory ---
                context_factory = make_context_factory(
                    _server_metadata,
                    lifespan_getter=lambda: self._lifespan_ctx,
                    log_level_state=log_state,
                )

                from lauren_mcp._types import JsonRpcRequest as _Req  # noqa: PLC0415

                # --- tools (catalog-backed; registered even when empty so
                #     dynamically added tools work) ---
                _tl_inner = make_tools_list_handler(
                    catalog.list_tools,
                    ensure_digest_current=catalog.ensure_digest_current,
                    presentation_policy=_presentation,
                    host_defers=_host_defers,
                )
                _tc_inner = make_tools_call_handler(
                    srv,
                    catalog.list_tools,
                    context_factory=context_factory,
                    dispatcher=dispatcher,
                    container=self._container,
                    owning_module=_McpModule,
                    server_metadata=_server_metadata,
                    mrtr_codec=mrtr_codec,
                    presentation_policy=_presentation,
                    task_manager=task_manager,
                )

                async def _tools_list(params: dict[str, Any] | None) -> dict[str, Any]:
                    return await _tl_inner(_Req(method="tools/list", params=params))

                async def _tools_call(params: dict[str, Any] | None) -> dict[str, Any]:
                    return await _tc_inner(_Req(method="tools/call", params=params))

                dispatcher.register("tools/list", _tools_list)
                dispatcher.register("tools/call", _tools_call)

                # --- tasks extension (only routable when the peer negotiated it) ---
                for _method, _spec in (
                    ("tasks/get", "get"),
                    ("tasks/list", "list"),
                    ("tasks/cancel", "cancel"),
                    ("tasks/result", "result"),
                ):
                    extensions.register_method(_method, TASKS_EXTENSION)

                async def _tasks_get(params: dict[str, Any] | None) -> dict[str, Any]:
                    params = params or {}
                    record = task_manager.get(str(params.get("taskId", "")))
                    if record is None:
                        raise McpInvalidParamsError("taskId", "no such task")
                    return record.as_wire()

                async def _tasks_list(params: dict[str, Any] | None) -> dict[str, Any]:
                    return {"tasks": [r.as_wire() for r in task_manager.list()]}

                async def _tasks_cancel(params: dict[str, Any] | None) -> dict[str, Any]:
                    params = params or {}
                    record = task_manager.cancel(str(params.get("taskId", "")))
                    if record is None:
                        raise McpInvalidParamsError("taskId", "no such task")
                    return record.as_wire()

                async def _tasks_result(params: dict[str, Any] | None) -> dict[str, Any]:
                    params = params or {}
                    record = task_manager.get(str(params.get("taskId", "")))
                    if record is None:
                        raise McpInvalidParamsError("taskId", "no such task")
                    # `GetTaskPayloadResult`: "The structure matches the result type of
                    # the original request. For example, a tools/call task would return
                    # the CallToolResult structure." So the payload is the stored result
                    # itself, unwrapped. Before the task finishes there is nothing to
                    # return yet, which is a bad request rather than an empty envelope.
                    if not record.state.terminal or record.result is None:
                        raise McpInvalidParamsError(
                            "taskId", f"task {record.task_id!r} has no result yet"
                        )
                    payload: dict[str, Any] = record.result
                    return payload

                dispatcher.register("tasks/get", _tasks_get)
                dispatcher.register("tasks/list", _tasks_list)
                dispatcher.register("tasks/cancel", _tasks_cancel)
                dispatcher.register("tasks/result", _tasks_result)

                # --- resources ---
                _rl_inner = make_resources_list_handler(catalog.list_resources)
                _rt_inner = make_resource_templates_list_handler(catalog.list_resources)
                _rr_inner = make_resources_read_handler(
                    srv,
                    catalog.list_resources,
                    container=self._container,
                    owning_module=_McpModule,
                    server_metadata=_server_metadata,
                    context_factory=context_factory,
                    mrtr_codec=mrtr_codec,
                    dispatcher=dispatcher,
                )

                async def _resources_list(params: dict[str, Any] | None) -> dict[str, Any]:
                    return await _rl_inner(_Req(method="resources/list", params=params))

                async def _resources_templates_list(
                    params: dict[str, Any] | None,
                ) -> dict[str, Any]:
                    return await _rt_inner(_Req(method="resources/templates/list", params=params))

                async def _resources_read(params: dict[str, Any] | None) -> dict[str, Any]:
                    return await _rr_inner(_Req(method="resources/read", params=params))

                dispatcher.register("resources/list", _resources_list)
                dispatcher.register("resources/templates/list", _resources_templates_list)
                dispatcher.register("resources/read", _resources_read)

                # --- resources/subscribe, resources/unsubscribe ---
                async def _resources_subscribe(
                    params: dict[str, Any] | None,
                ) -> dict[str, Any]:
                    from lauren_mcp._server._binding import CURRENT_BINDING  # noqa: PLC0415

                    p = params or {}
                    uri = p.get("uri")
                    if not uri:
                        raise ValueError("resources/subscribe requires 'uri'")
                    binding = CURRENT_BINDING.get()
                    session_key = binding.subscription_key if binding else None
                    send_notification = binding.send_notification if binding else None
                    if send_notification is None or session_key is None:
                        raise ValueError(
                            "resources/subscribe requires a push-capable transport "
                            "with a connection-scoped identity"
                        )
                    # Wrap the dict-based send_notification into a raw-string SendFn
                    import json as _json  # noqa: PLC0415

                    _sn = send_notification

                    async def _raw_send(raw: str) -> None:
                        await _sn(_json.loads(raw))

                    sub_mgr.subscribe(uri, session_key, _raw_send)
                    return {}

                async def _resources_unsubscribe(
                    params: dict[str, Any] | None,
                ) -> dict[str, Any]:
                    from lauren_mcp._server._binding import CURRENT_BINDING  # noqa: PLC0415

                    p = params or {}
                    uri = p.get("uri")
                    if not uri:
                        raise ValueError("resources/unsubscribe requires 'uri'")
                    binding = CURRENT_BINDING.get()
                    session_key = binding.subscription_key if binding else None
                    if session_key is None:
                        raise ValueError(
                            "resources/unsubscribe requires a push-capable transport "
                            "with a connection-scoped identity"
                        )
                    sub_mgr.unsubscribe(uri, session_key)
                    return {}

                dispatcher.register("resources/subscribe", _resources_subscribe)
                dispatcher.register("resources/unsubscribe", _resources_unsubscribe)

                # --- subscriptions/listen (modern era; a stream, not a result) ---
                # What this server can honour follows what it advertises: a list is
                # offered only when its ``listChanged`` capability is, per-URI
                # subscriptions only when ``resources.subscribe`` is.
                _listen_supports: set[str] = set()
                for _cap, _list_method in (
                    (_sc.tools, "tools/list"),
                    (_sc.prompts, "prompts/list"),
                    (_sc.resources, "resources/list"),
                ):
                    if _cap and _cap.get("listChanged"):
                        _listen_supports.add(_list_method)
                if _sc.resources and _sc.resources.get("subscribe"):
                    _listen_supports.add("resources/subscribe")
                _listen_supported = frozenset(_listen_supports)

                async def _subscriptions_listen(
                    params: dict[str, Any] | None, ident: str | int
                ) -> Any:
                    filt, snapshot, coalesce = parse_listen_params(
                        params, hub.config, _listen_supported
                    )
                    return hub.open(ident, filt, snapshot=snapshot, coalesce_ms=coalesce)

                dispatcher.register_stream(LISTEN_METHOD, _subscriptions_listen)

                # --- prompts ---
                _pl_inner = make_prompts_list_handler(catalog.list_prompts)
                _pg_inner = make_prompts_get_handler(
                    srv,
                    catalog.list_prompts,
                    context_factory=context_factory,
                    mrtr_codec=mrtr_codec,
                    dispatcher=dispatcher,
                )

                async def _prompts_list(params: dict[str, Any] | None) -> dict[str, Any]:
                    return await _pl_inner(_Req(method="prompts/list", params=params))

                async def _prompts_get(params: dict[str, Any] | None) -> dict[str, Any]:
                    return await _pg_inner(_Req(method="prompts/get", params=params))

                dispatcher.register("prompts/list", _prompts_list)
                dispatcher.register("prompts/get", _prompts_get)

                # --- completion/complete ---
                if _completions:
                    _cc_inner = make_completion_handler(srv, _completions)

                    async def _completion_complete(
                        params: dict[str, Any] | None,
                    ) -> dict[str, Any]:
                        return await _cc_inner(_Req(method="completion/complete", params=params))

                    dispatcher.register("completion/complete", _completion_complete)

                # --- OpenTelemetry instrumentation ---
                from lauren_mcp._server._otel import (  # noqa: PLC0415
                    instrument_dispatcher,
                    is_otel_available,
                    resolve_semconv_mode,
                )

                effective_otel = _instrument_otel
                if effective_otel is None:
                    effective_otel = is_otel_available()

                if effective_otel:
                    if not is_otel_available():
                        raise ImportError(
                            "instrument_otel=True requires the otel extra (opentelemetry-api): "
                            "pip install 'lauren-mcp[otel]'"
                        )
                    instrument_dispatcher(dispatcher, semconv=resolve_semconv_mode(_otel_semconv))

            @pre_destruct
            async def _shutdown(self) -> None:
                """End open listen streams and close the lifespan generator at shutdown."""
                # Streams first: an open stream keeps its HTTP response (and so the
                # server's graceful shutdown) waiting until it is told to end.
                self._hub.close_all("server_shutdown")
                gen = self._lifespan_gen
                self._lifespan_gen = None
                if gen is not None:
                    await gen.aclose()

        # With ``from __future__ import annotations`` all annotations are
        # stored as strings.  Lauren's DI evaluates them via
        # ``typing.get_type_hints()``, which looks up names in the module
        # globals — ``server_cls`` is a local, so it won't be found.
        # Override the annotation with the actual class object so the DI
        # compiler can locate the provider.
        _McpHandlerRegistrar.__init__.__annotations__["server_instance"] = server_cls

        _McpHandlerRegistrar.__name__ = f"McpHandlerRegistrar[{server_cls.__name__}]"
        _McpHandlerRegistrar.__qualname__ = _McpHandlerRegistrar.__name__

        # ------------------------------------------------------------------
        # 8. Build the @module class — a thin container; all lifecycle
        #    logic lives in _McpHandlerRegistrar above.
        # ------------------------------------------------------------------
        from lauren.reflect import (  # noqa: PLC0415
            reflect_guards,
            reflect_interceptors,
            reflect_middlewares,
        )

        _composition_providers: list[type] = []
        if mounts:
            from ._composition import make_mount_binder  # noqa: PLC0415

            for mounted_cls, prefix in mounts:
                _composition_providers.append(mounted_cls)
                _composition_providers.append(make_mount_binder(mounted_cls, prefix))
        if proxies:
            from ._composition import make_proxy_binder  # noqa: PLC0415

            for proxy_client, prefix in proxies:
                _composition_providers.append(make_proxy_binder(proxy_client, prefix))

        _existing_extra = set(providers or [])
        _auto_guard_providers: list[type] = [
            cls
            for cls in (
                *reflect_guards(server_cls),
                *reflect_interceptors(server_cls),
                *reflect_middlewares(server_cls),
            )
            if cls not in _existing_extra
        ]
        _auto_guard_set = set(_auto_guard_providers)

        # Collect per-method guard, interceptor, and exception_handler classes
        # not already in providers — auto-register them so DI can resolve them.
        _method_level_providers: list[type] = []
        for _meta_item in (*_tools, *_resources, *_prompts):
            for _cls in (
                *getattr(_meta_item, "guards", ()),
                *getattr(_meta_item, "interceptors", ()),
                *getattr(_meta_item, "exception_handlers", ()),
            ):
                if (
                    isinstance(_cls, type)
                    and _cls not in _existing_extra
                    and _cls not in _auto_guard_set
                    and _cls not in _method_level_providers
                ):
                    _method_level_providers.append(_cls)

        _all_providers = [
            server_cls,
            McpDispatcher,
            SseSessionStore,
            StreamableSessionStore,
            McpConnectionRegistry,
            McpCatalogManager,
            SubscriptionHub,
            ResourceSubscriptionManager,
            _McpHandlerRegistrar,
            *_composition_providers,
            *_auto_guard_providers,
            *_method_level_providers,
            *(providers or []),
        ]
        _all_imports = list(imports or [])
        _all_exports = list(exports or [])

        @module(
            providers=_all_providers,
            imports=_all_imports,
            exports=_all_exports,
            controllers=controllers,
        )
        class _McpModule:
            """Auto-generated Lauren module for MCP server integration."""

        _McpModule.__name__ = f"McpModule[{server_cls.__name__}]"
        _McpModule.__qualname__ = (
            f"McpServerModule.for_root.<locals>._McpModule[{server_cls.__name__}]"
        )
        # Expose the registrar for tests that need to wire handlers without DI.
        _McpModule._handler_registrar_cls = _McpHandlerRegistrar  # type: ignore[attr-defined]

        return _McpModule
