"""DD-50: deleted data inside SQLite pages still in use (a row deleted without secure_delete stays in its page).

The free space of every b-tree page (free blocks and the unallocated gap) is compared with the live cells: a stale copy
of a row that still exists (page splits leave them during ordinary inserts) is not held; a deleted row, or the old value
of an update that shrank a row, is. Every database is built here, from scratch, with invented values only. Each "held"
test checks that the database has NO free page, so the old check (free pages only) did not hold it.
"""

from __future__ import annotations

import random
import sqlite3
import struct
import time
from pathlib import Path

import pytest

from themis_shield.formats import FormatError, Limits, extract
from themis_shield.formats import sqlite_db

IN_USE = "deleted data inside pages in use"
FIRST = ["Quillon", "Maresta", "Tovrin", "Ysolde", "Brannick", "Ellowyn", "Corvath", "Idrena", "Pellam", "Saffiel"]
LAST = ["Dunmarrow", "Vexholt", "Ashcombe", "Rendlesham", "Tarrowby", "Gilravel", "Orsk", "Whitlecombe"]


def _people(count: int, seed: int = 11):
    rnd = random.Random(seed)
    return [(i + 1, f"{rnd.choice(FIRST)} {rnd.choice(LAST)}", f"{rnd.randint(1, 999)} Larkspur Row, Unit {i}",
             f"04{rnd.randint(10_000_000, 99_999_999)}", rnd.randint(18, 90), "memo " * rnd.randint(0, 30))
            for i in range(count)]


def _build(path: Path, rows, after=(), indexes=0, secure=False, page_size=None, encoding=None, without_rowid=False,
           big_every=0) -> Path:
    con = sqlite3.connect(path, isolation_level=None)
    if page_size:
        con.execute(f"PRAGMA page_size = {page_size}")
    if encoding:
        con.execute(f"PRAGMA encoding = '{encoding}'")
    if secure:
        con.execute("PRAGMA secure_delete = ON")
    tail = " WITHOUT ROWID" if without_rowid else ""
    con.execute("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT, address TEXT, phone TEXT, age INTEGER,"
                f" notes TEXT){tail}")
    for number, columns in enumerate(["name", "phone, age", "address"][:indexes]):
        con.execute(f"CREATE INDEX people_{number} ON people ({columns})")
    data = rows if isinstance(rows, list) else _people(rows)
    if big_every:                                   # long values spill to overflow pages
        data = [row[:5] + ("Lorem ipsum " * 400,) if row[0] % big_every == 0 else row for row in data]
    con.execute("BEGIN")
    con.executemany("INSERT INTO people VALUES (?, ?, ?, ?, ?, ?)", data)
    con.execute("COMMIT")
    for statement in after:
        con.execute(statement)
    con.close()
    return path


def _probe_shape(path: Path, rows: int, after=(), index=False) -> Path:
    """The shape of the maintainer's probe (tools/probe_sqlite_residue.py): Person i, a note of i % 200 x's."""
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT, note TEXT)")
    if index:
        con.execute("CREATE INDEX t_name ON t (name)")
    con.execute("BEGIN")
    con.executemany("INSERT INTO t (name, note) VALUES (?, ?)", [(f"Person {i}", "x" * (i % 200)) for i in range(rows)])
    con.execute("COMMIT")
    for statement in after:
        con.execute(statement)
    con.close()
    return path


def _free_pages(path: Path) -> int:
    con = sqlite3.connect(path)
    try:
        return con.execute("PRAGMA freelist_count").fetchone()[0]
    finally:
        con.close()


def _residue(extraction) -> list:
    return [u for u in extraction.unreadable if u.reason == "residue-deleted-data"]


def _assert_held(path: Path, *secrets: str) -> None:
    assert _free_pages(path) == 0           # the old check (free pages) would not hold this file
    e = extract(path)
    residue = _residue(e)
    assert len(residue) == 1 and residue[0].address.startswith(IN_USE + " (") and not e.complete
    assert residue[0].address.endswith(" pages)") and all(s not in residue[0].address for s in secrets)


def _assert_clean(path: Path) -> None:
    e = extract(path)
    assert _residue(e) == [], [u.address for u in _residue(e)]
    assert sqlite_db.pages_with_residue(path) == 0


# ------------------------------------------------------------------------------------------------- clean: not held
@pytest.mark.parametrize("shape", [
    "one row", "probe 5,000 rows", "probe 5,000 rows with an index", "20,000 rows, three indexes",
    "page size 1024, two indexes", "page size 65536, two indexes", "without rowid, two indexes",
    "UTF-16le, two indexes", "rows on overflow pages", "updates that grow rows", "insert-select doubling"])
def test_clean_databases_are_not_held(tmp_path, shape):
    p = tmp_path / "clean.db"
    if shape == "one row":
        _build(p, 1)
    elif shape == "probe 5,000 rows":
        _probe_shape(p, 5000)
    elif shape == "probe 5,000 rows with an index":
        _probe_shape(p, 5000, index=True)
    elif shape == "20,000 rows, three indexes":
        _build(p, 20000, indexes=3)
    elif shape == "page size 1024, two indexes":
        _build(p, 5000, indexes=2, page_size=1024)
    elif shape == "page size 65536, two indexes":
        _build(p, 20000, indexes=2, page_size=65536)
    elif shape == "without rowid, two indexes":
        _build(p, 5000, indexes=2, without_rowid=True)
    elif shape == "UTF-16le, two indexes":
        _build(p, 5000, indexes=2, encoding="UTF-16le")
    elif shape == "rows on overflow pages":
        _build(p, 3000, indexes=1, big_every=7)
    elif shape == "updates that grow rows":                 # the old value is inside the new one: nothing is lost
        _build(p, 3000, ["UPDATE people SET notes = notes || ' and more and more' WHERE id % 3 = 0"], indexes=1)
    else:
        _build(p, 10, ["INSERT INTO people SELECT NULL, name, address, phone, age, notes FROM people"] * 10,
               indexes=2)
    _assert_clean(p)


def test_vacuum_after_delete_is_not_held(tmp_path):
    p = _build(tmp_path / "v.db", 5000, ["DELETE FROM people WHERE id % 3 = 0", "VACUUM"], indexes=2)
    _assert_clean(p)
    p2 = _probe_shape(tmp_path / "v2.db", 50, ["DELETE FROM t WHERE id = 20", "VACUUM"])
    _assert_clean(p2)


@pytest.mark.parametrize("deletes", ["DELETE FROM people WHERE id = 2345", "DELETE FROM people WHERE id % 3 = 0"])
def test_secure_delete_is_not_held(tmp_path, deletes):
    p = _build(tmp_path / "s.db", 5000, [deletes], indexes=2, secure=True)
    e = extract(p)
    assert not [u for u in _residue(e) if u.address.startswith(IN_USE)]
    probe = _probe_shape(tmp_path / "s2.db", 50, ["PRAGMA secure_delete = ON", "DELETE FROM t WHERE id = 20"])
    assert not _residue(extract(probe))


# --------------------------------------------------------------------------------------------- deleted data: held
SECRET = (99, "Zephyrine Quolltravers", "17 Obsidian Wharf, Unit 404", "0419283746", 41, "parole officer visits")


def _with_secret(count: int, position: int):
    rows = _people(count)
    rows[position - 1] = (position,) + SECRET[1:]
    return rows


@pytest.mark.parametrize("position", [1, 25, 50])
def test_deleted_row_is_held_first_middle_last(tmp_path, position):
    p = _build(tmp_path / "d.db", _with_secret(50, position), [f"DELETE FROM people WHERE id = {position}"])
    _assert_held(p, "Zephyrine", "Quolltravers")


def test_deleted_row_one_of_many_pages_with_indexes_is_held(tmp_path):
    p = _build(tmp_path / "d.db", _with_secret(20000, 12345), ["DELETE FROM people WHERE id = 12345"], indexes=2)
    _assert_held(p, "Zephyrine")


def test_deleted_row_utf16_is_held(tmp_path):
    p = _build(tmp_path / "d.db", _with_secret(3000, 1234), ["DELETE FROM people WHERE id = 1234"],
               encoding="UTF-16le")
    _assert_held(p, "Zephyrine")


def test_update_that_shrinks_a_row_is_held(tmp_path):
    p = _build(tmp_path / "u.db", _with_secret(60, 30), ["UPDATE people SET notes = '' WHERE id = 30"])
    _assert_held(p, "parole")


@pytest.mark.parametrize("label, after", [
    ("delete last row", ["DELETE FROM t WHERE id = 50"]),
    ("delete first row", ["DELETE FROM t WHERE id = 1"]),
    ("update shrinks a row", ["UPDATE t SET note = '' WHERE id = 49"]),
])
def test_probe_shapes_deleted_are_held(tmp_path, label, after):
    p = _probe_shape(tmp_path / "p.db", 50, after)
    _assert_held(p, "Person")
    assert sqlite_db.pages_with_residue(p) == 1, label


def test_probe_shape_delete_middle_of_many_is_held(tmp_path):
    p = _probe_shape(tmp_path / "p.db", 5000, ["DELETE FROM t WHERE id = 2500"])
    _assert_held(p, "Person")


# ----------------------------------------------------------------------------------------------- bounds and hostile
def test_over_the_limits_is_held_as_not_checked(tmp_path):
    p = _build(tmp_path / "l.db", 500)
    con = sqlite3.connect(p)
    roots = [r[0] for r in con.execute("SELECT rootpage FROM sqlite_master")]
    con.close()
    assert sqlite_db._residue_pages(p, roots, Limits(max_text_chars=1000)) is None
    assert sqlite_db._residue_pages(p, roots, Limits(max_cells=10)) is None
    assert sqlite_db._residue_pages(p, roots, Limits()) == 0


def _page_offset(path: Path, number: int) -> int:
    page_size = struct.unpack(">H", path.read_bytes()[16:18])[0]
    return (number - 1) * page_size


def _patched(tmp_path: Path, name: str, patch) -> Path:
    """A clean database of a few pages, with a b-tree page header crafted by ``patch(data, leaf, interior)``."""
    p = _build(tmp_path / name, 400, indexes=1)
    con = sqlite3.connect(p)
    root = con.execute("SELECT rootpage FROM sqlite_master WHERE name = 'people'").fetchone()[0]
    con.close()
    data = bytearray(p.read_bytes())
    interior = _page_offset(p, root)
    assert data[interior] == 5                     # the table's root is an interior page
    child = struct.unpack(">I", data[interior + 8:interior + 12])[0]
    leaf = _page_offset(p, child)
    assert data[leaf] == 13
    patch(data, leaf, interior)
    p.write_bytes(bytes(data))
    return p


HOSTILE = {
    "cell count past the page": lambda d, leaf, _i: d.__setitem__(slice(leaf + 3, leaf + 5), b"\xff\xf0"),
    "cell pointer out of range": lambda d, leaf, _i: d.__setitem__(slice(leaf + 8, leaf + 10), b"\xff\xfe"),
    "content start past the page": lambda d, leaf, _i: d.__setitem__(slice(leaf + 5, leaf + 7), b"\x00\x08"),
    "free block chain loop": lambda d, leaf, _i: (
        d.__setitem__(slice(leaf + 1, leaf + 3), struct.pack(">H", 4000)),
        d.__setitem__(slice(leaf + 4000, leaf + 4004), struct.pack(">HH", 4000, 8))),
    "free block out of range": lambda d, leaf, _i: d.__setitem__(slice(leaf + 1, leaf + 3), b"\xff\xf0"),
    "free block size past the page": lambda d, leaf, _i: (
        d.__setitem__(slice(leaf + 1, leaf + 3), struct.pack(">H", 4000)),
        d.__setitem__(slice(leaf + 4000, leaf + 4004), struct.pack(">HH", 0, 900))),
    "child out of range": lambda d, _l, interior: d.__setitem__(
        slice(interior + 8, interior + 12), b"\x7f\xff\xff\xff"),
    "child is its own parent": lambda d, _l, interior: d.__setitem__(
        slice(interior + 8, interior + 12), struct.pack(">I", interior // 4096 + 1)),
    "page type unknown": lambda d, leaf, _i: d.__setitem__(leaf, 0x42),
}


@pytest.mark.parametrize("crafted", sorted(HOSTILE))
def test_hostile_page_headers_are_refused_or_held(tmp_path, crafted):
    p = _patched(tmp_path, "h.db", HOSTILE[crafted])
    started = time.monotonic()
    try:
        e = extract(p, Limits(max_seconds=60))
    except FormatError as error:
        assert str(error) in ("bad-sqlite", "over-time")
    else:
        assert not e.complete
    assert time.monotonic() - started < 60


def test_hostile_root_page_out_of_range_is_refused_or_held(tmp_path):
    p = _build(tmp_path / "r.db", 50)
    con = sqlite3.connect(p)
    con.execute("PRAGMA writable_schema = ON")
    con.execute("UPDATE sqlite_master SET rootpage = 99999 WHERE name = 'people'")
    con.commit()
    con.close()
    try:
        e = extract(p)
    except FormatError as error:
        assert str(error) == "bad-sqlite"
    else:
        assert not e.complete
