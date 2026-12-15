"""Native engine guarantees adopted in v0.3.0-alpha: idempotency claims,
honest provenance, entities, think() personality off."""
from __future__ import annotations

import pytest

from yantrikdb_muse import MuseMemory


@pytest.fixture()
def mem(tmp_path):
    return MuseMemory(tmp_path / "m.db")


def test_record_uses_native_idempotency_and_dedups(mem):
    a = mem.record("Alex lives in Berlin.")
    b = mem.record("Alex lives in Berlin.")
    assert a["rid"] == b["rid"] and b["deduplicated"] is True
    assert len(mem._all_rows()) == 1


def test_default_provenance_is_system_not_user(mem):
    mem.record("A stored summary fact.")
    assert mem._all_rows()[0]["source"] == "system"
    mem.record("Verbatim user words.", source="user")
    sources = {r["text"]: r["source"] for r in mem._all_rows()}
    assert sources["Verbatim user words."] == "user"


def test_entities_exposed_and_privacy_gated(mem):
    rid = mem.record("Alex lives in Berlin.")["rid"]
    mem.think()  # entity extraction runs in maintenance, not on write
    assert "Alex" in mem.memory_entities(rid)
    assert any(e["name"] == "Alex" for e in mem.entities("Alex"))
    secret = mem.record("Maria takes medication Zeta.",
                        sensitivity="private")["rid"]
    mem.think()
    assert mem.memory_entities(secret) == []
    assert mem.memory_entities(secret, include_private=True)


def test_think_keeps_personality_off(mem):
    mem.record("Alex lives in Berlin.")
    before = mem._db.get_personality()
    mem.think()
    assert mem._db.get_personality() == before


def test_multilingual_recall_smoke(mem):
    mem.record("Hugo fährt mit dem Fahrrad zur Arbeit.")
    mem.record("Maria trinkt morgens schwarzen Kaffee.")
    hits = mem.recall("Wie kommt Hugo zur Arbeit?", limit=5)
    assert hits and "Fahrrad" in hits[0]["text"]
