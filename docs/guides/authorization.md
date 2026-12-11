# Authorization

`lauren-mcp` speaks OAuth in two places and is deliberately small in both:

- as a **client**, `ClientCredentialsProvider` fetches a bearer token and attaches it to
  every HTTP request;
- as a **server**, the Streamable HTTP transport publishes discovery metadata and can,
  when you ask it to, **verify the token and check that it was issued for this server**.

It is not an authorization server: it never mints tokens, serves `/authorize`, `/token`
or `/register`, or shows a consent screen.

!!! warning "By default the server validates nothing"
    Unless you configure a verifier and a resource policy (below), `lauren-mcp` does
    **not** authenticate callers. The `.well-known/oauth-protected-resource` document is
    only a description: nothing checks a token. Either put a gateway or `oauth2-proxy`
    in front of the process, or enable the in-process verifier described here.

## Why resource binding matters

Two servers behind one authorization server (`https://tools-a.example.com/mcp` and
`https://tools-b.example.com/mcp`) and one client. If the client asks for a token without
naming a resource, the authorization server issues a token with its default audience,
valid at *both*. A token captured at A can then be replayed at B: the confused-deputy
problem. Binding needs both ends:

1. the **client** names the resource when it requests the token (RFC 8707 `resource`);
2. the **server** rejects any token whose `aud` does not name *it*.

## Client: request a token for one resource

```python
from lauren_mcp import ClientCredentialsProvider, McpServer

auth = ClientCredentialsProvider(
    token_endpoint="https://auth.example.com/oauth/token",
    client_id="https://client.example.com/client.json",
    client_secret="...",
    scopes=["mcp.read"],
)
client = McpServer.streamable_http(
    "https://tools-a.example.com/mcp",
    auth=auth,
    resource="https://tools-a.example.com/mcp",   # RFC 8707
)
```

`resource=` may also be given to `ClientCredentialsProvider` directly. Each resource is
canonicalised (no fragment or query, lower-case host, default port dropped) and sent as
its own repeated `resource` form field, never space-joined. A malformed URI raises
`ValueError` in your constructor, not on the first request.

- Without `resource=`, the token request is byte-for-byte what it was before, and the
  factory logs one `INFO` line saying the token is unbound.
- A provider can be bound exactly once, and only before its first token request; use one
  provider (and one `TokenStorage`) per resource. Never share a storage object between
  providers bound to different resources.
- `extra_params` is a vendor escape hatch (for example Auth0's `audience`). Prefer
  `resource`, and do not put `resource` in `extra_params`.
- A `client_id` that is not a URL is the shape of a *dynamically registered* client and
  logs one `WARNING` at construction (see [Client ID Metadata Documents](#client-id-metadata-documents)).
- The token endpoint is never followed across a redirect, so the client secret cannot be
  forwarded to another host. A non-`https` token endpoint (other than loopback) logs a
  warning.
- Tokens, secrets and token responses are never logged, and `repr()` hides the secret.

!!! note "stdio is exempt"
    stdio has no `auth` parameter and no token: the OS user that spawned the process is
    the authority boundary. Nothing here changes it.

## Server: enforce the audience

```python
from lauren_mcp import (
    HmacTokenVerifier,
    McpServerModule,
    OAuthSettings,
    ResourcePolicy,
    mcp_server,
    mcp_tool,
)


@mcp_server("/mcp", transport="streamable")
class ToolsA:
    @mcp_tool()
    async def ping(self) -> str:
        """Ping."""
        return "pong"


settings = OAuthSettings(
    protected_resource_metadata=my_resource_metadata,   # optional, has .to_dict()
    verifier=HmacTokenVerifier(SECRET),                 # signature
    resource_policy=ResourcePolicy(                      # claims
        canonical_uri="https://tools-a.example.com/mcp",
        issuer="https://auth.example.com",
        metadata_url="https://tools-a.example.com/.well-known/oauth-protected-resource",
    ),
)

McpServerModule.for_root(ToolsA, transport="streamable", oauth_settings=settings)
```

With both a `verifier` and a `resource_policy`, every `POST`, `GET` and `DELETE` on the
MCP endpoint needs `Authorization: Bearer <token>`. The check runs **before** the request
body is read, so an unauthenticated caller never reaches the JSON-RPC parser. The two
`.well-known` discovery endpoints stay public. With neither set, nothing is read or
checked and behaviour is unchanged.

Setting only one of the two is refused at construction: a verifier alone would accept any
validly signed token whatever its audience, and a policy alone would trust unsigned
claims. Enforcement is Streamable HTTP only; `for_root` raises `ValueError` if you combine
it with a `ws`, `sse`, `both` or `all` transport rather than leave those endpoints open.

### What is checked

| Check | Rule |
|---|---|
| signature | the `TokenVerifier` (`HmacTokenVerifier` by default, or `JwksTokenVerifier` from the `jwt` extra; `HmacTokenVerifier` is HS256 only, key of at least 32 bytes, constant-time compare, signature checked before the payload is parsed; `alg: none` and every other algorithm rejected) |
| audience | `aud` (string or list) and an RFC 8707 `resource` echo must contain this server's canonical URI, compared exactly: no prefix match, trailing slash significant, entries that are not valid resource URIs (a bare client id) never match |
| missing audience | rejected (`require_audience=True`, the default); accepted only with `require_audience=False`, and even then a token that names *another* resource is rejected |
| issuer | `iss` must equal `ResourcePolicy.issuer` exactly when one is configured; a missing `iss` is rejected then |
| expiry | `exp` required by default (`require_expiry=True`); `exp` and `nbf` are checked with `clock_skew_s` (default 60) |
| scope | every entry of `required_scopes` must be in `scope`/`scp`, else `403 insufficient_scope` |

A rejection is `401` with `WWW-Authenticate: Bearer error="invalid_token", error_description="...", resource_metadata="..."`
(RFC 6750 section 3). The `resource_metadata` URL comes from the policy, never from an
inbound header. With no credentials at all the challenge carries no `error` code, as RFC
6750 requires. The response body is a fixed string: nothing from the request or the token
is reflected, and nothing about them is logged.

### Several verifiers, and subject binding

`TokenVerifierChain([...])` tries verifiers in order and uses the first that
authenticates the token, so an issuer or algorithm migration needs no flag day:

```python
from lauren_mcp import HmacTokenVerifier, JwksTokenVerifier, TokenVerifierChain

verifier = TokenVerifierChain([
    JwksTokenVerifier("https://auth.example.com/jwks.json"),
    HmacTokenVerifier(legacy_secret),
])
```

A verifier raises `TokenRejected` for a token it does not own; anything else it
raises is treated as "unavailable for this token", so a broken backend neither
accepts nor rejects the whole world.

To bind a token to the request, `ResourcePolicy(require_subject=True)` rejects a
token with no `sub`, and `subject_binding=("tenant", fn)` additionally requires that
claim to equal `fn(subject)` for this request — a valid token for another tenant is
refused even though its signature, audience and expiry are fine.

### Your own verifier (RS256, JWKS, introspection)

`HmacTokenVerifier` is the dependency-free default. For RS256/ES256 tokens use
`JwksTokenVerifier`, which verifies against a JWKS document; it lives behind the `jwt`
extra (`pip install 'lauren-mcp[jwt]'`) because it needs `cryptography`, so the runtime
dependencies stay `lauren`/`anyio`/`jsonschema`. Without that extra it raises
`ImportError` from its constructor, so a missing dependency is a startup error rather
than a silently skipped check.

```python
from lauren_mcp import JwksTokenVerifier

verifier = JwksTokenVerifier(
    "https://auth.example.com/jwks.json", issuer="https://auth.example.com"
)
```

It accepts only RS256 (RSA >= 2048) and ES256 (P-256), selects the key by `kid`
(rejecting an unknown one rather than trying every key), verifies before parsing the
payload, requires an https `jwks_uri`, and caches the key set.

For anything else (introspection, a vendor SDK) implement `TokenVerifier`. It only
establishes authenticity; the audience, issuer, expiry and scope checks always run after
it, so a custom verifier cannot forget them:

```python
from lauren_mcp import TokenRejected

class JwksVerifier:
    async def verify(self, token: str) -> dict:
        claims = await my_jwks_client.decode(token)   # raises on a bad signature
        if claims is None:
            raise TokenRejected("invalid signature")  # short fixed phrase, no token
        return claims
```

A verifier that raises anything other than `TokenRejected`, or returns something that is
not a mapping, fails closed with `401`.

### Rolling out

The authorization server must honour `resource`. Some ignore it and mint unbound tokens;
the server then answers `401 audience does not name this resource`, which is the intended
failure mode (it fails closed rather than accepting replayed tokens). Canary a policy and
read `error_description` before enforcing everywhere. If one `client_id`/`client_secret`
is shared across servers, mint one client per resource and pass `resource=`.

## Client ID Metadata Documents

A Client ID Metadata Document (CIMD, SEP-991) is the registration path recommended by MCP
`2026-07-28`: the `client_id` is an `https` URL you control, and fetching it returns a
JSON document that names itself. Dynamic client registration (DCR) is **deprecated** in
`2026-07-28` with a window of at least twelve months before removal, and `lauren-mcp`
does not implement it.

```python
from lauren_mcp import fetch_client_metadata

doc = await fetch_client_metadata("https://client.example.com/oauth/client.json")
doc.client_id, doc.redirect_uris, doc.token_endpoint_auth_method
```

The fetch is rejected (`CimdError`) unless: the URL is `https` (or loopback `http`) with a
path and no fragment, query or user information; redirects stay on the same origin and
number at most two; the body is at most 64 KiB and served as JSON; the document's
`client_id` equals the URL it was fetched from; `redirect_uris` is non-empty and
`https`/loopback; and the document does not use a `client_secret_*` auth method or carry a
`client_secret` (a public document cannot hold a shared secret). Validated documents are
cached for `ttl` seconds (default 300); failures are not cached.

`fetch_client_metadata` is for a client reading its **own** document. Do not point it at a
client-supplied URL on an authorization server without adding SSRF protection first. Note
that a `client_credentials` client authenticating with a secret is not a CIMD client; CIMD
is for hosts that drive an authorization-code flow themselves (or use `private_key_jwt`).
`resolve_client_id(client_id_url=..., static_client_id=...)` applies the resolution order:
a validated CIMD URL first, otherwise the static id, never silently downgrading a failed
CIMD fetch.

## Threat model

| # | Attack | Control |
|---|---|---|
| T1 | Cross-resource replay: capture a token at A, replay at B | the client binds the token at mint (`resource`), the server rejects a foreign `aud` |
| T2 | Issuer substitution: a rogue authorization server mints the right audience | `ResourcePolicy.issuer` |
| T3 | Replay after expiry or before `nbf` | `exp`/`nbf` with bounded skew, `exp` required |
| T4 | Identity spoofing; one shared secret for every server | one client per resource; CIMD ties `client_id` to a document the client controls |
| T5 | Metadata lie: steering a client to an attacker's metadata | `resource_metadata` is taken from the policy, never from a request header |
| T6 | `alg: none` / algorithm confusion | `HmacTokenVerifier` accepts HS256 only |
| T7 | Secret forwarded via a token-endpoint redirect | the token request never follows redirects |

Residual risk: an authorization server that ignores `resource` still mints unbound tokens.
The client cannot detect that at mint time, but the server fails closed. Sessions are not
bound to a token subject: anyone holding *a* valid token for this server can use a
session id they learn.
