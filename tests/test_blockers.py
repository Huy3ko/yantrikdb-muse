"""Regression tests for the joint re-review blockers B1-B3 (2026-12-14).
Synthetic data only."""
import json
import multiprocessing as mp
import sqlite3

import pytest

from yantrikdb_muse import MuseMemory, MemoryUnavailable, ScrubbedInput
from yantrikdb_muse.scrub import scrub_text

ENV_SECRETS = [
    "DB_PASSWORD=hunter2x",
    "client_secret=abc123xyz",
    "MY_API_KEY=xyz789abc",
    "OPENAI_API_KEY=sk-abcdefghijklmnopqrstuv",
    "token: abc12345",
    "credentials: hunter2x",
    "apiKey: abc12345",
]


@pytest.fixture()
def mem(tmp_path):
    return MuseMemory(tmp_path / "test.db")


# B1: env-var style credential names refused / scrubbed on every path
@pytest.mark.parametrize("secret", ENV_SECRETS)
def test_b1_scrubber_env_var_names(secret):
    cleaned, scrubbed = scrub_text(f"note {secret} end")
    assert scrubbed
    assert secret.split("=")[-1].split(":")[-1].strip() not in cleaned


@pytest.mark.parametrize("secret", ENV_SECRETS)
def test_b1_record_refused(mem, secret):
    with pytest.raises(ScrubbedInput):
        mem.record(f"Config value {secret} for the server.")
    assert mem.stats().get("total_memories", 0) == 0 or not mem._all_rows()


def test_b1_recall_query_not_persisted(mem):
    mem.record("Alex likes hiking in the Alps.")
    mem.recall("what is DB_PASSWORD=hunter2QUERY and OPENAI_API_KEY=sk-QUERYTOKENabcdefghij")
    conn = sqlite3.connect(str(mem.db_path))
    try:
        rows = conn.execute(
            "SELECT query_norm, sample_text FROM recall_demand").fetchall()
    finally:
        conn.close()
    blob = json.dumps(rows)
    assert "hunter2QUERY" not in blob and "QUERYTOKEN" not in blob


def test_b1_correct_reason_scrubbed(mem):
    rid = mem.record("Alex lives in Berlin.")["rid"]
    out = mem.correct(rid, "Alex lives in Hamburg.",
                      reason="user pasted DB_PASSWORD=hunter2secret")
    assert out["reason_scrubbed"] is True
    assert "hunter2secret" not in json.dumps(out["history"])


def test_b1_false_positives_kept():
    for text in ("The password is required before login.",
                 "We keep the secret: a recipe in the vault.",
                 "The secret is out.",
                 "monkey=banana", "author: Alex", "sort key: name"):
        assert scrub_text(text) == (text, False), text


def test_b3_multiword_value_fully_redacted():
    cleaned, scrubbed = scrub_text("password=hello world tail")
    assert scrubbed and "world" not in cleaned and "tail" not in cleaned


# B2: restore safety
def test_b2_restore_refuses_plain_sqlite(tmp_path, mem):
    mem.record("Version one fact that must survive.")
    plain = tmp_path / "plain.db"
    conn = sqlite3.connect(str(plain))
    conn.execute("CREATE TABLE t(x)")
    conn.commit()
    conn.close()
    with pytest.raises(MemoryUnavailable):
        MuseMemory.restore(plain, mem.db_path)
    # existing store untouched and still usable
    assert [r["text"] for r in mem._all_rows()] == [
        "Version one fact that must survive."]


def test_b2_restore_bak_contains_wal_rows(tmp_path, mem):
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    mem.record("Version two only in WAL maybe.")
    db_path = mem.db_path
    mem.close()  # exclusive restore: no open handles (F6)
    restored = MuseMemory.restore(backup, db_path)
    assert [r["text"] for r in restored._all_rows()] == ["Version one."]
    # no leftover sidecars (check before opening .bak: even a read-only
    # sqlite open of a WAL-mode file creates -wal/-shm)
    for suffix in (".restore-tmp", ".restore-tmp-wal", ".restore-tmp-shm",
                   ".bak-wal", ".bak-shm"):
        assert not (tmp_path / f"test.db{suffix}").exists(), suffix
    # .bak must contain both versions (online backup, not raw file copy)
    conn = sqlite3.connect(f"file:{mem.db_path}.bak?mode=ro", uri=True)
    try:
        texts = [r[0] for r in conn.execute("SELECT text FROM memories")]
    finally:
        conn.close()
    assert "Version one." in texts
    assert "Version two only in WAL maybe." in texts


def test_b2_stale_handle_refuses(tmp_path, mem):
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    mem.record("Version two.")
    # Exclusive restore refuses while a handle is open (F6 SIGBUS:
    # idle handles mmap the WAL -shm that restore must remove).
    with pytest.raises(MemoryUnavailable):
        MuseMemory.restore(backup, mem.db_path)
    db_path = mem.db_path
    mem.close()
    restored = MuseMemory.restore(backup, db_path)
    # closed handle: reads and writes fail loudly
    with pytest.raises(MemoryUnavailable):
        mem.record("Write through stale handle.")
    with pytest.raises(MemoryUnavailable):
        mem.recall("Version")
    assert [r["text"] for r in restored._all_rows()] == ["Version one."]


def _burst_writer(db_path, n, queue, started=None):
    try:
        m = MuseMemory(db_path)
        ok = 0
        for i in range(n):
            try:
                m.record(f"Burst fact number {i} about topic {i}.")
                ok += 1
                if started is not None and ok == 1:
                    started.set()  # deterministic barrier (F6)
            except MemoryUnavailable:
                break  # explicit refusal after restore is acceptable
        m.close()  # explicit close: process-exit cleanup races -shm
        queue.put(("ok", ok))
    except Exception as exc:  # noqa: BLE001
        queue.put(("error", repr(exc)))


def test_b2_concurrent_writer_no_silent_loss(tmp_path, mem):
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    # spawn, never fork after the engine is imported/open (F6 SIGBUS);
    # barrier makes the restore/write overlap deterministic.
    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    started = ctx.Event()
    proc = ctx.Process(target=_burst_writer,
                       args=(str(mem.db_path), 40, queue, started))
    proc.start()
    assert started.wait(timeout=60), "writer never started"
    # Exclusive restore refuses while writer/parent handles are open;
    # no crash, no silent loss (F6).
    with pytest.raises(MemoryUnavailable):
        MuseMemory.restore(backup, mem.db_path)
    proc.join(timeout=120)
    assert proc.exitcode == 0
    status, ok = queue.get(timeout=10)
    assert status == "ok" and ok == 40
    db_path = mem.db_path
    mem.close()
    restored = MuseMemory.restore(backup, db_path)
    # Every write the writer reported as successful is either in the
    # restored store (written after swap via fresh inode check would have
    # refused, so: in .bak) — never silently gone from both.
    conn = sqlite3.connect(f"file:{mem.db_path}.bak?mode=ro", uri=True)
    try:
        bak_texts = [r[0] for r in conn.execute("SELECT text FROM memories")]
    finally:
        conn.close()
    restored_texts = [r["text"] for r in restored._all_rows()]
    burst_in_bak = sum(t.startswith("Burst fact") for t in bak_texts)
    burst_in_restored = sum(t.startswith("Burst fact")
                            for t in restored_texts)
    assert burst_in_bak + burst_in_restored >= ok


def test_b2_backup_dest_self_refused(mem):
    with pytest.raises(MemoryUnavailable):
        mem.backup(mem.db_path)


# B3: smaller items
def test_b3_correct_duplicate_guard(mem):
    a = mem.record("Alex lives in Berlin.")["rid"]
    mem.record("Alex lives in Hamburg.")
    with pytest.raises(ValueError):
        mem.correct(a, "Alex lives in Hamburg.", reason="move")
    texts = sorted(r["text"] for r in mem._all_rows())
    assert texts == ["Alex lives in Berlin.", "Alex lives in Hamburg."]


def test_b3_markdown_unicode_separators(tmp_path, mem):
    fact = "Line one\u2028Line two\u2029end\vtab\fform\x85next"
    mem.record(fact)
    md = mem.export_markdown()
    other = MuseMemory(tmp_path / "other.db")
    result = other.import_markdown(md)
    assert result["imported"] == 1
    assert [r["text"] for r in other._all_rows()] == [fact]


def test_b3_recall_crowding_adaptive(mem):
    for i in range(60):
        mem.record(f"Private medication note {i} about dosage.",
                   sensitivity="private")
    mem.record("Public medication overview for everyone.")
    hits = mem.recall("medication dosage overview", limit=5)
    assert any("Public medication" in h["text"] for h in hits)
