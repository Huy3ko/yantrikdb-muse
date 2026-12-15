"""Regression tests for the Vela engine-hardening contribution (B1/B2/B3)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from yantrikdb_muse import MuseMemory, MemoryUnavailable, ScrubbedInput
from yantrikdb_muse.scrub import scrub_text


def _mem(tmp_path: Path, name: str = "m.db") -> MuseMemory:
    return MuseMemory(tmp_path / name)


@pytest.fixture()
def mem(tmp_path):
    return _mem(tmp_path)


# --- B1: scrubber coverage and precision -----------------------------------
@pytest.mark.parametrize("text", [
    "DB_PASSWORD=hunter2",
    "MY_API_KEY=AAAA1111",
    "OPENAI_API_KEY=sk-1234567890abcdef",
    "client_secret=AAAA1111",
    "credentials: AAAA1111",
    "token: AAAA1111",
])
def test_env_style_and_bare_secret_keys_are_detected(text):
    cleaned, hit = scrub_text(text)
    assert hit and "[REDACTED]" in cleaned


def test_multi_word_assignment_value_is_fully_removed():
    cleaned, hit = scrub_text("password=hello world tail")
    assert hit
    assert "world" not in cleaned and "tail" not in cleaned


@pytest.mark.parametrize("text", [
    "The password is required before login.",
    "We keep the secret: a recipe in the vault.",
])
def test_ordinary_prose_is_not_a_secret(text):
    assert scrub_text(text) == (text, False)


def test_env_secret_record_is_refused(mem):
    with pytest.raises(ScrubbedInput):
        mem.record("store config OPENAI_API_KEY=sk-1234567890abcdef here")


# --- B2: backup/restore safety ---------------------------------------------
def test_restore_refuses_a_plain_sqlite_file(tmp_path):
    target = tmp_path / "target.db"
    _mem(tmp_path, "target.db").record("Version one fact.")
    fake = tmp_path / "fake.db"
    conn = sqlite3.connect(fake)
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(MemoryUnavailable):
        MuseMemory.restore(fake, target)
    assert any("Version one" in r["text"] for r in _mem(tmp_path, "target.db")._all_rows())


def test_backup_refuses_live_store_as_destination(mem):
    mem.record("A fact.")
    with pytest.raises(MemoryUnavailable):
        mem.backup(mem.db_path)


def test_backup_keeps_wal_rows_in_a_new_file(tmp_path, mem):
    mem.record("Fact stored while engine is open.")
    dest = mem.backup(tmp_path / "snapshot.db")
    other = _mem(tmp_path, "snapshot.db")
    assert any("stored while engine" in r["text"] for r in other._all_rows())


# --- B3: correctness and edge cases ----------------------------------------
def test_correct_refuses_to_create_a_duplicate(mem):
    a = mem.record("Alex lives in Berlin.")[ "rid"]
    b = mem.record("Alex lives in Hamburg.")[ "rid"]
    with pytest.raises(ValueError):
        mem.correct(a, "Alex lives in Hamburg.", reason="moved")
    texts = [r["text"] for r in mem._all_rows()]
    assert texts.count("Alex lives in Hamburg.") == 1
    assert b


def test_markdown_roundtrip_preserves_unicode_line_separators(tmp_path):
    mem = _mem(tmp_path)
    text = "line one\u2028line two\u2029line three"
    mem.record(text)
    md = mem.export_markdown()
    fresh = _mem(tmp_path, "fresh.db")
    assert fresh.import_markdown(md)["imported"] == 1
    assert any(r["text"] == text for r in fresh._all_rows())


def test_recall_escalates_past_a_dense_private_block(tmp_path):
    mem = _mem(tmp_path)
    for i in range(60):
        mem.record(f"medication schedule detail {i}", sensitivity="private")
    mem.record("medication is in the kitchen cabinet")
    hits = mem.recall("medication", limit=5)
    assert any("kitchen cabinet" in h["text"] for h in hits)


def test_think_keeps_personality_off(mem):
    mem.record("Alex lives in Berlin.")
    before = mem._db.get_personality()
    mem.think()
    after = mem._db.get_personality()
    assert after == before
