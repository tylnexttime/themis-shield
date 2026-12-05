"""Single-file SQLite databases (the format of a local app's store, a memory database, a mobile backup).

Opened read-only and immutable (mode=ro&immutable=1): never written, nothing attached, no trigger or view executed
(views are read as SQL text, never queried). Every table's schema (table and column names) and every text cell is a
surface; integers are kept (IDs, phone numbers, ages); non-integer floats are not text.

Held as unreadable, because they can hold personal data this adapter cannot read as text:
- BLOB values (an embedding vector can be partly inverted back to text; a picture is a picture);
- full-text-search index tables (the index stores the documents' terms in binary pages);
- free pages (deleted rows remain until VACUUM) and -wal / -journal files beside the database (immutable mode does
  not read them, so their rows are NOT in the extraction).
Full-text-search content tables are read, marked as copies: a stale copy can differ from the source table.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .base import Extraction, FormatError, Limits

_FTS_SHADOW = re.compile(r"^(?P<base>.+)_(content|data|idx|docsize|config|segments|segdir|stat|docsize)$")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def extract(path: Path, limits: Limits) -> Extraction:
    result = Extraction("sqlite")
    for suffix in ("-wal", "-journal", "-shm"):
        sibling = path.with_name(path.name + suffix)
        if sibling.exists() and sibling.stat().st_size > 0 and suffix != "-shm":
            result.hold(sibling.name, "residue-uncheckpointed-file")
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error:
        raise FormatError("bad-sqlite") from None
    try:
        con.execute("PRAGMA query_only = 1")
        try:
            objects = con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall()
        except sqlite3.DatabaseError:
            raise FormatError("bad-sqlite") from None
        free = con.execute("PRAGMA freelist_count").fetchone()[0]
        if free:
            result.hold(f"free pages ({free})", "residue-deleted-data")
        virtual = {name for kind, name, _, sql in objects
                   if kind == "table" and sql and re.match(r"\s*CREATE\s+VIRTUAL\s+TABLE", sql, re.I)}
        fts = {name for name in virtual if re.search(r"USING\s+fts\d", next(s for k, n, _, s in objects if n == name),
                                                      re.I)}
        cells = 0
        for kind, name, _table, sql in objects:
            if name.startswith("sqlite_"):
                continue
            if kind in ("view", "trigger"):
                result.add(f"{kind} {name} definition", sql, "query")
                continue
            if kind != "table":
                continue
            result.add(f"table name", name, "schema")
            if name in virtual:
                result.add(f"virtual table {name} definition", sql, "query")
                continue                                      # read through its shadow tables, never its module
            shadow = _FTS_SHADOW.match(name)
            is_copy = bool(shadow and shadow.group("base") in fts)
            if is_copy and not name.endswith("_content"):
                result.hold(f"table {name}", "fts-index")
                continue
            columns = [row[1] for row in con.execute(f"PRAGMA table_info({_q(name)})")]
            for column in columns:
                result.add(f"table {name} column name", column, "schema")
            blob_bytes = {}
            try:
                rows = con.execute(f"SELECT * FROM {_q(name)}")
            except sqlite3.DatabaseError:
                result.hold(f"table {name}", "unreadable-table")
                continue
            for number, row in enumerate(rows, start=1):
                parts = []
                for column, value in zip(columns, row):
                    cells += 1
                    if isinstance(value, bytes):
                        blob_bytes[column] = blob_bytes.get(column, 0) + len(value)
                    elif isinstance(value, str) and value.strip():
                        parts.append(f"{column}: {value}")
                    elif isinstance(value, int) and not isinstance(value, bool):
                        parts.append(f"{column}: {value}")
                    elif isinstance(value, float) and value.is_integer():
                        parts.append(f"{column}: {int(value)}")
                if cells > limits.max_cells:
                    result.hold(f"table {name} from row {number}", "over-limit")
                    break
                if parts:
                    result.add(f"table {name} row {number}", " | ".join(parts), "copy" if is_copy else "body")
            for column, size in blob_bytes.items():
                result.hold(f"table {name} column {column} ({size} bytes of BLOB)", "blob")
    finally:
        con.close()
    return result
