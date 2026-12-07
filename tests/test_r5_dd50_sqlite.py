"""Review 5, R5-06 to R5-09 (DD-50, deleted data inside SQLite pages in use).

- R5-06: only the TEXT (and BLOB) values of a freed record are compared with live data: the old byte of a small
  integer beside a text is no deleted text, so an integer update no longer holds an ordinary database.
- R5-07: the live runs are kept in one buffer with sorted offsets, not as one object each.
- R5-08: a page reached by nothing (no tree, no overflow chain, not the freelist, a pointer map or the lock-byte page)
  holds the file.
- R5-09: the freed-cell parser checks the time budget and bounds a record header.

Every database is built here from scratch; every value is invented.
"""

from __future__ import annotations

import random
import sqlite3
import string
import time
import tracemalloc

import pytest

from themis_shield.formats import FormatError, extract
from themis_shield.formats import sqlite_db
from themis_shield.formats.base import ACTIVE_DEADLINE, DEFAULT_LIMITS

RNG = random.Random(20261208)
NAMES = ("Wendeline Ashcombe", "Torvald Ingersby", "Pernille Okonkwo")


def _word(n=8):
    return "".join(RNG.choice(string.ascii_lowercase) for _ in range(n))


def _name():
    return f"{_word(6).title()} {_word(9).title()}"


def _build(path, script, *, page_size=4096, auto_vacuum="NONE"):
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA page_size={page_size}")
    con.execute(f"PRAGMA auto_vacuum={auto_vacuum}")
    con.execute("PRAGMA journal_mode=DELETE")
    script(con)
    con.commit()
    con.close()
    return path


def _held(path):
    return sorted({(u.address, u.reason) for u in extract(path).unreadable})


# ---------------------------------------------------------------------------------------------- R5-06 integer updates
@pytest.mark.parametrize("last", ["INTEGER", "REAL"])
def test_an_integer_update_next_to_a_text_is_not_held(tmp_path, last):
    def script(con):
        con.execute(f"CREATE TABLE visits(id INTEGER PRIMARY KEY, who TEXT, hits {last})")
        for who in NAMES:
            con.execute("INSERT INTO visits(who, hits) VALUES (?, 90)", (who,))
        con.commit()
        con.execute("UPDATE visits SET hits = 70000.5 WHERE id = 2" if last == "REAL"
                    else "UPDATE visits SET hits = 70000 WHERE id = 2")
    path = _build(tmp_path / "counter.db", script)
    assert sqlite_db.pages_with_residue(path) == 0
    assert _held(path) == []


def test_counters_updated_many_times_are_not_held(tmp_path):
    def script(con):
        con.execute("CREATE TABLE visits(id INTEGER PRIMARY KEY AUTOINCREMENT, who TEXT, hits INTEGER)")
        for _ in range(400):
            con.execute("INSERT INTO visits(who, hits) VALUES (?, 0)", (_name(),))
        for _ in range(5):
            for i in range(1, 401, 3):
                con.execute("UPDATE visits SET hits = hits + ? WHERE id = ?", (RNG.choice((1, 90, 300, 70000)), i))
    path = _build(tmp_path / "counters.db", script)
    assert sqlite_db.pages_with_residue(path) == 0


@pytest.mark.parametrize("change", ["rename", "delete"])
def test_control_a_changed_text_beside_an_integer_is_still_held(tmp_path, change):
    def script(con):
        con.execute("CREATE TABLE visits(id INTEGER PRIMARY KEY, who TEXT, hits INTEGER)")
        for who in NAMES:
            con.execute("INSERT INTO visits(who, hits) VALUES (?, 90)", (who,))
        con.commit()
        con.execute("UPDATE visits SET who = 'Henrietta Vallombrosa-Quince' WHERE id = 2" if change == "rename"
                    else "DELETE FROM visits WHERE id = 2")
    path = _build(tmp_path / "changed.db", script)
    assert sqlite_db.pages_with_residue(path) == 1


# ------------------------------------------------------------------------------------------------------ R5-07 memory
def _many_runs(path, runs: int):
    alphabet = bytes(range(0x21, 0x7f))
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE b(id INTEGER PRIMARY KEY, v BLOB)")
    n, batch = 0, []
    while n < runs:
        out = bytearray()
        for _ in range(min(600, runs - n)):
            out += bytes((alphabet[n % 94], alphabet[n // 94 % 94], alphabet[n // 8836 % 94],
                          alphabet[n // 830584 % 94])) + b"\x01"
            n += 1
        batch.append((bytes(out),))
    con.executemany("INSERT INTO b(v) VALUES (?)", batch)
    con.commit()
    con.close()
    return path


def test_the_live_runs_cost_bytes_not_objects(tmp_path):
    """One million distinct 4-character runs: the old scan peaked near 200 MB (about 190 bytes a run); the packed
    buffers keep the scan well under 120 MB, Python allocations measured."""
    path = _many_runs(tmp_path / "runs.db", 1_000_000)
    con = sqlite3.connect(path)
    roots = [row[0] for row in con.execute("SELECT rootpage FROM sqlite_master")]
    con.close()
    tracemalloc.start()
    try:
        assert sqlite_db._residue_pages(path, roots, DEFAULT_LIMITS) == 0
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    print(f"\npeak {peak / 2**20:.0f} MB")
    assert peak < 120 * 2**20


def test_packed_runs_answer_like_a_sorted_list():
    pieces = [bytes(_word(RNG.randrange(4, 12)), "ascii") for _ in range(5000)]
    packed = sqlite_db._Packed()
    old, sqlite_db._BATCH = sqlite_db._BATCH, 700           # several chunks, merged
    try:
        for piece in pieces + pieces[:100]:
            packed.add(piece)
        packed.finish()
    finally:
        sqlite_db._BATCH = old
    assert list(packed) == sorted(set(pieces))
    for piece in pieces[:200]:
        assert packed.starts(piece[:3]) and packed.starts(piece)
    assert not packed.starts(b"~~~~")
    assert bytes(packed.buffer).count(sqlite_db._SEP) == len(set(pieces))


# --------------------------------------------------------------------------------------------- R5-08 unreached pages
def test_a_page_reached_by_nothing_holds_the_file(tmp_path):
    secret = "Ottoline Quarrington, 1 Example Lane, Marlowe"
    old = _build(tmp_path / "old.db", lambda con: (
        con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT)"),
        [con.execute("INSERT INTO t(body) VALUES (?)", (f"{secret} {i}",)) for i in range(20)]))
    path = _build(tmp_path / "orphan.db", lambda con: (
        con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT)"),
        con.execute("INSERT INTO t(body) VALUES ('keep me')")))
    data = bytearray(path.read_bytes()) + old.read_bytes()[4096:8192]
    data[28:32] = (len(data) // 4096).to_bytes(4, "big")
    path.write_bytes(bytes(data))
    assert ("pages reached by nothing (1)", "residue-deleted-data") in _held(path)


@pytest.mark.parametrize("shape", ["overflow_rows", "auto_vacuum_full", "auto_vacuum_incremental_with_free",
                                   "indexes_and_overflow", "big_pages"])
def test_ordinary_databases_have_no_unreached_page(tmp_path, shape):
    def script(con):
        con.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, who TEXT, body TEXT)")
        if shape == "indexes_and_overflow":
            con.execute("CREATE INDEX notes_body ON notes(body)")
        for i in range(600):
            body = " ".join(_word(7) for _ in range(RNG.choice((3, 30, 900 if i % 7 == 0 else 40))))
            con.execute("INSERT INTO notes(who, body) VALUES (?, ?)", (_name(), body))
        if shape == "auto_vacuum_incremental_with_free":
            con.commit()
            con.execute("DELETE FROM notes WHERE id % 3 = 0")
    vacuum = {"auto_vacuum_full": "FULL", "auto_vacuum_incremental_with_free": "INCREMENTAL"}.get(shape, "NONE")
    path = _build(tmp_path / f"{shape}.db", script, auto_vacuum=vacuum,
                  page_size=65536 if shape == "big_pages" else 4096)
    stats: dict = {}
    con = sqlite3.connect(path)
    roots = [row[0] for row in con.execute("SELECT rootpage FROM sqlite_master")]
    con.close()
    sqlite_db._residue_pages(path, roots, DEFAULT_LIMITS, stats=stats)
    assert stats["unreached"] == 0
    assert not any(address.startswith("pages reached by nothing") for address, _ in _held(path))


# -------------------------------------------------------------------------------------------- R5-09 the time budget
def test_a_crafted_free_block_is_parsed_quickly():
    block = (bytes((0x81, 0xFA, 0x00)) * 21_700)[:65_000]
    began = time.perf_counter()
    sqlite_db._freed_cell(block, "utf-8")
    assert time.perf_counter() - began < 10


def test_the_freed_cell_parser_checks_the_time_budget():
    token = ACTIVE_DEADLINE.set(time.monotonic() - 1)
    try:
        with pytest.raises(FormatError, match="over-time"):
            sqlite_db._freed_cell(bytes((0x81, 0xFA, 0x00)) * 1400, "utf-8")
    finally:
        ACTIVE_DEADLINE.reset(token)
