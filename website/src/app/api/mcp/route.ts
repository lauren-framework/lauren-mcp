import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import {
  DOC_VERSIONS,
  LATEST_DOC_VERSION,
  PROJECT_VERSION,
  getAllDocMetas,
  getDoc,
  resolveVersion,
  searchDocs,
  sectionOfSlug,
} from "@/lib/docs-server";
import { SITE } from "@/site.config";

/** Transport-level request cap. Legitimate calls are tiny (a tool name and a
 * query); anything larger is rejected without being read. */
const MCP_MAX_BODY_BYTES = 64 * 1024;

/**
 * MCP endpoint (Model Context Protocol) for the documentation.
 *
 * Transport: MCP "Streamable HTTP" — every POST carries a JSON-RPC 2.0
 * message and receives either an application/json response, or 202 Accepted
 * for notifications. The server is stateless: no session id is issued and
 * GET (SSE stream) and DELETE (session termination) answer 405, which the
 * specification allows for servers without session support.
 *
 * Capabilities:
 *   tools     — list_doc_versions, list_docs, get_doc, search_docs,
 *               get_quickstart, get_api_reference, get_changelog; every tool
 *               accepts an optional `version` parameter (default: latest)
 *   resources — every documentation page of every version as
 *               <mcpName>://docs/<version>/<slug> (text/markdown); the
 *               unversioned form <mcpName>://docs/<slug> resolves to latest
 */

const SUPPORTED_PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"] as const;
const LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0];

const JSONRPC = "2.0";

const URI_PREFIX = `${SITE.mcpName}://docs/`;
const URI_PATTERN = new RegExp(
  `^${SITE.mcpName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}://docs/[a-z0-9._+-]+(?:/[a-z0-9_-]+)?$`
);

// ---------------------------------------------------------------------------
// JSON-RPC plumbing
// ---------------------------------------------------------------------------

interface JsonRpcRequest {
  jsonrpc: "2.0";
  id: string | number | null;
  method: string;
  params?: unknown;
}

interface JsonRpcNotification {
  jsonrpc: "2.0";
  method: string;
  params?: unknown;
}

type JsonRpcMessage = JsonRpcRequest | JsonRpcNotification;

interface JsonRpcSuccess {
  jsonrpc: "2.0";
  id: string | number | null;
  result: unknown;
}

interface JsonRpcError {
  jsonrpc: "2.0";
  id: string | number | null;
  error: { code: number; message: string; data?: unknown };
}

type JsonRpcResponse = JsonRpcSuccess | JsonRpcError;

const PARSE_ERROR = -32700;
const INVALID_REQUEST = -32600;
const METHOD_NOT_FOUND = -32601;
const INVALID_PARAMS = -32602;
const INTERNAL_ERROR = -32603;

function success(id: JsonRpcRequest["id"], result: unknown): JsonRpcSuccess {
  return { jsonrpc: JSONRPC, id, result };
}

function failure(
  id: JsonRpcRequest["id"],
  code: number,
  message: string,
  data?: unknown
): JsonRpcError {
  return {
    jsonrpc: JSONRPC,
    id,
    error: data === undefined ? { code, message } : { code, message, data },
  };
}

function isRequest(message: JsonRpcMessage): message is JsonRpcRequest {
  return "id" in message;
}

function isErrorResponse(message: JsonRpcResponse): message is JsonRpcError {
  return "error" in message;
}

const corsHeaders: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers":
    "Content-Type, Authorization, Mcp-Session-Id, Mcp-Protocol-Version, Last-Event-ID",
  "Access-Control-Expose-Headers": "Mcp-Session-Id",
};

// ---------------------------------------------------------------------------
// Tool registry
// ---------------------------------------------------------------------------

class ToolInputError extends Error {}

interface ToolDefinition {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  handler: (args: Record<string, unknown>) => Promise<string> | string;
}

function json(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function sectionOf(slug: string, version: string): string {
  return sectionOfSlug(slug, version);
}

/**
 * Resolve the optional `version` tool argument. Defaults to the latest
 * documentation version; unknown versions raise a tool input error.
 */
function versionArg(args: Record<string, unknown>): string {
  if (args.version === undefined || args.version === null || args.version === "") {
    return LATEST_DOC_VERSION;
  }
  const requested = z.string().parse(args.version);
  const resolved = resolveVersion(requested);
  if (!resolved) {
    throw new ToolInputError(
      `Unknown documentation version '${requested}'. Call list_doc_versions for the available versions.`
    );
  }
  return resolved;
}

const OPTIONAL_VERSION_PROPERTY = {
  version: {
    type: "string",
    description:
      "Documentation version, e.g. 0.5.0 or 0.4.0 (default: the latest version). Versions come from list_doc_versions.",
  },
} as const;

const tools: ToolDefinition[] = [
  {
    name: "list_doc_versions",
    description:
      "List every documentation version served by this site (latest release plus archived snapshots) with its status, release date and URL layout. Call this first when version-aware behavior matters.",
    inputSchema: { type: "object", properties: {}, additionalProperties: false },
    handler: () =>
      json(
        DOC_VERSIONS.map((info) => ({
          version: info.version,
          status: info.status,
          released: info.released,
          title: info.title,
          pages_url: `/docs/${info.version}/index`,
          raw_markdown_url: `/api/docs/${info.version}/<page>.md`,
          resource_uri: `${URI_PREFIX}${info.version}/<page>`,
        }))
      ),
  },
  {
    name: "list_docs",
    description:
      "List every documentation page of one version with its title, one-line description and section. Call this before get_doc to discover what is available. Defaults to the latest version.",
    inputSchema: {
      type: "object",
      properties: { ...OPTIONAL_VERSION_PROPERTY },
      additionalProperties: false,
    },
    handler: (args) => {
      const version = versionArg(args);
      const sections: Record<
        string,
        { slug: string; title: string; description: string }[]
      > = {};
      for (const meta of getAllDocMetas(version)) {
        (sections[sectionOf(meta.slug, version)] ??= []).push({
          slug: meta.slug,
          title: meta.title,
          description: meta.description,
        });
      }
      return json({ version, sections });
    },
  },
  {
    name: "get_doc",
    description:
      "Return the full markdown content of one documentation page by slug, for one documentation version. Slugs come from list_docs. Defaults to the latest version.",
    inputSchema: {
      type: "object",
      properties: {
        slug: {
          type: "string",
          description: "Documentation page slug, e.g. getting-started",
        },
        ...OPTIONAL_VERSION_PROPERTY,
      },
      required: ["slug"],
      additionalProperties: false,
    },
    handler: (args) => {
      const slug = z.string().parse(args.slug);
      const version = versionArg(args);
      const doc = getDoc(slug, version);
      if (!doc) {
        throw new ToolInputError(
          `Unknown documentation slug '${slug}' in version ${version}. Call list_docs (optionally with that version) for valid slugs.`
        );
      }
      return doc.content;
    },
  },
  {
    name: "search_docs",
    description:
      "Full-text search across one documentation version. Returns the matching pages, where the match was found (title, heading or body) and a snippet. Defaults to the latest version.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Search text (min 2 characters)" },
        ...OPTIONAL_VERSION_PROPERTY,
        limit: {
          type: "number",
          description: "Maximum hits to return (default 12)",
        },
      },
      required: ["query"],
      additionalProperties: false,
    },
    handler: (args) => {
      const query = z.string().min(2).parse(args.query);
      const version = versionArg(args);
      const limit =
        args.limit === undefined
          ? 12
          : z.number().int().positive().max(50).parse(args.limit);
      return json({ version, hits: searchDocs(query, version, limit) });
    },
  },
  {
    name: "get_quickstart",
    description:
      "Return the getting-started guide: installation and the first working example.",
    inputSchema: {
      type: "object",
      properties: { ...OPTIONAL_VERSION_PROPERTY },
      additionalProperties: false,
    },
    handler: (args) => {
      const version = versionArg(args);
      const doc = getDoc(SITE.slugs.gettingStarted, version);
      if (!doc)
        throw new ToolInputError(
          `${SITE.slugs.gettingStarted}.md is missing from the ${version} docs set`
        );
      return doc.content;
    },
  },
  {
    name: "get_api_reference",
    description:
      "Return the full API reference.",
    inputSchema: {
      type: "object",
      properties: { ...OPTIONAL_VERSION_PROPERTY },
      additionalProperties: false,
    },
    handler: (args) => {
      const version = versionArg(args);
      const doc = getDoc(SITE.slugs.apiReference, version);
      if (!doc)
        throw new ToolInputError(
          `${SITE.slugs.apiReference}.md is missing from the ${version} docs set`
        );
      return doc.content;
    },
  },
  {
    name: "get_changelog",
    description:
      "Return the release history. With a version argument, returns the changelog exactly as that release shipped it.",
    inputSchema: {
      type: "object",
      properties: { ...OPTIONAL_VERSION_PROPERTY },
      additionalProperties: false,
    },
    handler: (args) => {
      const version = versionArg(args);
      const doc = getDoc(SITE.slugs.changelog, version);
      if (!doc)
        throw new ToolInputError(
          `${SITE.slugs.changelog}.md is missing from the ${version} docs set`
        );
      return doc.content;
    },
  },
];

// ---------------------------------------------------------------------------
// MCP method handlers
// ---------------------------------------------------------------------------

function negotiateProtocolVersion(requested: unknown): string {
  if (
    typeof requested === "string" &&
    (SUPPORTED_PROTOCOL_VERSIONS as readonly string[]).includes(requested)
  ) {
    return requested;
  }
  return LATEST_PROTOCOL_VERSION;
}

const initializeParamsSchema = z.object({
  protocolVersion: z.string().optional(),
  capabilities: z.record(z.string(), z.unknown()).optional(),
  clientInfo: z.object({ name: z.string(), version: z.string().optional() }).optional(),
});

function handleInitialize(id: JsonRpcRequest["id"], params: unknown): JsonRpcResponse {
  const parsed = initializeParamsSchema.safeParse(params ?? {});
  if (!parsed.success) {
    return failure(id, INVALID_PARAMS, "Invalid initialize params");
  }
  const protocolVersion = negotiateProtocolVersion(parsed.data.protocolVersion);
  return success(id, {
    protocolVersion,
    capabilities: {
      tools: { listChanged: false },
      resources: { subscribe: false, listChanged: false },
    },
    serverInfo: {
      name: `${SITE.mcpName}-docs`,
      title: `${SITE.name} documentation server`,
      version: PROJECT_VERSION,
    },
    instructions:
      `Documentation for ${SITE.name} ${PROJECT_VERSION}. ${SITE.description} ` +
      `Documentation is versioned: call "list_doc_versions" for the available releases, ` +
      `"list_docs" then "get_doc" for a specific page (each accepts an optional version ` +
      `argument, default latest). Pages are also exposed as resources under ` +
      `${URI_PREFIX}<version>/<slug>; the unversioned form ${URI_PREFIX}<slug> ` +
      `resolves to the latest version.`,
  });
}

function handleToolsList(id: JsonRpcRequest["id"]): JsonRpcResponse {
  return success(id, {
    tools: tools.map((tool) => ({
      name: tool.name,
      description: tool.description,
      inputSchema: tool.inputSchema,
    })),
  });
}

const callToolParamsSchema = z.object({
  name: z.string(),
  arguments: z.record(z.string(), z.unknown()).optional(),
});

async function handleToolsCall(
  id: JsonRpcRequest["id"],
  params: unknown
): Promise<JsonRpcResponse> {
  const parsed = callToolParamsSchema.safeParse(params);
  if (!parsed.success) {
    return failure(id, INVALID_PARAMS, "Invalid params for tools/call");
  }
  const { name, arguments: args } = parsed.data;
  const tool = tools.find((t) => t.name === name);
  if (!tool) {
    return failure(id, INVALID_PARAMS, `Unknown tool '${name}'`, {
      available: tools.map((t) => t.name),
    });
  }
  try {
    const output = await tool.handler(args ?? {});
    return success(id, { content: [{ type: "text", text: output }], isError: false });
  } catch (error) {
    let message: string;
    if (error instanceof ToolInputError) {
      message = error.message;
    } else if (error instanceof z.ZodError) {
      message = `Invalid arguments for tool '${name}': ${error.message}`;
    } else {
      message = `Tool '${name}' failed: ${error instanceof Error ? error.message : String(error)}`;
    }
    return success(id, { content: [{ type: "text", text: message }], isError: true });
  }
}

function handleResourcesList(id: JsonRpcRequest["id"]): JsonRpcResponse {
  const resources = DOC_VERSIONS.flatMap((info) =>
    getAllDocMetas(info.version).map((meta) => ({
      uri: `${URI_PREFIX}${info.version}/${meta.slug}`,
      name: `${meta.title} (${SITE.name} ${info.version})`,
      description: meta.description,
      mimeType: "text/markdown",
    }))
  );
  return success(id, { resources });
}

const readResourceParamsSchema = z.object({
  uri: z
    .string()
    .regex(URI_PATTERN, "Unsupported resource URI"),
});

function handleResourcesRead(
  id: JsonRpcRequest["id"],
  params: unknown
): JsonRpcResponse {
  const parsed = readResourceParamsSchema.safeParse(params);
  if (!parsed.success) {
    return failure(id, INVALID_PARAMS, "Invalid params for resources/read", {
      expected: `${URI_PREFIX}<version>/<slug> — see resources/list for valid URIs`,
    });
  }
  const tail = parsed.data.uri.slice(URI_PREFIX.length);
  const segments = tail.split("/");
  let version: string | null;
  let slug: string;
  if (segments.length === 2) {
    version = resolveVersion(segments[0]);
    slug = segments[1];
    if (!version) {
      return failure(
        id,
        INVALID_PARAMS,
        `Unknown documentation version '${segments[0]}' in resource URI`,
        {
          available: DOC_VERSIONS.map((info) => info.version),
        }
      );
    }
  } else {
    // Legacy unversioned URI: ${URI_PREFIX}<slug> resolves to the latest version.
    version = LATEST_DOC_VERSION;
    slug = segments[0];
  }
  const doc = getDoc(slug, version);
  if (!doc) {
    return failure(id, INVALID_PARAMS, `Unknown resource URI '${parsed.data.uri}'`, {
      hint: "Call resources/list for valid URIs, or list_docs for the slugs of a version.",
    });
  }
  return success(id, {
    contents: [
      {
        uri: parsed.data.uri,
        mimeType: "text/markdown",
        text: doc.content,
      },
    ],
  });
}

async function dispatch(request: JsonRpcRequest): Promise<JsonRpcResponse> {
  const { id, method, params } = request;
  try {
    switch (method) {
      case "initialize":
        return handleInitialize(id, params);
      case "ping":
        return success(id, {});
      case "tools/list":
        return handleToolsList(id);
      case "tools/call":
        return await handleToolsCall(id, params);
      case "resources/list":
        return handleResourcesList(id);
      case "resources/templates/list":
        return success(id, { resourceTemplates: [] });
      case "resources/read":
        return handleResourcesRead(id, params);
      case "prompts/list":
        return success(id, { prompts: [] });
      default:
        return failure(id, METHOD_NOT_FOUND, `Method '${method}' not found`, {
          supported: [
            "initialize",
            "ping",
            "tools/list",
            "tools/call",
            "resources/list",
            "resources/read",
            "resources/templates/list",
            "prompts/list",
          ],
        });
    }
  } catch (error) {
    return failure(
      id,
      INTERNAL_ERROR,
      error instanceof Error ? error.message : String(error)
    );
  }
}

/** Notifications the server understands and silently accepts. */
const KNOWN_NOTIFICATIONS = new Set([
  "notifications/initialized",
  "notifications/cancelled",
  "notifications/progress",
  "notifications/roots/list_changed",
]);

// ---------------------------------------------------------------------------
// Route handlers
// ---------------------------------------------------------------------------

export const runtime = "nodejs";

export async function OPTIONS() {
  return new NextResponse(null, { status: 204, headers: corsHeaders });
}

export async function GET() {
  return NextResponse.json(
    {
      jsonrpc: JSONRPC,
      id: null,
      error: {
        code: METHOD_NOT_FOUND,
        message:
          "GET is not supported: this stateless MCP server accepts JSON-RPC 2.0 messages via POST only (no SSE stream).",
      },
    },
    { status: 405, headers: { ...corsHeaders, Allow: "POST, OPTIONS" } }
  );
}

export async function DELETE() {
  return NextResponse.json(
    {
      jsonrpc: JSONRPC,
      id: null,
      error: {
        code: METHOD_NOT_FOUND,
        message:
          "DELETE is not supported: the server is stateless and issues no sessions.",
      },
    },
    { status: 405, headers: { ...corsHeaders, Allow: "POST, OPTIONS" } }
  );
}

function parseMessage(body: unknown): JsonRpcMessage | null {
  if (typeof body !== "object" || body === null) return null;
  const candidate = body as Record<string, unknown>;
  if (candidate.jsonrpc !== JSONRPC || typeof candidate.method !== "string") {
    return null;
  }
  if (isRequestLike(candidate)) {
    return {
      jsonrpc: JSONRPC,
      id: candidate.id as string | number | null,
      method: candidate.method,
      params: candidate.params,
    };
  }
  return {
    jsonrpc: JSONRPC,
    method: candidate.method,
    params: candidate.params,
  };
}

function isRequestLike(candidate: Record<string, unknown>): boolean {
  return (
    "id" in candidate &&
    (typeof candidate.id === "string" ||
      typeof candidate.id === "number" ||
      candidate.id === null)
  );
}

export async function POST(request: NextRequest) {
  // Resource limit (docs/security-posture.md): cap the request body before
  // parsing. The largest legitimate call is graph_validate at ~300 KiB of
  // artifact; anything bigger is rejected without being read.
  const contentLength = Number(request.headers.get("content-length") ?? "0");
  if (Number.isFinite(contentLength) && contentLength > MCP_MAX_BODY_BYTES) {
    return NextResponse.json(
      failure(null, INVALID_REQUEST, `Request body too large (limit ${MCP_MAX_BODY_BYTES} bytes)`),
      { status: 413, headers: corsHeaders }
    );
  }
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(failure(null, PARSE_ERROR, "Invalid JSON body"), {
      status: 400,
      headers: corsHeaders,
    });
  }

  // The endpoint accepts a single JSON-RPC message or a batch array.
  const batch = Array.isArray(body) ? body : [body];
  if (batch.length === 0) {
    return NextResponse.json(failure(null, INVALID_REQUEST, "Empty batch"), {
      status: 400,
      headers: corsHeaders,
    });
  }

  const responses: JsonRpcResponse[] = [];
  for (const raw of batch) {
    const message = parseMessage(raw);
    if (!message) {
      responses.push(failure(null, INVALID_REQUEST, "Not a JSON-RPC 2.0 message"));
      continue;
    }
    if (isRequest(message)) {
      responses.push(await dispatch(message));
    } else if (KNOWN_NOTIFICATIONS.has(message.method)) {
      // Notifications produce no response; 202 Accepted below.
      continue;
    } else {
      responses.push(
        failure(
          null,
          METHOD_NOT_FOUND,
          `Notification '${message.method}' not supported`
        )
      );
    }
  }

  if (responses.length === 0) {
    return new NextResponse(null, { status: 202, headers: corsHeaders });
  }

  const status = responses.some(isErrorResponse) ? 400 : 200;
  return NextResponse.json(batch.length === 1 ? responses[0] : responses, {
    status,
    headers: corsHeaders,
  });
}
