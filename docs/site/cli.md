# CLI

The `lmcp` command ships in the `[cli]` extra:

```sh
uv add "lauren-mcp[cli]"
```

## `lmcp run`

Serve a `@mcp_server` class from a file:

```sh
lmcp run server.py --transport all --host 127.0.0.1 --port 8000
```

`file_spec` is `file.py` or `file.py:ClassName` when the file holds more than one
server. `--transport` accepts `ws`, `sse`, `streamable` or `all`. `--stdio` serves the
same app over stdin/stdout instead of a socket, which is what an MCP host that expects a
subprocess wants:

```sh
lmcp run server.py --stdio
```

`--env-file` loads a `.env` before the app is created.

## `lmcp dev`

Development server for the same file spec, with the same transport options.

## `lmcp inspect`

Print a server's catalogue — tools, resources, prompts and resource templates — either
from a file or from a running server's WebSocket URL:

```sh
lmcp inspect server.py
lmcp inspect ws://127.0.0.1:8000/mcp/ws
```

It runs locally by importing the file in a subprocess, or remotely against the given
URL.

## `lmcp call`

Invoke one tool, locally or remotely:

```sh
lmcp call server.py add --args '{"a": 2, "b": 3}'
lmcp call ws://127.0.0.1:8000/mcp/ws add --args '{"a": 2, "b": 3}'
```

## `lmcp install`

Write an MCP host configuration for a server, so a host starts it over stdio:

```sh
lmcp install server.py
```

Generated configs use `python -m lauren_mcp.cli run <absolute-file> --stdio`, which is
the form hosts expect. `lmcp hosts` lists the host profiles that are supported.

## `lmcp conformance`

Run the built-in conformance scenarios against an era and transport combination:

```sh
lmcp conformance --era all --transport all
```

This is how the library's own spec conformance is checked; `--update-baseline` rewrites
the recorded baseline after an intentional change.
