"""Client ID Metadata Documents: fetch + validation rules (_client/_cimd.py)."""

from __future__ import annotations

import json
from typing import Any

import pytest

httpx = pytest.importorskip("httpx")

from lauren_mcp._client._cimd import (  # noqa: E402
    CimdDocument,
    CimdError,
    clear_client_metadata_cache,
    fetch_client_metadata,
    resolve_client_id,
)

from ._fake_http import FakeHttp, install  # noqa: E402

URL = "https://client.example.com/oauth/client.json"


def _doc(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "client_id": URL,
        "client_name": "Lauren Agent",
        "redirect_uris": ["https://client.example.com/callback"],
        "token_endpoint_auth_method": "none",
    }
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def _json(doc: Any, **kw: Any) -> httpx.Response:
    return httpx.Response(200, json=doc, **kw)


@pytest.fixture
def http(monkeypatch):
    clear_client_metadata_cache()
    fake = FakeHttp()
    install(monkeypatch, fake)
    yield fake
    clear_client_metadata_cache()


class TestHappyPath:
    async def test_valid_document(self, http):
        http.on("GET", URL, _json(_doc()))
        doc = await fetch_client_metadata(URL)
        assert isinstance(doc, CimdDocument)
        assert doc.client_id == URL
        assert doc.redirect_uris == ("https://client.example.com/callback",)
        assert doc.token_endpoint_auth_method == "none"
        assert doc.client_name == "Lauren Agent"
        assert doc.raw["client_name"] == "Lauren Agent"

    async def test_auth_method_defaults_to_none(self, http):
        http.on("GET", URL, _json(_doc(token_endpoint_auth_method=None)))
        assert (await fetch_client_metadata(URL)).token_endpoint_auth_method == "none"

    async def test_private_key_jwt_is_allowed(self, http):
        http.on("GET", URL, _json(_doc(token_endpoint_auth_method="private_key_jwt")))
        assert (await fetch_client_metadata(URL)).token_endpoint_auth_method == "private_key_jwt"

    async def test_loopback_http_accepted(self, http):
        url = "http://127.0.0.1:8765/client.json"
        http.on(
            "GET",
            url,
            _json(_doc(client_id=url, redirect_uris=["http://127.0.0.1:8765/cb"])),
        )
        assert (await fetch_client_metadata(url)).client_id == url

    async def test_client_id_compared_after_canonicalisation(self, http):
        http.on(
            "GET", URL, _json(_doc(client_id="https://CLIENT.example.com:443/oauth/client.json"))
        )
        assert (await fetch_client_metadata(URL)).client_id == URL

    async def test_accept_header_and_no_compression(self, http):
        http.on("GET", URL, _json(_doc()))
        await fetch_client_metadata(URL)
        req = http.requests[0]
        assert req.headers["accept"] == "application/json"
        assert req.headers["accept-encoding"] == "identity"
        assert "authorization" not in req.headers

    async def test_same_origin_redirects_followed_up_to_two(self, http):
        http.on("GET", URL, httpx.Response(302, headers={"location": "/a"}))
        http.on(
            "GET", "https://client.example.com/a", httpx.Response(307, headers={"location": "/b"})
        )
        http.on("GET", "https://client.example.com/b", _json(_doc()))
        assert (await fetch_client_metadata(URL)).client_id == URL
        assert len(http.requests) == 3


class TestCache:
    async def test_second_fetch_is_cached(self, http):
        http.on("GET", URL, _json(_doc()))
        a = await fetch_client_metadata(URL)
        b = await fetch_client_metadata(URL)
        assert a is b and len(http.requests) == 1

    async def test_ttl_zero_disables_the_cache(self, http):
        http.on("GET", URL, _json(_doc()))
        await fetch_client_metadata(URL, ttl=0)
        await fetch_client_metadata(URL, ttl=0)
        assert len(http.requests) == 2

    async def test_expired_entry_is_refetched(self, http, monkeypatch):
        import lauren_mcp._client._cimd as cimd

        now = [1000.0]
        monkeypatch.setattr(cimd.time, "monotonic", lambda: now[0])
        http.on("GET", URL, _json(_doc()))
        await fetch_client_metadata(URL, ttl=10)
        now[0] += 5
        await fetch_client_metadata(URL, ttl=10)
        assert len(http.requests) == 1
        now[0] += 10
        await fetch_client_metadata(URL, ttl=10)
        assert len(http.requests) == 2

    async def test_failures_are_not_cached(self, http):
        http.on("GET", URL, httpx.Response(500))
        for _ in range(2):
            with pytest.raises(CimdError):
                await fetch_client_metadata(URL)
        assert len(http.requests) == 2

    async def test_cache_is_bounded(self, http):
        import lauren_mcp._client._cimd as cimd

        for i in range(cimd._CACHE_MAX_ENTRIES + 20):
            u = f"https://client.example.com/c{i}.json"
            http.on("GET", u, _json(_doc(client_id=u)))
            await fetch_client_metadata(u)
        assert len(cimd._cache) <= cimd._CACHE_MAX_ENTRIES


class TestRejected:
    @pytest.mark.parametrize(
        "bad",
        [
            "http://client.example.com/client.json",  # plaintext, not loopback
            "ftp://client.example.com/client.json",
            "https://client.example.com/client.json#frag",
            "https://user:pw@client.example.com/client.json",
            "https://client.example.com",  # no path
            "https://client.example.com/a/../client.json",  # dot segment
            "https://client.example.com/client.json?x=1",  # query
            "client.json",
        ],
    )
    async def test_bad_client_id_url_never_fetched(self, http, bad):
        with pytest.raises(CimdError):
            await fetch_client_metadata(bad)
        assert http.requests == []

    async def test_https_redirecting_to_http_rejected(self, http):
        http.on(
            "GET", URL, httpx.Response(302, headers={"location": "http://client.example.com/x"})
        )
        with pytest.raises(CimdError, match="https"):
            await fetch_client_metadata(URL)
        assert len(http.requests) == 1

    async def test_cross_origin_redirect_rejected(self, http):
        http.on(
            "GET", URL, httpx.Response(302, headers={"location": "https://evil.example/c.json"})
        )
        http.on("GET", "https://evil.example/c.json", _json(_doc()))
        with pytest.raises(CimdError, match="origin"):
            await fetch_client_metadata(URL)
        assert http.hosts() == {"client.example.com"}

    async def test_different_port_is_a_different_origin(self, http):
        http.on(
            "GET",
            URL,
            httpx.Response(302, headers={"location": "https://client.example.com:8443/c"}),
        )
        with pytest.raises(CimdError, match="origin"):
            await fetch_client_metadata(URL)

    async def test_three_redirects_rejected(self, http):
        for src, dst in [
            (URL, "/a"),
            ("https://client.example.com/a", "/b"),
            ("https://client.example.com/b", "/c"),
        ]:
            http.on("GET", src, httpx.Response(302, headers={"location": dst}))
        http.on("GET", "https://client.example.com/c", _json(_doc()))
        with pytest.raises(CimdError, match="redirects"):
            await fetch_client_metadata(URL)

    async def test_redirect_without_location_rejected(self, http):
        http.on("GET", URL, httpx.Response(302))
        with pytest.raises(CimdError, match="Location"):
            await fetch_client_metadata(URL)

    async def test_body_over_64_kib_rejected(self, http):
        padding = "x" * (65 * 1024)
        http.on("GET", URL, _json(_doc(client_name=padding)))
        with pytest.raises(CimdError, match="64 KiB"):
            await fetch_client_metadata(URL)

    async def test_streamed_body_over_64_kib_rejected_without_content_length(self, http):
        big = json.dumps(_doc(client_name="x" * (65 * 1024))).encode()

        class _Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for i in range(0, len(big), 4096):
                    yield big[i : i + 4096]

        http.on(
            "GET",
            URL,
            httpx.Response(200, headers={"content-type": "application/json"}, stream=_Stream()),
        )
        with pytest.raises(CimdError, match="64 KiB"):
            await fetch_client_metadata(URL)

    async def test_document_just_under_the_limit_accepted(self, http):
        http.on("GET", URL, _json(_doc(client_name="x" * (60 * 1024))))
        assert (await fetch_client_metadata(URL)).client_id == URL

    async def test_client_id_mismatch_rejected(self, http):
        http.on("GET", URL, _json(_doc(client_id="https://other.example.com/client.json")))
        with pytest.raises(CimdError, match="does not match"):
            await fetch_client_metadata(URL)

    @pytest.mark.parametrize("bad_id", [None, 42, "", "not a url", ["x"]])
    async def test_missing_or_malformed_client_id_rejected(self, http, bad_id):
        d = _doc()
        d["client_id"] = bad_id
        http.on("GET", URL, _json(d))
        with pytest.raises(CimdError, match="does not match"):
            await fetch_client_metadata(URL)

    @pytest.mark.parametrize(
        "uris",
        [
            None,
            [],
            "https://client.example.com/cb",
            [1],
            ["http://evil.example/cb"],
            ["https://client.example.com/cb#x"],
            ["javascript:alert(1)"],
        ],
    )
    async def test_bad_redirect_uris_rejected(self, http, uris):
        d = _doc()
        d["redirect_uris"] = uris
        if uris is None:
            del d["redirect_uris"]
        http.on("GET", URL, _json(d))
        with pytest.raises(CimdError):
            await fetch_client_metadata(URL)

    @pytest.mark.parametrize(
        "method", ["client_secret_basic", "client_secret_post", "client_secret_jwt"]
    )
    async def test_shared_secret_methods_rejected(self, http, method):
        http.on("GET", URL, _json(_doc(token_endpoint_auth_method=method)))
        with pytest.raises(CimdError, match="client_secret"):
            await fetch_client_metadata(URL)

    @pytest.mark.parametrize("field", ["client_secret", "client_secret_expires_at"])
    async def test_secret_fields_rejected(self, http, field):
        http.on("GET", URL, _json(_doc(**{field: "s3cr3t"})))
        with pytest.raises(CimdError, match=field):
            await fetch_client_metadata(URL)

    async def test_non_json_content_type_rejected(self, http):
        http.on(
            "GET",
            URL,
            httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>"),
        )
        with pytest.raises(CimdError, match="application/json"):
            await fetch_client_metadata(URL)

    @pytest.mark.parametrize("body", [b"not json", b"[1]", b'"str"'])
    async def test_non_object_json_rejected(self, http, body):
        http.on(
            "GET",
            URL,
            httpx.Response(200, headers={"content-type": "application/json"}, content=body),
        )
        with pytest.raises(CimdError):
            await fetch_client_metadata(URL)

    async def test_http_error_status_rejected(self, http):
        http.on("GET", URL, httpx.Response(404))
        with pytest.raises(CimdError, match="404"):
            await fetch_client_metadata(URL)

    async def test_network_failure_wrapped(self, http):
        # No route registered -> the fake raises httpx.ConnectError.
        with pytest.raises(CimdError, match="ConnectError"):
            await fetch_client_metadata(URL)


class TestResolveClientId:
    async def test_cimd_precedes_static(self, http):
        http.on("GET", URL, _json(_doc()))
        assert await resolve_client_id(client_id_url=URL, static_client_id="lauren-prod") == URL

    async def test_static_used_without_cimd(self, http):
        assert await resolve_client_id(static_client_id="lauren-prod") == "lauren-prod"
        assert http.requests == []

    async def test_invalid_cimd_is_not_downgraded_to_static(self, http):
        http.on("GET", URL, httpx.Response(500))
        with pytest.raises(CimdError):
            await resolve_client_id(client_id_url=URL, static_client_id="lauren-prod")

    async def test_nothing_configured(self, http):
        with pytest.raises(ValueError):
            await resolve_client_id()


class TestInvariants:
    def test_no_dcr_in_src(self):
        import pathlib

        src = pathlib.Path(__file__).resolve().parents[2] / "src"
        hits = [p for p in src.rglob("*.py") if "registration_endpoint" in p.read_text()]
        assert hits == []

    def test_rfc_8707_is_cited_in_src(self):
        import pathlib

        src = pathlib.Path(__file__).resolve().parents[2] / "src"
        assert any("RFC 8707" in p.read_text() for p in src.rglob("*.py"))

    def test_stdio_client_does_not_import_oauth_or_cimd(self):
        import pathlib

        text = (
            pathlib.Path(__file__).resolve().parents[2] / "src/lauren_mcp/_client/_stdio.py"
        ).read_text()
        assert "_oauth" not in text and "_cimd" not in text and "Authorization" not in text
