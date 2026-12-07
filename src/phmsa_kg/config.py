"""Paths, identifiers and settings shared by the whole package."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

BASE = "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/"
ONT = BASE + "ontology#"
ID = BASE + "id/"
GRAPH = BASE + "graph/"  # the named graphs a build writes

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
STAGING_DIR = DATA_DIR / "staging"
BUILD_DIR = DATA_DIR / "build"
GOLD_FILE = ROOT / "benchmark" / "qa" / "gold.json"  # the question set; names the builds its answers came from
LINK_BASELINES = DATA_DIR / "link-baselines.json"  # written by `phmsa-kg links accept`
PRIVATE_DIR = ROOT / "private"  # gitignored: the name review list lives here

# The first slice: Enbridge, Enterprise Crude, Buckeye and Mid-Valley (hazardous liquid only).
SLICE_OPERATORS: tuple[int, ...] = (11169, 30829, 1845, 12470)

# The snapshot sources a build reads. Each is checked against SHA256SUMS before the build starts.
BUILD_SOURCES: tuple[str, ...] = ("phmsa-incidents", "phmsa-enforcement", "phmsa-annual-reports", "ecfr",
                                 "ecfr-versions", "final-orders-sample")

_INCIDENT_DIR = RAW_DIR / "PHMSA_Pipeline_Safety_Flagged_Incidents"
INCIDENT_FILES: dict[str, tuple[Path, str]] = {  # file key: (workbook, sheet). The key is the `hl` or `gt` in incident IRIs.
    "hl": (_INCIDENT_DIR / "hl2010toPresent.xlsx", "hl2010toPresent"),
    "gt": (_INCIDENT_DIR / "gtggungs2010toPresent.xlsx", "gtggungs2010toPresent"),
}
MANUFACTURER_LOOKUP = ROOT / "data" / "lookups" / "manufacturers.csv"  # reviewed at release: Claude-drafted, maintainer-checked
ENFORCEMENT_FILE = RAW_DIR / "PHMSA Pipeline Enforcement Raw Data.txt"
ANNUAL_HL_DIR = RAW_DIR / "annual_hazardous_liquid_2010_present"
ANNUAL_GT_DIR = RAW_DIR / "annual_gas_transmission_gathering_2010_present"
ECFR_DIR = RAW_DIR / "ecfr_title49_parts_192_195_2026-10-01"
ECFR_191_FILE = RAW_DIR / "ecfr_title49_part_191_2026-10-01" / "part-191.xml"
ECFR_VERSIONS_DIR = RAW_DIR / "ecfr_title49_versions"  # part-NNN/DATE.xml: the part's wording from that date
FINAL_ORDERS_DIR = RAW_DIR / "final_orders_sample"  # the sampled orders as text, with manifest.csv
ORDER_LABELS_FILE = ROOT / "benchmark" / "final-orders" / "labels.csv"  # the maintainer's hand labels (Decision 4)
NARRATIVE_PROMPT = "narrative-v1"  # the narrative prompt's file name: its version in every cache key, trace and graph IRI
PILOT_SAMPLE_FILE = ROOT / "benchmark" / "narratives" / "pilot-sample.csv"  # the pilot's incident IRIs, nothing else
FINDINGS_CHECK_FILE = ROOT / "benchmark" / "narratives" / "findings-check.csv"  # the hand-check sheet (git ignores it)
NARRATIVE_DECISION_FILE = DATA_DIR / "narrative-decision.json"  # `read all` or `stop`, from the filled sheet (D40)
JUDGE_PROMPT = "faithfulness-judge-v2"  # test 7's judge prompt: its file name, and its version in every cache key
JUDGE_BRIEFS_FILE = ROOT / "benchmark" / "judge" / "briefs.json"  # the briefs and answers test 7 judges (Task 16 saves them)
JUDGE_SHEET_FILE = ROOT / "benchmark" / "judge" / "spot-check.csv"  # the maintainer's spot check (git ignores it)
TOC_FILE = RAW_DIR / "ecfr_title49_structure_2026-10-01" / "title-49-structure.json"


def part_xml(part: str) -> Path:
    """The current text of a part: Part 191 sits in its own folder, Parts 192 and 195 share one."""
    return ECFR_191_FILE if part == "191" else ECFR_DIR / f"part-{part}.xml"


def part_versions_file(part: str) -> Path:
    """The eCFR's list of the dated versions of a part."""
    return ECFR_191_FILE.parent / "versions-191.json" if part == "191" else ECFR_DIR / f"versions-{part}.json"


def cache_dir(root: Path | None = None) -> Path:
    """The LLM cache: usage log, traces, results and review files. `PHMSA_KG_CACHE_DIR` when set; otherwise the
    main checkout's `data/cache`, found through git's common directory so every worktree shares one; otherwise
    this checkout's own."""
    if os.environ.get("PHMSA_KG_CACHE_DIR"):
        return Path(os.environ["PHMSA_KG_CACHE_DIR"])
    here = root or ROOT
    try:
        common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=here, capture_output=True, text=True,
                                check=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return DATA_DIR / "cache"
    git_dir = (here / common).resolve()
    return git_dir.parent / "data" / "cache" if git_dir.name == ".git" else DATA_DIR / "cache"


def _dotenv_value(raw: str) -> str:
    quoted = re.match(r"""\s*(["'])(.*?)\1""", raw)
    if quoted:
        return quoted.group(2)  # matching quotes keep everything inside, `#` included
    return raw.strip().split(" #", 1)[0].rstrip()  # an unquoted value ends at ` #`


def _dotenv(path: Path) -> dict[str, str]:
    """The KEY=VALUE pairs of a `.env` file, read as Docker Compose reads it, except for escapes and `${VAR}`."""
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = re.sub(r"^export\s+", "", line.strip())
            if not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = _dotenv_value(value)
    return values


NEO4J_URI = "bolt://localhost:7687"  # fixed: the build clears this database, so it never follows NEO4J_URI


def neo4j_settings() -> tuple[str, str, str]:
    """URI, user and password for the project's local Neo4j. For the password, the environment wins over `.env`."""
    dotenv = _dotenv(ROOT / ".env")
    password = os.environ.get("NEO4J_PASSWORD") or dotenv.get("NEO4J_PASSWORD", "")
    return NEO4J_URI, "neo4j", password


def anthropic_key() -> str | None:
    """The Anthropic API key: the environment wins over `.env`. None when neither has one, and the SDK looks further."""
    dotenv = _dotenv(ROOT / ".env")
    return os.environ.get("ANTHROPIC_API_KEY") or dotenv.get("ANTHROPIC_API_KEY") or None


ONTOLOGY_DIR = ROOT / "ontology"
ONTOLOGY_FILE = ONTOLOGY_DIR / "phmsa-kg.ttl"
SHAPES_FILE = ONTOLOGY_DIR / "shapes" / "core.ttl"
RULES_FILE = ONTOLOGY_DIR / "shapes" / "significance.ttl"
MAPPING_FILE = ONTOLOGY_DIR / "mapping" / "neo4j.yaml"
QUERIES_DIR = ROOT / "queries"


GRAPHDB_URL = "http://127.0.0.1:7200"  # the port is published on 127.0.0.1 only; localhost may resolve to ::1
GRAPHDB_REPOSITORY = "phmsa-kg"
GRAPHDB_LICENSE = ROOT / "secrets" / "graphdb.license"  # absent until the license key is obtained: GraphDB is then skipped
GRAPHDB_REPOSITORY_FILE = ONTOLOGY_DIR / "graphdb" / "repository.ttl"


def graphdb_settings() -> tuple[str, str, str]:
    """URL, admin password and reader password for the local GraphDB. The environment wins over `.env`."""
    dotenv = _dotenv(ROOT / ".env")

    def value(key: str) -> str:
        return os.environ.get(key) or dotenv.get(key, "")

    return GRAPHDB_URL, value("GRAPHDB_ADMIN_PASSWORD"), value("GRAPHDB_READER_PASSWORD")
