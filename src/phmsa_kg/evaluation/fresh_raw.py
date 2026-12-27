"""The second way to each fresh gold answer: Python over the raw files, with none of the pipeline's code.

Only `phmsa_kg.config` (the files' paths) is imported from the package, so a bug in a reader, the loader or a gold
query can't hide behind the same code here. `Raw` reads the snapshot's files once, and `answer` works out a question's
answer from them by the name of its gold query. Reading the 32 annual workbooks takes minutes, so the few columns used
are kept as CSV files in a cache folder.

Two answers can't come from raw files alone. The communities (CQ5) and the look-alikes (CQ6) end in a Neo4j Graph Data
Science algorithm, and the look-alikes' starts from random vectors tied to the database. For them this module builds
the algorithm's whole input from the raw files, and `rerun` runs the algorithm again on that input. The saved
communities and links are never read.
"""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd
from defusedxml import ElementTree

from phmsa_kg import config

AS_OF = date(2026, 8, 31)
INCIDENT_COLUMNS = [
    "REPORT_NUMBER", "OPERATOR_ID", "NAME", "LOCAL_DATETIME", "ONSHORE_STATE_ABBREVIATION", "SYSTEM_PART_INVOLVED",
    "CAUSE", "CAUSE_DETAILS", "FATAL", "INJURE", "TOTAL_COST_IN84", "IGNITE_IND", "EXPLODE_IND",
    "COMMODITY_RELEASED_TYPE", "SIGNIFICANT", "INSTALLATION_YEAR", "MATERIAL_INVOLVED", "PIPE_MANUFACTURER",
]
ONLY_IN = {"hl": ["UNINTENTIONAL_RELEASE_BBLS", "INTENTIONAL_RELEASE_BBLS"], "gt": ["SYSTEM_TYPE"]}
# The annual reports' columns for the pipe installed in each decade, by system.
DECADE_COLUMNS = {
    "hl": {"pre-1940": ["PARTIPRE20", "PARTI192029", "PARTI193039"],
           **{f"19{d}0s": [f"PARTI19{d}0{d}9"] for d in range(4, 10)},
           "2000s": ["PARTI200009"], "2010s": ["PARTI201019"], "2020s": ["PARTI202029"]},
    "gt": {"pre-1940": ["PARTJTONPRE1940"], **{f"19{d}0s": [f"PARTJTON19{d}0{d}9"] for d in range(4, 10)},
           "2000s": ["PARTJTON200009"], "2010s": ["PARTJTON201019"], "2020s": ["PARTJTON202029"]},
}
TOTAL_COLUMN = {"hl": "PARTITOTAL", "gt": "PARTJTONTOTAL"}
MATERIAL_COLUMNS = {
    "hl": {"steel": ["PARTDONCPB", "PARTDONCPC", "PARTDONCUB", "PARTDONCUC"], "plastic": ["PARTDONCUP"],
           "other": ["PARTDONCUO"]},
    "gt": {"steel": ["PARTDTONCPB", "PARTDTONCPC", "PARTDTONCUB", "PARTDTONCUC"], "plastic": ["PARTDTONP"],
           "other": ["PARTDTONCI", "PARTDTONWI", "PARTDTONC", "PARTDTONO"]},
}
MATERIAL_OF_INCIDENT = {"CARBON STEEL": "steel", "PLASTIC": "plastic", "MATERIAL OTHER THAN CARBON STEEL": "other",
                        "MATERIAL OTHER THAN CARBON STEEL OR PLASTIC": "other"}
WORKBOOKS = {"hl": (config.ANNUAL_HL_DIR, "annual_hazardous_liquid_{}.xlsx", "HL AR Part I", "HL AR Part A to E"),
             "gt": (config.ANNUAL_GT_DIR, "annual_gas_transmission_gathering_{}.xlsx", "GT AR Part J",
                    "GT AR Part A to D")}
REPORT_COLUMNS = ["REPORT_YEAR", "REPORT_NUMBER", "SUPPLEMENTAL_NUMBER", "OPERATOR_ID", "PARTA2NAMEOFCOMP"]
YEARS = range(2010, 2026)
SCORED_FROM = 100  # onshore miles: an operator with fewer in a state gets no risk rank there
CASE_REPORT = re.compile(r"(Hazardous Liquid|Gas Transmission and Gathering) - (\d{8})")
CITED = re.compile(r"§?\s*(\d{2,3}\.\d+[a-z]?)(?=\s*(?:\(|$))")
# A section number in running text, standing alone: not part of a longer number such as 10.1.1.3, and not a measurement.
NUMBER = re.compile(r"(?<![\w.])(\d{2,3}\.\d+[a-z]?)(?![\w.]?\d)(?!\s?(?:mm|cm|m|km|in|ft|kPa|MPa|psi|(?:milli)?meters)\b)")
# The annual reports write a state's name, the incident files its postal code.
STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA", "COLORADO": "CO",
    "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC", "WASHINGTON DC": "DC", "FLORIDA": "FL",
    "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI",
    "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA", "PUERTO RICO": "PR",
    "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX",
    "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI",
    "WYOMING": "WY",
}


def words(name: Any) -> str:
    """A company name in capitals, without dots, commas and extra spaces."""
    return " ".join(re.sub(r"[.,]", "", str(name).upper()).split())


def label_key(label: str) -> str:
    """A cause's label as the project's IRIs write it: lower case, hyphens for everything else."""
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def _money(text: str) -> str:
    return text.replace("$", "").replace(",", "").strip()


def _workbook_rows(path: Path, sheet: str, wanted: list[str]) -> Iterator[dict[str, Any]]:
    """The sheet's rows under its header, the first row with more than three filled cells."""
    book = openpyxl.load_workbook(path, read_only=True)
    try:
        book[sheet].reset_dimensions()
        rows = book[sheet].iter_rows(values_only=True)
        header = next(list(row) for row in rows if sum(cell not in (None, "") for cell in row) > 3)
        place = {column: header.index(column) for column in wanted}
        for row in rows:
            yield {column: row[i] if i < len(row) else None for column, i in place.items()}
    finally:
        book.close()


def extract_miles(system: str, year: int, cache: Path) -> tuple[Path, Path]:
    """Keep one annual workbook's columns for miles by state and decade, and by material, as two CSV files."""
    folder, name, by_state, by_material = WORKBOOKS[system]
    decades = [column for columns in DECADE_COLUMNS[system].values() for column in columns]
    materials = [column for columns in MATERIAL_COLUMNS[system].values() for column in columns]
    out = (cache / f"{system}-{year}-decades.csv", cache / f"{system}-{year}-materials.csv")
    for path, sheet, columns in ((out[0], by_state, [*REPORT_COLUMNS, "STATE_NAME", TOTAL_COLUMN[system], *decades]),
                                 (out[1], by_material, [*REPORT_COLUMNS, *materials])):
        if path.exists():
            continue
        part = path.with_suffix(".part")
        with part.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, columns)
            writer.writeheader()
            writer.writerows(_workbook_rows(folder / name.format(year), sheet, columns))
        part.rename(path)
    return out


class Raw:
    """The snapshot's raw files, each read when first needed."""

    def __init__(self, cache: Path) -> None:
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)

    # --- incidents ---

    @cached_property
    def incidents(self) -> pd.DataFrame:
        """Every row of both incident workbooks. `file` is hl or gt, `system` hl, gt, gg or ungs."""
        frames = []
        for file, (path, sheet) in config.INCIDENT_FILES.items():
            kept = self.cache / f"incidents-{file}.csv"
            if not kept.exists():
                pd.read_excel(path, sheet_name=sheet, dtype=str, usecols=INCIDENT_COLUMNS + ONLY_IN[file]
                              ).to_csv(kept, index=False)
            frames.append(pd.read_csv(kept, dtype=str, keep_default_na=False).assign(file=file))
        rows = pd.concat(frames, ignore_index=True).fillna("")
        rows = rows.apply(lambda column: column.str.strip())
        rows["system"] = [("hl" if file == "hl" else kind.split(" ")[0].lower())
                          for file, kind in zip(rows.file, rows.SYSTEM_TYPE)]
        rows["operator"] = rows.OPERATOR_ID.astype(float).astype(int)
        rows["day"] = pd.to_datetime(rows.LOCAL_DATETIME).dt.date
        rows["year"] = [day.year for day in rows.day]
        rows["line_pipe"] = rows.SYSTEM_PART_INVOLVED.str.startswith("ONSHORE PIPELINE")
        return rows.rename(columns={"ONSHORE_STATE_ABBREVIATION": "state"})

    def significant(self, row: Any) -> tuple[bool, bool]:
        """(PHMSA's own flag, the definition worked out from the row's figures)."""
        def number(value: str) -> float:
            return float(value.replace(",", "")) if value else 0.0

        found = number(row.FATAL) + number(row.INJURE) > 0 or number(row.TOTAL_COST_IN84) >= 50_000
        if row.file == "hl":
            barrels = number(row.UNINTENTIONAL_RELEASE_BBLS) + number(row.INTENTIONAL_RELEASE_BBLS)
            limit = 5 if row.COMMODITY_RELEASED_TYPE.upper().startswith("HVL") else 50
            found = found or barrels >= limit or "YES" in (row.IGNITE_IND.upper(), row.EXPLODE_IND.upper())
        return row.SIGNIFICANT.upper() == "YES", found

    def of_cause(self, cause_iri: str) -> pd.Series:
        """Which incidents have this cause, or a sub-cause of it."""
        category, _, detail = cause_iri.split("/cause/")[1].partition("/")
        match = self.incidents.CAUSE.map(label_key) == category
        return match & (self.incidents.CAUSE_DETAILS.map(label_key) == detail) if detail else match

    # --- miles ---

    def _miles(self, kind: str) -> pd.DataFrame:
        frames = [pd.read_csv(extract_miles(system, year, self.cache)[kind == "materials"], dtype=str,
                              keep_default_na=False).assign(system=system) for system in WORKBOOKS for year in YEARS]
        for i, frame in enumerate(frames):  # a supplement replaces its report: only the highest number counts
            number = pd.to_numeric(frame.SUPPLEMENTAL_NUMBER, errors="coerce").fillna(0)
            newest = number.groupby(frame.REPORT_NUMBER).transform("max")
            frames[i] = frame[(number == newest) & pd.to_numeric(frame.OPERATOR_ID, errors="coerce").notna()]
        rows = pd.concat(frames, ignore_index=True).fillna("")
        for column in rows.columns.difference([*REPORT_COLUMNS, "STATE_NAME", "system"]):
            rows[column] = pd.to_numeric(rows[column].str.replace(",", ""), errors="coerce").fillna(0.0)
        rows["operator"] = rows.OPERATOR_ID.astype(float).astype(int)
        rows["year"] = rows.REPORT_YEAR.astype(float).astype(int)
        return rows

    @cached_property
    def by_state(self) -> pd.DataFrame:
        """Onshore miles by report and state: `miles`, and one column for each decade."""
        rows = self._miles("decades")
        rows["state"] = rows.STATE_NAME.str.strip().str.upper().map(STATES)  # federal waters (OCS-…) have no code
        rows = rows[rows.state.notna()].copy()
        rows["miles"] = [row[TOTAL_COLUMN[row["system"]]] for row in rows.to_dict("records")]
        for decade in DECADE_COLUMNS["hl"]:
            rows[decade] = [sum(row[c] for c in DECADE_COLUMNS[row["system"]][decade]) for row in rows.to_dict("records")]
        return rows[["system", "operator", "year", "state", "miles", *DECADE_COLUMNS["hl"]]]

    @cached_property
    def by_material(self) -> pd.DataFrame:
        rows = self._miles("materials")
        for group in ("steel", "plastic", "other"):
            rows[group] = [sum(row[c] for c in MATERIAL_COLUMNS[row["system"]][group]) for row in rows.to_dict("records")]
        return rows[["system", "operator", "year", "steel", "plastic", "other"]]

    # --- enforcement cases ---

    @cached_property
    def cases(self) -> pd.DataFrame:
        """Every usable case: `opened`, `named` (its incidents as file/report number), `cited` (its citations as
        (section, citation)) and `categories`. A case with no operator, or an unreadable date or penalty, is left out."""
        rows = pd.read_csv(config.ENFORCEMENT_FILE, sep="\t", dtype=str, keep_default_na=False, encoding="latin-1")
        rows = rows.apply(lambda column: column.str.strip())
        rows = rows[(rows.Operator_ID != "") & (rows.Opened_Date != "")]
        for column in ("Opened_Date", "Closed_Date", "Final_Order_Date"):
            rows = rows[(rows[column] == "") | pd.to_datetime(rows[column], format="%m/%d/%y", errors="coerce").notna()]
        for column in ("Proposed_Penalties", "Assessed_Penalties"):
            money = rows[column].map(_money)
            rows = rows[(money == "") | pd.to_numeric(money, errors="coerce").notna()]
        rows = rows.reset_index(drop=True)
        rows["operator"] = rows.Operator_ID.astype(float).astype(int)
        rows["opened"] = pd.to_datetime(rows.Opened_Date, format="%m/%d/%y").dt.date
        rows["year"] = [day.year for day in rows.opened]
        held = set(self.incidents.file + "/" + self.incidents.REPORT_NUMBER)
        file = {"Hazardous Liquid": "hl", "Gas Transmission and Gathering": "gt"}
        rows["named"] = [{f"{file[kind]}/{report}" for kind, report in CASE_REPORT.findall(cell)} & held
                         for cell in rows.Report_Number]
        rows["cited"] = [self._citations(cell) for cell in rows.Cited_Regulations]
        rows["categories"] = [[c.strip() for c in cell.split(",") if c.strip()] for cell in rows.Violation_Category]
        return rows

    @staticmethod
    def _citations(cell: str) -> list[tuple[str | None, str]]:
        tokens = dict.fromkeys(token.strip() for token in cell.split(",") if token.strip())
        return [(match.group(1) if (match := CITED.match(token)) else None, token) for token in tokens]

    # --- the regulation ---

    @cached_property
    def rules(self) -> dict[str, dict[str, Any]]:
        """Each section with text in Parts 191, 192 and 195: its part, subpart and the section numbers its text names."""
        found: dict[str, dict[str, Any]] = {}
        for part in ("191", "192", "195"):
            root = ElementTree.parse(config.part_xml(part)).getroot()
            subpart_of = {id(section): subpart.get("N") for subpart in root.iter("DIV6") for section in subpart.iter("DIV8")}
            for section in root.iter("DIV8"):
                number, head = section.get("N") or "", section.find("HEAD")
                if not re.fullmatch(r"\d{3}\.\d+[a-z]?", number) or "[Reserved]" in "".join(head.itertext()):
                    continue
                text = " ".join(" ".join("".join(child.itertext()).split()) for child in section
                                if child.tag not in ("HEAD", "CITA"))
                found[number] = {"part": int(part), "subpart": subpart_of.get(id(section)),
                                 "names": set(NUMBER.findall(text)) - {number}}
        return found

    @cached_property
    def known_sections(self) -> set[str]:
        """Every section number there is: those with text, and those in the outline of Title 49."""
        numbers, nodes = set(self.rules), [json.loads(config.TOC_FILE.read_text())]
        while nodes:
            node = nodes.pop()
            if node.get("type") == "section" and not node.get("reserved"):
                numbers.add(node["identifier"])
            nodes += node.get("children") or []
        return numbers

    # --- what the algorithms start from ---

    def cause_shares(self, system: str) -> dict[int, dict[str, float]]:
        """CQ5's input: for each operator with 5 or more incidents of the system, each cause category's share of them."""
        rows = self.incidents[(self.incidents.system == system) & (self.incidents.day <= AS_OF)]
        found = {}
        for operator, group in rows.groupby("operator"):
            if len(group) >= 5:
                found[int(operator)] = {cause: n / len(group) for cause, n in Counter(group.CAUSE).items()}
        return found

    def alike(self, system: str) -> list[tuple[int, int, float]]:
        """CQ5's network: each operator joined to its 10 most similar (weighted Jaccard of the shares, 0.5 or more)."""
        shares = self.cause_shares(system)
        joined: dict[tuple[int, int], float] = {}
        for a in sorted(shares):
            scored = []
            for b in sorted(shares):
                causes = shares[a].keys() | shares[b].keys()
                if a != b:
                    low = sum(min(shares[a].get(c, 0.0), shares[b].get(c, 0.0)) for c in causes)
                    high = sum(max(shares[a].get(c, 0.0), shares[b].get(c, 0.0)) for c in causes)
                    if low / high >= 0.5:
                        scored.append((low / high, b))
            for score, b in sorted(scored, key=lambda pair: (-pair[0], pair[1]))[:10]:
                pair = (min(a, b), max(a, b))
                joined[pair] = max(score, joined.get(pair, 0.0))
        return [(a, b, score) for (a, b), score in sorted(joined.items())]

    def profiles(self) -> list[dict[str, Any]]:
        """CQ6's input: for each operator with 5 or more incidents or 3 or more cases, the share of its incidents in
        each cause category and the share of its alleged violations in each violation category."""
        cases = self.cases[self.cases.opened <= AS_OF]
        votes: dict[str, Counter[str]] = defaultdict(Counter)  # a section's categories, from one-category cases
        every = pd.read_csv(config.ENFORCEMENT_FILE, sep="\t", dtype=str, keep_default_na=False, encoding="latin-1")
        for cell, cited in zip(every.Violation_Category, every.Cited_Regulations):
            names = [c.strip() for c in cell.split(",") if c.strip()]
            if len(names) == 1:
                for token in (t.strip() for t in cited.split(",")):
                    if match := CITED.match(token):
                        votes[match.group(1)][names[0]] += 1
        kinds: dict[int, list[str | None]] = defaultdict(list)
        for case in cases.itertuples():
            for section, _ in case.cited:
                if len(case.categories) == 1:
                    kinds[case.operator].append(case.categories[0])
                else:
                    best = max(((votes[section][c], c) for c in case.categories if votes[section][c]), default=None
                               ) if section else None
                    kinds[case.operator].append(best[1] if best else None)
        incidents = self.incidents[self.incidents.day <= AS_OF].groupby("operator").CAUSE.agg(list).to_dict()
        opened = Counter(cases.operator)
        rows = []
        for operator in sorted(set(incidents) | set(opened)):
            causes, violations = incidents.get(operator, []), kinds.get(operator, [])
            if len(causes) < 5 and opened[operator] < 3:
                continue
            rows += [{"operator": int(operator), "kind": "CAUSED_BY", "target": cause, "weight": n / len(causes)}
                     for cause, n in Counter(causes).items()]
            rows += [{"operator": int(operator), "kind": "CITED_FOR", "target": kind, "weight": n / len(violations)}
                     for kind, n in Counter(violations).items() if kind]
        return sorted(rows, key=lambda r: (r["operator"], r["kind"], r["target"]))

    # --- risk ---

    def risk_scores(self, state: str, system: str) -> list[int]:
        """CQ8: the state's operators, highest risk first. The score adds an operator's shrunk rates of significant and
        of all line-pipe incidents since 2010, each as a z-score among the country's operators with 100 miles or more.
        The weights and the prior are the fitted model's (backtest.json); everything else is counted here."""
        model = json.loads((config.BUILD_DIR / (config.BUILD_DIR / "latest.txt").read_text().strip()
                            / "backtest.json").read_text())
        weights, prior = model["weights"], model["prior"]
        assert not weights["enforcement_rate"] and not weights["old_pipe_share"]
        miles = self.by_state[self.by_state.system == system].groupby(["operator", "state", "year"]).miles.sum()
        now = {key[:2]: value for key, value in miles.items() if key[2] == 2025 and value > 0}
        exposure: Counter[tuple[int, str]] = Counter()
        for (operator, place, _), value in miles.items():
            exposure[operator, place] += value / 1000
        rows = self.incidents[(self.incidents.system == system) & self.incidents.line_pipe
                              & (self.incidents.day <= AS_OF)]
        every: Counter[tuple[int, str]] = Counter()
        serious: Counter[tuple[int, str]] = Counter()
        for row in rows.itertuples():
            unit = (row.operator, row.state)
            if unit in now and miles.get((*unit, min(row.year, 2025)), -1.0) >= 0:  # its own year has a report
                every[unit] += 1
                serious[unit] += self.significant(row)[1]
        total = sum(exposure[unit] for unit in now)
        score = dict.fromkeys(now, 0.0)
        for counts, weight in ((serious, weights["shrunk_sig_rate"]), (every, weights["shrunk_incident_rate"])):
            mean = sum(counts[unit] for unit in now) / total
            rate = {unit: (counts[unit] + prior * mean) / (exposure[unit] + prior) for unit in now}
            big = [rate[unit] for unit in now if now[unit] >= SCORED_FROM]
            middle = sum(big) / len(big)
            spread = math.sqrt(sum((r - middle) ** 2 for r in big) / len(big))
            for unit in now:
                score[unit] += weight * (rate[unit] - middle) / spread
        here = [(-score[unit], unit[0]) for unit in now if unit[1] == state and now[unit] >= SCORED_FROM]
        return [operator for _, operator in sorted(here)]


# --- the algorithms, run again ---

_PROJECT_ALIKE = """
UNWIND range(0, size($pairs) - 1) AS i
WITH i, $pairs[i] AS pair
MATCH (a:Operator {operator_id: pair.a})
OPTIONAL MATCH (b:Operator {operator_id: pair.b})
WITH a, b, pair ORDER BY i
RETURN gds.graph.project($name, a, b, {relationshipType: 'ALIKE', relationshipProperties: {score: pair.score}},
                         {undirectedRelationshipTypes: ['ALIKE']}).graphName
"""
_LOUVAIN = """
CALL gds.louvain.stream($name, {relationshipWeightProperty: 'score', concurrency: 1}) YIELD nodeId, communityId
RETURN gds.util.asNode(nodeId).operator_id AS operator, communityId AS community
"""
_PROJECT_PROFILES = """
UNWIND $rows AS row
MATCH (o:Operator {operator_id: row.operator})
CALL (row) {
  WITH row WHERE row.kind = 'CAUSED_BY' MATCH (t:Cause {label: row.target}) WHERE NOT (t)-[:BROADER]->() RETURN t
  UNION
  WITH row WHERE row.kind = 'CITED_FOR' MATCH (t:ViolationCategory {label: row.target}) RETURN t
}
WITH o, t, row ORDER BY row.operator, row.kind, row.target
RETURN gds.graph.project($name, o, t, {sourceNodeLabels: labels(o), targetNodeLabels: labels(t),
                                       relationshipType: row.kind, relationshipProperties: {weight: row.weight}},
                         {undirectedRelationshipTypes: ['*']}).graphName
"""
_EMBED = """
CALL gds.fastRP.stream($name, {embeddingDimension: 64, iterationWeights: [0.0, 1.0, 1.0],
                               relationshipWeightProperty: 'weight', randomSeed: 42, concurrency: 1})
YIELD nodeId, embedding
WITH gds.util.asNode(nodeId) AS o, embedding WHERE o:Operator
RETURN o.operator_id AS operator, embedding
"""


class Rerun:
    """CQ5's and CQ6's algorithms run again on input built from the raw files."""

    def __init__(self, raw: Raw, driver: Any) -> None:
        self.raw, self.driver = raw, driver
        self._groups: dict[str, dict[int, int]] = {}

    def _run(self, name: str, project: str, query: str, **parameters: Any) -> list[dict[str, Any]]:
        with self.driver.session() as session:
            try:
                session.run(project, name=name, **parameters).consume()
                return [dict(row) for row in session.run(query, name=name)]
            finally:
                session.run("CALL gds.graph.drop($name, false) YIELD graphName", name=name).consume()

    def groups(self, system: str) -> dict[int, int]:
        """Each compared operator's community, from Louvain over the network built from the raw files."""
        if system not in self._groups:
            alone = [{"a": operator, "b": None, "score": 0.0} for operator in sorted(self.raw.cause_shares(system))]
            joined = [{"a": a, "b": b, "score": score} for a, b, score in self.raw.alike(system)]
            rows = self._run(f"fresh-alike-{system}", _PROJECT_ALIKE, _LOUVAIN, pairs=alone + joined)
            self._groups[system] = {row["operator"]: row["community"] for row in rows}
        return self._groups[system]

    def members(self, operator: int, system: str) -> list[int]:
        groups = self.groups(system)
        return sorted(o for o, community in groups.items() if community == groups.get(operator))

    @cached_property
    def _vectors(self) -> dict[int, list[float]]:
        rows = self._run("fresh-profiles", _PROJECT_PROFILES, _EMBED, rows=self.raw.profiles())
        return {row["operator"]: row["embedding"] for row in rows}

    def lookalikes(self, operator: int, k: int) -> list[int]:
        """The k operators whose embeddings point most nearly the same way, closest first, ties by operator ID."""
        def cosine(a: list[float], b: list[float]) -> float:
            size = math.sqrt(math.sumprod(a, a) * math.sumprod(b, b))
            return math.sumprod(a, b) / size if size else 0.0

        mine = self._vectors[operator]
        ranked = sorted((-cosine(mine, vector), other) for other, vector in self._vectors.items() if other != operator)
        return [other for _, other in ranked[:k]]


# --- each question's answer ---

class Answers:
    """A question's answer worked out without the graph's facts, by its gold query's name and parameters. Lists and
    rankings give their items as text, the rest a value; a name shared by several operators gives each one's count."""

    def __init__(self, raw: Raw, driver: Any) -> None:
        self.raw, self.rerun = raw, Rerun(raw, driver)

    def answer(self, query: str, params: dict[str, Any]) -> Any:
        return getattr(self, "_" + query.removesuffix(".cypher").replace("-", "_"))(**params)

    def _pipe(self, system: str, first: int, last: int, state: str | None) -> pd.DataFrame:
        """The line-pipe incidents of a system in the years given, in one state or all."""
        rows = self.raw.incidents
        rows = rows[(rows.system == system) & rows.line_pipe & rows.year.between(first, last)]
        return rows if state is None else rows[rows.state == state]

    def _one(self, system: str, report: str) -> Any:
        rows = self.raw.incidents
        return next(rows[(rows.system == system) & (rows.REPORT_NUMBER == report)].itertuples())

    def _cq1_refers_to(self, section: str) -> list[str]:
        return sorted(self.raw.rules[section]["names"] & self.raw.known_sections)

    def _cq1_referred_by_any(self, section: str) -> list[str]:
        return sorted(number for number, rule in self.raw.rules.items() if section in rule["names"])

    def _cq2_significant(self, system: str, report: str) -> bool | None:
        flag, figures = self.raw.significant(self._one(system, report))
        return flag if flag == figures else None

    def _cq3_sections(self, cause: str, k: int, as_of: str) -> list[str]:
        day = date.fromisoformat(as_of)
        rows = self.raw.incidents[self.raw.of_cause(cause) & (self.raw.incidents.day <= day)]
        chosen, cited = set(rows.file + "/" + rows.REPORT_NUMBER), Counter[str]()
        for case in self.raw.cases[self.raw.cases.opened <= day].itertuples():
            if case.named & chosen:
                cited.update(section for section, _ in case.cited if section in self.raw.known_sections)
        return [section for section, _ in sorted(cited.items(), key=lambda pair: (-pair[1], pair[0]))[:k]]

    def _in_decade(self, rows: pd.DataFrame, decade: str) -> int:
        years = [int(y) for y in rows.INSTALLATION_YEAR if re.fullmatch(r"\d{4}", y)]
        return sum(y < 1940 if decade == "pre-1940" else y // 10 * 10 == int(decade[:4]) for y in years)

    def _cq4_decade_count(self, system: str, state: str | None, first_year: int, last_year: int, decade: str,
                          **_: Any) -> int:
        return self._in_decade(self._pipe(system, first_year, last_year, state), decade)

    def _cq4_decade_rate(self, system: str, state: str | None, first_year: int, last_year: int, decade: str,
                         **_: Any) -> float:
        miles = self.raw.by_state
        miles = miles[(miles.system == system) & miles.year.between(first_year, last_year)]
        miles = miles if state is None else miles[miles.state == state]
        count = self._in_decade(self._pipe(system, first_year, last_year, state), decade)
        return 1000 * count / float(miles[decade].sum())

    def _cq4_material_rate(self, system: str, first_year: int, last_year: int, material: str, **_: Any) -> float:
        miles = self.raw.by_material
        miles = miles[(miles.system == system) & miles.year.between(first_year, last_year)]
        rows = self._pipe(system, first_year, last_year, None)
        count = int((rows.MATERIAL_INVOLVED.map(MATERIAL_OF_INCIDENT) == material).sum())
        return 1000 * count / float(miles[material].sum())

    def _cq4_manufacturer_count(self, system: str, state: str | None, first_year: int, last_year: int,
                                manufacturer: str, **_: Any) -> int:
        with config.MANUFACTURER_LOOKUP.open(newline="", encoding="utf-8") as file:  # the reviewed spellings
            name_of = {r["spelling"]: r["name"] for r in csv.DictReader(line for line in file if line[0] != "#")}
        rows = self._pipe(system, first_year, last_year, state)
        return int((rows.PIPE_MANUFACTURER.map(name_of) == manufacturer).sum())

    def _cq5_members(self, operator: int, system: str) -> list[str]:
        return sorted(str(other) for other in self.rerun.members(operator, system) if other != operator)

    def _cq5_size(self, operator: int, system: str) -> int:
        return len(self.rerun.members(operator, system))

    def _cq5_same(self, a: int, b: int, system: str) -> bool:
        return b in self.rerun.members(a, system)

    def _cq6_lookalikes(self, operator: int, k: int) -> list[str]:
        return [str(other) for other in self.rerun.lookalikes(operator, k)]

    def _cq6_among(self, a: int, b: int, k: int) -> bool:
        return b in self.rerun.lookalikes(a, k)

    def _cq7_cause(self, system: str, report: str) -> list[str]:
        return [self._one(system, report).CAUSE_DETAILS]

    def _cq8_ranking(self, state: str, system: str, k: int) -> list[str]:
        return [str(operator) for operator in self.raw.risk_scores(state, system)[:k]]

    # --- the hard ones ---

    def _cases(self, first: int, last: int) -> pd.DataFrame:
        return self.raw.cases[self.raw.cases.year.between(first, last)]

    def _miles_now(self, system: str, state: str | None = None) -> dict[int, float]:
        """Each operator's onshore miles of a system in 2025, in one state or all."""
        rows = self.raw.by_state
        rows = rows[(rows.system == system) & (rows.year == 2025)]
        rows = rows if state is None else rows[rows.state == state]
        return {int(operator): float(miles) for operator, miles in rows.groupby("operator").miles.sum().items()}

    def _join_operators(self, system: str, state: str, miles: int, cause: str, first_year: int, last_year: int
                        ) -> list[str]:
        big = {operator for operator, found in self._miles_now(system, state).items() if found >= miles}
        rows = self._pipe(system, first_year, last_year, state)
        hurt = set(rows[self.raw.of_cause(cause).reindex(rows.index)].operator)
        return sorted(str(operator) for operator in big & hurt & set(self._cases(first_year, last_year).operator))

    def _join_sections(self, section: str, state: str) -> list[str]:
        rows = self.raw.incidents[self.raw.incidents.state == state]
        there = set(rows.file + "/" + rows.REPORT_NUMBER)
        cited = {number for case in self.raw.cases.itertuples() if case.named & there for number, _ in case.cited}
        return sorted(self.raw.rules[section]["names"] & self.raw.known_sections & cited)

    def _join_rate_ranking(self, system: str, miles: int, cases: int, cause: str, first_year: int, last_year: int,
                           k: int) -> list[str]:
        opened = Counter(self._cases(first_year, last_year).operator)
        rows = self._pipe(system, first_year, last_year, None)
        hurt = Counter(rows[self.raw.of_cause(cause).reindex(rows.index)].operator)
        reports = self.raw.by_state
        reports = reports[(reports.system == system) & reports.year.between(first_year, last_year)]
        exposure = reports.groupby("operator").miles.sum()
        rates = [(-hurt[operator] / float(exposure[operator]), operator)
                 for operator, found in self._miles_now(system).items() if found >= miles and opened[operator] >= cases]
        return [str(operator) for _, operator in sorted(rates)[:k]]

    def _join_miles(self, system: str, state: str, part: int, subpart: str, first_year: int, last_year: int) -> float:
        chapter = {n for n, rule in self.raw.rules.items() if (rule["part"], rule["subpart"]) == (part, subpart)}
        cited = {case.operator for case in self._cases(first_year, last_year).itertuples()
                 if any(section in chapter for section, _ in case.cited)}
        return sum(found for operator, found in self._miles_now(system, state).items() if operator in cited)

    def _no_incidents_in_year(self, year: int) -> int:
        return int((self.raw.incidents.year == year).sum())

    def _no_distribution_incidents(self) -> int:
        """The rows of either file that aren't hazardous liquid, gas transmission, gathering or underground storage."""
        return int((~self.raw.incidents.system.isin(["hl", "gt", "gg", "ungs"])).sum())

    @cached_property
    def _names_now(self) -> dict[int, str]:
        """Each operator's name in its latest filing: an incident on its date, a case on its opening date, an annual
        report on December 31 of its year."""
        latest: dict[int, tuple[date, str]] = {}

        def see(operator: Any, day: date, name: str) -> None:
            if name.strip():
                latest[int(operator)] = max(latest.get(int(operator), (date.min, "")), (day, name.strip()))

        for row in self.raw.incidents.itertuples():
            see(row.operator, row.day, row.NAME)
        for row in self.raw.cases.itertuples():
            see(row.operator, row.opened, row.Operator_Name)
        for system in WORKBOOKS:
            for year in YEARS:
                for path in extract_miles(system, year, self.raw.cache):
                    rows = pd.read_csv(path, dtype=str, keep_default_na=False,
                                       usecols=["OPERATOR_ID", "PARTA2NAMEOFCOMP"]).drop_duplicates()
                    for operator, name in zip(rows.OPERATOR_ID, rows.PARTA2NAMEOFCOMP):
                        if operator:
                            see(float(operator), date(year, 12, 31), name)
        return {operator: name for operator, (_, name) in latest.items()}

    def _called(self, name: str) -> list[int]:
        return sorted(operator for operator, now in self._names_now.items() if words(now) == name)

    def _same_name_incidents(self, name: str, first_year: int, last_year: int) -> dict[str, int]:
        counts = Counter(self.raw.incidents[self.raw.incidents.year.between(first_year, last_year)].operator)
        return {str(operator): counts[operator] for operator in self._called(name)}

    def _same_name_cases(self, name: str, first_year: int, last_year: int) -> dict[str, int]:
        counts = Counter(self._cases(first_year, last_year).operator)
        return {str(operator): counts[operator] for operator in self._called(name)}
