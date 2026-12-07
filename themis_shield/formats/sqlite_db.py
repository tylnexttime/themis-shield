"""Single-file SQLite databases (the format of a local app's store, a memory database, a mobile backup).

Opened read-only and immutable (mode=ro&immutable=1): never written, nothing attached, no trigger or view executed
(views are read as SQL text, never queried). Every table's schema (table and column names) and every text cell is a
surface; integers are kept (IDs, phone numbers, ages); non-integer floats are not text.

Held as unreadable, because they can hold personal data this adapter cannot read as text:
- BLOB values (an embedding vector can be partly inverted back to text; a picture is a picture);
- full-text-search index tables (the index stores the documents' terms in binary pages);
- free pages (deleted rows remain until VACUUM) and -wal / -journal files beside the database (immutable mode does
  not read them, so their rows are NOT in the extraction);
- deleted data inside pages still in use (DD-50): a row deleted without secure_delete stays in its page, in a free
  block or in the unallocated gap. Page splits during ordinary inserts leave stale copies of rows that still exist
  there too, so free space alone proves nothing: the free space of every b-tree page is compared with the live cells,
  and only data that is not a copy of live data holds the file (the rule is above _RUNS).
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
        try:
            roots = [row[0] for row in con.execute("SELECT rootpage FROM sqlite_master")]
        except sqlite3.DatabaseError:
            raise FormatError("bad-sqlite") from None
        residue = _residue_pages(path, roots, limits)
        if residue is None:
            result.hold("free space inside pages in use (not checked: over the limits)", "residue-deleted-data")
        elif residue:
            result.hold(f"deleted data inside pages in use ({residue} pages)", "residue-deleted-data")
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


# --- DD-50: deleted data inside pages still in use -----------------------------------------------------------------
#
# The rule. A b-tree page's free space (the bodies of its free blocks, and the unallocated gap between the cell-pointer
# array and the cell content area) holds stale bytes: deleted rows and the old values of updated rows, but also stale
# copies of rows that still exist (a page split or rebuild copies cells elsewhere and leaves the old bytes behind), so
# free space alone proves nothing (the first attempt flagged clean databases). Fragmented bytes (at most 3 per
# fragment) are too small to hold a value and are not read. Every run of 4 or more printable characters in the free
# space is compared with the printable runs of the LIVE cells of the same database (every cell of every b-tree
# reached from the schema, read raw from the pages: a run that crosses from one column into the next is compared with
# the same columns as stored, header bytes included).
#
# - In a free block (where SQLite puts a freed cell, intact but for its first 4 bytes): the run must lie inside one
#   live run. Tolerated: up to 4 leading characters written over (an older free block's header, a cell pointer), and
#   when the run is cut (more stale bytes follow it, or SQLite gave the end of the block to a new cell), up to 4
#   trailing characters or the head of a second stale cell (at most 16 bytes, checked against the first 8 raw bytes
#   of the live cells). The last run of a block whose bytes end as a record ends (_freed_cell: a record header and
#   exactly that much body, text valid, plus at most a 3-byte fragment) is not cut: read strictly to the record end.
# - At the end of the gap (where SQLite moves the content start past a deleted lowest cell): the same, and if the
#   bytes there parse as one whole leaf cell ending exactly at the content start (a well-formed record of exactly the
#   right length), that strict answer stands. Otherwise, as inside the gap:
# - Inside the gap: remnants of older layouts of the page, written over each other at any byte (measured: "Lane,
#   UnLane, Unit", "IolantheIolanthe Ma"), which no copy test can tell from new text. A run counts only if it holds 8
#   characters in a row that no 4-character piece of any live run covers: text new to the database.
#
# Anything not explained is residue: the page counts, and the file is held ("residue-deleted-data").
#
# Why it is correct: a stale copy is byte-for-byte the cell it copies, so its runs are found; a deleted row or the old
# value of a shrunk update is in no live cell, so it is found only if, after the tolerances above, it is also inside a
# live run (then it tells nothing the extraction does not already show). A row grown by an update leaves its old value
# inside the new one: not held, nothing is lost. secure_delete zeroes freed cells: nothing printable stays. Free pages
# (and the overflow pages of deleted rows, which go to the freelist) are reported by freelist_count above; -wal and
# -journal files are held by name above (immutable mode reads neither, and neither does this scan).
# Known limit: deleted text that a later rebuild of the page pushed inside the gap is held only when it is new to the
# database (8 characters in a row in no live run), not when it repeats live values piece by piece.
#
# Bounds: pages are read one at a time (twice: live cells, then free space) and the time budget is checked per page;
# the live runs are capped at max_text_chars and the live cells at max_cells, and the substring searches at
# _SCAN_BYTES in all (over any of them the free space is held as not checked); the live runs are sorted once, so most
# runs are answered by binary search; the gram filter is a fixed 8 MB. A page whose header does not hold together
# (cells past the page, a free block chain that loops or leaves the page, a child out of range or reached twice, a
# tree deeper than 64) refuses the file ("bad-sqlite").

_RUNS = {
    1: re.compile(rb"(?:[\x20-\x7e]|[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}){4,}"),
    2: re.compile(rb"(?:[\x20-\x7e]\x00){4,}"),                      # UTF-16le: ASCII characters only
    3: re.compile(rb"(?:\x00[\x20-\x7e]){4,}"),                      # UTF-16be
}
_SEP = b"\xff"                     # never inside a run of any encoding above
_HEAD = 8                          # raw bytes kept of each live cell's start
_JUNCTION = 16                     # longest head of a second stale cell after a first one
_MIN = 4                           # characters in the shortest run read
_LEAD = 4                          # leading characters of a run that may be written over (see copied())
_TRAIL = 4                         # trailing characters of a run that may be written over (see explained())
_GRAM = 4                          # characters per gram in the gap check (see novel())
_NOVEL = 8                         # characters in a row no live gram covers: new text, not a remnant
_BITS = 1 << 26                    # bits in the gram filter (8 MB)
_SCAN_BYTES = 8 << 30              # bytes of live runs searched for one database (over it: not checked)
_ONE, _ZERO = bytes((1,)), bytes((0,))
_TREE_TYPES = {2: 12, 5: 12, 10: 8, 13: 8}   # page type -> b-tree page header size (interior 12, leaf 8)
_MAX_DEPTH = 64


class _BadPage(Exception):
    pass


class _OverBudget(Exception):
    pass


def _u16(data, at):
    return int.from_bytes(data[at:at + 2], "big")


def _page_layout(data: bytes, number: int, usable: int, pages: int):
    """Header, cell offsets, free blocks and children of one b-tree page; _BadPage if they do not hold together."""
    base = 100 if number == 1 else 0
    if len(data) < base + 8 or data[base] not in _TREE_TYPES:
        raise _BadPage
    kind = data[base]
    header = _TREE_TYPES[kind]
    count = _u16(data, base + 3)
    content = _u16(data, base + 5) or 65536
    pointers_end = base + header + 2 * count
    if pointers_end > content or content > usable:
        raise _BadPage
    cells = []
    for i in range(count):
        offset = _u16(data, base + header + 2 * i)
        if not content <= offset < usable:
            raise _BadPage
        cells.append(offset)
    blocks = []
    at = _u16(data, base + 1)
    floor = content
    while at:
        if at < floor or at + 4 > usable:
            raise _BadPage
        size = _u16(data, at + 2)
        if size < 4 or at + size > usable:
            raise _BadPage
        blocks.append((at, size))
        floor = at + size                          # strictly increasing: a chain cannot loop
        at = _u16(data, at)
    children = []
    if kind in (2, 5):
        children.append(int.from_bytes(data[base + 8:base + 12], "big"))
        for offset in cells:
            if offset + 4 > usable:
                raise _BadPage
            children.append(int.from_bytes(data[offset:offset + 4], "big"))
        if any(not 1 <= child <= pages for child in children):
            raise _BadPage
    return base, header, cells, content, pointers_end, blocks, children


def _tree_pages(handle, roots, page_size: int, usable: int, pages: int):
    """Yield (number, data, layout) for every page of every b-tree, each page read once, depth-first."""
    seen = set()
    stack = [(root, 0) for root in reversed(sorted(set(roots)))]
    while stack:
        check_deadline()
        number, depth = stack.pop()
        if number in seen or depth > _MAX_DEPTH or not 1 <= number <= pages:
            raise _BadPage
        seen.add(number)
        handle.seek((number - 1) * page_size)
        data = handle.read(page_size)
        if len(data) != page_size:
            raise _BadPage
        layout = _page_layout(data, number, usable, pages)
        for child in reversed(layout[6]):
            stack.append((child, depth + 1))
        yield number, data, layout


def _varint(data: bytes, at: int):
    """(value, next offset) of the SQLite varint at ``at``; None past the end."""
    value = 0
    for i in range(9):
        if at + i >= len(data):
            return None
        byte = data[at + i]
        if i == 8:
            return (value << 8) | byte, at + 9
        value = (value << 7) | (byte & 0x7F)
        if byte < 0x80:
            return value, at + i + 1
    return None


def _serial_size(serial: int):
    if serial >= 12:
        return (serial - 12) // 2
    return (0, 1, 2, 3, 4, 6, 8, 8, 0, 0, None, None)[serial]


def _ends_with_cell(region: bytes, page_type: int, usable: int) -> bool:
    """True when the region ends with one whole leaf cell (a well-formed record of exactly the right length): what a
    deleted lowest cell leaves at the end of the gap. Each start is tried once; parsing stops at the first bad byte."""
    if page_type not in (10, 13):
        return False
    table = page_type == 13
    most = usable - 35 if table else (usable - 12) * 64 // 255 - 23
    least = (usable - 12) * 32 // 255 - 23
    for start in range(len(region) - 2, max(-1, len(region) - usable - 1), -1):
        parsed = _varint(region, start)
        if parsed is None:
            continue
        payload, at = parsed
        if table:
            parsed = _varint(region, at)
            if parsed is None:
                continue
            at = parsed[1]
        local = payload
        if payload > most:
            spill = least + (payload - least) % (usable - 4)
            local = (spill if spill <= most else least) + 4
        if at + local != len(region) or payload < 1:
            continue
        parsed = _varint(region, at)
        if parsed is None or not 1 <= parsed[0] <= min(payload, local):
            continue
        header = parsed[0]
        header_end, at = at + header, parsed[1]
        body = 0
        while at < header_end:
            parsed = _varint(region, at)
            if parsed is None or _serial_size(parsed[0]) is None:
                break
            body += _serial_size(parsed[0])
            at = parsed[1]
        else:
            if at == header_end and body == payload - header:
                return True
    return False


def _serials(region: bytes, at: int, stop: int):
    """The serial types from ``at`` to exactly ``stop``; None if they do not end there."""
    types = []
    while at < stop:
        parsed = _varint(region, at)
        if parsed is None or _serial_size(parsed[0]) is None:
            return None
        types.append(parsed[0])
        at = parsed[1]
    return types if at == stop else None


def _record_fits(region: bytes, body: int, types, codec: str, stop: int) -> bool:
    """The body from ``body`` holds exactly these values up to ``stop``, every text value valid."""
    if body + sum(_serial_size(serial) for serial in types) != stop:
        return False
    for serial in types:
        size = _serial_size(serial)
        if serial >= 13 and serial % 2:
            try:
                region[body:body + size].decode(codec)
            except UnicodeDecodeError:
                return False
        body += size
    return True


def _freed_cell(region: bytes, codec: str):
    """Where a free block's body ends as a freed cell ends: the number of bytes after the last record (0 to 3: SQLite
    adds a fragment that follows a freed cell to its block), or None when no record ends there (the block's end was
    cut: SQLite gives the end of a free block to a new cell). A record ends there when, from some byte, a record
    header (hdrlen, then at least two serial types ending exactly hdrlen bytes on) is followed by exactly that much
    body, its text values valid in the database's encoding. The block's own header overwrote the first 4 bytes of its
    first cell, hdrlen included in a small cell: then the serial types left (at least two) may start the block's body
    and fill it exactly. Several fits: the most bytes after (the reading that cuts least)."""
    fits = set()
    for start in range(len(region) - 2):
        parsed = _varint(region, start)
        if parsed is None or not 2 <= parsed[0] <= len(region) - start:
            continue
        types = _serials(region, parsed[1], start + parsed[0])
        if types is None or len(types) < 2:
            continue
        for after in range(4):
            if _record_fits(region, start + parsed[0], types, codec, len(region) - after):
                fits.add(after)
    at, types = 0, []
    while at < len(region):
        parsed = _varint(region, at)
        if parsed is None or _serial_size(parsed[0]) is None:
            break
        types.append(parsed[0])
        at = parsed[1]
        if len(types) >= 2 and _record_fits(region, at, types, codec, len(region)):
            fits.add(0)
            break
    return max(fits) if fits else None


def _free_regions(data: bytes, layout, page_size: int, usable: int):
    base, header, cells, content, pointers_end, blocks, _children = layout
    regions = [("block", data[at + 4:at + size]) for at, size in blocks]   # the first 4 bytes are its own header
    start = pointers_end
    if page_size >= 16384:
        # Stale cell pointers at the start of the gap: on pages this large their bytes can be printable.
        while start + 2 <= content and pointers_end <= _u16(data, start) < usable:
            start += 2
    if start < content:
        regions.append(("gap", data[start:content]))
    return regions


def _residue_pages(path: Path, roots, limits: Limits, report=None):
    """The number of b-tree pages whose free space holds data that is not a copy of a live cell; None if over the
    limits (not checked). Raises FormatError("bad-sqlite") for a page that does not hold together."""
    from bisect import bisect_left
    try:
        roots = [1] + [int(r) for r in roots if r]
        with open(path, "rb") as handle:
            head = handle.read(100)
            if len(head) < 100 or not head.startswith(b"SQLite format 3\x00"):
                raise _BadPage
            page_size = _u16(head, 16)
            page_size = 65536 if page_size == 1 else page_size
            if page_size < 512 or page_size & (page_size - 1):
                raise _BadPage
            usable = page_size - head[20]
            if usable < 480:
                raise _BadPage
            encoding = int.from_bytes(head[56:60], "big") or 1
            runs = _RUNS.get(encoding)
            if runs is None:
                raise _BadPage
            width = 1 if encoding == 1 else 2
            codec = {1: "utf-8", 2: "utf-16-le", 3: "utf-16-be"}[encoding]
            handle.seek(0, 2)
            pages = handle.tell() // page_size
            # Pass 1: the printable runs of every live cell, and the first bytes of every live cell.
            live = set()
            size = 0
            heads = []
            with_free = []
            for number, data, layout in _tree_pages(handle, roots, page_size, usable, pages):
                cells, blocks = layout[2], layout[5]
                ends = sorted(set(cells) | {at for at, _size in blocks} | {usable})
                for offset in cells:
                    end = ends[bisect_left(ends, offset + 1)]
                    cell = data[offset:end]
                    heads.append(cell[:_HEAD])
                    for match in runs.finditer(cell):
                        piece = match.group()
                        if piece not in live:
                            live.add(piece)
                            size += len(piece)
                if size > limits.max_text_chars or len(heads) > limits.max_cells:
                    return None
                if blocks or layout[4] < layout[3]:
                    with_free.append(number)
            heads.sort()
            forward = sorted(live)
            backward = sorted(piece[::-1] for piece in live)
            del live

            def starts(table, text: bytes) -> bool:
                i = bisect_left(table, text)
                return i < len(table) and table[i].startswith(text)

            joined = _SEP.join(forward)
            scanned = [0]

            def inside(text: bytes) -> bool:
                """A substring search of all live runs, within _SCAN_BYTES in all (_OverBudget past it)."""
                scanned[0] += len(joined)
                if scanned[0] > _SCAN_BYTES:
                    raise _OverBudget
                check_deadline()
                return text in joined

            def found(run: bytes) -> bool:
                """The run is inside one live run. The start or the end of a live run (a copy cut at one end) is found
                by binary search; anything else by a substring search."""
                return quick(run) or inside(run)

            def quick(run: bytes) -> bool:
                return starts(forward, run) or starts(backward, run[::-1])

            def is_head(raw: bytes) -> bool:
                return starts(heads, raw)

            def explained(region: bytes, start: int, end: int, cut: bool, found) -> bool:
                run = region[start:end]
                if found(run):
                    return True
                if not cut:     # it ends where its free block ends, as a freed cell does: no tolerance at the end
                    return False
                if any(found(run[:-trail]) for trail in range(1, min(_TRAIL * width, len(run) - 1) + 1)):
                    return True                             # a few bytes written over (an older free block's header)
                return any(found(run[:split]) and is_head(region[start + split:start + split + _HEAD])
                           for split in range(max(1, len(run) - _JUNCTION), len(run)))   # a second stale cell's head

            grams = None
            gram = _GRAM * width

            def novel(run: bytes) -> bool:
                """True when the run holds _NOVEL characters in a row that no live gram covers."""
                nonlocal grams
                if grams is None:
                    grams = bytearray(_BITS // 8)
                    for count, piece in enumerate(forward):
                        if not count % 4096:
                            check_deadline()
                        for i in range(len(piece) - gram + 1):
                            h = hash(piece[i:i + gram]) & (_BITS - 1)
                            grams[h >> 3] |= 1 << (h & 7)
                covered = bytearray(len(run))
                for i in range(len(run) - gram + 1):
                    h = hash(run[i:i + gram]) & (_BITS - 1)
                    if grams[h >> 3] >> (h & 7) & 1:
                        covered[i:i + gram] = _ONE * gram
                return _ZERO * (_NOVEL * width) in covered

            def strict(region: bytes, start: int, end: int, cut: bool) -> bool:
                most = min(_LEAD * width, end - start - 1)
                core = region[start + most:max(start + most + 1, end - _JUNCTION)]
                # Every reading in explained() keeps the core: if it is in no live run, none of them can be.
                # The binary searches first; the substring searches (budgeted) only when they do not answer.
                return (quick(region[start:end])
                        or any(explained(region, start + lead, end, cut, quick) for lead in range(most + 1))
                        or (found(core) and any(explained(region, start + lead, end, cut, found)
                                                for lead in range(most + 1))))

            known: dict = {}

            def copied(kind: str, region: bytes, start: int, end: int, page_type: int) -> bool:
                """Is this run of the free space a copy of live data? Up to _LEAD leading characters may belong to
                something written over the stale bytes (an older free block's size, a cell pointer, a piece of an
                older layout of the page); the end of a run is cut when more stale bytes follow it."""
                run = region[start:end]
                if kind == "block" and end == len(region):
                    # The end of a free block: where a freed cell ended (its last run is not cut: read strictly, up
                    # to the end of its record), or where SQLite gave the rest of the block to a new cell (cut).
                    after = _freed_cell(region, codec)
                    if after is None:
                        return strict(region, start, end, True)
                    end -= -(-after // width) * width           # whole characters (UTF-16: 2 bytes each)
                    return end - start < _MIN * width or strict(region, start, end, False)
                if kind == "block":
                    key = (run, region[end:end + _HEAD])
                    if key not in known:
                        if len(known) >= 100_000:
                            known.clear()
                        known[key] = strict(region, start, end, True)
                    return known[key]
                if end < len(region):
                    # Inside the gap: remnants of older layouts of the page (a page rebuilt by a split, or
                    # defragmented), written over each other at any byte. Only text new to the database counts (a
                    # copy of live data is never new: the readings of strict() could not change the answer).
                    return quick(run) or not novel(run)
                # The end of the gap, where the content area now starts: the head of an older cell cut there, or
                # remnants as above, or a deleted lowest cell (SQLite moves the content start past it). A whole
                # cell ending exactly there is read strictly; anything else as a remnant.
                if strict(region, start, end, True):
                    return True
                return not _ends_with_cell(region, page_type, usable) and not novel(run)

            # Pass 2: the free space of every page that has some, read again one page at a time.
            flagged = 0
            for number in with_free:
                check_deadline()
                handle.seek((number - 1) * page_size)
                data = handle.read(page_size)
                layout = _page_layout(data, number, usable, pages)
                residue = [(kind, region, m) for kind, region in _free_regions(data, layout, page_size, usable)
                           for m in runs.finditer(region)
                           if not copied(kind, region, m.start(), m.end(), data[layout[0]])]
                if residue:
                    flagged += 1
                    if report is not None:                  # a maintainer's probe only; never in an extraction
                        report.extend((number, data[layout[0]], kind, region[max(0, m.start() - 12):m.end() + 12])
                                      for kind, region, m in residue)
            return flagged
    except _OverBudget:
        return None
    except (_BadPage, OSError, ValueError, TypeError, OverflowError):
        raise FormatError("bad-sqlite") from None


def pages_with_residue(path, report=None) -> int | None:
    """The number of pages in use that hold deleted data (a maintainer's probe; extract() is the real entry)."""
    path = Path(path)
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    try:
        roots = [row[0] for row in con.execute("SELECT rootpage FROM sqlite_master")]
    finally:
        con.close()
    from .base import DEFAULT_LIMITS
    return _residue_pages(path, roots, DEFAULT_LIMITS, report)
