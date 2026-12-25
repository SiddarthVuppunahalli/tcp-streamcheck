import argparse
from pathlib import Path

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
    args = cli.parse_args()
    return demo(args.report)


if __name__ == "__main__":
    raise SystemExit(main())
