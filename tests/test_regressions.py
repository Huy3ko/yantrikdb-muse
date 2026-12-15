"""Regression tests for Vela's independent review (2026-12-14), F1-F19.
Synthetic data only."""
import json
import multiprocessing as mp
import sqlite3

import pytest

from yantrikdb_muse import MuseMemory, MemoryUnavailable, ScrubbedInput
from yantrikdb_muse.cli import main as cli_main
from yantrikdb_muse.maintenance import main as maintenance_main
from yantrikdb_muse.scrub import scrub_text, classify_runtime_message


@pytest.fixture()
def mem(tmp_path):
    return MuseMemory(tmp_path / "test.db")


# F1/F2: privacy policy on every read path, never_proactive separate
def test_f1_f2_privacy_everywhere(mem):
    mem.record("Alex takes medication Zeta every morning.",
               sensitivity="never_proactive")
    mem.record("Alex attends therapy on Tuesdays.", sensitivity="private")
    mem.record("Alex likes hiking.")
    # recall defaults exclude both tiers
    texts = [h["text"] for h in mem.recall("Alex medication therapy hiking")]
    assert not any("Zeta" in t or "therapy" in t for t in texts)
    # private opt-in does not unlock never_proactive, and vice versa
    texts = [h["text"] for h in mem.recall("medication therapy",
                                           include_private=True)]
    assert not any("Zeta" in t for t in texts)
    texts = [h["text"] for h in mem.recall(
        "medication", include_never_proactive=True)]
    assert any("Zeta" in t for t in texts)
    # export default contains neither
    md = mem.export_markdown()
    assert "Zeta" not in md and "therapy" not in md
    assert "Zeta" in mem.export_markdown(include_never_proactive=True)
    # history hidden by default for private record
    rid = mem.record("Alex has a private diagnosis note.",
                     sensitivity="private")["rid"]
    mem.correct(rid, "Alex has an updated private note.", reason="update")
    assert mem.history(rid) == []
    assert mem.history(rid, include_private=True)


def test_f1_conflicts_and_digest_hide_private_values(mem):
    mem.record("Alex lives in Berlin.", sensitivity="private")
    mem.record("Alex lives in Munich.", sensitivity="private")
    mem.think()
    assert mem.conflicts() == []
    digest = mem.digest()
    assert digest["conflicts"] == [] and digest["hidden_conflicts"] >= 1
    assert "Berlin" not in json.dumps(digest)
    assert mem.conflicts(include_private=True)


# F3: recall query scrubbed before engine logs it
def test_f3_recall_query_not_persisted(mem, tmp_path):
    mem.record("Alex lives in Berlin.")
    mem.recall("what is my password=hunter2QUERYTOKEN and "
               "api_key=sk-QUERYTOKEN1234567890")
    conn = sqlite3.connect(str(mem.db_path))
    try:
        rows = conn.execute(
            "SELECT query_norm, sample_text FROM recall_demand").fetchall()
    finally:
        conn.close()
    assert rows, "engine should have logged the (scrubbed) query"
    assert all("QUERYTOKEN" not in (a or "") + (b or "") for a, b in rows)


# F4: correct() validation parity
def test_f4_correct_validation(mem):
    rid = mem.record("Alex lives in Berlin.")["rid"]
    with pytest.raises(ScrubbedInput):
        mem.correct(rid, "[BACKGROUND MESSAGE HANDOFF] cron job fired",
                    reason="test")
    with pytest.raises(ScrubbedInput):
        mem.correct(rid, "   ", reason="blank")
    out = mem.correct(rid, "Alex lives in Hamburg.",
                      reason="user gave password=hunter2secret")
    assert out["reason_scrubbed"] is True
    assert "hunter2secret" not in json.dumps(out["history"])


# F5/F6/F7: markdown round-trip
def test_f5_f6_markdown_roundtrip_tiers_and_multiline(mem, tmp_path):
    mem.record("Fact alpha is private.", sensitivity="private")
    mem.record("Fact beta is never proactive.", sensitivity="never_proactive")
    mem.record("Fact gamma is normal.")
    mem.record("First line of a fact.\n- second line starts with dash")
    md = mem.export_markdown(include_private=True,
                             include_never_proactive=True)
    fresh = MuseMemory(tmp_path / "fresh.db")
    assert fresh.import_markdown(md)["imported"] == 4
    by_text = {}
    for line in fresh.export_markdown(
            include_private=True, include_never_proactive=True).splitlines():
        if line.startswith("- "):
            payload = json.loads(line[2:])
            by_text[payload["text"]] = payload["sensitivity"]
    assert by_text["Fact alpha is private."] == "private"
    assert by_text["Fact beta is never proactive."] == "never_proactive"
    assert by_text["Fact gamma is normal."] == "normal"
    assert "First line of a fact.\n- second line starts with dash" in by_text


def test_f7_import_ignores_arbitrary_markdown(mem):
    assert mem.import_markdown("# Shopping\n- Buy milk\n- Call mom\n") == \
        {"imported": 0, "skipped": 0}


# F8: honest scope - edited snapshot adds, does not correct/delete
def test_f8_import_is_additive_only(mem):
    mem.record("Alex lives in Berlin.")
    md = mem.export_markdown().replace("Berlin", "Hamburg")
    assert mem.import_markdown(md)["imported"] == 1
    texts = [h["text"] for h in mem.recall("Alex lives", limit=10)]
    assert any("Berlin" in t for t in texts)
    assert any("Hamburg" in t for t in texts)


# F9: correction updates hash; no duplicate of corrected text
def test_f9_correction_hash(mem, tmp_path):
    rid = mem.record("Alex lives in Berlin.")["rid"]
    mem.correct(rid, "Alex lives in Hamburg.", reason="moved")
    again = mem.record("Alex lives in Hamburg.")
    assert again["deduplicated"] is True and again["rid"] == rid
    old = mem.record("Alex lives in Berlin.")
    assert old["deduplicated"] is False  # old text is a new fact again
    reopened = MuseMemory(mem.db_path)
    assert reopened.record("Alex lives in Hamburg.")["deduplicated"] is True


# F10: dedup upgrades sensitivity
def test_f10_dedup_sensitivity_upgrade(mem):
    mem.record("Health fact one.")
    res = mem.record("Health fact one.", sensitivity="private")
    assert res["deduplicated"] is True
    assert res["previous_sensitivity"] == "normal"
    assert res["sensitivity"] == "private"
    assert not mem.recall("Health fact one")
    assert mem.recall("Health fact one", include_private=True)


# F11: cross-process dedup via lock file
def _record_worker(db_path, barrier, results):
    m = MuseMemory(db_path)
    barrier.wait()
    results.put(m.record("Barrier identical fact for dedup.")["deduplicated"])
    m.close()


def test_f11_cross_process_dedup(tmp_path):
    db = str(tmp_path / "race.db")
    MuseMemory(db).record("Seed fact.")
    ctx = mp.get_context("spawn")  # never fork with engine open (F6)
    barrier, results = ctx.Barrier(4), ctx.Queue()
    procs = [ctx.Process(target=_record_worker, args=(db, barrier, results))
             for _ in range(4)]
    for p in procs:
        p.start()
    outcomes = [results.get(timeout=120) for _ in procs]
    for p in procs:
        p.join(timeout=120)
    assert outcomes.count(False) == 1, outcomes
    rows = MuseMemory(db)._all_rows()
    assert sum("Barrier identical" in r["text"] for r in rows) == 1


# F12/F13: digest read-only, surfaces pending triggers
def test_f12_f13_digest_readonly_and_triggers(mem):
    for i in range(4):
        mem.record(f"Alex likes hiking on weekends in the forest {i}.")
    before = mem.stats()["pending_triggers"]
    digest = mem.digest()
    assert digest["stats"]["pending_triggers"] == before
    # digest must not create conflicts/triggers: second call identical counts
    again = mem.digest()
    assert len(again["triggers"]) == len(digest["triggers"])
    mem.think()
    digest = mem.digest()
    assert digest["triggers"], "pending triggers must surface in digest"
    assert digest["stats"]["pending_triggers"] == len(digest["triggers"])


def test_f12_digest_does_not_create_conflicts(mem):
    mem.record("Alex lives in Berlin.")
    mem.record("Alex lives in Munich.")
    assert mem.digest()["conflicts"] == []  # no think() inside digest


# F14: backup/restore safety
def test_f14_restore_rolls_back_and_verifies(tmp_path, mem):
    mem.record("Version one fact.")
    backup = mem.backup(tmp_path / "backup.db")
    mem.record("Version two fact added after backup.")
    db_path = mem.db_path
    mem.close()
    restored = MuseMemory.restore(backup, db_path)
    texts = [r["text"] for r in restored._all_rows()]
    assert any("Version one" in t for t in texts)
    assert not any("Version two" in t for t in texts)
    assert (tmp_path / "test.db.bak").exists()
    # truncated backup refused before touching target
    bad = tmp_path / "bad.db"
    data = backup.read_bytes()
    bad.write_bytes(data[: len(data) // 3])
    with pytest.raises(MemoryUnavailable):
        MuseMemory.restore(bad, tmp_path / "other.db")


# F15: CLI commands + --db placement
def test_f15_cli(tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    assert cli_main(["--db", db, "record", "Alex lives in Berlin."]) == 0
    rid = json.loads(capsys.readouterr().out)["rid"]
    assert cli_main(["correct", rid, "Alex lives in Hamburg.",
                     "--reason", "moved", "--db", db]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "history", rid]) == 0
    assert "Berlin" in capsys.readouterr().out
    assert cli_main(["--db", db, "backup", str(tmp_path / "b.db")]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "forget", rid]) == 0
    assert json.loads(capsys.readouterr().out)["forgotten"] is True
    assert cli_main(["--db", db, "restore", str(tmp_path / "b.db")]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "recall", "Where does Alex live?"]) == 0
    assert "Hamburg" in capsys.readouterr().out


# F16: maintenance silent on clean
def test_f16_maintenance_silent(tmp_path, capsys):
    db = str(tmp_path / "m.db")
    MuseMemory(db).record("Alex likes hiking.")
    assert maintenance_main(["--db", db]) == 0
    assert capsys.readouterr().out == ""


# F17: recall limit + over-fetch before filter
def test_f17_recall_limit_and_overfetch(mem):
    for i in range(15):
        mem.record(f"Alex medication schedule detail {i}.",
                   sensitivity="private")
    mem.record("Alex medication is stored in the kitchen cabinet.")
    hits = mem.recall("Alex medication", limit=20)
    assert any("kitchen cabinet" in h["text"] for h in hits)
    many = MuseMemory(mem.db_path.parent / "many.db")
    for i in range(25):
        many.record(f"Topic fact number {i} about gardening tools.")
    assert len(many.recall("gardening tools topic", limit=20)) > 10


# F18: scrubber/classifier precision
def test_f18_scrubber():
    for text in ("The wifi password is hunter2",
                 "Authorization: Bearer abc123.DEF456",
                 "Bearer abc123.DEF456",
                 "https://example.com/path?token=ABC123"):
        cleaned, scrubbed = scrub_text(text)
        assert scrubbed, text
        assert "hunter2" not in cleaned and "ABC123" not in cleaned
    commit = "commit 0123456789abcdef0123456789abcdef01234567"
    assert scrub_text(commit) == (commit, False)
    assert not classify_runtime_message(
        "The doctor said the heartbeat monitor was normal.")
    assert classify_runtime_message("heartbeat: ok")
    assert classify_runtime_message("[BACKGROUND MESSAGE HANDOFF] x")


# F19: secret-bearing records refused; no fingerprint stored
def test_f19_secret_records_refused(mem):
    for text in ("My api_key=AAAA1111 is set.", "My api_key=BBBB2222 is set."):
        with pytest.raises(ScrubbedInput):
            mem.record(text)
    assert mem.stats()["active_memories"] == 0
