"""The eight join rates a build measures, and the gate that stops one from falling below its accepted baseline."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, computed_field

from phmsa_kg.facts.models import FactSet

# The profile's figures, as fractions: used only to set a build's rates beside them in the report.
PROFILE_RATES: dict[str, Decimal | None] = {
    "incident_to_mileage": Decimal("0.991"),
    "incident_to_reporting_operator": Decimal("0.999"),
    "case_to_incident": None,
    "case_to_reporting_operator": Decimal("0.910"),
    "citation_to_section": Decimal("0.988"),
    "citation_to_paragraph": Decimal("0.869"),
    "citation_to_category": Decimal("0.995"),
    "citation_to_version": Decimal("0.577"),
}


class Rate(BaseModel):
    name: str
    numerator: int
    denominator: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def value(self) -> Decimal:
        return Decimal(self.numerator) / Decimal(self.denominator) if self.denominator else Decimal(0)


def _rate(name: str, numerator: int, denominator: int) -> Rate:
    return Rate(name=name, numerator=numerator, denominator=denominator)


def link_rates(facts: FactSet) -> dict[str, Rate]:
    """The eight gated rates (D29), in the order of PROFILE_RATES."""
    reporting = ({m.operator_iri for m in facts.mileage} | {m.operator_iri for m in facts.material_mileage})
    line_pipe = [i for i in facts.incidents if i.line_pipe]
    violations = [v for c in facts.cases for v in c.violations]
    known = {s.number for s in facts.sections}  # stubs count
    parts = [v for v in violations if v.section_number and v.section_number.split(".")[0] in ("191", "192", "195")]
    rules_192_195 = [v for v in parts if not v.section_number.startswith("191.")]  # type: ignore[union-attr]
    linked = [v for v in parts if v.section_number in known]
    rates = [
        _rate("incident_to_mileage", sum(i.mileage_unit_iri is not None for i in line_pipe), len(line_pipe)),
        _rate("incident_to_reporting_operator", sum(i.operator_iri in reporting for i in facts.incidents),
              len(facts.incidents)),
        _rate("case_to_incident", sum(len(c.names) for c in facts.cases), sum(c.reports_named for c in facts.cases)),
        _rate("case_to_reporting_operator", sum(c.operator_iri in reporting for c in facts.cases), len(facts.cases)),
        _rate("citation_to_section", sum(v.section_number in known for v in violations), len(violations)),
        _rate("citation_to_paragraph", sum(v.paragraph_exact for v in rules_192_195), len(rules_192_195)),
        _rate("citation_to_category", sum(v.category_iri is not None for v in violations), len(violations)),
        _rate("citation_to_version", sum(v.version_iri is not None for v in linked), len(linked)),
    ]
    return {r.name: r for r in rates}


def percent(value: Decimal) -> str:
    return f"{value * 100:.2f}%"


def check_links(rates: dict[str, Rate], baselines: dict[str, dict],
                tolerance_points: Decimal = Decimal("0.5")) -> list[str]:
    """A failure for each rate more than `tolerance_points` percentage points below its baseline, or with a baseline
    but nothing to measure. A rate with no baseline is no failure (see `unaccepted`)."""
    failures = []
    for name, rate in rates.items():
        if name not in baselines:
            continue
        baseline = Decimal(baselines[name]["value"])
        if not rate.denominator:  # a source that read nothing must not pass the gate
            failures.append(f"{name}: nothing to measure, against its baseline {percent(baseline)}")
        elif (baseline - rate.value) * 100 > tolerance_points:
            failures.append(f"{name}: {percent(rate.value)} is more than {tolerance_points} points below its "
                            f"baseline {percent(baseline)}")
    return failures


def unaccepted(rates: dict[str, Rate], baselines: dict[str, dict]) -> list[str]:
    return [name for name, rate in rates.items() if rate.denominator and name not in baselines]


def read_baselines(path: Path) -> dict[str, dict]:
    path = Path(path)
    return json.loads(path.read_text()) if path.exists() else {}


def accept_links(build_dir: Path, path: Path, note: str) -> None:
    """Write the build's rates as the baselines, from its `links.json`."""
    build_dir = Path(build_dir)
    rates = {name: Rate(**{k: v for k, v in raw.items() if k != "value"})
             for name, raw in json.loads((build_dir / "links.json").read_text()).items()}
    today = datetime.now(UTC).date().isoformat()
    saved = {name: {"value": f"{rate.value:.4f}", "build": build_dir.name, "accepted_on": today, "note": note}
             for name, rate in rates.items() if rate.denominator}
    Path(path).write_text(json.dumps(saved, indent=2) + "\n")
