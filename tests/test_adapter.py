"""Synthetic-data tests for the Muse adapter. No personal data."""
import pytest

from yantrikdb_muse import MuseMemory, MemoryUnavailable, ScrubbedInput
from yantrikdb_muse.scrub import scrub_text, classify_runtime_message


@pytest.fixture()
def mem(tmp_path):
    return MuseMemory(tmp_path / "test.db")


def test_remember_and_recall_english(mem):
    mem.record("Alex lives in Berlin and works as a carpenter.")
    hits = mem.recall("Where does Alex live?")
    assert hits and "Berlin" in hits[0]["text"]


def test_recall_german(mem):
    mem.record("Maria wohnt in Hamburg und fährt ein blaues Fahrrad.")
    hits = mem.recall("Wo wohnt Maria?")
    assert hits and "Hamburg" in hits[0]["text"]


def test_duplicate_ingestion_prevented(mem):
    a = mem.record("Sam prefers tea over coffee.")
    b = mem.record("Sam prefers tea over coffee.")
    assert a["rid"] == b["rid"] and b["deduplicated"] is True


def test_correction_preserves_history(mem):
    rid = mem.record("Alex lives in Berlin.")["rid"]
    out = mem.correct(rid, "Alex lives in Hamburg.", reason="user moved")
    assert out["history"], "revision history must be preserved"
    assert "Berlin" in out["history"][0]["prior_text"]
    hits = mem.recall("Where does Alex live?")
    assert any("Hamburg" in h["text"] for h in hits)


def test_genuine_contradiction_detected(mem):
    mem.record("Alex lives in Berlin and works as a carpenter.")
    mem.record("Alex lives in Munich and works as a carpenter.")
    think = mem.think()
    triggers = [t for t in think.get("triggers", [])
                if t.get("trigger_type") == "potential_conflict"]
    assert triggers or mem.conflicts(), "contradiction must surface"


def test_no_false_contradiction_for_compatible_facts(mem):
    mem.record("Alex lives in Berlin.")
    mem.record("Alex likes hiking on weekends.")
    think = mem.think()
    triggers = [t for t in think.get("triggers", [])
                if t.get("trigger_type") == "potential_conflict"]
    assert not triggers


def test_runtime_pollution_refused(mem):
    with pytest.raises(ScrubbedInput):
        mem.record("[BACKGROUND MESSAGE HANDOFF] cron job fired")
    assert classify_runtime_message("Internal delivery event: x")


def test_secret_scrubbing(mem):
    cleaned, scrubbed = scrub_text("token is 123456789:AAEabcdefghijklmnopqrstuvwxyz0123456789")
    assert scrubbed and "[REDACTED]" in cleaned
    # v0.2 policy: records containing detected secrets are refused
    # entirely; no redacted copy and no fingerprint is stored.
    with pytest.raises(ScrubbedInput):
        mem.record("The wifi password=supersecret123 for the guest network")


def test_sensitivity_tiers(mem):
    mem.record("Alex takes medication X every morning.", sensitivity="private")
    assert mem.recall("medication", include_private=True)
    # Safe default: private excluded unless explicitly included.
    assert not [h for h in mem.recall("medication")
                if "medication X" in h["text"]]


def test_restart_persistence(tmp_path):
    path = tmp_path / "persist.db"
    MuseMemory(path).record("Jordan's dog is called Pepper.")
    reopened = MuseMemory(path)
    hits = reopened.recall("What is Jordan's dog called?")
    assert hits and "Pepper" in hits[0]["text"]


def test_backup_and_restore(tmp_path, mem):
    mem.record("Sam's favourite colour is green.")
    backup = mem.backup(tmp_path / "backup.db")
    restored = MuseMemory.restore(backup, tmp_path / "restored.db")
    hits = restored.recall("favourite colour")
    assert hits and "green" in hits[0]["text"]


def test_markdown_snapshot_idempotent(mem):
    mem.record("Alex lives in Berlin.")
    md = mem.export_markdown()
    first = mem.import_markdown(md)
    second = mem.import_markdown(md)
    assert first["imported"] == 0 and second["imported"] == 0
    fresh = MuseMemory(mem.db_path.parent / "fresh.db")
    assert fresh.import_markdown(md)["imported"] == 1
    assert fresh.import_markdown(md)["imported"] == 0


def test_digest_and_stats(mem):
    mem.record("Alex lives in Berlin.")
    digest = mem.digest()
    assert "conflicts" in digest and "stats" in digest
    assert mem.stats()["active_memories"] >= 1


def test_unavailable_engine(monkeypatch, tmp_path):
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "yantrikdb":
            raise ImportError("no engine")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(MemoryUnavailable):
        MuseMemory(tmp_path / "x.db")
