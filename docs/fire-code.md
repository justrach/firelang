# Fire Code

[Fire](../README.md) · [The Fire language](language.md) · [Projects, builds and targets](native.md) · [Compiler tools and benchmarks](tools.md)

`./firec code` extends [Microsoft FreeHand’s model-facing loop](https://github.com/microsoft/FreeHand/tree/a5e3ebefb17393649549ff855551e4fd74bccadc#the-idea) with named tools, parallel advisers and a JSONL interface. The model picks the strategy and ends a task by replying without tool calls. [Fire](../harness/agent.fire) owns the conversation loop. The [executor](../harness/execution.fire) runs interactive, headless, JSONL and adviser requests through the same provider boundary. Providers propose work; Fire checks the batch, enforces budgets and asks for approval locally. The launcher builds the agent and [file operations](../harness/workspace.fire) with the self-hosted Fire compiler and Apple linker. This native kit targets Apple Silicon macOS and uses system APIs, [system libcurl](../runtime/http.c), a [bundled timeout helper](../runtime/deadline.c) and static cJSON (`brew install cjson` to build).

```sh
./firec code --demo        # no key or network; scripted model, real commands
./firec code --demo-tools  # five utilities and Fire navigation; no model or shell tool
./firec code --help
```

The offline demo checks an intentionally broken proof, replaces the earlier exchange with a short summary, then runs [N-queens](../examples/queens.fire). The solver packs occupied columns into a natural number, proves that popping reverses a push, and searches the board by backtracking. Eight queens have 92 solutions, four have 2.

`--demo-tools` uses six fixed **named operations**. `ffd` finds `ring.fire`, `fgrep` locates its requirement, `fdu` measures logical bytes, `fjq` selects `ring`, `fawk` sums a column to 42 and `fnav` locates `next` and its callers in `examples/ring.fire`. See [examples/tools](../examples/tools/README.md) for standalone usage and limits.

## Sign in with CodeGraff

```sh
firecode login         # from a checkout: ./firec code login
firecode               # from a checkout: ./firec code
```

Open the codegraff.com link printed in the terminal and approve only if the code matches. Fire Code waits for approval without opening a browser. No other CLI is required. First interactive launch also offers sign-in if no credential is available. Headless and ACP sessions never prompt for login. The offline commands above need no account.

With no model, provider or URL configured, the default is `codegraff/mimo-v2.6-pro`. Select another gateway model with `--model codegraff/MODEL` (or `--model MODEL`), or set `FIRE_MODEL=codegraff/MODEL`. The gateway uses HTTPS, not `--ws`. Prompts, history and approved tool results go to the selected service; usage may incur charges.

Fire Code saves its own key in `~/.fire-codegraff` (mode `0600`). `CODEGRAFF_API_KEY` overrides it for automation. Unset the variable before running `login` again. Delete the file to remove the local login; this does not revoke the key on the service. Explicit provider routes and existing `FIRE_MODEL` configurations still work as described below.

## Choose a profile

```sh
./fire code                  # ./fire alone shows language help; ./firec still opens the agent
./firec code                 # Normal by default; the packaged command is firecode
./firec code normal          # full tool kit, starts in Build
./firec code normal --plan   # reads, navigation and checklist only
./firec code normal --yolo   # auto-approve enabled tools for this invocation only
./firec code base            # direct answers and a single Bash tool
export FIRE_CODE_PROFILE=base  # optional shell default; 'normal' overrides it per run
```

Both profiles use the same provider, budget and approval logic. Choose the profile before other options (`--base` and `--normal` are also accepted). `/tools` lists what's enabled. Normal advertises five tools in Build (`codemode`, `read_file`, `edit_file`, `write_file`, `bash`) and two in Plan (`codemode`, `read_file`). The six native utilities and both checklist operations are available inside Code Mode in either mode, without eight extra tool definitions on every request. `--swarm auto` adds one tool. `/plan` removes shell, edits and writes at dispatch; `/build` restores them under the launch approval policy. `--plan` and `--build` select Normal even if your shell default is Base; combining either with explicit Base is an error. Base does not build the navigation utilities or let `/build` silently expand the tool set. It is not a sandbox. `-c` uses a separate saved history for Base; Normal retains existing sessions.

In an interactive terminal, `/help` lists session commands. The short line under each answer covers **that turn**, including its tool rounds and advisers. `/cache` shows reused and uncached input tokens for the **last turn** and the **session**, without calling the model. `/meter` shows all session totals. `0% cached` means the provider reported zero reads; `cache unknown` means there was no usable report. If a request fails or lacks cache counts, `(partial)` covers only requests with a valid cache breakdown. Neither a miss nor a missing report means Fire forgot the conversation. ChatGPT requests use a project cache key, not the OpenAI API cache TTL setting.

Set `NO_COLOR=1` to keep the compact layout without styling. Redirection, `TERM=dumb`, `-p` and `--json` keep the plain output formats. By default, interactive file operations require a `y` for each operation. The same operations work locally **without a model**:

```sh
./firec code tool fnav '{"path":"harness","action":"callpath","query":"agentLoop procWait"}'
./firec code tool fgrep '{"path":"examples/ring.fire","pattern":"requires"}'
./firec code --local <<'END'
/policy baseline
/tool fnav {"path":"harness","action":"context","query":"codeword"}
/policy climb
/tool fnav {"path":"harness","action":"context","query":"codeword"}
/policy reset
/quit
END
```

`fnav` indexes Fire declarations and references locally per query. Give it a directory or a single visible `.fire` file. To avoid indexing unrelated files, try `./firec code tool fnav '{"path":"examples/ring.fire","action":"around","query":"next"}'`. Each source must fit in 256 KiB and the whole index input must fit in 8 MiB. Normal and standalone `fnav` start with **policy 1365**, with no training at startup. `context` finds substrings regardless of case. When the old scores tie, it now favors case-insensitive prefixes and suffixes. For example, `codeword` ranks `codeWord` ahead of `codeWordSize`. `/policy` shows the active setting, `/policy baseline` selects the original 65, and `/policy reset` restores 1365. `./firec code climb` replays the experiment from the previous winner, 85. `/policy climb` applies a validated winner to the current session only.

The [Fire hill climber](../examples/tools/nav/climb.fire) scores first place in `context` for each uniquely named declaration. The original queries are its name and, for names longer than five bytes, its first and last five bytes. Ambiguous fragments count. A second suite lowercases those queries, counting only spellings that change.

Each of at most eight rounds tries all legal ±1 changes to one of six two-bit weights: name, prefix, suffix, exact match, lowercase prefix and lowercase suffix. A step must improve lowercase first-place hits without falling below 85’s original-query score. Only the final winner faces the separate compiler holdout, with the same two requirements. The [build proofs](../examples/tools/nav/proof.fire) bound the score by 102 and show the two new weights can only break ties.

Compare the reported first-place hits on `harness/` (training) and `bootstrap/` (holdout) for both original and lowercase queries. Counts change with the sources. This measures identifier retrieval, not coding success or latency.

```sh
./firec code package dist/fire-code    # new destination, built from the source checkout
(cd dist/fire-code && shasum -a 256 -c SHA256SUMS)
dist/fire-code/fire-code --demo-tools
dist/fire-code/firec check examples/ring.fire
```

The local, ad-hoc-signed macOS kit includes `firec`, its Z3 library, the native agent, all six tools, example inputs and the training/holdout sources. The native navigation, ranking and offline demo need neither Python nor a model login. Building programs still needs Apple developer tools (and GMP for `nat`). Optional portable compiler, tuning, preview-lab and provider routes retain their normal dependencies. The manifest checks integrity, not publisher identity.

## Agent Client Protocol v2

Use the [ACP v2](https://agentclientprotocol.com/protocol/v2/overview) stdio agent with a trusted editor. After `firecode login`, point its command at the unpacked `firecode` executable with these arguments for the default route:

```json
["acp"]
```

From a checkout use `./firec code acp`. To select another route, append `--model provider/model` and optionally `--ws` on supported routes. The first source build needs Go; the kit includes the adapter. Configure the provider or sign in **before** connecting. The adapter supports v2 only. It reads newline-delimited JSON-RPC on stdin and reserves stdout for protocol messages. Diagnostics go to stderr.

- Initialize with `protocolVersion: 2`, `info` and `capabilities`. Create a session with an absolute `cwd` and no MCP servers. Each session runs its own native Fire Code worker in **Plan** mode. No shell, edits, writes, swarm, custom system prompts or client authentication commands. `resource_link` content is passed as text, not fetched.
- `session/prompt` accepts text and resource links. The returned `messageId` confirms insertion, not completion. Watch `session/update` for messages, tool calls and an idle `state_update`. A complete `agent_message` replaces prior chunks with the same ID. `session/request_permission` requires an explicit allow-once choice for each file or directory operation, including reads inside Code Mode. Rejecting or cancelling never grants permission.
- Prompts queue in order. `idempotencyKey` deduplicates retries per session. `session/cancel` cancels active work and held prompts. `session/close` stops the worker. On the **same connection**, `session/list` and `session/resume` can reopen a closed session in the same directory. Include `replayFrom: {"type":"start"}` for history followed by `replay_complete` and the current state. Only the transcript survives worker restart, not bindings, checklists or permissions.
- Sessions are temporary, not `-c` histories. Normal adapter exit removes all private checkpoints. Limits: 32 sessions per connection, 16 queued prompts per session, 1 MiB per input frame, and under 16 KiB per encoded Fire user event. Model calls use the configured provider and may cost money.

## Direct providers, HTTP/2 and WebSockets

`./firec code --providers` prints the [registry](../harness/routes.fire) offline. Set the named key in your environment and pass the provider's model ID. For example:

```sh
./firec code --provider openai --model gpt-4.1 --http2 -p 'What is an invariant?'
./firec code normal --provider openai --model gpt-4.1 --ws
./firec code base --provider openai-chat --model gpt-4.1 --stream
./firec code --provider anthropic --model "$FIRE_MODEL" --build
```

| Provider ID | Request format | Key at the built-in endpoint |
|---|---|---|
| `codegraff` (default) | Chat Completions; Responses for GPT-5.6+ and Grok 4.6; Messages for Claude | `firecode login` or `CODEGRAFF_API_KEY` |
| `openai` (`openai-responses` alias) / `openai-chat` | Responses / Chat Completions | `OPENAI_API_KEY` |
| `anthropic` | Messages | `ANTHROPIC_API_KEY` |
| `google` | Interactions | `GEMINI_API_KEY` |
| `xai` / `xai-chat` | Responses / Chat Completions | `XAI_API_KEY` |
| `chatgpt` (`chatgpt-new` alias) | Responses over HTTPS or WSS | ChatGPT file login |
| `minimax` | Messages (bearer) | `MINIMAX_API_KEY` |
| `kimi` / `kimi-messages` | Chat Completions / Messages | `KIMI_API_KEY` |
| `deepseek` | Chat Completions | `DEEPSEEK_API_KEY` |
| `openrouter` | Chat Completions | `OPENROUTER_API_KEY` |
| `gateway` | Vercel AI Gateway, Chat Completions | `AI_GATEWAY_API_KEY` |
| `compatible` | Chat Completions at `FIRE_API_URL` | `FIRE_API_KEY` if required |

`FIRE_API_URL` is the **full** endpoint, not a base URL. CodeGraff and ChatGPT reject overrides. For other providers it overrides the destination, not the format. Only `FIRE_API_KEY` is read for a different destination; unset `FIRE_API_URL` to use built-in endpoints. Prompts, retained messages and tool results go to that destination. Never put keys in URLs. Without `--provider` or `--model`, an ordinary `FIRE_MODEL` still selects the gateway or your configured Chat Completions endpoint.

Direct HTTPS uses system libcurl to negotiate HTTP/2 via ALPN with HTTP/1.1 fallback. `--http1.1` pins the client to HTTP/1.1. Plain HTTP is loopback only and defaults to HTTP/1.1; use `--http2` for an h2c server that accepts HTTP/2 directly. Fire does not follow redirects or automatically resend interrupted generations. `/meter` and JSONL report the actual response protocol. The session reuses connections until you switch routes or exit. Direct `--swarm N` requests can multiplex on one HTTP/2 connection when the server permits it. Advisers have no tools and never stream text to the terminal.

`--stream` requests server-sent events on direct routes. Public text appears as it arrives (`delta` events with `--json`); the final `turn` contains the complete answer. Do not append it to the deltas. Only a complete response may propose tools. A truncated stream can leave partial text on screen but cannot dispatch that batch. A provider that returns ordinary JSON instead is decoded normally. The [adapters](../harness/wire.fire) support text and function tools, not hosted tools or multimodal input. Use `openai-chat` or `xai-chat` for the previous Chat Completions behavior. Responses uses `store: false`. Use a model supporting the selected format.

**Google Interactions** sends validated tool selection when tools are enabled and defaults to low thinking (`FIRE_INTERACTIONS_THINKING=low|medium|high`). `-c` enables provider storage and `previous_interaction_id`; set `FIRE_INTERACTIONS_STORE=0` to disable storage or `1` to enable it without `-c`. Fire keeps signed steps for full replay after cursor expiry or history changes. Advisers never use storage.

**Anthropic Messages** preserves signed thinking and grouped tool results across turns. Supported Claude models use adaptive thinking and model-specific token limits. Set `FIRE_ANTHROPIC_EFFORT=low|medium|high|xhigh|max` according to model support. Ephemeral cache markers cover the stable system prefix and the last two user or tool-result boundaries. Set `FIRE_ANTHROPIC_CACHE=off` to disable them or `1h` for longer, potentially more expensive writes.

**[Responses WebSockets](https://developers.openai.com/api/docs/guides/websocket-mode/)**: add `--ws` instead of an HTTP version flag on `openai`, `openai-responses` or `chatgpt`. Fire sends `previous_response_id` and only new inputs when settings and history still match on the same connection. A reset, reconnect or changed prefix requires full input. An unsupported upgrade (404, 405, 426 or 501) falls back to HTTP. An immediate `previous_response_not_found` allows one full retry within the call budget. Lost or interrupted generations are not replayed.

`--stream-id NAME` selects a foreground lane (1–256 ASCII letters, digits, `_`, `-`, `.`); omit it for the default lane. `--ws --swarm N` uses one socket for 2–8 independent adviser lanes and then synthesizes in the foreground. `--ws-fork` spends one extra call to warm just the shared task with `generate: false` and forks each focus from that response. The parent history and tools stay out of adviser requests. Named lanes and forks require the direct OpenAI API. The ChatGPT endpoint rejects `stream_id`, so use `--ws` without `--stream-id` or `--ws-fork` there. ChatGPT advisers run over parallel HTTP while the foreground uses the socket.

```sh
./firec code normal --model chatgpt-new/gpt-6.3-astra --ws
./firec code eval                 # all offline provider suites, Python 3.9+
./firec code eval codemode        # or responses / interactions / anthropic
python3 bench/code_walkthrough.py ./firec --ws  # live ChatGPT, 7 model calls
```

`code eval` runs the native CLI with synthetic credentials and temporary workspaces against loopback servers. It checks wire behavior, tool dispatch, replay and usage accounting, not live model quality, latency or cache hit rates.

**Live Code Mode benchmark** (opt in; may incur provider charges). `python3 -I -B bench/climb_codemode.py ./firec --verbose` lets Astra choose its tools on a synthetic rendering walkthrough and a separate lookup with a follow-up. Only read-only operations on the fixture are approved on the first turn, never shell commands or changes. Follow-ups can use saved bindings but cannot reread files. Each case uses a private temporary session with Google storage off. Results are JSON lines; missing provider counters are null. Pass `--model google/MODEL --model anthropic/MODEL` with actual model IDs to compare routes; missing keys are reported as skips with a nonzero exit. Only the selected route's credential is used.

Add `--case all --repeat 2` to include a third task: project a JSON tag and sum a CSV column in one answer. `request_bytes` sums the serialized requests reported by the meter, excluding transport headers; it is null if a request is missing. `tool_bytes` counts the retained tool result bodies, not the schemas. Compare input and uncached tokens separately: a smaller prompt can change cache hits.

Add `--case render --climb` to try up to five preview sizes. `--repeat N` repeats each case with fresh data. Only correct runs with approved reads and no denials qualify. Render and lookup must use Code Mode; the projection task also accepts direct utility calls for comparison with older builds. Fewer model calls win, then fewer bytes in tool results. The command reports a recommendation, never edits settings. Try it with `FIRE_CODE_PEEK_LINES=N` on your next agent session.

Compare candidates against the eight-line default. Repeat before changing it: both the fixture and the model response can vary.

**Prompt caching is separate from transport.** Both profiles send a `prompt_cache_key` by default on ChatGPT and direct OpenAI Responses and Chat Completions requests. ChatGPT also needs the `session-id` header for consistent cache routing across requests. Fire hashes the canonical Git project root locally. Subdirectories and verified linked worktrees share a key across sessions. Outside Git, Fire uses a shared scratch key. Swarm advisers use four routing buckets, or one shared bucket for a warmed fork. Set `FIRE_PROMPT_CACHE_KEY` to override the key (1–64 non-secret ASCII letters, digits, `.`, `_`, `-`) or set it to an empty string to omit all Fire cache hints.

For direct OpenAI Responses on GPT-5.6 and later, Fire also requests a 30-minute cache window and marks the end of the stable instructions and tools before conversation history. WebSocket continuations omit the marker; a full resend includes it. Advisers request explicit caching only. `FIRE_OPENAI_CACHE_TTL=12h` requests an experimental longer lifetime for the stable prefix only. Use `FIRE_OPENAI_CACHE_TTL=off` to keep just the routing key if an endpoint rejects these options.

A routing key does not guarantee [cache hits](https://developers.openai.com/api/docs/guides/prompt-caching/): the prompt prefix must match. After several turns, check `/meter` or JSONL `session_cache_read_percent` (cached input tokens divided by all input tokens, rounded down) and `session_uncached_input_tokens`. These fields require complete cache counts and nonzero input. A smaller `last_request_bytes` over WebSockets is not a token discount.

Inside a temporary session, `/providers` lists routes and `/provider ID MODEL` changes routes with fresh history, checklist and meter. `-c` sessions are bound to a provider, model, endpoint and workspace. For compatibility, implicit HTTP routes keep their original slot, separate from explicit `--provider` selections.

## Direct ChatGPT access

```sh
./firec code login chatgpt                    # only if you need to sign in
./firec code normal --model chatgpt-new/gpt-6.3-astra
```

Fire sends native Responses requests directly to ChatGPT over HTTPS. The `chatgpt-new` prefix is an alias for `--provider chatgpt`; `FIRE_MODEL=chatgpt-new/gpt-6.3-astra` works too. Model availability depends on the account. Fire owns the tool loop, approval policy, transcript and cache key. It requires no other agent process during inference.

`login chatgpt` uses the OpenAI Codex CLI for device sign-in only. If you have an existing file-based ChatGPT login, skip that step. Fire reads the login from `$CODEX_HOME/auth.json` (default `~/.codex/auth.json`), requiring an owned, private file. Fire does not refresh or rewrite credentials. Repeat device sign-in if the login expires. Unset `FIRE_API_URL` for this route. For API-key access, use `--provider openai --model MODEL` instead.

`--model provider/model` selects a native provider. With explicit `--provider ID`, the model argument is the provider's own ID, including any slashes. `/providers` lists routes, `/models` shows an offline example, `/model` shows the current selection and `/model provider/model` starts a fresh temporary context. Saved sessions are route-specific; switch with a new invocation and `-c`.

To measure prompt reuse, run `python3 bench/code_cache.py dist/fire-code/fire-code --model chatgpt-new/gpt-6.3-astra` (ten live synthetic prompts). Add `--swarm 2 --restart --turns 2` to measure advisers and the coordinator across restarts.

To resume an interrupted `-c --swarm 2` turn, resubmit the same prompt with the same settings in the same workspace. In a packaged test against a local mock API, stopping Fire Code after one adviser finished left only two requests on resume: the unfinished adviser and the coordinator. The restored adviser’s `agent_output` reported `reused: true` and zero new tokens. This is a local checkpoint hit, not a provider prompt-cache hit. Requests still in flight at interruption may be repeated.

## Running and resuming Fire Code

```sh
./firec code                               # interactive; type y to approve a command
./firec code -p 'Explain the N-queens problem'  # headless; no file or shell access
```

```sh
# With FIRE_MODEL configured:
./firec code -c                         # start or resume the saved session here
./firec code -c -p 'What did we learn?'  # continue it headlessly
printf 'Explain the difference between check and run.\n' | ./firec code -p -
```

When tools are enabled, Normal defaults to [Code Mode](../harness/codemode.fire). The model can send a short program as the `code` string of one `codemode` call:

```fire
let s := read_file("VERSION");
let n := len(s);
print(n)
```

This returns the byte count, not the file. For a lookup, `print(grep(s,"target"))` sends just matching lines. For exploration, batch `let a := peek("src/a.fire"); let b := peek("src/b.fire")`. Each `peek` uses one normal `read_file` approval and tool slot, saves the complete file under its name and automatically emits a labeled preview (first 8 lines, up to 768 bytes; `FIRE_CODE_PEEK_LINES` sets the line limit from 1 to 32). `[... more]` marks omitted text. Use `print(lines(a,20,30))` later without rereading. Snapshots do not track edits; refresh them when files change. Bindings stay in memory and are not restored by `-c`. Run a read-only program without a model using `./fire code --local 'print(line_count(ffd("harness", ".fire")))'` or `/code PROGRAM` in a local session. The six native tools and `read_file` can feed each other or the text helpers. For example, if a single `target.json` under `config` names a symbol in `src`:

```sh
./fire code --local 'let path := trim(ffd("config", "target.json")); emit(fnav("src", "around", trim(fjq(path, ".symbol"))))'
```

`trim` removes surrounding whitespace, including the trailing newline on a path or symbol. The program passes tool output directly, without an exit-status prefix, and stops on failure or truncated tool output. Local programs cannot write files or run shell commands. `fawk` runs with `-S`, so its expression cannot either: redirections, `system` and other files are errors. The individual `./fire code tool NAME JSON` commands still work.

Model and local programs accept up to eight calls in total, including nested calls. Code Mode accepts both `let x := f(...)` and `let x = f(...)`; this alias does not change the Fire language. Arguments can be JSON strings, decimal digits, bound names or results of other calls. They stop on error without rolling back earlier actions. The usual workspace, approval, Plan and tool-budget rules still apply; `bash` stays a separate tool.

For exact values the model can finish a read-only program with `answer(lookup(s,"version"))` or `answer(fjq("build.json",".tag"), fawk("jobs.csv",",","{s+=$2} END {print s}"))`. It accepts one to three nonempty IDs or numbers (ASCII letters, digits, `._+-`), trims each, and joins them with spaces (128 bytes total). When this is the only output of a single tool call with no accompanying assistant text, Fire records the tool result and returns the value without another model request. Reads still need approval. Denials, errors and other batches follow the normal model loop. Use `print` for exploration, local scripts and workers.

**Offline Code Mode.** Run a snippet with `--eval` or save it as a [script](../examples/codemode/errors.firecode) and run it with `--script`. Add `--stdin` to bind piped text to `input`. Neither command calls a model or gives the script access to workspace tools.

```sh
# Count lines containing “partial def ” in Fire Code's own source.
cat harness/*.fire | ./fire code --eval 'let defs := grep(input, "partial def "); let n := line_count(defs); print(n)' --stdin

# Count error lines and show the first five.
printf 'ok\nerror: A\nerror: B\n' | ./fire code --script examples/codemode/errors.firecode --stdin
```

Both modes share the same [text helpers](../harness/codetext.fire). Nest calls for a single use, as in `print(line_count(grep(input, "error")))`, or bind an intermediate result with `let` to reuse it.

- `grep(text, needle)` keeps each matching line once, including its original line ending. The search is literal, nonempty and single-line.
- `count(text, needle)` counts non-overlapping occurrences of a nonempty string. `line_count(text)` counts lines, including a final line without a newline.
- `lines(text, start, stop)` selects lines and `slice(text, start, stop)` selects bytes. Both start at zero and exclude `stop`. Byte slices cannot split a UTF-8 character.
- `print(value)` adds a newline; `emit(value)` does not.

Offline scripts allow 16 KiB of source, 64 calls, 32 bindings (including `input`) and up to 4 MiB of input text. For full Fire programs, use `./fire run` instead.

Normal's direct Build tools are `bash`, `read_file`, `edit_file`, `write_file`, `todo_write`, `todo_read` and the six native operations above. `/todo` shows the in-memory checklist, cleared on reset, model switch or exit. Interactive file operations require individual approval by default and are limited to non-hidden, workspace-relative text files up to 16 KiB. An edit replaces one unique span in the last file read and checks for intervening changes; a write creates a new file only. Bash does not have those file restrictions.

Approved commands run in fresh shells in the launch directory. `-p -` reads a multiline task (up to 16 KiB). Final text goes to stdout; activity goes to stderr. In the terminal `/meter` reports requests, tools, last request bytes, reported tokens and elapsed time. Direct provider usage includes prompt and completion tokens when the provider supplies both, even without a total. Cache reads are part of the prompt, never added twice. Missing cache counts display as unknown; totals-only replies still count toward the session total. Tool results also tell the model its current step and requests left. Monetary cost is unknown, not estimated.

`/context` shows the message count, serialized request size and path to the [editable transcript](../harness/context.fire), also available to Bash as `$FIRE_TRANSCRIPT`. It contains a JSON object with an `items` array of messages. The model can prune, shorten or reorder messages itself using an approved command. Keep assistant tool calls and matching results together. Fire reads edits between turns and after each tool batch, preserving the active user request and fresh tool exchange. Invalid edits during a session keep the prior context. The first call of a batch can instead use `remember` to summarize. `/reset` clears context; `/quit` exits.

`/compact` drops earlier history and keeps the latest user turn, including its adviser messages and tool calls with their results. It makes no model call and does not summarize dropped instructions. At the 512 KiB request or checkpoint limit (or 4,096 saved messages), Fire removes old turns and reports the count. With `-c`, Fire drops only the minimum needed to fit, including from the saved transcript. An oversized active turn is never split: a request that still cannot fit stops locally, and an oversized checkpoint leaves the last saved file in place. These are byte limits, not a provider's token window. Use `/compact` sooner if needed.

By default the transcript is temporary. Use `-c` or `--continue` **from the first invocation** for a saved history. Only one process can use that slot at a time. A separate pending marker covers tool execution through the result checkpoint. On interruption Fire warns before continuing, never automatically replays historical calls, and blocks both `--allow-shell` and `--yolo` until you resume without auto-approval. Check local changes before asking the model to continue; this is not rollback or an exactly-once guarantee. This is terminal-loop compatibility, not a port of FreeHand’s desktop/web UI, snapshots, or provider integrations. Fire retains bounded commands and asks before running them by default.

**YOLO mode** skips approval prompts for all enabled tools, including Bash, file reads and changes, and operations inside Code Mode. For example, in a disposable environment:

```sh
./firec code normal --model chatgpt-new/gpt-6.3-astra --yolo
./firec code normal --yolo -p 'Run the example and explain it'  # with FIRE_MODEL set
```

**There is no sandbox.** Commands run with your user permissions and results go to the provider. `--yolo` applies only to this launch, including when using `-c`. It doesn't grant extra tools to Base or advisers, override tool limits, or permit writes or Bash in `/plan`. It can't be combined with `--plan`, `--json`, `--preview` or `--allow-shell`. For shell approval alone, use `--allow-shell -p 'task'`. See [security limits](../SECURITY.md#fire-code).

## Evolving Fire Code in an offline lab

```sh
./firec code normal --preview tuned    # bundled split, no lab setup (set FIRE_MODEL)
./firec code lab evolve --seed 42       # synthetic logs only; no model or tool calls
# Copy the full Candidate ID from that run, then:
./firec code lab show "$id"             # review the generated .fire and recheck its scores
./firec code --preview "$id"            # opt in for one interactive session (set FIRE_MODEL)
./firec code lab evolve --from "$id"   # use it as a parent, not as trusted code
```

The [lab](../harness/lab/lab.py) needs Apple Silicon macOS, `sandbox-exec`, Node 24, Python 3.9+ and Z3. It evolves only a pure Fire function that divides a **4 KiB** preview between the beginning and end of previously approved shell output. It sees three booleans: did the command fail, and does `error:` occur in the first or last 4 KiB? It cannot see the output itself. The compiler proves the split is bounded, and a fresh isolated Wasm worker evaluates all eight inputs. Syntax and safety checks, scoring and permissions stay outside the search.

The optimizer keeps four parents, mutates branches and crosses trees. To qualify, the finalist must retain every evidence string the parent kept and find additional ones on **both** training and held-out cases. Seed 42 evaluated 38 mutations in five generations. Against `--preview balanced`, it went from 104/128 to 128/128 training markers and 65/80 to 80/80 held-out markers. This measures synthetic evidence retention at equal byte budgets, not coding quality or token savings. Lineage and inactive candidates are in `.fire-build/lab/`.

`--preview tuned` uses the reviewed seed-42 split (`44441174`) without running the lab. On failure it favors the beginning if only that end contains `error:`, balances if both ends do, and otherwise favors the tail. Successes stay balanced. Both presets affect only approved Bash results. For a custom ID the launcher revalidates the policy and uses just eight numbers. No generated code is linked into the native agent. Output over 4 KiB shows an omission marker; output beyond the ordinary 16 KiB capture limit is never available. Omit `--preview` to return to the ordinary capture policy. The lab is isolated; approved Bash commands themselves are **not**. See [security boundaries](../SECURITY.md#offline-evolution-boundary).

## Test the evolving policy on Daytona

From the project root, with local `uv` and `z3`, run:

```sh
uv run --no-project --python 3.13 --with 'daytona[v0-sdk]==2.12.0' \
  python -I -B harness/lab/daytona_check.py
```

Append `--os linux` or `--os windows` to test only one sandbox, or `--local` to exercise the worker transport on this machine without creating a sandbox. For remote runs the [controller](../harness/lab/daytona_check.py) uses `DAYTONA_API_KEY` or asks for hidden terminal input. Use a short-lived key with `write:sandboxes` and `delete:sandboxes`. Never paste keys into a chat, source, command line or logs. [Windows](https://www.daytona.io/docs/en/windows-sandboxes/) requires Tier 3+ and Windows access. Remote use may incur charges.

This runs the **Wasm policy** of each generation on `daytona-small` and `windows-small` in sequence, not the Darwin-specific Fire Code executable. Z3, scoring, mutation and synthetic logs stay local. Only the worker script, generated Wasm batches and (if needed) a checksum-pinned Node runtime go to the private sandboxes. The controller requests blocked outbound traffic, two-minute idle stop, deletion on stop and a six-minute hard expiry. It checks the reported OS and every branch against the local expectation. It requests deletion and waits for destruction in `finally`; check `.fire-build/lab/daytona-*.json` for separate execution and cleanup results. Never promote a candidate based only on a remote reply.

## Parallel advisers and automation

```sh
# Live example: two parallel calls plus one synthesis, with tools disabled.
printf '%s\n' '{"type":"user","text":"Give only the decimal value of (9 XOR 7)."}' | \
  ./firec code --model chatgpt-new/gpt-6.3-astra --swarm 2 \
    --max-model-calls 3 --max-run-tool-calls 0 --json
```

`--swarm N` starts 2–8 independent advisers on the selected model. Each gets the current prompt and a different role, not prior history, files or tools. Fire passes their suggestions to the main agent for synthesis. Each adviser costs one request; leave at least one more for the answer. Set `--max-model-calls` (1–12) and `--max-run-tool-calls` (0–96) before `-c` or `-p`. Limits apply per user input; a tool batch over budget is rejected as a whole.

For **automatic delegation**, start Normal with the optional parent `swarm` tool:

```sh
./firec code normal --model chatgpt-new/gpt-6.3-astra --ws --swarm auto --swarm-trace
```

Ask for two independent reviews, then try a simple follow-up. The model can answer directly or propose one batch per turn, including short read-only Code Mode programs. Fire validates the jobs, checks the remaining budget, and reserves a final parent request. Two workers require at least four model calls overall (parent, two workers, synthesis); the swarm tool and each nested read count toward `--max-run-tool-calls`. No recursive delegation. Workers are read-only by default. Auto uses ordinary tool results, not manual-plan recovery. Prefer solo for quick lookups: parallel reviews can cost more time and tokens.

`--swarm-trace` shows dispatches, dependency waves, evidence size, reads, timing and outcomes live for any swarm mode. `A <- ["B"]` means A receives B's report; `waits` means order only. Type `/swarm` for the latest turn or `/swarm reports` to see assignments and unverified answers, without another model request. The view clears on the next user turn or reset. With `--json`, tracing adds `agent_start`, elapsed milliseconds on `agent_output`, `swarm_end` totals (reused included in completed), or `swarm_skipped` for a direct auto turn. Trace events include worker names, not raw code, assignments or reports. Worker timing measures dispatch to completion, including any patch approval wait; swarm time also includes preparation.

**Parallel implementation.** In Build mode, specify each existing file a worker may edit:

```sh
./firec code normal --model chatgpt-new/gpt-6.3-astra --ws --swarm auto --swarm-trace \
  --swarm-edit src/parser.py --swarm-edit tests/test_parser.py
```

Ask the parent to delegate one edit per file. The `edit` job field replaces `code` and selects one literal path. Fire rejects duplicate or out-of-scope assignments before reads. Each writer gets its own approved snapshot (visible regular text, ≤16 KiB) and returns one exact replacement. Fire collects proposals in parallel, then applies them in declaration order within each wave using the normal edit approval policy. Each writer costs one model call and reserves two tools (read and edit), in addition to the parent swarm call. A conflict or denial blocks dependents, not unrelated work. There is no batch rollback. `/swarm reports` shows applied patches; `verified` means the file matched on read-back, not that project tests passed. Run `./firec code eval swarm_edit` offline, or `python3 -I -B bench/climb_swarm_edit.py ./firec` for a billable two-file trial on synthetic inputs.

Run `./firec code eval auto_swarm` offline or `python3 -I -B bench/climb_swarm.py ./firec --variant all --seed 42` for a **live, billable** Astra comparison. The benchmark checks exact answers and routing separately on synthetic files and a greeting. Code Mode's `lookup(text,key)` extracts one unique nonempty `key=value` from plain text, trimming whitespace (no section or comment syntax). It can be nested to resolve references locally instead of sending whole files.

For named jobs, use `./firec code normal --model chatgpt-new/gpt-6.3-astra --ws --swarm-plan review.json --max-model-calls 4` and enter a task. Example `review.json`:

```json
[
  {"name":"parser", "task":"Explain how precedence is handled.", "code":"let s := read_file(\"parser.py\"); print(grep(s,\"precedence\"))"},
  {"name":"tests", "task":"List the covered cases.", "code":"let s := read_file(\"tests.py\"); print(grep(s,\"def test_\"))"},
  {"name":"review", "task":"Identify one missing precedence test.", "after":["parser","tests"]}
]
```

The plan replaces `--swarm N` and cannot use `--ws-fork`. Give 2–8 jobs unique names and reference only earlier jobs. Use `"depends_on":["parser"]` to wait for success **without** sharing the report; `"after":["parser"]` waits and explicitly passes its report. Each turn, Fire runs independent requests in parallel batches. A job sees the current prompt, its assignment, its own optional Code Mode output, and only the direct `after` reports. A failure blocks its dependents before any reads or requests. The parent gets unverified suggestions in declaration order, including gaps, and remains the only agent that can edit. If no adviser succeeds, the turn stops without synthesis.

Use a trusted, visible workspace file (≤16 KiB). `code` is a **user-supplied** read-only program, not model-generated code. It needs Normal with tools enabled, has private bindings, and must produce 1–4096 bytes of nonblank output. Reads require the usual approvals and count against the turn’s tool budget. Headless `--json` denies reads; omit `code` or use pure expressions there. On a `-c` retry, Fire checks the plan and recomputes approved inputs before reusing matching reports. `agent_output` events identify each job by `name`, `wave` and `status` (`completed`, `failed`, `blocked`). Run `./firec code eval swarm` offline to exercise this path.

`--json` reads one user event per line. Stdout carries `agent_output` statuses, `tool_call` proposals (not approval), `context_compacted` counts, `execution_interrupted` warnings and `turn` or `error` results. Results include `provider`, `wire` and, when known, `http_version` for the last direct response. `api_calls` and `tool_calls` are per input; `last_request_bytes` reports serialized bytes. `session_tokens` and `usage_complete` cover this process's session. Native routes expose `session_input_tokens`, `session_cache_read_tokens` and `session_output_tokens` when available. HTTP omits unavailable breakdowns instead of reporting them as zero. File and shell access are denied in JSONL mode.

## Measure live token usage

`python3 -B bench/code_tokens.py` checks four fresh no-tool requests. `python3 -B bench/code_walkthrough.py ./firec` exercises one direct ChatGPT session in a disposable project, approving only four exact Bash reads and checking greeting and recall from earlier tool results. Both use live inference.

## Compare the offline harness with Zig

Run `python3 -B bench/code.py` on Apple Silicon with Zig 0.17.0. It builds both harnesses before timing, runs two warm-up pairs, then alternates which goes first across six measured pairs. Both must reject the broken proof and produce the exact N-queens counts. The [Zig replay](../bench/code.zig) uses simpler JSON and history than the full Fire demo. Timings include the shell, compiler, linker and search, but **no network or model inference**. This measures the two-command workflow, not raw language speed or agent quality.

On an earlier Apple Silicon run of the Bash-only harness (`python3 -B bench/code.py 10`), Fire Code took 116 ms median and Zig 128 ms. The paired median difference was +1.5 ms for Fire with outliers over three seconds for both: **no clear workflow winner**. The Fire executable shrank from 69,592 to 53,080 bytes; Zig's replay was 461,096 bytes in fast mode and 203,216 with `-O small -fstrip`. These are file sizes, not RAM or complete installations. Fire dynamically links cJSON (89,936 bytes locally); both workflows also invoke the Fire compiler and its dependencies.
