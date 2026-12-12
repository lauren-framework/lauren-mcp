# Inspector surface (U-01, AC-14)

Settled against **`@modelcontextprotocol/inspector@2.16.0`**, fetched from npm with
`npm pack` (tarball `modelcontextprotocol-inspector-2.16.0.tgz`).

Inspector 2.16.0 ships four clients — web, CLI, TUI and `mcpdo`. The comparison uses the
**CLI**, because it is the only scriptable surface and therefore the only one comparable
to `lmcp inspect`. Inspector's column is cited from `package/README.md` lines 1–70 (the
four-client overview) and from the flag table recovered by extracting every long option
from `package/clients/cli/build/index.js`.

## Rows

| Capability | Inspector 2.16.0 | `lmcp inspect` | `lmcp` source |
|---|---|---|---|
| List tools, resources, prompts | CLI has no list-only mode; `--tool-name` invokes | text view and `--json` | `cli/_commands.py:86` (`--json`), `cli/_inspect/_catalogue.py:38` (`inputSchema`) |
| Show input schemas | web UI schema pane; CLI returns the raw record | printed per tool, and in `--json` | `cli/_inspect/_catalogue.py:38` |
| Call a tool with JSON args | `--tool-name` + `--tool-arg` / `--tool-args-json` | `--call NAME --args JSON` | `cli/_commands.py:106` |
| Raw result envelope | `--format` selects the output shape | `--raw` prints the envelope unchanged | `cli/_commands.py:110` |
| Transport selection | `--transport`, `--server-url`, `--tcp` | `--transport ws\|sse\|streamable` (stdio default) | `cli/_commands.py` `inspect_cmd` signature |
| Ping, log level, completion | `--method` (generic) | scenario ops `ping`, `set_logging_level`, `complete` | `cli/_inspect/_scenario.py` (`SUPPORTED_OPS` consumers) |
| Scripted checks with exit codes | — (single `--method` calls only) | `--script` with `0` pass / `1` assertion / `2` refused / `3` needs `--allow-exec` | `cli/_commands.py:88`, `cli/_inspect/_scenario.py` (`EXIT_*`) |
| Record and replay | `--load-baseline` (load-test baselines, different purpose) | `--record` / `--diff` over step results | `cli/_commands.py:90`, `:93` |
| Frame transcript | web UI frames pane; no CLI transcript | `--transcript`, redacted by default | `cli/_commands.py:96`, `cli/_inspect/_transcript.py` (`_SENSITIVE`) |
| Interactive server-initiated requests | `--input-responses` | `--interactive` (`:commands` plus answer lines) | `cli/_commands.py:99` |
| Execution opt-in | n/a — the target is always an argument it spawns | `--allow-exec` gates a scenario naming a file | `cli/_commands.py:103` |
| Tool catalogue budget | — | `--presentation`, `--mode`, `--host` | `cli/_commands.py:122`, `:128` |
| Tasks extension | `--task-id` | not implemented | absent |
| Load testing | `--load-*` (18 flags: `--load-concurrency`, `--load-duration`, `--load-p95`, …) | not implemented | absent |

## What this settles

`lmcp inspect` covers the interactive core: listing, schemas, tool calls, raw envelopes,
transport selection, scripted scenarios with a stable exit-code contract, record/replay,
a redacted frame transcript, and interactive answers to server-initiated requests. It
additionally covers two things Inspector's CLI does not: scenario files with assertions,
and a catalogue-size budget (`--presentation`).

Three Inspector capabilities have **no `lmcp` equivalent**, stated rather than glossed:

1. `--load-*` load testing — excluded by this PRD's §3 ("no load testing, fuzzing, or
   benchmarking"), so a decided non-goal, not an unrecorded gap.
2. `--task-id` for the tasks extension — `lmcp inspect` does not drive `tasks/*`; the
   server side is implemented, the inspector side is not.
3. `--tcp` and the OAuth client flags (`--client-id`, `--client-secret`,
   `--use-stored-auth`, `--callback-url`, …) — `lmcp inspect` authenticates with headers
   via the transport, and does not run an OAuth flow.

Where the two disagree on shape, this repository's behaviour is defined by
`docs/reference/cli.md` and its tests, not by parity with Inspector (§3).

## Regenerating this document

```bash
npm pack @modelcontextprotocol/inspector@2.16.0
tar xzf modelcontextprotocol-inspector-2.16.0.tgz
sed -n '1,70p' package/README.md
grep -oE '\-\-[a-z][a-z0-9-]+' package/clients/cli/build/index.js | sort -u
```
