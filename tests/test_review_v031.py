"""Regression tests for the Vela/Helper v0.3.1 review (F1-F7, 2026-12-15).
Synthetic data only."""
import json
import os
import sqlite3
import threading
import time

import pytest

from yantrikdb_muse import MuseMemory, MemoryUnavailable
from yantrikdb_muse.cli import main as cli_main


@pytest.fixture()
def mem(tmp_path):
    return MuseMemory(tmp_path / "test.db")


# F3 P0: derived data must not leak private content
def test_f3_entities_and_profile_privacy(mem):
    mem.record("ZetaCorp medication dosage is secret detail.",
               sensitivity="private")
    mem.record("NeverProactiveSecret plan is hidden.",
               sensitivity="never_proactive")
    mem.think()
    assert mem.entities("Zeta") == []
    assert mem.entities("Secret") == []
    assert mem.entity_profile("ZetaCorp") == {}
    assert any(e["name"] == "ZetaCorp"
               for e in mem.entities("Zeta", include_private=True))
    profile = mem.entity_profile("ZetaCorp", include_private=True)
    assert profile["mention_count"] == 1


def test_f3_entities_after_forget(mem):
    rid = mem.record("ZetaCorp medication dosage is secret detail.",
                     sensitivity="private")["rid"]
    mem.think()
    assert mem.entities("Zeta", include_private=True)
    mem.forget(rid)
    assert mem.entities("Zeta", include_private=True) == []
    assert mem.entity_profile("ZetaCorp", include_private=True) == {}
    assert mem.memory_entities(rid, include_private=True) == []


def test_f3_think_triggers_redacted(mem):
    for i in range(14):
        mem.record(
            f"SecretProjectX has private configuration item {i} "
            f"with value Alpha{i}.", sensitivity="private")
    result = mem.think()
    blob = json.dumps(result)
    assert "SecretProjectX" not in blob
    assert "Alpha" not in blob
    assert result["hidden_triggers"] >= 1
    # Even with private included, verbatim text fields are stripped.
    result_priv = mem.think(include_private=True)
    blob_priv = json.dumps(result_priv)
    assert "text_a" not in blob_priv and "snippet_a" not in blob_priv
    # pending_triggers / digest: hidden by default, sanitised when shown
    assert mem.pending_triggers() == []
    assert "SecretProjectX" not in json.dumps(mem.digest())
    shown = mem.pending_triggers(include_private=True)
    assert shown and "text_a" not in json.dumps(shown)
    # Consolidation copies private text into new active records without
    # sensitivity metadata; they must inherit the source tier (F3).
    assert "SecretProjectX" not in json.dumps(
        mem.recall("SecretProjectX private configuration"))
    assert "SecretProjectX" not in mem.export_markdown()
    assert mem.entities("Secret") == []


def test_f3_cli_think_and_entities_privacy(tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    mem = MuseMemory(db)
    for i in range(14):
        mem.record(
            f"SecretProjectX has private configuration item {i} "
            f"with value Alpha{i}.", sensitivity="private")
    mem.close()
    assert cli_main(["--db", db, "think"]) == 0
    out = capsys.readouterr().out
    assert "SecretProjectX" not in out and "Alpha" not in out
    assert cli_main(["--db", db, "entities", "Secret"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert cli_main(["--db", db, "entity-profile", "SecretProjectX"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


# F4 P0: lifecycle — no silent non-writes
def test_f4_record_after_forget_creates_new_live_record(mem):
    first = mem.record("Fact X alpha.")
    mem.forget(first["rid"])
    assert mem._all_rows() == []
    second = mem.record("Fact X alpha.")
    assert second["deduplicated"] is False
    assert second["rid"] != first["rid"]
    assert [r["text"] for r in mem._all_rows()] == ["Fact X alpha."]


def test_f4_record_old_text_after_correct(mem):
    rid = mem.record("Fact A old.")["rid"]
    mem.correct(rid, "Fact B new.", reason="test")
    again = mem.record("Fact A old.")
    assert again["deduplicated"] is False
    assert again["rid"] != rid
    texts = sorted(r["text"] for r in mem._all_rows())
    assert texts == ["Fact A old.", "Fact B new."]


def test_f4_provenance_conflict_reported(mem):
    mem.record("Fact Y same text.", source="system")
    dup = mem.record("Fact Y same text.", source="user")
    assert dup["deduplicated"] is True
    assert dup["source"] == "system"
    assert dup["provenance_conflict"] == {
        "existing_source": "system", "requested_source": "user"}


def test_f4_dedup_same_provenance_no_conflict(mem):
    mem.record("Fact Z same text.", source="user")
    dup = mem.record("Fact Z same text.", source="user")
    assert dup["deduplicated"] is True
    assert dup["provenance_conflict"] is None


# F1/F2 P1: exclusive lock contract, canonical paths
def test_f2_symlink_alias_shares_lock(tmp_path, mem):
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    alias = tmp_path / "alias.db"
    os.symlink(mem.db_path, alias)
    alias_mem = MuseMemory(alias)
    assert alias_mem.db_path == mem.db_path
    # Holding the lock via the alias blocks restore via the real path.
    done = []
    def do_restore():
        try:
            MuseMemory.restore(backup, mem.db_path)
            done.append(True)
        except MemoryUnavailable:
            done.append("refused")  # open handles: exclusive restore
    with alias_mem._store_lock():
        thread = threading.Thread(target=do_restore)
        thread.start()
        time.sleep(0.5)
        assert not done, "restore ran while alias lock was held"
    thread.join(timeout=60)
    assert done


def test_f1_recall_and_think_block_restore(tmp_path, mem, monkeypatch):
    """Actual in-flight recall/think hold the lock: restore cannot
    complete (or even refuse) until the operation finishes."""
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    for method_name, op in (("recall_text", lambda: mem.recall("Version")),
                            ("think", mem.think)):
        entered, release = threading.Event(), threading.Event()
        real_db = mem._db
        original = getattr(real_db, method_name)
        def blocking(*args, **kwargs):
            entered.set()
            assert release.wait(timeout=30)
            return original(*args, **kwargs)
        class _Proxy:
            def __getattr__(self, name):
                if name == method_name:
                    return blocking
                return getattr(real_db, name)
        monkeypatch.setattr(mem, "_db", _Proxy())
        done, op_done = [], []
        def do_op():
            op(); op_done.append(True)
        def do_restore():
            try:
                MuseMemory.restore(backup, mem.db_path)
                done.append(True)
            except MemoryUnavailable:
                done.append("refused")
        op_thread = threading.Thread(target=do_op)
        op_thread.start()
        assert entered.wait(timeout=30), f"{method_name} never entered"
        restore_thread = threading.Thread(target=do_restore)
        restore_thread.start()
        time.sleep(0.5)
        assert not done, f"restore finished during in-flight {method_name}"
        assert not op_done
        release.set()
        op_thread.join(timeout=60)
        restore_thread.join(timeout=60)
        assert op_done
        # After the operation, restore refuses: mem handle still open.
        assert done == ["refused"]
        monkeypatch.setattr(mem, "_db", real_db)


def test_acceptance_derived_explicit_tier_cannot_bypass_evidence(mem, monkeypatch):
    rows = {
        "src": {"rid": "src", "metadata": {"sensitivity": "private"}},
    }
    monkeypatch.setattr(mem, "_raw_row_by_rid", lambda rid: rows.get(rid))
    derived = {"rid": "d", "metadata": {
        "sensitivity": "normal", "consolidated_from": ["src"]}}
    assert mem._effective_sensitivity(derived) == "private"
    # Explicit stricter tier on derived row still wins upward.
    rows["src"] = {"rid": "src", "metadata": {"sensitivity": "normal"}}
    derived["metadata"]["sensitivity"] = "never_proactive"
    assert mem._effective_sensitivity(derived) == "never_proactive"


def test_acceptance_nested_consolidation_depth_cap(mem, monkeypatch):
    rows = {}
    for i in range(6):
        rows[f"r{i}"] = {"rid": f"r{i}", "metadata": {
            "consolidated_from": [f"r{i+1}"]}}
    rows["r6"] = {"rid": "r6", "metadata": {"sensitivity": "normal"}}
    monkeypatch.setattr(mem, "_raw_row_by_rid", lambda rid: rows.get(rid))
    # Chain deeper than the cap: unknown beyond depth -> private.
    assert mem._effective_sensitivity(rows["r0"]) == "private"
    assert mem._effective_sensitivity(rows["r4"]) == "normal"


def test_f2_backup_dest_alias_refused(tmp_path, mem):
    mem.record("Version one.")
    alias = tmp_path / "alias.db"
    os.symlink(mem.db_path, alias)
    with pytest.raises(MemoryUnavailable):
        mem.backup(alias)


def test_import_markdown_holds_lock(tmp_path, mem):
    other = MuseMemory(tmp_path / "other.db")
    other.record("Imported fact one.")
    md = other.export_markdown()
    done = []
    def do_import():
        mem.import_markdown(md)
        done.append(True)
    with mem._store_lock():
        # Same-process re-entry is allowed; cross-check via thread:
        thread = threading.Thread(target=do_import)
        thread.start()
        time.sleep(0.5)
        assert not done, "import ran while store lock held by other thread"
    thread.join(timeout=60)
    assert done


# F5 P1: strict restore identity validation
def _tamper(path, sql):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(sql)
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("sql", [
    "UPDATE meta SET value='999' WHERE key='schema_version'",
    "DELETE FROM meta WHERE key='schema_version'",
    "UPDATE meta SET value='other-model' WHERE key='embedder_name'",
    "DELETE FROM meta WHERE key='embedder_name'",
    "DELETE FROM meta WHERE key='embedder_digest'",
    "DELETE FROM meta WHERE key='embedder_dim'",
    "UPDATE meta SET value='1024' WHERE key='embedder_dim'",
])
def test_f5_restore_identity_validation(tmp_path, mem, sql):
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    mem.record("Version two.")
    _tamper(backup, sql)
    with pytest.raises(MemoryUnavailable):
        MuseMemory.restore(backup, mem.db_path)
    # Target untouched.
    texts = sorted(r["text"] for r in MuseMemory(mem.db_path)._all_rows())
    assert texts == ["Version one.", "Version two."]


def test_f5_restore_valid_backup_still_works(tmp_path, mem):
    mem.record("Version one.")
    backup = mem.backup(tmp_path / "backup.db")
    mem.record("Version two.")
    db_path = mem.db_path
    mem.close()
    restored = MuseMemory.restore(backup, db_path)
    assert [r["text"] for r in restored._all_rows()] == ["Version one."]
    bak = MuseMemory(str(mem.db_path) + ".bak")
    assert sorted(r["text"] for r in bak._all_rows()) == [
        "Version one.", "Version two."]
