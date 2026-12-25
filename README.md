# StreamCheck

StreamCheck checks whether a TCP telemetry service still parses messages, handles disconnects, and responds on time after a server or proxy change. The demo compares two parsers on the same nine checks. It runs entirely on localhost with Python 3.10+.

## Quick start

From the repository root, create and activate a virtual environment.

```bash
python -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell, use `.\.venv\Scripts\Activate.ps1` for activation.

```bash
python -m pip install -r requirements.txt
python -m pytest -q
python -m streamcheck demo
```

The demo writes `report.md` with a coverage matrix and failure evidence. Use `--report PATH` to choose another file. The command succeeds when the split-frame check exposes the bug and every corrected check passes. GitHub Actions runs pytest and the demo on Python 3.10 and 3.13. Neither needs a key.

## Architecture

```text
pytest / CLI demo ──> checks.py ──> scripted recv ──────────> protocol.py
       │                  │                                     ▲
       │                  └──> TCP client <── loopback ──> service.py
       └──> report.md

suggest ──> OpenAI or fixed mock ──> validation ──> suggestions.json ──> human review
run-approved ──> validated names ──> scripted recv ──> protocol.py ──> report.md
```

The service binds an ephemeral port on `127.0.0.1` for each socket check. The client sends requests and checks the returned IDs and statuses. The CLI and pytest call the same hand-written checks. Pytest also covers boundary cases and the optional AI workflow.

## Wire protocol

Each request and acknowledgment starts with a **4-byte unsigned big-endian** length. It counts the UTF-8 JSON bytes that follow, excluding the header. The valid range is 1–4096 bytes.

| Direction | Example JSON body |
| --- | --- |
| Request | `{"id": 7, "value": 21.5}` |
| Acknowledgment | `{"id": 7, "status": "ok"}` |

The request must be an object with an integer `id` and a `value` of any JSON type. The server processes frames in order until the connection ends.

| Condition | Behavior |
| --- | --- |
| EOF between frames | End the session cleanly. |
| EOF inside a header or body | Report the received and expected byte counts in the parser. Close without acknowledging the partial frame. |
| Zero or oversized length | Close immediately without reading a body. |
| Invalid UTF-8, JSON, or request fields | Close without an acknowledgment. |
| Disconnect or 2 seconds of inactivity during a socket operation | End the session. A new client can connect. |
| Silent peer during an acknowledgment read | The client raises `TimeoutError` with `timed out waiting for acknowledgment`. |

## What the checks prove

TCP delivers an ordered byte stream. Two `sendall()` calls can be read together, and one call can span many reads. Neither the number of sends nor the number of reads tells you how many TCP packets crossed the network.

The buggy parser calls `recv()` once and expects exactly one frame. The corrected parser loops until it has four header bytes, validates the length, then reads exactly that many body bytes. It decodes UTF-8 only after assembling the body.

| Check | What to look for |
| --- | --- |
| Split frame | The scripted source splits the header and the two bytes of `°`. The original JSON survives both splits. |
| Joined frames | One scripted chunk contains two frames. Each parser call must return one message in order. |
| Truncated body | EOF after 2 of 10 body bytes produces an explicit error. |
| Half-close | A client shuts down its write side mid-frame and reads EOF instead of an ACK. |
| Oversized length | A 4097-byte declaration alone triggers closure. |
| Invalid JSON | A complete frame containing only `{` triggers closure. |
| Reconnect | Two successive connections each receive the correct ACK and close cleanly. |
| Two requests | One connection carries two requests before the client reads either ACK. |
| Silent peer | A real socket stays open without replying. The client hits its 50 ms read timeout. |

## Optional AI suggestions

Set `OPENAI_API_KEY` in your shell environment using your secret manager. Keep the key out of source files. The optional command sends the protocol and nine-check coverage matrix to OpenAI's `gpt-4o-mini` and requests structured JSON.

```bash
python -m streamcheck suggest
```

Review `suggestions.json` before running anything. The command creates a new file. Use `--output PATH` for another batch. Each proposal includes a plain-text reason naming a coverage gap.

```json
{"scenarios": [
  {"name": "bytewise", "reason": "Current checks do not cover several frames read one byte at a time.", "messages": 3, "read_size": 1, "ending": "partial_header"}
]}
```

Approve a case by naming it explicitly. Repeat `--name` for more cases. This command runs offline.

```bash
python -m streamcheck run-approved suggestions.json --name bytewise
```

The validator accepts 1–5 unique cases, a 10–240 character plain-text reason for each, 1–8 valid messages, a read cap of 1–64 bytes, and one of eight predefined endings. It checks the file again at execution time. Python constructs the bytes and defines expected results. The example reads three valid frames one byte at a time, checks the ACK objects, then expects EOF halfway through the next header. The model supplies no code or verdicts.

`run-approved` adds the reviewed scenario, proposed gap, input parameters, and Python result to `report.md`. Use `--report PATH` if the demo used a different report path. Each invocation replaces the approved-scenarios section with its selected cases, so run all desired names together. Run `demo` first to keep the hand-written coverage matrix in the same report.

For a repeatable interview demo without an API key, use a **fixed simulated model response**. The `--mock` flag sends that response through the same local validation and review-file workflow. It does not make an API request.

```bash
python -m streamcheck demo
python -m streamcheck suggest --mock
# Read suggestions.json and choose the scenario name
python -m streamcheck run-approved suggestions.json --name three-bytewise-then-eof
# Open report.md to see both the coverage matrix and the approved result
```

Remove or rename `suggestions.json` before repeating the mock command because `suggest` never overwrites an existing review file.

## Two-to-three-minute demo

1. **0:00–0:30** Run `python -m pytest -q`. Explain how the scripted source controls read boundaries and how the localhost tests exercise actual connection lifetimes.
2. **0:30–1:15** Run `python -m streamcheck demo`. Point to the short header and the extra bytes from a second frame. Compare `read_frame_buggy` and `read_frame` in `streamcheck/protocol.py`.
3. **1:15–1:45** Open `report.md`. Walk through half-close, reconnect, and the silent peer. A timeout passes that check because the client raised the expected exception.
4. **1:45–2:30** Run `python -m streamcheck suggest --mock`, review the gap reason in `suggestions.json`, then run the named case. Open the approved-scenarios section in `report.md`. Explain that the simulated response makes the workflow repeatable and Python owns the expected result.

Example output from the demo, abbreviated. The buggy socket results can vary with read timing.

```text
Buggy parser
  Split frame: FAIL - single recv returned 2 of 4 header bytes
  Joined frames: FAIL - single recv returned 53 payload bytes, expected 27
5/9 passed

Corrected parser
  Split frame: PASS
  Joined frames: PASS
9/9 passed

Report: report.md
```

## Limitations and next steps

The sample service is a local fixture with per-read timeouts and one thread per connection. It has no authentication, persistence, or load testing. A useful next step is to point the socket checks at a configurable staging endpoint behind a proxy and add an overall deadline for slow frames.
