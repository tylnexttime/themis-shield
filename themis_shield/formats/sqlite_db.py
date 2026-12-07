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
import time
from pathlib import Path

from .base import Extraction, FormatError, Limits, check_deadline

MAX_VALUE_BYTES = 64 * 1024 * 1024
_FTS_SHADOW = re.compile(r"^(?P<base>.+)_(content|data|idx|docsize|config|segments|segdir|stat|docsize)$")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def extract(path: Path, limits: Limits) -> Extraction:
    result = Extraction("sqlite")
    # Fixed addresses, never the sibling's own name: it is the database's file name plus a suffix, and names never
    # travel (review 4, R4-07).
    for suffix, address in (("-wal", "write-ahead log beside the database"),
                            ("-journal", "rollback journal beside the database")):
        sibling = path.with_name(path.name + suffix)
        if sibling.exists() and sibling.stat().st_size > 0:
            result.hold(address, "residue-uncheckpointed-file")
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error:
        raise FormatError("bad-sqlite") from None
    try:
        con.execute("PRAGMA query_only = 1")
        # A generated column is computed when its row is read; a crafted one (zeroblob(999999999)) would allocate
        # about 1 GB per row. Cap any one value, and treat the schema as untrusted (no unsafe functions in it).
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        con.execute("PRAGMA trusted_schema = OFF")
        # A time budget for the whole database (R2-19): SQLite calls this every 10,000 steps; non-zero interrupts.
        deadline = time.monotonic() + limits.max_sql_seconds
        out_of_time = [False]

        def budget() -> int:
            if time.monotonic() > deadline:
                out_of_time[0] = True
                return 1
            return 0

        con.set_progress_handler(budget, 10_000)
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
            # sqlite_sequence and sqlite_stat* are read like any table (stat4 samples are copies of index keys).
            if kind in ("view", "trigger"):
                result.add(f"{kind} {name} definition", sql, "query")
                continue
            if kind != "table":
                continue
            result.add(f"table name", name, "schema")
            # The definition: column defaults, CHECK lists and generated-column expressions are text too.
            result.add(f"table {name} definition", sql, "query")
            if name in virtual:
                result.add(f"virtual table {name} definition", sql, "query")
                continue                                      # read through its shadow tables, never its module
            shadow = _FTS_SHADOW.match(name)
            is_copy = bool(shadow and shadow.group("base") in fts)
            if is_copy and not name.endswith("_content"):
                result.hold(f"table {name}", "fts-index")
                continue
            # table_xinfo lists generated columns too (table_info does not, and SELECT * returns them: every label
            # after one was shifted and the last value dropped, R2-09). A VIRTUAL generated column (hidden = 2) is
            # computed on every read, so it is never selected: its expression is in the definition above. Stored
            # generated columns (hidden = 3) are data in the file and are read.
            try:
                info = con.execute(f"PRAGMA table_xinfo({_q(name)})").fetchall()
            except sqlite3.DatabaseError:
                result.hold(f"table {name}", "unreadable-table")
                continue
            columns = [row[1] for row in info if row[6] in (0, 3)]
            for column in [row[1] for row in info]:
                result.add(f"table {name} column name", column, "schema")
            blob_bytes = {}
            if not columns:
                continue
            try:
                rows = con.execute(f"SELECT {', '.join(_q(c) for c in columns)} FROM {_q(name)}")
                if [d[0] for d in rows.description] != columns:
                    result.hold(f"table {name}", "column-mismatch")
                    continue
            except sqlite3.DatabaseError:
                result.hold(f"table {name}", "over-time" if out_of_time[0] else "unreadable-table")
                continue
            try:
                cells = _read_rows(result, rows, name, columns, is_copy, cells, blob_bytes, limits)
            except sqlite3.DatabaseError:           # a corrupt page, an over-long value or the time budget
                result.hold(f"table {name}", "over-time" if out_of_time[0] else "unreadable-table")
            for column, size in blob_bytes.items():
                result.hold(f"table {name} column {column} ({size} bytes of BLOB)", "blob")
    finally:
        con.close()
    return result


def _read_rows(result, rows, name, columns, is_copy, cells, blob_bytes, limits) -> int:
    for number, row in enumerate(rows, start=1):
        check_deadline()
        parts = []
        for column, value in zip(columns, row):
            cells += 1
            if isinstance(value, bytes):
                blob_bytes[column] = blob_bytes.get(column, 0) + len(value)
            elif isinstance(value, str) and value.strip():
                parts.append(f"{column}: {value}")
            elif isinstance(value, int) and not isinstance(value, bool):
                parts.append(f"{column}: {value}")
            elif isinstance(value, float):          # a location or an amount is personal data too (R2-22)
                parts.append(f"{column}: {int(value) if value.is_integer() else repr(value)}")
        if cells > limits.max_cells:
            result.hold(f"table {name} from row {number}", "over-limit")
            break
        if parts:
            result.add(f"table {name} row {number}", " | ".join(parts), "copy" if is_copy else "body")
    return cells
