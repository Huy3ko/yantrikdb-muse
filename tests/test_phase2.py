"""Phase 2: maintenance error paths, CLI entities, contract honesty."""
import json

from yantrikdb_muse import MuseMemory
from yantrikdb_muse.cli import main as cli_main
from yantrikdb_muse.maintenance import main as maintenance_main


def test_maintenance_missing_store_is_error_not_created(tmp_path, capsys):
    db = tmp_path / "nope.db"
    assert maintenance_main(["--db", str(db)]) == 2
    assert not db.exists()  # never mask a lost store by creating one
    out = capsys.readouterr()
    assert out.out == "" and "does not exist" in out.err


def test_maintenance_corrupted_store_exit2(tmp_path, capsys):
    db = tmp_path / "bad.db"
    db.write_bytes(b"not a sqlite database" * 64)
    assert maintenance_main(["--db", str(db)]) == 2
    out = capsys.readouterr()
    assert out.out == "" and out.err.strip()


def test_maintenance_db_flag_without_value(tmp_path, capsys):
    assert maintenance_main(["--db"]) == 2
    assert capsys.readouterr().out == ""


def test_maintenance_clean_store_silent(tmp_path, capsys):
    db = str(tmp_path / "m.db")
    MuseMemory(db).record("Alex lives in Berlin.")
    assert maintenance_main(["--db", db]) == 0
    assert capsys.readouterr().out == ""


def test_cli_entities_and_stats(tmp_path, capsys):
    db = str(tmp_path / "m.db")
    assert cli_main(["--db", db, "record",
                     "Maria works with Jonas in Hamburg."]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "think"]) == 0
    capsys.readouterr()
    assert cli_main(["--db", db, "entities"]) == 0
    entities = json.loads(capsys.readouterr().out)
    assert isinstance(entities, list)
    assert cli_main(["--db", db, "stats"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["active_memories"] >= 1
