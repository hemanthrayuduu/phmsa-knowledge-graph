"""The paragraphs of a section, as a tree: (a), then (1), then (i), then (A), then italic (1) and italic (i)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence

from phmsa_kg.facts.models import Paragraph
from phmsa_kg.ids import paragraph_iri, slug

_ITALIC_OPEN, _ITALIC_CLOSE = "\x01", "\x02"
_LABELS = re.compile(rf"^((?:\((?:{_ITALIC_OPEN}[^{_ITALIC_CLOSE})]{{1,6}}{_ITALIC_CLOSE}|[A-Za-z0-9]{{1,6}})\)\s*)+)")
_ONE_LABEL = re.compile(rf"\(({_ITALIC_OPEN})?([^{_ITALIC_CLOSE})]+?){_ITALIC_CLOSE}?\)")
_LEADING_LABELS = re.compile(r"^(?:\([^)\s]{1,6}\)\s*)+")
_VERB = re.compile(r"(means|has the meaning|includes|is defined)\b")
_ROMAN = {"i": 1, "v": 5, "x": 10}
_LETTER, _ROMAN_NUMERAL, _DIGIT = "letter", "roman", "digit"
_LEVEL_KIND = {1: _LETTER, 2: _DIGIT, 3: _ROMAN_NUMERAL, 4: _LETTER, 5: _DIGIT, 6: _ROMAN_NUMERAL}


def _roman_value(text: str) -> int | None:
    if not text or any(c not in _ROMAN for c in text):
        return None
    total = 0
    for here, after in zip(text, text[1:] + " "):
        total += -_ROMAN[here] if _ROMAN.get(after, 0) > _ROMAN[here] else _ROMAN[here]
    return total if _roman_text(total) == text else None


def _roman_text(value: int) -> str:
    out = ""
    for number, symbol in ((10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while value >= number:
            out, value = out + symbol, value - number
    return out


def _next(label: str, kind: str) -> str | None:
    """The label that follows `label` when it is read as a letter, a roman numeral or a number."""
    if kind == _DIGIT:
        return str(int(label) + 1) if label.isdigit() else None
    if kind == _ROMAN_NUMERAL:
        value = _roman_value(label.lower())
        following = _roman_text(value + 1) if value else None
        return following.upper() if following and label.isupper() else following
    if len(set(label)) != 1 or not label.isalpha():
        return None
    if label[0] in "zZ":
        return ("A" if label.isupper() else "a") * (len(label) + 1)
    return chr(ord(label[0]) + 1) * len(label)


def _first(label: str, kind: str) -> bool:
    return label in {_DIGIT: ("1",), _ROMAN_NUMERAL: ("i",), _LETTER: ("a", "A")}[kind]


def _levels(label: str, italic: bool) -> list[int]:
    """The levels a label can belong to. Only a lowercase label made of i, v and x is both a letter and a numeral."""
    if italic:
        if label.isdigit():
            return [5]
        return [6] if _roman_value(label) and label.islower() else []
    if re.fullmatch(r"\d+[a-z]*", label):
        return [2]
    if label.isupper() and len(set(label)) == 1 and label.isalpha():
        return [4]
    if label.islower() and len(set(label)) == 1 and label.isalpha():
        return [1, 3] if _roman_value(label) else [1]
    return [3] if label.islower() and _roman_value(label) else []


def definition_of(p: ET.Element) -> tuple[str, str] | None:
    """The term a <P> defines and the rest of the sentence, when it opens with an italic term and then `means`,
    `has the meaning`, `includes` or `is defined`, after any paragraph labels."""
    italic = p.find("I")
    if italic is None:
        return None
    text = _LEADING_LABELS.sub("", _plain(p))
    term = _plain(italic)
    rest = text[len(term):].lstrip() if text.startswith(term) else ""
    return (term, rest) if term and _VERB.match(rest) else None


def _marked(p: ET.Element) -> str:
    """The text of a <P>, with each italic run between marker characters."""
    parts = [p.text or ""]
    for child in p:
        inner = "".join(child.itertext())
        parts.append(f"{_ITALIC_OPEN}{inner}{_ITALIC_CLOSE}" if child.tag == "I" else inner)
        parts.append(child.tail or "")
    return "".join(parts)


def _plain(p: ET.Element) -> str:
    return re.sub(r"\s+", " ", "".join(p.itertext())).strip()


def _labels_of(marked: str) -> list[tuple[str, bool]]:
    """The labels a <P> starts with. A heading in italics may sit between two groups: `(b) <I>Heading.</I> (1) Text`."""
    text = marked.lstrip()
    found: list[tuple[str, bool]] = []
    for _ in range(3):
        match = _LABELS.match(text)
        if not match:
            break
        found += [(m.group(2), bool(m.group(1))) for m in _ONE_LABEL.finditer(match.group(1))]
        heading = re.match(rf"{_ITALIC_OPEN}[^{_ITALIC_CLOSE}]*{_ITALIC_CLOSE}[\s\u2014]*", text[match.end():])
        if not heading:
            break
        text = text[match.end() + heading.end():]
    return found if all(_levels(label, italic) for label, italic in found) else []


class _Open:
    """The paragraphs open while a section is read: one per level, shallowest first."""

    def __init__(self) -> None:
        self.entries: list[tuple[int, str, str, str]] = []  # level, key (the label that orders it), segment, label text

    @property
    def innermost(self) -> int:
        return self.entries[-1][0] if self.entries else 0

    def at(self, level: int) -> str | None:
        return next((key for lvl, key, _, _ in self.entries if lvl == level), None)

    def resolve(self, label: str, italic: bool, following: str | None, nested: bool = False) -> tuple[int, str]:
        """The level of `label` and how it fits: `continue`, `new` or `guess`.

        `nested` is true for a label that follows another label in the same <P>, as `(i)` does in
        `(4) <I>Heading</I>—(i) Text`: it opens a child of the label before it rather than a sibling further up."""
        found: dict[int, str] = {}
        for level in _levels(label, italic):
            previous = self.at(level)
            if previous is not None and _next(previous, _LEVEL_KIND[level]) == label:
                found[level] = "continue"
            elif level == self.innermost + 1 and _first(label, _LEVEL_KIND[level]):
                found[level] = "new"
        if len(found) == 2 and nested and found.get(self.innermost + 1) == "new":
            return self.innermost + 1, "new"
        if len(found) == 2:  # a letter or a numeral: the next label decides
            roman = following is not None and following == _next(label, _ROMAN_NUMERAL)
            level = 3 if roman else 1
            return level, found[level]
        if found:
            ((level, how),) = found.items()
            return level, how
        levels = _levels(label, italic)
        fitting = [level for level in levels if level <= self.innermost + 1]
        return (max(fitting) if fitting else min(levels)), "guess"

    def open(self, level: int, key: str, segment: str, label: str) -> None:
        while self.entries and self.entries[-1][0] >= level:
            self.entries.pop()
        self.entries.append((level, key, segment, label))

    @property
    def path(self) -> tuple[str, ...]:
        return tuple(segment for _, _, segment, _ in self.entries)


def parse_paragraphs(div: ET.Element, number: str) -> list[Paragraph]:
    """The labelled paragraphs of a section, each with its parent and its text.

    A paragraph's text is its <P> plus any unlabelled <P> or <FP> that follows, up to the next labelled <P>.
    In a definitions section each defined term also opens a paragraph, labelled by the term, so that the (1) and (2)
    under one definition don't share an IRI with the (1) and (2) under the next.
    """
    blocks: list[tuple[list[tuple[str, bool]], str, str | None]] = []  # the labels a <P> starts with, its text, its term
    for child in div:
        if child.tag == "P":
            labels = _labels_of(_marked(child))
            defined = None if labels else definition_of(child)
            blocks.append((labels, _plain(child), defined[0].rstrip(".") if defined else None))
        elif child.tag == "FP":
            blocks.append(([], _plain(child), None))
    labelled = [labels for labels, _, _ in blocks if labels]

    state = _Open()
    made: list[tuple[tuple[str, ...], str, list[str]]] = []  # path, label text, text pieces
    seen = 0
    for labels, text, term in blocks:
        if term:
            state.open(0, term, slug(term), term)
            made.append((state.path, term, [text]))
            continue
        if not labels:
            if made and text:
                made[-1][2].append(text)
            continue
        seen += 1
        following = labelled[seen][0][0] if seen < len(labelled) else None
        index = 0
        while index < len(labels):
            label, italic = labels[index]
            level, how = state.resolve(label, italic, following if index == len(labels) - 1 else labels[index + 1][0],
                                    nested=index > 0)
            if how == "new" and index + 1 < len(labels):  # "(A)(iii)": a stray label before the sibling it was meant for
                after, after_italic = labels[index + 1]
                next_level, next_how = state.resolve(after, after_italic, following)
                if next_how == "continue" and next_level <= state.innermost:
                    state.open(next_level, after, f"{label}-{after}", f"({label})({after})")
                    index += 2
                    made.append((state.path, state.entries[-1][3], []))
                    continue
            state.open(level, label, label, f"({label})")
            made.append((state.path, state.entries[-1][3], []))
            index += 1
        made[-1][2].append(text)

    return [Paragraph(iri=paragraph_iri(number, path), section_number=number, path=path, label=label,
                      parent_iri=paragraph_iri(number, path[:-1]) if len(path) > 1 else None,
                      text=" ".join(pieces)) for path, label, pieces in made]


def label_path(paragraph: str) -> list[str]:
    """`(h)(2)` gives [`h`, `2`]."""
    return re.findall(r"\(([0-9a-zA-Z]+)\)", paragraph)


def deepest(section: str, path: Sequence[str], known: set[str]) -> tuple[str | None, bool]:
    """The IRI of the deepest paragraph along `path` that exists, and whether the whole path does."""
    for length in range(len(path), 0, -1):
        iri = paragraph_iri(section, path[:length])
        if iri in known:
            return iri, length == len(path)
    return None, False
