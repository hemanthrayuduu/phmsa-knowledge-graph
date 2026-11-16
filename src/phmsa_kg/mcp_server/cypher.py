"""The guard in front of the free-form `cypher` tool: a query reaches Neo4j only when its text is a single read.

The read transaction is what stops a write. This check stops what a read transaction lets through: `LOAD CSV`, which
Neo4j 5 Community runs over http even in read mode, and procedure calls, a few of which can change settings or reach
outside. It reads the query as Cypher's lexer does, with comments, string literals and quoted names taken out (each
becomes a space or a placeholder), so a keyword hidden in a string is no keyword, and one behind a comment or a line
break is still found. Anything it can't read, such as an unclosed string, is refused.
"""

from __future__ import annotations

import re
import string

ALLOWED_PROCEDURES = frozenset({"db.labels", "db.relationshipTypes", "db.propertyKeys", "db.schema.visualization"})
READ_STARTS = frozenset({"MATCH", "OPTIONAL", "WITH", "UNWIND", "RETURN", "CALL"})  # the clauses a read begins with
WRITES = ("CREATE", "MERGE", "SET", "DELETE", "REMOVE", "DETACH", "FOREACH")
# Every character that ends a line for any reader: a `//` comment ends at the first of them, so that no reader sees
# code where this one saw a comment.
LINE_ENDS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
QUOTED_NAME = "_"  # what a `quoted name` becomes: a name that is no keyword and no allowed procedure
_KEPT = re.escape(string.punctuation)

_LOAD_CSV = re.compile(r"\bLOAD\W*CSV\b", re.IGNORECASE)
_USE = re.compile(r"\bUSE\b", re.IGNORECASE)
_WRITE = re.compile(rf"\b({'|'.join(WRITES)})\b", re.IGNORECASE)
_PLUGIN = re.compile(r"\b(apoc|gds)\s*\.", re.IGNORECASE)
_CALL = re.compile(r"\bCALL\b\s*(?P<name>[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)?", re.IGNORECASE)
_FIRST_WORD = re.compile(r"\s*(\w+)")


class CypherRefused(ValueError):
    """A query the `cypher` tool won't run, and why."""


def code_of(query: str) -> str:
    """The query with each comment and string literal replaced by a space, and each `quoted name` by a placeholder
    name. Raises CypherRefused on an unclosed string, comment or quoted name."""
    out: list[str] = []
    at, end = 0, len(query)
    while at < end:
        char = query[at]
        if query.startswith("//", at):
            at += 2
            while at < end and query[at] not in LINE_ENDS:
                at += 1
            out.append(" ")
        elif query.startswith("/*", at):
            close = query.find("*/", at + 2)
            if close < 0:
                raise CypherRefused("The query has an unclosed /* comment.")
            out.append(" ")
            at = close + 2
        elif char in "'\"":
            at += 1
            while at < end and query[at] != char:
                at += 2 if query[at] == "\\" else 1  # an escaped character, the quote included, ends nothing
            if at >= end:
                raise CypherRefused("The query has an unclosed string.")
            out.append(" ")
            at += 1
        elif char == "`":
            at += 1
            while at < end and not (query[at] == "`" and query[at + 1:at + 2] != "`"):
                at += 2 if query[at] == "`" else 1  # `` is a backtick inside the name
            if at >= end:
                raise CypherRefused("The query has an unclosed `quoted name`.")
            out.append(f" {QUOTED_NAME} ")
            at += 1
        else:
            out.append(char)
            at += 1
    # Any other character that is neither a word character, ASCII punctuation nor white space (a no-break space, a
    # zero-width mark) reads as a space, so it can't sit between two keywords unseen.
    return re.sub(rf"[^\w\s{_KEPT}]", " ", "".join(out))


def checked_cypher(query: str) -> str:
    """`query` when it is one read statement; CypherRefused, saying why, when it isn't. The query is run as written:
    the check reads a copy without its comments and strings."""
    code = code_of(query).strip()
    if code.endswith(";"):  # one statement may end with a semicolon
        code = code[:-1].rstrip()
    if ";" in code:
        raise CypherRefused("Only one statement is allowed: the query has a semicolon inside it.")
    if not code:
        raise CypherRefused("The query is empty.")
    if _LOAD_CSV.search(code):
        raise CypherRefused("LOAD CSV is refused: the tool reads the graph, and never a file or a URL.")
    if _USE.search(code):
        raise CypherRefused("USE is refused: the tool reads the project's database only.")
    write = _WRITE.search(code)
    if write:
        raise CypherRefused(f"{write.group(1).upper()} is refused: the tool runs reads only.")
    plugin = _PLUGIN.search(code)
    if plugin:
        raise CypherRefused(f"The {plugin.group(1).lower()} plugin's procedures and functions are refused.")
    for call in _CALL.finditer(code):
        name = re.sub(r"\s+", "", call.group("name") or "")
        if name not in ALLOWED_PROCEDURES:
            what = f"CALL {name}" if name and name != QUOTED_NAME else "A CALL subquery or a quoted procedure name"
            raise CypherRefused(f"{what} is refused: the only procedures allowed are "
                                f"{', '.join(sorted(ALLOWED_PROCEDURES))}.")
    first = _FIRST_WORD.match(code)
    if not first or first.group(1).upper() not in READ_STARTS:
        raise CypherRefused("Only a read is allowed: a query that begins with MATCH, OPTIONAL MATCH, WITH, UNWIND, "
                            "RETURN or one of the allowed CALLs.")
    return query


def plain(value):
    """A value from a Neo4j record as JSON data: dates and times as ISO text, anything else unknown as text. A node's
    `embedding` (its search vector) is left out: it is no evidence, and it would fill the size limit."""
    if isinstance(value, dict):
        return {str(key): plain(inner) for key, inner in value.items() if key != "embedding"}
    if isinstance(value, list | tuple):
        return [plain(inner) for inner in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if hasattr(value, "iso_format"):  # neo4j.time types
        return value.iso_format()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def keyed(value, key: str = ""):
    """Every string, number and boolean in a value with the key it is held under, depth first, in order. A list's
    items are held under the list's key."""
    if isinstance(value, dict):
        for inner_key, inner in value.items():
            yield from keyed(inner, str(inner_key))
    elif isinstance(value, list):
        for inner in value:
            yield from keyed(inner, key)
    else:
        yield key, value
