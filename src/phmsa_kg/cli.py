"""Command line: `phmsa-kg slice` builds the first slice; `phmsa-kg ask cq1|cq2|cq3` answers a question.

`phmsa-kg snapshot` holds the maintainer's tools for building the next data snapshot.
"""

from __future__ import annotations

import argparse
import re
import sys

import neo4j

from phmsa_kg import config
from phmsa_kg.ask import ask, ask_neo4j_cq3, latest_graph
from phmsa_kg.build import build_slice
from phmsa_kg.snapshot.ecfr import fetch_ecfr
from phmsa_kg.snapshot.http import FetchFailed
from phmsa_kg.snapshot.orders import fetch_orders, staged_cases
from phmsa_kg.snapshot.stage import stage
from phmsa_kg.snapshot.verify import SnapshotMismatch
from phmsa_kg.validate.gate import GateFailed

QUESTIONS = {
    "cq1": "Which Part 195 sections govern corrosion control, and which sections do they cross-reference?",
    "cq2": "Is incident X significant? Classify it from PHMSA's definition and explain why.",
    "cq3": "Which rule sections are cited most often in enforcement cases linked to corrosion incidents?",
}


def print_table(rows: list[dict]) -> None:
    if not rows:
        print("(no rows)")
        return
    columns = list(rows[0])
    cells = [[("" if row[c] is None else str(row[c])) for c in columns] for row in rows]
    widths = [min(60, max(len(c), *(len(r[i]) for r in cells))) for i, c in enumerate(columns)]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)))
    print("  ".join("-" * w for w in widths))
    for r in cells:
        print("  ".join(v[:w].ljust(w) for v, w in zip(r, widths)))


def incident_id(value: str) -> str:
    """`--incident` names the system and the report number, as in hl/20100181."""
    if not re.fullmatch(r"[a-z]+/\d+", value):
        raise argparse.ArgumentTypeError(f"{value!r} isn't an incident: give the system and report number, "
                                         "like hl/20100181")
    return value


def run_snapshot(args: argparse.Namespace) -> int:
    """Run one snapshot tool on `data/staging/<tag>`. A failed check or fetch prints why and returns 1."""
    staged = config.STAGING_DIR / args.tag
    try:
        if args.step == "stage":
            print(f"Staged the snapshot's files → {stage(args.tag)}")
        elif args.step == "fetch-ecfr":
            counts = fetch_ecfr(staged / "raw")
            print(f"part 191: {counts['191']} dates, part 192: {counts['192']}, part 195: {counts['195']}")
        elif args.step == "fetch-orders":
            orders = fetch_orders(staged / "raw", staged_cases(staged / "raw"), size=args.size)
            print(f"{len(orders)} orders → {staged / 'raw' / 'final_orders_sample'}")
    except (SnapshotMismatch, FileExistsError, FetchFailed) as failure:
        print(failure, file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="phmsa-kg")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("slice", help="build the first slice and load it into Neo4j")
    build.add_argument("--no-neo4j", action="store_true", help="build the RDF graph only")
    question = commands.add_parser("ask", help="answer a competency question")
    question.add_argument("cq", choices=sorted(QUESTIONS))
    question.add_argument("--incident", type=incident_id, default="hl/20100181",
                          help="for cq2: system/report number")
    question.add_argument("--store", choices=["rdf", "neo4j"], default="rdf")
    snapshot = commands.add_parser("snapshot", help="maintainer tools that build the next data snapshot")
    steps = snapshot.add_subparsers(dest="step", required=True)
    tagged = argparse.ArgumentParser(add_help=False)
    tagged.add_argument("tag", help="the new snapshot, like data-2026-11: its files go to data/staging/TAG")
    steps.add_parser("stage", parents=[tagged], help="copy the current snapshot's files to data/staging/TAG/raw")
    steps.add_parser("fetch-ecfr", parents=[tagged],
                     help="fetch Part 191, and every dated wording of Parts 191, 192 and 195")
    orders = steps.add_parser("fetch-orders", parents=[tagged],
                              help="fetch a region-balanced sample of final and consent orders as text")
    orders.add_argument("--size", type=int, default=30, help="how many orders to sample (default: 30)")
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        return run_snapshot(args)

    if args.command == "slice":
        try:
            result = build_slice(load_neo4j=not args.no_neo4j)
        except SnapshotMismatch as failure:
            print(failure, file=sys.stderr)
            return 1
        except GateFailed as failure:
            print(failure.report)
            return 1
        print(f"Build {result.build_id} → {result.out_dir}")
        print("  " + ", ".join(f"{k} {v:,}" for k, v in result.counts.items()))
        print("  SHACL gate: conforms")
        print(f"  Neo4j: {result.neo4j_message}")
        return 0

    print(f"{args.cq.upper()}: {QUESTIONS[args.cq]}" + (f"  [incident {args.incident}]" if args.cq == "cq2" else ""))
    if args.store == "neo4j":
        if args.cq != "cq3":
            parser.error("only cq3 has a Cypher version in this slice")
        uri, user, password = config.neo4j_settings()
        try:
            with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
                rows = ask_neo4j_cq3(driver)
        except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
            print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make slice.",
                  file=sys.stderr)
            return 1
        print_table(rows)
        return 0
    try:
        graph = latest_graph()
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make slice first.", file=sys.stderr)
        return 1
    print_table(ask(args.cq, graph, incident=args.incident if args.cq == "cq2" else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
