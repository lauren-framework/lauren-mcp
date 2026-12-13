"""MCP client implementations."""

from __future__ import annotations

from ._cimd import CimdDocument, CimdError, fetch_client_metadata
from ._factory import McpServer
from ._oauth import ClientCredentialsProvider
from ._protocol import (
    McpClientProtocol,
    McpEraMismatch,
    McpRequestCancelled,
    McpToolsetDigestMismatch,
    McpUntrustedRedirectError,
)
from ._stdio import McpCallError, McpStdioClient
from ._tasks import Task

__all__ = [
    "CimdDocument",
    "CimdError",
    "ClientCredentialsProvider",
    "fetch_client_metadata",
    "McpClientProtocol",
    "McpRequestCancelled",
    "McpToolsetDigestMismatch",
    "McpUntrustedRedirectError",
    "McpEraMismatch",
    "McpStdioClient",
    "McpCallError",
    "McpServer",
    "Task",
]
