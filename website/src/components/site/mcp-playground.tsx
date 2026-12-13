"use client";

import { SITE } from "@/site.config";
import { LATEST_DOC_VERSION } from "@/lib/docs-versions";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, Send, TerminalSquare } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { STATIC_ONLY } from "@/lib/docs-versions";

interface JsonRpcResponse {
  jsonrpc?: string;
  id?: string | number | null;
  result?: unknown;
  error?: { code: number; message: string };
}

const PRESETS: { label: string; body: Record<string, unknown> }[] = [
  {
    label: "initialize",
    body: {
      jsonrpc: "2.0",
      id: 1,
      method: "initialize",
      params: {
        protocolVersion: "2025-06-18",
        capabilities: {},
        clientInfo: { name: "playground", version: "1.0.0" },
      },
    },
  },
  {
    label: "notifications/initialized",
    body: { jsonrpc: "2.0", method: "notifications/initialized" },
  },
  { label: "tools/list", body: { jsonrpc: "2.0", id: 2, method: "tools/list" } },
  {
    label: "tools/call · list_doc_versions",
    body: {
      jsonrpc: "2.0",
      id: 3,
      method: "tools/call",
      params: { name: "list_doc_versions", arguments: {} },
    },
  },
  {
    label: "tools/call · get_quickstart",
    body: {
      jsonrpc: "2.0",
      id: 4,
      method: "tools/call",
      params: { name: "get_quickstart", arguments: {} },
    },
  },
  {
    label: "tools/call · search_docs",
    body: {
      jsonrpc: "2.0",
      id: 5,
      method: "tools/call",
      params: { name: "search_docs", arguments: { query: "install" } },
    },
  },
  {
    label: "resources/list",
    body: { jsonrpc: "2.0", id: 6, method: "resources/list" },
  },
  {
    label: `resources/read · ${LATEST_DOC_VERSION}`,
    body: {
      jsonrpc: "2.0",
      id: 7,
      method: "resources/read",
      params: { uri: `${SITE.mcpName}://docs/${LATEST_DOC_VERSION}/index` },
    },
  },
  { label: "ping", body: { jsonrpc: "2.0", id: 8, method: "ping" } },
];

async function postMcp(
  body: unknown
): Promise<{ status: number; payload: JsonRpcResponse | null }> {
  const res = await fetch("/api/mcp", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  if (res.status === 202) return { status: 202, payload: null };
  return { status: res.status, payload: (await res.json()) as JsonRpcResponse };
}

interface ServerInfo {
  name?: string;
  title?: string;
  version?: string;
}

/**
 * Live playground for the /api/mcp MCP endpoint. Uses TanStack Query:
 * useQuery reports the negotiated server info, useMutation sends the
 * JSON-RPC request in the editor and renders the raw response.
 */
export function McpPlayground() {
  const [bodyText, setBodyText] = useState(() =>
    JSON.stringify(PRESETS[0].body, null, 2)
  );
  const [status, setStatus] = useState<number | null>(null);

  // Server status: a real MCP initialize handshake on load.
  const serverInfo = useQuery<ServerInfo>({
    queryKey: ["mcp-server-info"],
    queryFn: async () => {
      const { payload } = await postMcp(PRESETS[0].body);
      const result = payload?.result as { serverInfo?: ServerInfo } | undefined;
      if (!result?.serverInfo) throw new Error("initialize returned no serverInfo");
      return result.serverInfo;
    },
    staleTime: 10 * 60_000,
    refetchOnWindowFocus: false,
  });

  const send = useMutation({
    mutationFn: postMcp,
    onSuccess: ({ status }) => setStatus(status),
  });

  const applyPreset = (preset: (typeof PRESETS)[number]) => {
    setBodyText(JSON.stringify(preset.body, null, 2));
    setStatus(null);
  };

  const sendCurrent = () => {
    try {
      const parsed = JSON.parse(bodyText);
      send.mutate(parsed);
    } catch {
      send.mutate("not json"); // produces a parse-error response from the endpoint
    }
  };

  return (
    <Card className="min-w-0">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <TerminalSquare className="size-5 text-emerald-600 dark:text-emerald-400" />
            <CardTitle className="text-base">MCP playground</CardTitle>
          </div>
          <div className="text-muted-foreground flex items-center gap-2 text-xs">
            {serverInfo.isLoading ? (
              <span className="flex items-center gap-1.5">
                <Loader2 className="size-3 animate-spin" />
                connecting...
              </span>
            ) : serverInfo.isError ? (
              <Badge variant="destructive">server unreachable</Badge>
            ) : serverInfo.data ? (
              <Badge variant="secondary" className="font-mono">
                {serverInfo.data.name} v{serverInfo.data.version}
              </Badge>
            ) : null}
          </div>
        </div>
        <CardDescription>
          Post JSON-RPC 2.0 messages to{" "}
          <code className="bg-muted rounded px-1 py-0.5 text-xs">/api/mcp</code> and
          read the raw response — exactly what an MCP client does.
        </CardDescription>
        {STATIC_ONLY && (
          <div className="bg-muted text-muted-foreground rounded-md border border-dashed px-3 py-2 text-xs">
            This is a static deployment (GitHub Pages): the MCP endpoint only exists on
            a server deployment — run the site with Docker or Netlify, or{" "}
            <code className="bg-muted rounded px-1 py-0.5">bun run dev</code>, to try
            the playground against a live <code>/api/mcp</code>.
          </div>
        )}
      </CardHeader>
      <CardContent className="min-w-0 space-y-4">
        <div className="flex flex-wrap gap-2">
          {PRESETS.map((preset) => (
            <Button
              key={preset.label}
              type="button"
              variant="outline"
              size="sm"
              className="font-mono text-xs"
              onClick={() => applyPreset(preset)}
            >
              {preset.label}
            </Button>
          ))}
        </div>
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2">
          <div className="min-w-0 space-y-2">
            <Label htmlFor="mcp-request">JSON-RPC request</Label>
            <Textarea
              id="mcp-request"
              value={bodyText}
              onChange={(event) => setBodyText(event.target.value)}
              spellCheck={false}
              className="min-h-[220px] font-mono text-xs"
            />
            <Button onClick={sendCurrent} disabled={send.isPending} className="gap-2">
              {send.isPending ? (
                <Loader2 className="size-4 animate-spin" />
              ) : (
                <Send className="size-4" />
              )}
              Send request
            </Button>
          </div>
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Label htmlFor="mcp-response">Response</Label>
              {status !== null && (
                <Badge
                  variant={status === 200 ? "secondary" : "outline"}
                  className="font-mono"
                >
                  HTTP {status}
                  {status === 202 && " · notification accepted"}
                </Badge>
              )}
            </div>
            <pre
              id="mcp-response"
              className="border-border max-h-[260px] min-h-[220px] w-full max-w-full overflow-auto rounded-lg border bg-zinc-950 p-4 font-mono text-xs leading-5 text-zinc-100"
            >
              {send.isError ? (
                <span className="text-red-400">
                  network error:{" "}
                  {send.error instanceof Error ? send.error.message : "unknown"}
                </span>
              ) : send.data ? (
                send.data.payload === null ? (
                  "202 Accepted — notification produced no response"
                ) : (
                  JSON.stringify(send.data.payload, null, 2)
                )
              ) : (
                <span className="text-zinc-500">
                  Send a request to see the response.
                </span>
              )}
            </pre>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
