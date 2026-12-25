import argparse
from pathlib import Path

from . import suggestions
from .checks import CHECKS
from .protocol import read_frame, read_frame_buggy


def run_suite(label, parser):
    print(f"\n{label} parser")
    results = []
    for check in CHECKS:
        try:
            check.run(parser)
        except (AssertionError, ValueError, OSError) as exc:
            result = f"FAIL - {exc}"
        else:
            result = "PASS"
        print(f"  {check.name}: {result}")
        results.append(result)
    print(f"{results.count('PASS')}/{len(results)} passed")
    return results


def demo(path):
    buggy = run_suite("Buggy", read_frame_buggy)
    fixed = run_suite("Corrected", read_frame)
    lines = [
        "# StreamCheck regression report",
        "",
        "The buggy parser assumes a single recv returns exactly one frame.",
        "",
        "| Check | Coverage | Buggy | Corrected |",
        "| --- | --- | --- | --- |",
    ]
    for check, before, after in zip(CHECKS, buggy, fixed):
        lines.append(f"| {check.name} | {check.coverage} | {before} | {after} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nReport: {path}")
    exposed_bug = buggy[0].startswith("FAIL - single recv")
    return int(not exposed_bug or any(result != "PASS" for result in fixed))


def main():
    cli = argparse.ArgumentParser(prog="python -m streamcheck")
    commands = cli.add_subparsers(dest="command", required=True)
    demo_cmd = commands.add_parser("demo", help="compare parsers and write a Markdown report")
    demo_cmd.add_argument("--report", type=Path, default=Path("report.md"))
    suggest = commands.add_parser("suggest", help="save OpenAI proposals for review")
    suggest.add_argument("--output", type=Path, default=Path("suggestions.json"))
    suggest.add_argument("--mock", action="store_true", help="use a fixed simulated model response")
    approved = commands.add_parser("run-approved", help="run only explicitly selected scenarios")
    approved.add_argument("file", type=Path)
    approved.add_argument("--name", action="append", required=True)
    approved.add_argument("--report", type=Path, default=Path("report.md"))
    args = cli.parse_args()
    try:
        if args.command == "demo":
            return demo(args.report)
        if args.command == "suggest":
            suggestions.save(args.output, mock=args.mock)
            print(f"Review proposals in {args.output} before running them.")
        else:
            suggestions.run_approved(args.file, args.name, args.report)
    except (OSError, ValueError, AssertionError) as exc:
        cli.exit(1, f"StreamCheck: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
