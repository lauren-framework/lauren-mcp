"""Shared fixtures for the conformance tests."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from tests.conformance import harness

needs_net = pytest.mark.skipif(
    os.environ.get("LMCP_NETWORK_TESTS") != "1",
    reason="network-gated; set LMCP_NETWORK_TESTS=1 (see .github/workflows/tests.yml)",
)


@pytest.fixture(scope="session")
def http_url() -> Iterator[str]:
    """One real Streamable HTTP fixture server shared by the whole session."""
    with harness.http_target() as target:
        assert target.url is not None
        yield target.url


@pytest.fixture(scope="session")
def stateless_url() -> Iterator[str]:
    """A second fixture server built with ``stateless_http=True``."""
    with harness.http_target(stateless=True) as target:
        assert target.url is not None
        yield target.url
