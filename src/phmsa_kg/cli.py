"""Command line: `phmsa-kg build --all` builds every operator (`phmsa-kg slice` builds the first slice);
`phmsa-kg ask cq1|cq2|cq3|cq4` answers a question (cq4 always answers from Neo4j: `ask cq4 --system gt`).

`phmsa-kg backtest` runs test 1 and writes its report; `phmsa-kg rank --state TX --system hl` ranks the units in a
state and system, and `--save` keeps every ranking in Neo4j.

`phmsa-kg communities --system hl` groups the operators whose incidents have similar causes (CQ5; `--save` keeps the
communities in Neo4j), and `phmsa-kg central-rules` ranks the rule sections by how central they are in the rules'
cross-references.

`phmsa-kg lookalikes --operator 11169` finds the companies most like one company, and `lookalikes --penalized` the
companies that look like those that later received large penalties, and how often they were penalized too (CQ6;
`lookalikes --save` keeps every company's look-alikes in Neo4j).

`ask cq4`, `communities`, `central-rules` and `lookalikes` first check that Neo4j holds the latest build, because the
Neo4j tests replace it with fixtures (`make demo-db` restores it).

`phmsa-kg brief --state TX --system hl` has an agent write a cited inspection brief for a state and system, and
`phmsa-kg investigate "question" [--as-of DATE]` has it answer any question (both need the `agents` extra and an
Anthropic key). The agent works over the domain MCP server, which it starts; the result is printed, saved with its
evidence ledger, and saved in Neo4j as an investigation.

`phmsa-kg verify` checks the latest build's answers against the raw files, without the pipeline's code, and Neo4j's
counts when it holds that build.

`phmsa-kg snapshot` holds the maintainer's tools for building the next data snapshot; `snapshot fixtures` writes the CI
fixtures from it.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import neo4j

from phmsa_kg import config
from phmsa_kg.analytics.backtest import BACKTEST_FILE, REPORT_FILE, read_model, render_report, run_backtest
from phmsa_kg.analytics.graph import (
    AS_OF_LATEST,
    AS_OF_PENALTIES,
    MIN_CASES,
    MIN_INCIDENTS,
    PENALTY_PERCENTILE,
    central_rules,
    operator_communities,
    penalty_lookalikes,
    similar_operators,
    similarities,
)
from phmsa_kg.analytics.metrics import SCORED_SYSTEMS
from phmsa_kg.analytics.rates import MATERIAL_CAVEAT, _line_pipe, decade_coverage
from phmsa_kg.analytics.score import MODEL_VERSION, assessments, rank
from phmsa_kg.analytics.units import FIRST_YEAR, LATEST_YEAR, latest_dir, load_facts
from phmsa_kg.ask import (
    QUESTION_GRAPHS,
    ask,
    ask_neo4j_cq3,
    ask_neo4j_cq4,
    ask_neo4j_cq4_manufacturer,
    ask_neo4j_cq4_material,
    latest_graph,
)
from phmsa_kg.build import LinksBelowBaseline, SignificanceMismatch, build_slice
from phmsa_kg.ingest.incidents import ContactDetailsPresent
from phmsa_kg.ingest.manufacturers import draft_lookup, incident_spellings, write_lookup
from phmsa_kg.ingest.narratives import UnscrubbedSnapshot
from phmsa_kg.load.graphdb import GraphDBError, ask_graphdb
from phmsa_kg.load.neo4j_loader import PROJECT, save_assessments, save_communities, save_similarities
from phmsa_kg.prune import BUILD_ID, prune
from phmsa_kg.snapshot.ecfr import fetch_ecfr
from phmsa_kg.snapshot.fixtures import FIXTURES_DIR, OPERATORS, make_fixtures
from phmsa_kg.snapshot.http import FetchFailed
from phmsa_kg.snapshot.orders import fetch_orders, staged_cases
from phmsa_kg.snapshot.release import install, next_sources, release
from phmsa_kg.snapshot.scrub import (
    EMAIL,
    NARRATIVES,
    ORDERS,
    PHONE,
    ScrubIncomplete,
    apply_review,
    check_privacy,
    find_names,
    privacy_counts,
    read_keeps,
    read_review,
    read_scrubs,
    staged_texts,
    write_review,
)
from phmsa_kg.snapshot.stage import stage
from phmsa_kg.snapshot.verify import SnapshotMismatch, load_snapshot
from phmsa_kg.validate.gate import GateFailed
from phmsa_kg.validate.links import accept_links
from phmsa_kg.verify import verify_build

QUESTIONS = {
    "cq1": "Which Part 195 sections govern corrosion control, and which sections do they cross-reference?",
    "cq2": "Is incident X significant? Classify it from PHMSA's definition and explain why.",
    "cq3": "Which rule sections are cited most often in enforcement cases linked to corrosion incidents?",
    "cq4": "How do line-pipe incident rates per 1,000 mile-years vary with the decade the item involved was installed?",
}
CQ4_BY = {"decade": QUESTIONS["cq4"],
          "material": "How do line-pipe incident rates per 1,000 mile-years vary with the material of the item involved?",
          "manufacturer": "Which pipe manufacturers do the line-pipe incidents name, and how many each?"}
TOP_MANUFACTURERS = 20  # how many manufacturers `ask cq4 --by manufacturer` prints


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


def positive_int(value: str) -> int:
    """`-k` counts rows to print or to save: zero or fewer would print nothing, or save nothing or everything."""
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"{value!r} isn't a positive whole number")
    return number


BUILD_MARKER = "MATCH (b:Build {project: $project}) RETURN b.id AS id"


def holds_latest_build(driver) -> bool:
    """True when Neo4j was loaded from the latest build on disk. The analytics commands answer from whatever the
    database holds, and the Neo4j tests replace it with fixtures; only a build writes the `Build` marker. When it is
    missing or names another build, say so and return False."""
    try:
        latest = latest_dir().name
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make build first.", file=sys.stderr)
        return False
    with driver.session() as session:
        rows = session.run(BUILD_MARKER, project=PROJECT).data()
    if rows and rows[0]["id"] == latest:
        return True
    print("Neo4j doesn't hold the latest build (the Neo4j tests replace it): run make demo-db", file=sys.stderr)
    return False


def find_for_review(staged: Path, review: Path) -> None:
    """Write the name candidates to the review list, and say what `--apply` removes without review."""
    if review.exists():
        raise FileExistsError(f"{review} already exists: delete it to find names again (its decisions go with it)")
    texts = list(staged_texts(staged))
    hits = find_names(texts)
    write_review(hits, review)
    for group in [*NARRATIVES, ORDERS]:
        mine = [text for source, _, text in texts if source == group or source.startswith(f"{group}/")]
        found = [hit for hit in hits if hit.source == group or hit.source.startswith(f"{group}/")]
        print(f"{group}: {len(found)} name candidates in {len({(h.source, h.key) for h in found})} texts; "
              f"{sum(len(EMAIL.findall(t)) for t in mine)} e-mail addresses and "
              f"{sum(len(PHONE.findall(t)) for t in mine)} phone numbers to remove")
    print(f"Review the candidates → {review}")


def run_snapshot(args: argparse.Namespace) -> int:
    """Run one snapshot tool on `data/staging/<tag>`, or write the CI fixtures from the installed snapshot. A failed
    check or fetch prints why and returns 1."""
    if args.step == "fixtures":
        try:
            make_fixtures(config.DATA_DIR, FIXTURES_DIR)
        except (SnapshotMismatch, ContactDetailsPresent) as failure:
            print(failure, file=sys.stderr)
            return 1
        files = len((FIXTURES_DIR / "SHA256SUMS").read_text().splitlines())
        print(f"Fixtures for operators {' and '.join(map(str, OPERATORS))}: {files} files → {FIXTURES_DIR}")
        return 0
    if args.step == "check-privacy":
        return check_privacy_command()
    staged = config.STAGING_DIR / args.tag
    review = config.PRIVATE_DIR / f"name-review-{args.tag}.csv"
    try:
        if args.step == "stage":
            print(f"Staged the snapshot's files → {stage(args.tag)}")
        elif args.step == "fetch-ecfr":
            counts = fetch_ecfr(staged / "raw")
            print(f"part 191: {counts['191']} dates, part 192: {counts['192']}, part 195: {counts['195']}")
        elif args.step == "fetch-orders":
            orders = fetch_orders(staged / "raw", staged_cases(staged / "raw"), size=args.size)
            print(f"{len(orders)} orders → {staged / 'raw' / 'final_orders_sample'}")
        elif args.step == "scrub" and args.find:
            find_for_review(staged, review)
        elif args.step == "scrub":
            for group, changed in apply_review(staged, read_review(review)).items():
                print(f"{group}: {changed} {'texts' if group == ORDERS else 'narratives'} changed")
        elif args.step == "release":
            # raises ScrubIncomplete naming what is left, and each scrub row that wasn't applied
            check_privacy(staged_texts(staged), read_keeps(review), read_scrubs(review))
            archive = release(staged, args.tag, next_sources(load_snapshot(), staged))
            files = len((staged / "SHA256SUMS").read_text().splitlines())
            print(f"Privacy check passed. SHA256SUMS lists {files} files → {archive}")
        elif args.step == "install":
            install(args.tag)
            print(f"Installed {args.tag} → {config.DATA_DIR}")
    except (SnapshotMismatch, FileExistsError, FileNotFoundError, FetchFailed, ScrubIncomplete) as failure:
        print(failure, file=sys.stderr)
        return 1
    return 0


def check_privacy_command() -> int:
    """Print how many e-mail addresses, phone numbers and unreviewed name candidates the installed narratives and order
    texts hold: counts only, never the text. A name is reviewed when the maintainer's list for the installed
    snapshot, in `private/`, keeps it. Returns 1 when any count isn't zero."""
    try:
        review = config.PRIVATE_DIR / f"name-review-{load_snapshot(config.DATA_DIR).tag}.csv"
    except FileNotFoundError:
        review = Path("")
    keeps = read_keeps(review) if review.is_file() else set()
    try:
        counts = privacy_counts(staged_texts(config.DATA_DIR), keeps)
    except (FileNotFoundError, ValueError, KeyError) as failure:  # a missing file or sheet: name it, never a cell
        print(f"The installed narratives can't be read: {type(failure).__name__}", file=sys.stderr)
        return 1
    print("Privacy check of the installed narratives and order texts (counts only):")
    for name, count in counts.items():
        print(f"{name}: {count}")
    if not review.is_file():
        print(f"No name review list at {config.PRIVATE_DIR / 'name-review-<tag>.csv'}, so every name candidate counts "
              "as not reviewed.", file=sys.stderr)  # stdout stays counts only
    return 1 if any(counts.values()) else 0


def verify_command(args: argparse.Namespace) -> int:
    """Run the independent checks on a build and print each. Neo4j is checked too when it holds that build."""
    try:
        build_id = args.build or (config.BUILD_DIR / "latest.txt").read_text().strip()
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make build first.", file=sys.stderr)
        return 1
    out_dir = config.BUILD_DIR / build_id
    if not (out_dir / "graphs.json").exists():
        print(f"No finished build {build_id} in {config.BUILD_DIR}.", file=sys.stderr)
        return 1
    uri, user, password = config.neo4j_settings()
    driver, note = None, ""
    try:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
        with driver.session() as session:
            held = session.run(BUILD_MARKER, project=PROJECT).data()
        if not held or held[0]["id"] != build_id:
            note = f"it holds {held[0]['id'] if held else 'no build'}, not {build_id}: run make demo-db"
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        note = f"it isn't reachable ({exc})"
    try:
        checks = verify_build(out_dir, config.RAW_DIR, None if note else driver)
    except FileNotFoundError as missing:
        print(f"{missing}: the raw files are needed (see data/README.md).", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            driver.close()
    print(f"Build {build_id}, checked against {config.RAW_DIR}:")
    for check in checks:
        print(f"  {check.name}: {'passed' if check.passed else 'FAILED'}. {check.detail}")
    if note:
        print(f"  Neo4j: not checked, {note}")
    return 0 if all(check.passed for check in checks) else 1


def backtest_command(report: bool = False) -> int:
    """Run test 1 on the latest build: write backtest.json to the build's folder, and with `report` the committed
    report to docs/evaluation (which names the build, so a routine rebuild leaves it alone)."""
    try:
        result = run_backtest(load_facts())
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make build first.", file=sys.stderr)
        return 1
    (latest_dir() / BACKTEST_FILE).write_text(json.dumps(result, indent=2) + "\n")
    written = f"{BACKTEST_FILE} in {latest_dir()}"
    if report:
        REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
        REPORT_FILE.write_text(render_report(result))
        written += f", report {REPORT_FILE}"
    print(f"Backtest of build {result['build_id']}: {written}")
    return 0


def fetch_model_command() -> int:
    """Download the embedding model once, and say where it is."""
    from phmsa_kg.embed import MODEL_ID, fetch_model, model_revision

    try:
        directory = fetch_model()
    except ImportError:
        print("The embed extra isn't installed: pip install -e '.[embed]'", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError) as failure:  # a network or disk failure of the download
        print(f"The model wasn't fetched: {failure}", file=sys.stderr)
        return 1
    print(f"{MODEL_ID} (revision {model_revision(directory)}) is in {directory}")
    return 0


def prune_command() -> int:
    """Delete the builds nothing keeps, and say what that freed."""
    try:
        freed = prune(config.BUILD_DIR, config.GOLD_FILE)
    except FileNotFoundError as failure:
        print(f"Nothing pruned: {failure}", file=sys.stderr)
        return 1
    kept = sum(1 for path in config.BUILD_DIR.iterdir() if path.is_dir() and BUILD_ID.match(path.name))
    for name, size in sorted(freed.items()):
        print(f"removed {name} ({size / 1e6:,.0f} MB)")
    print(f"Kept {kept} builds, removed {len(freed)}, freed {sum(freed.values()) / 1e6:,.0f} MB")
    return 0


def eval_qa_command(args: argparse.Namespace) -> int:
    """Test 6: `--pin` writes the gold answers for the database's build and says which changed; `--draft` writes the
    questions; otherwise run the questions with `--setup` and print where the results went (no text of an answer)."""
    from phmsa_kg.evaluation import qa

    uri, user, password = config.neo4j_settings()
    try:
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            if args.draft:
                from phmsa_kg.evaluation.drafting import draft_questions

                if qa.QUESTIONS_FILE.exists() and any(q.review != "pending" for q in qa.load_questions()):
                    print("Some questions are already reviewed: not overwritten.", file=sys.stderr)
                    return 1
                questions = draft_questions(driver)
                qa.write_questions(questions)
                print(f"Drafted {len(questions)} questions in {qa.QUESTIONS_FILE}, all pending review.")
                return 0
            questions = qa.load_questions()
            if args.pin:
                for line in qa.pin(driver, questions, questions_path=qa.QUESTIONS_FILE).lines():
                    print(line)
                return 0
            if args.subset == "dev":
                questions = qa.dev_subset(questions)
            out = qa.run(args.setup, questions, driver=driver)
            print(f"Wrote {len(questions)} results to {out}")
            return 0
    except (qa.WrongBuild, qa.GoldError, qa.RunAborted, FileNotFoundError, neo4j.exceptions.DriverError) as failure:
        print(f"eval qa stopped: {failure}", file=sys.stderr)
        return 1


def _latest_build_id() -> str:
    return (config.BUILD_DIR / "latest.txt").read_text().strip()


def eval_test3_command(args: argparse.Namespace) -> int:
    """Test 3: every name PHMSA's files write for an operator through `find_operator` against the true IDs, and the
    manufacturer draft against the reviewed table (pending while `manufacturers.csv` is still the draft). Writes
    docs/evaluation/test-3-names.md. Prints counts and scores, never a name."""
    from phmsa_kg.evaluation import test2, test3
    from phmsa_kg.mcp_server.graph_tools import GraphTools

    try:
        facts = test2.latest_facts()
        names = test3.names_of(facts.operators)
        uri, user, password = config.neo4j_settings()
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            tools = GraphTools(driver)
            build = tools.find_operator("probe").build_id
            if build != _latest_build_id():
                print(f"eval test3 stopped: Neo4j holds build {build}, the latest build is {_latest_build_id()}; "
                      "run make demo-db.", file=sys.stderr)
                return 1
            def lookup(name):
                return tools.find_operator(name).values

            operators = test3.operator_scores(names, lookup)
            variants = {rule: test3.operator_scores(found, lookup)
                        for rule, found in test3.name_variants(names).items()}
        reviewed = None
        if test3.REVIEWED_FILE.read_bytes() != test3.DRAFT_FILE.read_bytes():
            reviewed = test3.manufacturer_scores(test3.read_table(test3.DRAFT_FILE),
                                                 test3.read_table(test3.REVIEWED_FILE))
    except (FileNotFoundError, neo4j.exceptions.DriverError) as failure:
        print(f"eval test3 stopped: {failure}", file=sys.stderr)
        return 1
    test3.write_report(test3.REPORT_FILE, test3.render(operators, reviewed, build=build, variants=variants))
    print(f"Looked up {operators.names} names: {operators.answered} answered ({operators.correct} right), "
          f"{operators.ambiguous} ambiguous, {operators.not_found} not found. Precision {operators.precision:.3f}, "
          f"recall {operators.recall:.3f} (indexed spellings, a ceiling). Variants: "
          + ", ".join(f"{rule} {v.names} (precision {v.precision:.3f}, recall {v.recall:.3f})"
                      for rule, v in variants.items())
          + f". Manufacturers: {'scored' if reviewed else 'pending the review'}. "
          f"Report: {test3.REPORT_FILE}")
    return 0


def eval_test4_command(args: argparse.Namespace) -> int:
    """Test 4: the SHACL-AF rule and the OWL class `kg:SignificantIncident` (a small evaluator in code) against PHMSA's
    flag, over every incident of the latest build. Writes docs/evaluation/test-4-significance.md."""
    from phmsa_kg import ask
    from phmsa_kg.evaluation import test4

    try:
        graph = ask.latest_graph(names=["ontology", "phmsa-incidents", "derived", "answer-key"])
        result = test4.run(graph)
        text = test4.render(result, _latest_build_id())
    except (FileNotFoundError, KeyError, test4.UnsupportedConstruct) as failure:
        print(f"eval test4 stopped: {failure}", file=sys.stderr)
        return 1
    test4.write_report(test4.REPORT_FILE, text)
    print(f"{result.incidents} incidents: the rule agrees with PHMSA's flag on {result.rule.agree}, the OWL class on "
          f"{result.owl.agree}; they differ from each other on {result.owl_vs_rule_differ}. Report: "
          f"{test4.REPORT_FILE}")
    return 0


def _judged_briefs(path: Path) -> list:
    """The saved briefs and answers of test 7: a JSON list of {setup, id, kind, draft, ledger}."""
    from phmsa_kg.agents.brief import AnswerDraft, BriefDraft
    from phmsa_kg.agents.ledger import EvidenceLedger
    from phmsa_kg.evaluation.test7 import JudgedBrief

    saved = json.loads(Path(path).read_text())
    return [JudgedBrief(item["setup"], item["id"],
                        (AnswerDraft if item["kind"] == "answer" else BriefDraft).model_validate(item["draft"]),
                        EvidenceLedger.of(item["ledger"])) for item in saved]


def eval_test7_command(args: argparse.Namespace) -> int:
    """Test 7: the faithfulness judge. `--sheet` writes the 30-claim spot-check sheet from the cached verdicts (no
    call); otherwise judge every claim in one batch (purpose `judge`, under the spend guard; cached claims cost
    nothing), score each setup, compare with the maintainer's sheet when it is filled in, and write
    docs/evaluation/test-7-faithfulness.md. Prints counts and scores, never a claim."""
    from phmsa_kg.evaluation import test7
    from phmsa_kg.llm import calls
    from phmsa_kg.mcp_server.graph_tools import GraphTools
    from phmsa_kg.mcp_server.record_tools import RecordTools

    try:
        briefs = _judged_briefs(config.JUDGE_BRIEFS_FILE)
        uri, user, password = config.neo4j_settings()
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            records = RecordTools(GraphTools(driver))

            def describe(iri):
                try:
                    values = records.describe_record(iri).values
                except ValueError:
                    return None
                return values.get("properties") if values.get("found") else None

            if args.sheet:
                verdicts = test7.cached_verdicts(briefs, describe)
                claims = {c.custom_id: (c.setup, c.text, c.label, c.evidence_text) for c in test7.claims_of(briefs, describe)}
                rows = test7.write_sheet(config.JUDGE_SHEET_FILE, test7.sheet_rows(
                    claims, {k: v for k, (_, v) in verdicts.items()}))
                print(f"Wrote {rows} claims to {config.JUDGE_SHEET_FILE}: the maintainer column is for the "
                      "maintainer to fill in (the sheet holds claims, so git ignores it).")
                return 0
            client = calls.make_client()
            if not client.auth_headers:
                print("eval test7 stopped: no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or "
                      ".env).", file=sys.stderr)
                return 1
            verdicts = test7.judge(client, briefs, describe)
            total = len(test7.claims_of(briefs, describe))
        checked = None
        if config.JUDGE_SHEET_FILE.exists():
            checked = test7.agreement({k: v for k, (_, v) in verdicts.items()},
                                      test7.read_sheet(config.JUDGE_SHEET_FILE))
    except (FileNotFoundError, test7.BadVerdict, test7.SheetHasChecks, neo4j.exceptions.DriverError) as failure:
        print(f"eval test7 stopped: {failure}", file=sys.stderr)
        return 1
    scores = test7.faithfulness(verdicts)
    test7.write_report(test7.REPORT_FILE, test7.render(scores, checked, unjudged=total - len(verdicts)))
    for setup, score in scores.items():
        print(f"{setup}: {score.supported} of {score.claims} claims supported ({100 * score.share:.1f}%), "
              f"{score.partly} partly, {score.unsupported} unsupported")
    return 0


def extract_orders_command() -> int:
    """Run one batch that reads the sampled final orders (purpose `order-outcomes`, under the spend guard). The
    count-only privacy check runs on the texts first, and a text with an unreviewed name candidate is never sent.
    Prints counts, never a quote."""
    from phmsa_kg.extract import labels, orders
    from phmsa_kg.llm import calls, spend

    cases, texts = labels.sample_cases(), labels.read_texts()
    if not texts:
        print("No sampled order texts in the snapshot.", file=sys.stderr)
        return 1
    try:
        review = config.PRIVATE_DIR / f"name-review-{load_snapshot(config.DATA_DIR).tag}.csv"
    except FileNotFoundError:
        review = Path("")
    keeps = read_keeps(review) if review.is_file() else set()
    counts = privacy_counts(orders.privacy_records(texts), keeps)
    if any(counts.values()):
        print("Not sent: the order texts hold " + ", ".join(f"{count} {name}" for name, count in counts.items()
                                                            if count) + " (counts only).", file=sys.stderr)
        return 1
    client = calls.make_client()
    if not client.auth_headers:
        print("No Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env): nothing was sent.",
              file=sys.stderr)
        return 1
    try:
        run = orders.extract(client, cases, texts)
    except (spend.BudgetExceeded, spend.UnknownPurpose) as stop:
        print(f"extract orders stopped: {stop}", file=sys.stderr)
        return 1
    kept = sum(len(found) for found in run.kept.values())
    dropped = sum(len(found) for found in run.dropped.values())
    print(f"Read {len(run.kept)} orders: {kept} outcomes kept, {dropped} dropped, {len(run.missing)} orders without "
          f"a usable reply, {run.name_candidates} kept quotes the name finder flags (counts only).")
    return 0


def extract_narratives_command(args: argparse.Namespace) -> int:
    """Run one batch that reads the pilot's narratives (`--pilot`, purpose `narrative-pilot`) or all of them (`--all`,
    purpose `narrative-all`, only once the read-all decision says so), under the spend guard. The count-only privacy
    check runs on the texts first, and a text with an unreviewed name candidate is never sent. Prints counts, never a
    quote."""
    from phmsa_kg.evaluation import test2
    from phmsa_kg.extract import narratives
    from phmsa_kg.facts import findings
    from phmsa_kg.ingest.narratives import UnscrubbedSnapshot
    from phmsa_kg.llm import calls, spend

    if args.all and findings.read_all_decided() is None:
        print(f"extract narratives --all stopped: {config.NARRATIVE_DECISION_FILE} doesn't say read all (it comes "
              "from the filled hand-check sheet: phmsa-kg eval test2).", file=sys.stderr)
        return 1
    try:
        if args.all:
            texts = narratives.texts_for()
        else:
            try:
                wanted = narratives.pilot_iris()
            except FileNotFoundError:  # the sample is chosen from the latest build, with no model output
                facts = test2.latest_facts()
                wanted = narratives.pilot_sample(facts, narratives.texts_for())
                narratives.write_pilot_sample(config.PILOT_SAMPLE_FILE, wanted)
                print(f"Wrote the pilot sample: {len(wanted)} incident IRIs to {config.PILOT_SAMPLE_FILE}.")
            texts = narratives.texts_for(wanted)
    except (UnscrubbedSnapshot, FileNotFoundError) as failure:
        print(f"extract narratives stopped: {failure}", file=sys.stderr)
        return 1
    if not texts:
        print("No narratives to read.", file=sys.stderr)
        return 1
    try:
        review = config.PRIVATE_DIR / f"name-review-{load_snapshot(config.DATA_DIR).tag}.csv"
    except FileNotFoundError:
        review = Path("")
    keeps = read_keeps(review) if review.is_file() else set()
    counts = privacy_counts(narratives.privacy_records(texts), keeps)
    if any(counts.values()):
        print("Not sent: the narratives hold " + ", ".join(f"{count} {name}" for name, count in counts.items()
                                                          if count) + " (counts only).", file=sys.stderr)
        return 1
    client = calls.make_client()
    if not client.auth_headers:
        print("No Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env): nothing was sent.",
              file=sys.stderr)
        return 1
    purpose = narratives.PURPOSE_ALL if args.all else narratives.PURPOSE_PILOT
    try:
        run = narratives.extract(client, sorted(texts), texts, purpose=purpose)
    except (spend.BudgetExceeded, spend.UnknownPurpose) as stop:
        print(f"extract narratives stopped: {stop}", file=sys.stderr)
        return 1
    kept = sum(len(found.findings) for found in run.kept.values())
    dropped = sum(len(found) for found in run.dropped.values())
    print(f"Read {len(run.kept)} narratives: {kept} findings kept, {dropped} dropped, {run.reasked} re-asked about the "
          f"shapes, {len(run.missing)} narratives without a usable reply, {run.name_candidates} kept quotes the name "
          "finder flags (counts only).")
    return 0


def eval_test2_command(args: argparse.Namespace) -> int:
    """Test 2: `--sheet` writes the hand-check sheet from the pilot's cached readings; otherwise score the readings
    against PHMSA's coded causes, take the decision from the filled sheet when there is one (writing
    data/narrative-decision.json), and write docs/evaluation/test-2-narratives.md. Prints counts and scores, never a
    quote."""
    from phmsa_kg.evaluation import test2
    from phmsa_kg.extract import narratives
    from phmsa_kg.llm.trace import new_run_id

    try:
        iris = narratives.pilot_iris()
        extraction = narratives.cached_readings(iris, narratives.texts_for(iris))
        if args.sheet:
            rows = test2.write_sheet(config.FINDINGS_CHECK_FILE, test2.sheet_rows(extraction.kept))
            print(f"Wrote {rows} findings to {config.FINDINGS_CHECK_FILE}: the correct and note columns are for the "
                  "maintainer to fill in (the sheet holds quotes, so git ignores it).")
            return 0
        decision = None
        if test2.any_checked(config.FINDINGS_CHECK_FILE):
            decision = test2.decide(test2.read_checks(config.FINDINGS_CHECK_FILE, extraction.kept))
            runs = sorted(set(extraction.batch_run.values()))
            test2.write_decision(config.NARRATIVE_DECISION_FILE, decision, run=new_run_id(),
                                 batch_run=runs[-1] if runs else "unknown",
                                 sheet_sha256=test2.sheet_checksum(config.FINDINGS_CHECK_FILE), replace=args.replace)
        result = test2.run(extraction, test2.coded_categories(iris), len(iris), decision)
    except (test2.SheetHasChecks, test2.SheetIncomplete, test2.SheetStale, test2.DecisionExists, test2.BadCheck,
            FileNotFoundError) as failure:
        print(f"eval test2 stopped: {failure}", file=sys.stderr)
        return 1
    test2.write_report(test2.REPORT_FILE, result)
    stats = result.stats
    print(f"Read {stats.narratives} of {result.narratives} pilot narratives: {stats.with_findings} with a finding, "
          f"{stats.with_signal} with a planner signal. Report: {test2.REPORT_FILE}")
    for name, score in result.scores.items():
        print(f"{name}: precision {score.precision:.2f}, recall {score.recall:.2f}, F1 {score.f1:.2f} "
              f"({score.support} coded)")
    if decision is not None:
        print(f"Hand check: {decision.correct} of {decision.checked} correct ({100 * decision.share:.1f}%): "
              f"{'read all' if decision.read_all else 'stop'}. Written to {config.NARRATIVE_DECISION_FILE}.")
    return 0


def eval_test5_command(args: argparse.Namespace) -> int:
    """Test 5: `--sheet` writes the blank hand-label sheet; otherwise score the model's cached readings of the orders
    against the labels and write docs/evaluation/test-5-final-orders.md. Prints counts and scores, never a quote."""
    from phmsa_kg.evaluation import test5
    from phmsa_kg.extract import labels, orders

    try:
        cases = labels.sample_cases()
        if args.sheet:
            rows = test5.write_sheet(config.ORDER_LABELS_FILE, cases)
            print(f"Wrote {rows} rows to {config.ORDER_LABELS_FILE}: the outcome and where columns are for the "
                  "maintainer to fill in.")
            return 0
        texts = labels.read_texts()

        def predicted_by(readings: orders.Extraction) -> dict[str, str]:
            return {o.alleged_violation: o.outcome for kept in readings.kept.values() for o in kept}

        run = orders.cached_readings(cases, texts)
        result = test5.run(labels.read_labels(), predicted_by(run), cases=cases,
                           dropped=sum(len(found) for found in run.dropped.values()),
                           quote_checked=run.quotes_checked, missing=len(run.missing),
                           name_candidates=run.name_candidates,
                           tried={version: predicted_by(orders.cached_readings(cases, texts, version))
                                  for version in orders.TRIED_VERSIONS})
    except (test5.SheetHasLabels, labels.BadLabel, FileNotFoundError) as failure:
        print(f"eval test5 stopped: {failure}", file=sys.stderr)
        return 1
    test5.write_report(test5.REPORT_FILE, result)
    print(f"Labeled {result.labeled} of {result.total} alleged violations; the model's checked outcomes cover "
          f"{result.predicted}. Report: {test5.REPORT_FILE}")
    for name, score in result.scores.items():
        print(f"{name}: precision {score.precision:.2f}, recall {score.recall:.2f}, F1 {score.f1:.2f} "
              f"({score.support} labeled)")
    return 0


def rank_command(args: argparse.Namespace) -> int:
    """Print the top units in a state and system, and with --save keep every scored unit's assessment in Neo4j."""
    try:
        facts = load_facts()
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make build first.", file=sys.stderr)
        return 1
    try:
        weights, prior = read_model()
    except FileNotFoundError:
        print(f"No {BACKTEST_FILE} in the latest build: run phmsa-kg backtest first.", file=sys.stderr)
        return 1
    top = rank(facts, args.state, args.system, args.as_of, args.k, weights, prior)
    print(f"{MODEL_VERSION} (prior {prior:g}), {args.system} units in {args.state} as of {args.as_of}")
    print_table([{"rank": row["rank"], "operator": row["operator"], "operator_id": row["operator_id"],
                  "miles": f"{row['miles']:,.0f}", "sig": row["sig_count"], "sig/1000mi-yr": f"{row['sig_rate']:.2f}",
                  "enforcement": f"{row['enforcement_rate']:.2f}", "score": f"{row['score']:.2f}",
                  "top factors": ", ".join(row["top_factors"])} for row in top.to_dict("records")])
    if args.save:
        rows = assessments(facts, args.as_of, weights, prior)
        uri, user, password = config.neo4j_settings()
        try:
            with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
                saved = save_assessments(driver, rows)
        except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
            print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make build.",
                  file=sys.stderr)
            return 1
        print(f"Saved {saved:,} of {len(rows):,} risk assessments to Neo4j ({MODEL_VERSION}, as of {args.as_of})")
    return 0


def lookups_command(args: argparse.Namespace) -> int:
    """`lookups manufacturers --draft` writes the draft manufacturer table from the incident files' spellings."""
    if not args.draft:
        print("lookups manufacturers needs --draft: the table is a draft the maintainer reviews at release",
              file=sys.stderr)
        return 1
    rows = draft_lookup(incident_spellings())
    write_lookup(config.MANUFACTURER_LOOKUP, rows)
    names = {name for _, name in rows if name}
    print(f"Wrote {len(rows):,} spellings, merged to {len(names):,} manufacturers → {config.MANUFACTURER_LOOKUP}")
    return 0


def cq4_command(args: argparse.Namespace) -> int:
    """Print incident rates by installation decade for a system and, if given, a state. The table is answered from
    Neo4j with Cypher; the lines below it say how many of the line-pipe incidents have an installation year, and what
    that year describes."""
    try:
        facts = load_facts()
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make build first.", file=sys.stderr)
        return 1
    uri, user, password = config.neo4j_settings()
    try:
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            if not holds_latest_build(driver):
                return 1
            if args.by == "manufacturer":
                rows = ask_neo4j_cq4_manufacturer(driver, args.system, args.state)
            else:
                rows = (ask_neo4j_cq4_material(driver, args.system) if args.by == "material"
                        else ask_neo4j_cq4(driver, args.system, args.state))
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make build.",
              file=sys.stderr)
        return 1
    if args.by == "manufacturer":
        print_table([{"manufacturer": row["manufacturer"], "incidents": row["incidents"],
                      "share": f"{row['share']:.1%}"} for row in rows[:TOP_MANUFACTURERS]])
        named = sum(row["incidents"] for row in rows)
        total = len(_line_pipe(facts, args.system, args.state, FIRST_YEAR, LATEST_YEAR))
        print(f"{named:,} of {total:,} line-pipe incidents name a manufacturer; the table shows the top "
              f"{min(len(rows), TOP_MANUFACTURERS)} of {len(rows):,}")
        print("Note: counts and shares only, with no rates: the annual reports give no miles by manufacturer")
        return 0
    key = "material" if args.by == "material" else "decade"
    no_rate = {"plastic"} if args.by == "material" and args.system == "hl" else set()  # the hl form has no plastic
    print_table([{key: row[key], "incidents": row["incidents"], "mile_years": f"{row['mile_years']:,.0f}",
                  "rate": "n/a" if row["rate"] is None or row[key] in no_rate else f"{row['rate']:.3f}"}
                 for row in rows])
    if args.by == "material":
        if no_rate:
            print("Note: the hazardous liquid incident form has no plastic value, so plastic has miles but no "
                  "incidents and no rate")
        print(MATERIAL_CAVEAT)
        return 0
    known, total = decade_coverage(facts, args.system, args.state)
    print(f"{known:,} of {total:,} line-pipe incidents have an installation year")
    print("Note: the year is when the item involved was installed, often a valve, fitting or other equipment and not "
          "the pipe, so read newer decades with care")
    return 0


def communities_command(args: argparse.Namespace) -> int:
    """Print the communities of operators with similar failure causes, and with --save keep them in Neo4j."""
    uri, user, password = config.neo4j_settings()
    try:
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            if not holds_latest_build(driver):
                return 1
            communities = operator_communities(driver, args.system, args.as_of)
            saved = save_communities(driver, communities, args.system, args.as_of) if args.save else None
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make build.",
              file=sys.stderr)
        return 1
    print(f"CQ5: which companies share failure-cause patterns?  [{args.system}, incidents up to {args.as_of}, "
          f"operators with at least {MIN_INCIDENTS} incidents]")
    if not communities.profiled:
        print(f"No operator has {MIN_INCIDENTS} incidents of this system up to {args.as_of}: is Neo4j loaded? "
              "Run make build.")
    for community in communities:
        print(f"\nCommunity {community['community']}: {community['size']} operators")
        print("  top causes: " + ", ".join(f"{t['cause']} {t['share']:.0%}" for t in community["top_causes"]))
        print("  most incidents: " + "; ".join(f"{m['name']} ({m['incidents']})" for m in community["leaders"]))
    print(f"\n{len(communities)} communities; {communities.unclustered} of {communities.profiled} profiled operators "
          "are in no community")
    if saved is not None:
        print(f"Saved {len(communities)} communities and {saved:,} operator links to Neo4j (as of {args.as_of})")
    return 0


def central_rules_command(args: argparse.Namespace) -> int:
    """Print the most central rule sections, and name the sections that were left out of the ranking."""
    uri, user, password = config.neo4j_settings()
    try:
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            if not holds_latest_build(driver):
                return 1
            result = central_rules(driver, args.part, args.k)
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make build.",
              file=sys.stderr)
        return 1
    print(f"The {args.k} most central rule sections by PageRank over their cross-references"
          + (f", in Part {args.part}" if args.part else ""))
    print_table([{"rank": rank, "section": f"§{rule['number']}", "title": rule["title"], "score": f"{rule['score']:.3f}",
                  "citations": rule["citations"]} for rank, rule in enumerate(result["rules"], start=1)])
    if result["left_out"]:
        print("Left out of the ranking, because they incorporate documents by reference and many sections "
              "refer to them: " + ", ".join(f"§{s['number']} (referred to by {s['referenced_by']} sections)"
                                             for s in result["left_out"]))
    return 0


def lookalike_names(lookalikes: list[dict]) -> str:
    return "; ".join(f"{row['name']} ({row['operator_id']}) {row['similarity']:.3f}" for row in lookalikes)


def lookalikes_command(args: argparse.Namespace) -> int:
    """Print the companies most like one company, or the check on the look-alikes of companies that later received
    large penalties; with --save, keep every company's look-alikes in Neo4j."""
    as_of = args.as_of or (AS_OF_PENALTIES if args.penalized else AS_OF_LATEST)
    uri, user, password = config.neo4j_settings()
    try:
        with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
            if not holds_latest_build(driver):
                return 1
            if args.save:
                saved = save_similarities(driver, similarities(driver, as_of, args.k), as_of)
            elif args.penalized:
                result = penalty_lookalikes(driver, as_of, args.k)
                by_seed = [penalty_lookalikes(driver, as_of, args.k, seed) for seed in range(1, (args.seeds or 0) + 1)]
            else:
                found = similar_operators(driver, args.operator, args.k, as_of)
    except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
        print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make build.",
              file=sys.stderr)
        return 1
    basis = f"incidents and cases up to {as_of}, companies with at least {MIN_INCIDENTS} incidents or {MIN_CASES} cases"
    if args.save:
        print(f"Saved {saved:,} look-alike links, each company's {args.k} most similar, to Neo4j (as of {as_of})")
        return 0
    if args.operator is not None:
        print(f"CQ6: which companies look most like operator {args.operator}?  [{basis}]")
        if not found:
            print(f"Operator {args.operator} has no profile up to {as_of}: it has fewer than {MIN_INCIDENTS} incidents "
                  f"and {MIN_CASES} cases, or is not in the graph. Is Neo4j loaded? Run make build.")
            return 0
        print_table([{"rank": rank, "operator_id": row["operator_id"], "name": row["name"],
                      "similarity": f"{row['similarity']:.3f}"} for rank, row in enumerate(found, start=1)])
        return 0
    print(f"CQ6: which companies look like those that later received large penalties?  [{basis}]")
    if result["threshold"] is None or not result["embedded"]:
        print(f"No penalty was assessed up to {as_of}, or no company has a profile: is Neo4j loaded? Run make build.")
        return 0
    print(f"A large penalty is an assessed penalty of at least ${result['threshold']:,.0f}, the "
          f"{round(PENALTY_PERCENTILE * 100)}th percentile of the penalties above $0 known by {as_of}: assessed in "
          f"cases opened up to then whose final order (or closing) was dated by then.")
    print(f"{len(result['targets'])} of {result['embedded']} companies were assessed one in a case opened later. "
          f"Their {args.k} most similar companies that weren't:")
    for target in result["targets"]:
        print(f"\n{target['name']} ({target['operator_id']})\n  " + lookalike_names(target["lookalikes"]))
    if result["hit_rate"] is None:
        print(f"\nNo company was assessed a large penalty after {as_of}, so there are no look-alikes to check.")
        return 0
    print(f"\nlook-alikes later penalized: {result['hits']} of {result['listed']} ({result['hit_rate']:.0%}), against "
          f"{result['base_hits']} of {result['others']} other companies ({result['base_rate']:.0%})")
    if by_seed:
        rates = [run["hit_rate"] for run in by_seed]
        print(f"Over the FastRP seeds 1 to {args.seeds}: look-alikes later penalized min {min(rates):.0%}, mean "
              f"{statistics.fmean(rates):.0%}, max {max(rates):.0%}, against {result['base_rate']:.0%} of other "
              "companies (the targets and that base rate don't depend on the seed)")
    return 0


AGENT_PACKAGES = ("anthropic", "mcp")


def _run_agent(work, render, folder: str, judged: str | None = None) -> int:
    """Run an agent (`work(ledger)` gives its coroutine), print what `render(result, ledger)` gives, and save the
    result with its ledger under the build's `folder`. One line on stderr when it fails."""
    import asyncio

    import anthropic
    from mcp.shared.exceptions import MCPError

    from phmsa_kg.agents import single
    from phmsa_kg.agents.ledger import EvidenceLedger
    from phmsa_kg.llm import pricing, spend

    ledger = EvidenceLedger()
    before = spend.spent()
    try:
        result = asyncio.run(work(ledger))
    except (spend.BudgetExceeded, single.AgentFailed, anthropic.AnthropicError, pricing.UnknownModel) as failure:
        print(failure, file=sys.stderr)
        return 1
    except (MCPError, OSError, BaseExceptionGroup) as exc:
        print(f"The domain MCP server didn't answer ({exc}). Check that `phmsa-kg mcp serve` starts, and that Neo4j "
              "is up (make up) and loaded (make build).", file=sys.stderr)
        return 1
    print(render(result, ledger))
    saved = config.BUILD_DIR / result.build_id / folder / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text(json.dumps({folder[:-1]: result.model_dump(), "ledger": [item.model_dump()
                                                                             for item in ledger.items]}, indent=2) + "\n")
    print(f"Saved it and its ledger → {saved}")
    if judged:  # the setup that wrote it, for test 7
        from phmsa_kg.evaluation import test7

        held = test7.save_judged(config.JUDGE_BRIEFS_FILE, test7.judged_entry(
            judged, f"{saved.stem}-{judged}", result, [item.model_dump() for item in ledger.items]))
        print(f"Added it for test 7 → {config.JUDGE_BRIEFS_FILE} ({held} held)")
    print(f"Saved in Neo4j as {result.investigation}" if result.investigation
          else "Not saved in Neo4j as an investigation (see the warning above).")
    print(f"Cost of this run: ${spend.spent() - before:.4f}; spent so far: ${spend.spent():.2f} "
          f"of the ${spend.STOP_AT:.0f} stop")
    for claim in result.removed_claims:
        print(f"Removed (failed the citation check): {claim}", file=sys.stderr)
    return 0


def brief_command(args: argparse.Namespace) -> int:
    """Have the agent write a brief for a state and system over the domain MCP server, print it, and save it with
    its ledger."""
    try:
        from phmsa_kg.agents import single
        from phmsa_kg.agents.brief import render_markdown
    except ModuleNotFoundError as missing:
        if missing.name not in AGENT_PACKAGES:
            raise
        print("The brief needs the anthropic and mcp packages: pip install -e '.[agents]'", file=sys.stderr)
        return 1
    question = single.default_question(args.state, args.system)
    work: Any
    if args.setup == "single":
        work = lambda ledger: single.run_brief(question, args.state, args.system, ledger=ledger)
    else:
        from phmsa_kg.agents import orchestrator
        work = lambda ledger: orchestrator.run_investigation(
            question, state=args.state, system=args.system, ledger=ledger)
    return _run_agent(work, render_markdown, "briefs", judged=args.setup if args.judge else None)


def investigate_command(args: argparse.Namespace) -> int:
    """Have the agent answer any question over the domain MCP server, print the answer, and save it with its
    ledger."""
    try:
        from phmsa_kg.agents import single
        from phmsa_kg.agents.brief import render_answer_markdown
    except ModuleNotFoundError as missing:
        if missing.name not in AGENT_PACKAGES:
            raise
        print("The agent needs the anthropic and mcp packages: pip install -e '.[agents]'", file=sys.stderr)
        return 1
    work: Any
    if args.setup == "single":
        work = lambda ledger: single.answer(args.question, args.as_of, ledger=ledger)
    else:
        from phmsa_kg.agents import orchestrator
        work = lambda ledger: orchestrator.run_investigation(
            args.question, as_of=args.as_of, ledger=ledger)
    return _run_agent(work, render_answer_markdown, "answers")


COSTS_FILE = config.ROOT / "docs" / "evaluation" / "costs.md"


def costs_command(write: bool) -> int:
    from phmsa_kg.llm import costs, spend

    report = costs.cost_report(spend.USAGE_LOG, config.cache_dir() / "traces")
    print(report)
    if write:
        COSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        COSTS_FILE.write_text(report)
        print(f"Wrote {COSTS_FILE}")
    return 0


def mcp_serve_command() -> int:
    """Serve the domain tools over stdio, for an MCP client that starts this command. Nothing but the protocol goes to
    stdout, and no port is opened."""
    try:
        from phmsa_kg.mcp_server.server import main as serve
    except ModuleNotFoundError as missing:
        if missing.name not in ("mcp", "anyio"):
            raise
        print("The MCP server needs the mcp package: pip install -e '.[agents]'", file=sys.stderr)
        return 1
    serve()
    return 0


APP_FILE = config.ROOT / "src" / "phmsa_kg" / "app" / "planner.py"


def app_command_line() -> list[str]:
    """The planner app's Streamlit command: it listens on 127.0.0.1:8501 only, opens no browser and sends no usage
    statistics."""
    return [sys.executable, "-m", "streamlit", "run", str(APP_FILE), "--server.address", "127.0.0.1",
            "--server.port", "8501", "--server.headless", "true", "--browser.gatherUsageStats", "false"]


def app_command() -> int:
    """Serve the planner app at http://127.0.0.1:8501 until it is stopped."""
    import subprocess

    try:
        import streamlit  # noqa: F401
    except ModuleNotFoundError:
        print("The app needs streamlit: pip install -e '.[app]'", file=sys.stderr)
        return 1
    print("The planner app: http://127.0.0.1:8501 (Ctrl-C stops it)")
    try:
        return subprocess.call(app_command_line(), cwd=config.ROOT)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="phmsa-kg")
    commands = parser.add_subparsers(dest="command", required=True)
    builds = argparse.ArgumentParser(add_help=False)
    builds.add_argument("--no-neo4j", action="store_true", help="build the RDF graph only")
    build = commands.add_parser("build", parents=[builds], help="build the slice, or every operator, and load Neo4j")
    build.add_argument("--all", action="store_true", help="build every operator, not just the slice's four")
    links = commands.add_parser("links", help="the join-rate baselines")
    links.add_argument("action", choices=["accept"], help="write the latest (or --build) build's rates as baselines")
    links.add_argument("--build", help="a build ID in data/build (default: the latest)")
    links.add_argument("--note", required=True, help="why these rates are accepted")
    commands.add_parser("slice", parents=[builds], help="build the first slice and load it (build without --all)")
    question = commands.add_parser("ask", help="answer a competency question")
    question.add_argument("cq", choices=sorted(QUESTIONS))
    question.add_argument("--incident", type=incident_id, default="hl/20100181",
                          help="for cq2: system/report number")
    question.add_argument("--store", choices=["rdf", "neo4j", "graphdb"], default="rdf")
    question.add_argument("--system", choices=["hl", "gt"], help="for cq4 (required): hazardous liquid or gas transmission")
    question.add_argument("--state", type=str.upper, help="for cq4: two-letter state, like TX (default: national)")
    question.add_argument("--by", choices=sorted(CQ4_BY), default="decade",
                          help="for cq4: group the rates by installation decade (default) or by material "
                               "(national: the material miles have no state), or count the incidents by manufacturer")
    lookups = commands.add_parser("lookups", help="maintainer tools for the lookup tables")
    lookups.add_argument("table", choices=["manufacturers"])
    lookups.add_argument("--draft", action="store_true",
                         help="write the draft table from the incident files' spellings (data/lookups)")
    backtest = commands.add_parser("backtest", help="run test 1, the risk-ranking backtest")
    backtest.add_argument("--report", action="store_true",
                          help="also write docs/evaluation/test-1-backtest.md (it names the build, so it is committed "
                               "only on purpose)")
    commands.add_parser("prune", help="delete the builds in data/build that nothing keeps (the latest, keep.txt and "
                                      "benchmark/qa/gold.json keep one)")
    evaluate = commands.add_parser("eval", help="the project's tests of its own answers")
    evaluation = evaluate.add_subparsers(dest="test", required=True)
    evaluation.add_parser("test3", help="test 3: operator name lookups against the true IDs, and the manufacturer "
                                        "draft against the reviewed table")
    evaluation.add_parser("test4", help="test 4: the SHACL-AF rule and the OWL class kg:SignificantIncident against "
                                        "PHMSA's flag, over every incident")
    judge_test = evaluation.add_parser("test7", help="test 7: judge whether each claim is supported by the evidence "
                                                     "it cites (one batch, purpose judge)")
    judge_test.add_argument("--sheet", action="store_true",
                            help="write the 30-claim spot-check sheet benchmark/judge/spot-check.csv from the cached "
                                 "verdicts (refused when it already holds the maintainer's verdicts)")
    sheet_test = evaluation.add_parser("test5", help="test 5: score the model's readings of the sampled final orders "
                                                     "against the maintainer's hand labels")
    sheet_test.add_argument("--sheet", action="store_true",
                            help="write the blank hand-label sheet benchmark/final-orders/labels.csv (refused when it "
                                 "already holds labels)")
    narrative_test = evaluation.add_parser("test2", help="test 2: score the model's readings of the pilot narratives "
                                                         "against PHMSA's coded causes, and decide whether to read all")
    narrative_test.add_argument("--sheet", action="store_true",
                                help="write the hand-check sheet benchmark/narratives/findings-check.csv (refused "
                                     "when it already holds checks)")
    narrative_test.add_argument("--replace", action="store_true",
                                help="overwrite an existing data/narrative-decision.json")
    qa_test = evaluation.add_parser("qa", help="test 6: answer the 80 questions with a setup and score them against "
                                               "gold answers pinned to one build")
    qa_test.add_argument("--setup", choices=["vector", "hybrid", "single", "multi"], default="vector")
    qa_test.add_argument("--subset", choices=["dev", "full"], default="dev",
                         help="dev: 16 questions, two for each CQ (default); full: all 80")
    qa_test.add_argument("--pin", action="store_true",
                         help="run every gold query and write benchmark/qa/gold.json for the build in Neo4j, then "
                              "list the questions whose gold changed")
    qa_test.add_argument("--draft", action="store_true", help="draft questions.jsonl from the gold query templates")
    extracting = commands.add_parser("extract", help="the optional LLM layer (needs an API key)")
    reads = extracting.add_subparsers(dest="what", required=True)
    reads.add_parser("orders", help="read the sampled final orders in one batch (about $0.02; the outcomes are scored "
                                    "in test 5 and never enter the graph)")
    narrative_read = reads.add_parser("narratives", help="read the narratives in one batch: the 200-narrative pilot, "
                                                         "or all of them once the read-all decision is made")
    which = narrative_read.add_mutually_exclusive_group(required=True)
    which.add_argument("--pilot", action="store_true", help="the 200 sampled narratives (under $0.05)")
    which.add_argument("--all", action="store_true",
                       help="every narrative (about $1 to $1.70), only when data/narrative-decision.json says read all")
    ranking = commands.add_parser("rank", help="rank the scored units in a state and system")
    ranking.add_argument("--state", type=str.upper, required=True, help="two-letter state, like TX")
    ranking.add_argument("--system", choices=SCORED_SYSTEMS, required=True)
    ranking.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 8, 31), help="default: 2026-08-31")
    ranking.add_argument("-k", type=int, default=10, help="how many units to print (default: 10)")
    ranking.add_argument("--save", action="store_true",
                         help="also save every scored state and system as of that date to Neo4j")
    grouping = commands.add_parser("communities", help="group the operators whose incidents have similar causes (CQ5)")
    grouping.add_argument("--system", choices=["hl", "gt"], required=True)
    grouping.add_argument("--as-of", type=date.fromisoformat, default=AS_OF_LATEST, help="default: 2026-08-31")
    grouping.add_argument("--save", action="store_true", help="also save the communities to Neo4j")
    centrality = commands.add_parser("central-rules", help="rank the rule sections by how central they are")
    centrality.add_argument("--part", type=int, choices=[191, 192, 195], help="only this part (default: all three)")
    centrality.add_argument("-k", type=positive_int, default=10, help="how many sections to print (default: 10)")
    similar = commands.add_parser(
        "lookalikes", help="find the companies most like one another, or like those that later received large "
                           "penalties (CQ6)",
        description="Companies are compared by the FastRP embedding of their failure-cause and violation-category "
                    "profiles. The results repeat exactly on one loaded database; FastRP draws its random vectors "
                    "from Neo4j's node IDs, so after a rebuild the similarity scores, and the order of near-ties, "
                    "can shift slightly.")
    what = similar.add_mutually_exclusive_group(required=True)
    what.add_argument("--operator", type=int, help="the operator ID to find the most similar companies to")
    what.add_argument("--penalized", action="store_true",
                      help="the check: how often the look-alikes of companies that later received large penalties "
                           "were penalized too")
    what.add_argument("--save", action="store_true", help="save every company's look-alikes to Neo4j (SIMILAR_TO)")
    similar.add_argument("--as-of", type=date.fromisoformat,
                         help="use what was dated up to this day (default: 2026-08-31, or 2021-12-31 for --penalized)")
    similar.add_argument("-k", type=positive_int, default=5, help="look-alikes for each company (default: 5)")
    similar.add_argument("--seeds", type=int, metavar="N",
                         help="with --penalized: also run FastRP with seeds 1 to N and print the minimum, mean and "
                              "maximum of the share of look-alikes later penalized")
    briefing = commands.add_parser("brief", help="have an agent write a cited inspection brief for a state and system")
    briefing.add_argument("--state", type=str.upper, required=True, help="two-letter state, like TX")
    briefing.add_argument("--system", choices=SCORED_SYSTEMS, required=True)
    briefing.add_argument("--setup", choices=("single", "multi"), default="multi",
                          help="one agent, or a supervisor with three specialists (default: multi)")
    briefing.add_argument("--judge", action="store_true",
                          help="also add the brief, its setup and its ledger to benchmark/judge/briefs.json, which "
                               "eval test7 judges")
    investigating = commands.add_parser("investigate", help="have an agent answer any question, with cited evidence")
    investigating.add_argument("question")
    investigating.add_argument("--as-of", type=date.fromisoformat, default=None,
                               help="read the facts as of this day (default: 2026-08-31)")
    investigating.add_argument("--setup", choices=("single", "multi"), default="multi",
                               help="one agent, or a supervisor with three specialists (default: multi)")
    costing = commands.add_parser("costs", help="report what the model calls cost, from the shared usage log")
    costing.add_argument("--write", action="store_true", help="also write docs/evaluation/costs.md")
    checking = commands.add_parser("verify", help="check a build's answers against the raw files, independently")
    checking.add_argument("--build", help="a build ID in data/build (default: the latest)")
    embedding = commands.add_parser("embed", help="the local embedding model")
    embedding.add_subparsers(dest="step", required=True).add_parser(
        "fetch-model", help="download the model into the cache folder (the only command that downloads anything)")
    commands.add_parser("app", help="serve the planner app at http://127.0.0.1:8501 (needs the app extra)")
    serving = commands.add_parser("mcp", help="the MCP servers a client starts")
    servers = serving.add_subparsers(dest="step", required=True)
    servers.add_parser("serve", help="serve the read-only graph tools over stdio (opens no port)")
    servers.add_parser("neo4j", help="run the official Neo4j MCP server, read-only, over stdio")
    servers.add_parser("graphdb", help="proxy GraphDB's /mcp endpoint to stdio, as the read-only user")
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
    scrub = steps.add_parser("scrub", parents=[tagged],
                             help="list name candidates for review, or remove the reviewed names and contact details")
    mode = scrub.add_mutually_exclusive_group(required=True)
    mode.add_argument("--find", action="store_true", help="write the candidates to private/name-review-TAG.csv")
    mode.add_argument("--apply", action="store_true",
                      help="replace the reviewed names, and every e-mail address and phone number, in place")
    steps.add_parser("release", parents=[tagged],
                     help="check the scrub, then write SHA256SUMS, snapshot.json and the zip to data/staging/TAG")
    steps.add_parser("install", parents=[tagged],
                     help="check data/staging/TAG, then copy its files over data/raw and its SHA256SUMS into data")
    steps.add_parser("check-privacy", help="count the e-mail addresses, phone numbers and unreviewed name candidates in "
                                           "the installed narratives and order texts (counts only)")
    steps.add_parser("fixtures", help="write the CI fixtures (operators 11169 and 31604) from the installed snapshot "
                                      "to tests/fixtures/data")
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        return run_snapshot(args)
    if args.command == "verify":
        return verify_command(args)
    if args.command == "backtest":
        return backtest_command(args.report)
    if args.command == "prune":
        return prune_command()
    if args.command == "eval":
        return {"test5": eval_test5_command, "test2": eval_test2_command, "test3": eval_test3_command,
                "test4": eval_test4_command, "test7": eval_test7_command}.get(args.test, eval_qa_command)(args)
    if args.command == "extract":
        return extract_narratives_command(args) if args.what == "narratives" else extract_orders_command()
    if args.command == "embed":
        return fetch_model_command()
    if args.command == "app":
        return app_command()
    if args.command == "mcp":
        if args.step in ("neo4j", "graphdb"):
            from phmsa_kg.mcp_server import launchers

            return launchers.mcp_neo4j_command() if args.step == "neo4j" else launchers.mcp_graphdb_command()
        return mcp_serve_command()
    if args.command == "rank":
        return rank_command(args)
    if args.command == "communities":
        return communities_command(args)
    if args.command == "central-rules":
        return central_rules_command(args)
    if args.command == "lookalikes":
        if args.seeds is not None and not (args.penalized and args.seeds >= 1):
            parser.error("--seeds N (at least 1) goes with --penalized")
        return lookalikes_command(args)
    if args.command == "lookups":
        return lookups_command(args)
    if args.command == "brief":
        return brief_command(args)
    if args.command == "investigate":
        return investigate_command(args)
    if args.command == "costs":
        return costs_command(args.write)

    if args.command == "links":
        latest = config.BUILD_DIR / "latest.txt"
        build_id = args.build or (latest.read_text().strip() if latest.exists() else "")
        if not build_id.startswith("all-"):  # only full builds are gated, so a slice's rates can't be the baseline
            print("Baselines come from a full build: run make build, or pass --build with an all-… build ID.",
                  file=sys.stderr)
            return 1
        if not (config.BUILD_DIR / build_id / "links.json").exists():
            print(f"No links.json in build {build_id}.", file=sys.stderr)
            return 1
        accept_links(config.BUILD_DIR / build_id, config.LINK_BASELINES, args.note)
        print(f"Baselines from {build_id} written to {config.LINK_BASELINES}")
        return 0

    if args.command in ("build", "slice"):
        try:
            result = build_slice(operators=None if getattr(args, "all", False) else config.SLICE_OPERATORS,
                                 load_neo4j=not args.no_neo4j, embedder="local")
        except (SnapshotMismatch, ContactDetailsPresent, UnscrubbedSnapshot) as failure:
            print(failure, file=sys.stderr)
            return 1
        except SignificanceMismatch as failure:
            print(f"{failure} The graphs weren't written (see build-report.md in the build folder). The incidents:",
                  file=sys.stderr)
            print("\n".join(failure.iris), file=sys.stderr)
            return 1
        except LinksBelowBaseline as failure:
            print(f"{failure} The graphs weren't written; the reports are in the build folder.", file=sys.stderr)
            return 1
        except GateFailed as failure:
            print(failure.report)
            return 1
        print(f"Build {result.build_id} → {result.out_dir}")
        print("  " + ", ".join(f"{k} {v:,}" if isinstance(v, int) else f"{k} {v}" for k, v in result.counts.items()))
        print("  SHACL gate: conforms")
        print(f"  {result.embeddings_message}")
        print(f"  Neo4j: {result.neo4j_message}")
        if result.graphdb_message:
            print(f"  {result.graphdb_message}")
        # The load was asked for and didn't happen: the build is on disk, but Neo4j isn't current.
        return 1 if not args.no_neo4j and result.neo4j_message.startswith(("failed:", "skipped:")) else 0

    if args.cq == "cq4" and args.system is None:
        parser.error("cq4 needs --system hl or --system gt")
    if args.cq == "cq4" and args.by == "material" and args.state:
        parser.error("cq4 --by material is national: the annual reports give material miles with no state")
    print(f"{args.cq.upper()}: {CQ4_BY[args.by] if args.cq == 'cq4' else QUESTIONS[args.cq]}" + (f"  [incident {args.incident}]" if args.cq == "cq2" else "")
          + (f"  [{args.system}, {args.state or 'national'}, by {args.by}, {FIRST_YEAR}-{LATEST_YEAR}]"
             if args.cq == "cq4" else ""))
    if args.cq == "cq4":  # only Cypher answers it, whatever --store says
        return cq4_command(args)
    if args.store == "graphdb":
        try:
            rows = ask_graphdb(args.cq, incident=args.incident if args.cq == "cq2" else None)
        except (OSError, GraphDBError) as exc:
            print(f"GraphDB didn't answer ({exc}). It needs secrets/graphdb.license and make up.", file=sys.stderr)
            return 1
        print_table(rows)
        return 0
    if args.store == "neo4j":
        if args.cq != "cq3":
            parser.error("only cq3 has a Cypher version in this slice")
        uri, user, password = config.neo4j_settings()
        try:
            with neo4j.GraphDatabase.driver(uri, auth=(user, password)) as driver:
                rows = ask_neo4j_cq3(driver)
        except (neo4j.exceptions.Neo4jError, neo4j.exceptions.DriverError, OSError) as exc:
            print(f"Neo4j didn't answer at {uri} ({exc}). Start it with make up, then load it with make build.",
                  file=sys.stderr)
            return 1
        print_table(rows)
        return 0
    try:
        graph = latest_graph(names=QUESTION_GRAPHS[args.cq])
    except FileNotFoundError:
        print(f"No build found in {config.BUILD_DIR}: run make build first.", file=sys.stderr)
        return 1
    print_table(ask(args.cq, graph, incident=args.incident if args.cq == "cq2" else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
