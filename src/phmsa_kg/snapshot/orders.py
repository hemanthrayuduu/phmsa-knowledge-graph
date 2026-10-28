"""A sample of PHMSA's final and consent orders, balanced across regions and fetched as text for hand-labeling."""

from __future__ import annotations

import hashlib
import io
import re
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, unquote

import pandas as pd
from pydantic import BaseModel

from phmsa_kg import config
from phmsa_kg.ingest.enforcement import parse_citation, split_list
from phmsa_kg.snapshot.http import http_get

CASE_PAGE = "https://primis.phmsa.dot.gov/enforcement-data/case/{cpf}"
DOCUMENTS = "https://primis.phmsa.dot.gov/enforcement-documents/"
MANIFEST_COLUMNS = ["cpf", "doc_type", "date", "url", "sha256_pdf", "words"]


class OrderDoc(BaseModel):
    """An order document that a case page links."""

    cpf: str
    doc_type: str
    date: date
    url: str


def staged_cases(raw: Path) -> pd.DataFrame:
    """The enforcement export staged under `raw`, every cell as stripped text, as the ingest reads it."""
    cases = pd.read_csv(Path(raw) / config.ENFORCEMENT_FILE.name, sep="\t", dtype=str, keep_default_na=False,
                        encoding="latin-1")
    return cases.apply(lambda column: column.str.strip())


def _cites_part_192_or_195(cell: str) -> bool:
    sections = (parse_citation(token)[0] for token in split_list(cell))
    return any(section is not None and section.startswith(("192.", "195.")) for section in sections)


def _hash(cpf: str) -> str:
    return hashlib.sha256(cpf.encode()).hexdigest()


def _seats(counts: dict[str, int], size: int) -> dict[str, int]:
    """Share `size` seats among the regions in proportion to their counts, by the largest-remainder method."""
    total = sum(counts.values())
    seats = {region: size * count // total for region, count in counts.items()}
    # the seats left over go to the biggest remainders; a tie goes to the region named first
    by_remainder = sorted(counts, key=lambda region: (-(size * counts[region] % total), region))
    for region in by_remainder[:size - sum(seats.values())]:
        seats[region] += 1
    return seats


def select_sample(cases: pd.DataFrame, size: int = 30) -> list[str]:
    """CPFs in the order to try them: first the ones that fill each region's seats, then the replacements.

    Only cases with a final or consent order that cite a Part 192 or 195 section can be chosen. Each region's seats
    are in proportion to its share of those cases. Within a region the order is the SHA-256 of the CPF, so a rerun
    chooses the same cases.
    """
    ordered = (cases.Final_Order_Ind == "Yes") | (cases.Consent_Order_Ind == "Yes")
    eligible = cases[ordered & cases.Cited_Regulations.map(_cites_part_192_or_195)]
    by_region = {region: sorted(group.CPF_Number, key=_hash) for region, group in eligible.groupby("Region")}
    seats = _seats({region: len(cpfs) for region, cpfs in by_region.items()}, size)
    chosen = [cpf for region, cpfs in by_region.items() for cpf in cpfs[:seats[region]]]
    replacements = [cpf for region, cpfs in by_region.items() for cpf in cpfs[seats[region]:]]
    return chosen + replacements


def _kind(doc_type: str) -> str | None:
    """`Final Order` or `Consent Order` when the document type names one, in whatever case, else None.

    The pages title a consent order's document `Consent Agreement and Order`, so that counts. A bare `consent
    agreement` doesn't: a closure letter about one is not an order.
    """
    lowered = doc_type.lower()
    names = (("final order", "Final Order"), ("consent order", "Consent Order"),
             ("consent agreement and order", "Consent Order"))
    return next((kind for name, kind in names if name in lowered), None)


def order_links(case_html: str, cpf: str) -> list[OrderDoc]:
    """The text copies of the case's final and consent orders that its page links, newest first.

    A link reads `CPF_type_MMDDYYYY_(id)_text.pdf`. Older cases leave out the `(id)` and may write the type in lower
    case, so the type is matched without regard to case. `doc_type` is `Final Order` or `Consent Order`, while the
    URL keeps the page's full name for it. On the same day a final order comes before a consent order. Each URL is
    percent-encoded, keeping `:/()`.
    """
    prefix = re.escape(f"{DOCUMENTS}{cpf}/{cpf}_")
    link = re.compile(rf'href="(?P<url>{prefix}(?P<type>[^"]*?)_(?P<day>\d{{8}})(?:_\([^")]*\))?_text\.pdf)"')
    docs = [OrderDoc(cpf=cpf, doc_type=kind, date=datetime.strptime(found["day"], "%m%d%Y").date(),
                     url=quote(unquote(found["url"]), safe=":/()"))
            for found in link.finditer(case_html) if (kind := _kind(found["type"]))]
    return sorted(docs, key=lambda doc: (doc.date, doc.doc_type == "Final Order"), reverse=True)


def pdf_text(data: bytes) -> str:
    """The text of a PDF: its pages' text, one after the other, joined with newlines."""
    from pypdf import PdfReader  # only the snapshot tools need it, so it is an optional extra

    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


def fetch_orders(raw: Path, cases: pd.DataFrame, size: int = 30, get: Callable[[str], bytes] = http_get,
                 to_text: Callable[[bytes], str] = pdf_text) -> list[OrderDoc]:
    """Fetch an order for each seat of the sample, and write them as text with a manifest to `raw/final_orders_sample/`.

    A case whose page links no order is skipped, and the next case of its region takes the seat. The folder's old
    texts and manifest are removed once the new sample is in hand, so a rerun never leaves a text the manifest
    doesn't list, and a run that fails leaves the old sample as it was.
    """
    ranking = select_sample(cases, size)
    region = dict(zip(cases.CPF_Number, cases.Region))
    open_seats = Counter(region[cpf] for cpf in ranking[:size])
    docs: list[OrderDoc] = []
    texts: dict[str, str] = {}
    manifest: list[dict] = []
    for cpf in ranking:
        if not open_seats[region[cpf]]:
            continue
        links = order_links(get(CASE_PAGE.format(cpf=cpf)).decode(errors="replace"), cpf)
        if not links:
            continue
        doc = links[0]
        pdf = get(doc.url)
        text = to_text(pdf)
        texts[cpf] = text
        manifest.append({"cpf": cpf, "doc_type": doc.doc_type, "date": doc.date.isoformat(), "url": doc.url,
                         "sha256_pdf": hashlib.sha256(pdf).hexdigest(), "words": len(text.split())})
        docs.append(doc)
        open_seats[region[cpf]] -= 1
    out = Path(raw) / "final_orders_sample"
    out.mkdir(parents=True, exist_ok=True)
    for old in [*out.glob("*.txt"), out / "manifest.csv"]:
        old.unlink(missing_ok=True)
    for cpf, text in texts.items():
        (out / f"{cpf}.txt").write_text(text, encoding="utf-8")
    pd.DataFrame(manifest, columns=MANIFEST_COLUMNS).to_csv(out / "manifest.csv", index=False)
    return docs
