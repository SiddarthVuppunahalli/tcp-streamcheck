"""Only bounded, declarative scenarios cross the model boundary."""

import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen

from .checks import CHECKS, ChunkSource, expect
from .protocol import HEADER, MAX_PAYLOAD, FrameError, acknowledge, encode, read_frame

# Each ending is a fixed wire suffix and the error the parser must report.
ENDINGS = {
    "clean_eof": (b"", None),
    "partial_header": (b"\x00\x00", "EOF in header: got 2 of 4 bytes"),
    "partial_body": (HEADER.pack(10) + b"{}", "EOF in payload: got 2 of 10 bytes"),
    "zero_length": (HEADER.pack(0), "invalid length 0"),
    "oversized": (HEADER.pack(MAX_PAYLOAD + 1), f"invalid length {MAX_PAYLOAD + 1}"),
    "invalid_utf8": (HEADER.pack(1) + b"\xff", "invalid UTF-8 or JSON"),
    "invalid_json": (HEADER.pack(1) + b"{", "invalid UTF-8 or JSON"),
    "missing_value": (encode({"id": 1}), "expected integer id and a value"),
}

FIELDS = {
    "name": {"type": "string"},
    "reason": {"type": "string"},
    "messages": {"type": "integer"},
    "read_size": {"type": "integer"},
    "ending": {"type": "string", "enum": list(ENDINGS)},
}
MOCK_CHOICE = {
    "finish_reason": "stop",
    "message": {
        "content": json.dumps({"scenarios": [{
            "name": "three-bytewise-then-eof",
            "reason": "Current split checks cover one frame, but not three consecutive bytewise frames followed by a partial header.",
            "messages": 3,
            "read_size": 1,
            "ending": "partial_header",
        }]}),
    },
}
SCHEMA = {
    "type": "object",
    "properties": {
        "scenarios": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": FIELDS,
                "required": list(FIELDS),
                "additionalProperties": False,
            },
        },
    },
    "required": ["scenarios"],
    "additionalProperties": False,
}


def validate(data):
    if not isinstance(data, dict) or data.keys() != {"scenarios"}:
        raise ValueError("expected only a scenarios array")
    cases = data["scenarios"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 5:
        raise ValueError("expected 1 to 5 scenarios")
    names = set()
    for case in cases:
        if not isinstance(case, dict) or case.keys() != FIELDS.keys():
            raise ValueError("unexpected or missing scenario fields")
        name = case["name"]
        if not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9-]{0,39}", name):
            raise ValueError("invalid scenario name")
        if name in names:
            raise ValueError("duplicate scenario name")
        names.add(name)
        reason = case["reason"]
        if not isinstance(reason, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9 .,;:!?()'/-]{9,239}", reason
        ):
            raise ValueError("reason must be 10 to 240 plain-text characters")
        for field, limit in (("messages", 8), ("read_size", 64)):
            if type(case[field]) is not int or not 1 <= case[field] <= limit:
                raise ValueError(f"{field} must be an integer from 1 to {limit}")
        if not isinstance(case["ending"], str) or case["ending"] not in ENDINGS:
            raise ValueError("unsupported ending")
    return cases


def parse_choice(choice):
    try:
        message = choice["message"]
        content = message.get("content")
        complete = choice["finish_reason"] == "stop" and not message.get("refusal")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("unexpected API response") from exc
    if not complete or not isinstance(content, str):
        raise ValueError("model declined or returned an incomplete response")
    return validate(json.loads(content))


def propose(mock=False):
    if mock:
        return parse_choice(MOCK_CHOICE)
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise ValueError("set OPENAI_API_KEY to request suggestions")
    coverage = "\n".join(f"- {check.name}: {check.coverage}" for check in CHECKS)
    prompt = f"""Propose 1 to 5 distinct regression scenarios to fill gaps in this coverage.
Protocol: unsigned 4-byte big-endian byte count (1..{MAX_PAYLOAD}), then UTF-8 JSON.
Requests contain an integer id and a value. ACKs echo id with status ok.
Clean EOF ends the session. Bad lengths, encoding, JSON, fields or partial EOF
close the connection without an ACK. The client times out on a silent peer.
Coverage:
{coverage}
Each scenario sends 1..8 valid messages followed by the selected ending.
read_size caps each scripted recv at 1..64 bytes. Use unique lowercase names
of up to 40 characters starting with a letter, using only letters, digits and hyphens.
For each scenario, give a 10..240 character plain-text reason that identifies
one specific gap in the coverage above."""
    body = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "scenarios", "schema": SCHEMA, "strict": True},
        },
    }
    request = Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=30) as response:
        try:
            choice = json.load(response)["choices"][0]
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ValueError("unexpected API response") from exc
    return parse_choice(choice)


def save(path: Path, mock=False):
    cases = propose(mock=mock)
    with path.open("x", encoding="utf-8") as file:
        json.dump({"scenarios": cases}, file, indent=2)
        file.write("\n")


def run_case(case):
    suffix, error = ENDINGS[case["ending"]]
    messages = [{"id": i, "value": i} for i in range(case["messages"])]
    source = ChunkSource(b"".join(map(encode, messages)) + suffix)

    def recv(limit):
        return source.recv(min(limit, case["read_size"]))

    for message in messages:
        actual = read_frame(recv)
        expect(actual, message)
        expect(acknowledge(actual), {"id": message["id"], "status": "ok"})
    try:
        last = read_frame(recv)
        if last is not None:
            acknowledge(last)
    except FrameError as exc:
        expect(str(exc), error)
    else:
        expect(last, None)
        expect(error, None)


def run_approved(path: Path, names: list[str], report: Path | None = None):
    cases = validate(json.loads(path.read_text(encoding="utf-8")))
    by_name = {case["name"]: case for case in cases}
    if not names or not set(names) <= by_name.keys():
        raise ValueError("select existing scenario names with --name")
    results = []
    for name in dict.fromkeys(names):
        try:
            run_case(by_name[name])
        except (AssertionError, FrameError) as exc:
            result = f"FAIL - {exc}"
        else:
            result = "PASS"
        print(f"{result}: {name}")
        results.append((by_name[name], result))
    if report is not None:
        heading = "\n## Approved AI scenarios\n"
        existing = report.read_text(encoding="utf-8") if report.exists() else "# StreamCheck regression report\n"
        existing = existing.split(heading, 1)[0].rstrip()
        lines = [
            heading,
            "These reviewed suggestions were executed by the deterministic Python runner.",
            "",
            "| Approved scenario | Proposed coverage gap | Inputs | Result |",
            "| --- | --- | --- | --- |",
        ]
        for case, result in results:
            inputs = f"{case['messages']} messages, read size {case['read_size']}, {case['ending']}"
            lines.append(f"| {case['name']} | {case['reason']} | {inputs} | {result} |")
        report.write_text(existing + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
    if any(result != "PASS" for _, result in results):
        raise AssertionError("one or more approved scenarios failed; see results above")
