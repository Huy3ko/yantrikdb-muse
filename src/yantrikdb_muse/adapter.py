"""MuseMemory: a thin, honest adapter over the embedded YantrikDB engine.

Design rules (see docs/architecture.md):
- Pull-based: Muse has no lifecycle hooks, so every operation is explicit.
- Markdown is a portable snapshot archive (export + additive import),
  NOT a synchronisation channel. YantrikDB is the cognitive layer.
- Never store secrets (records containing detected secrets are refused;
  no fingerprint of unscrubbed text is ever persisted) or runtime text.
- One privacy policy gates every read path. Defaults are safe:
  `private` and `never_proactive` are excluded unless explicitly included.
- Never silently resolve identity conflicts; surface them.
- Idempotent ingestion via content hashes of the stored text, guarded by
  a store-level lock file so parallel CLI processes cannot duplicate.
"""
from __future__ import annotations

try:
    import fcntl
except ImportError:  # Windows: no flock; locking is a no-op there
    fcntl = None  # type: ignore[assignment]
import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .scrub import scrub_text, classify_runtime_message

SENSITIVITY_TIERS = ("normal", "private", "never_proactive")
_TIER_RANK = {tier: i for i, tier in enumerate(SENSITIVITY_TIERS)}
EXPORT_HEADING = "# YantrikDB memory export"


class MemoryUnavailable(RuntimeError):
    """Raised when the engine cannot be opened or used. Callers must fall
    back to platform Markdown memory and tell the user memory is degraded."""


class ScrubbedInput(ValueError):
    """Raised when input is refused (secret, runtime pollution, or empty)."""


def _content_hash(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _sensitivity(row: dict[str, Any]) -> str:
    tier = (row.get("metadata") or {}).get("sensitivity", "normal")
    return tier if tier in SENSITIVITY_TIERS else "private"  # unknown = safe


class MuseMemory:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            from yantrikdb import YantrikDB
        except Exception as exc:
            raise MemoryUnavailable(f"yantrikdb engine unavailable: {exc}") from exc
        try:
            self._db = YantrikDB.with_default(str(self.db_path))
        except Exception as exc:
            raise MemoryUnavailable(f"cannot open store {self.db_path}: {exc}") from exc
        self._inode = self._stat_inode()

    def _stat_inode(self) -> int | None:
        try:
            return os.stat(self.db_path).st_ino
        except OSError:
            return None

    def _check_current(self) -> None:
        """Refuse to use a stale handle after restore replaced the store
        file (B2). Without this, writes through the old engine handle go
        to the unlinked pre-restore inode and are silently lost while
        reporting success; reads serve pre-rollback rows. Failing loudly
        and telling the caller to reopen is the safe behaviour."""
        if self._stat_inode() != self._inode:
            raise MemoryUnavailable(
                "store file was replaced (restore?) since this handle was "
                "opened; reopen MuseMemory before further use")

    # -- internals ---------------------------------------------------------
    def _call(self, fn, *args, **kwargs):
        self._check_current()
        try:
            return fn(*args, **kwargs)
        except MemoryUnavailable:
            raise
        except Exception as exc:
            raise MemoryUnavailable(f"engine call failed: {exc}") from exc

    @contextmanager
    def _store_lock(self) -> Iterator[None]:
        """Cross-process lock around check-then-write sequences (F11).
        Every writer (record/correct/forget/set_sensitivity/backup) and
        restore take this lock, so restore can never swap the store
        underneath an in-flight adapter write (B2)."""
        with self._lock_for(self.db_path):
            yield

    @staticmethod
    @contextmanager
    def _lock_for(db_path: Path) -> Iterator[None]:
        if fcntl is None:
            yield
            return
        lock_path = Path(str(db_path) + ".lock")
        try:
            fh = open(lock_path, "a+")
        except OSError as exc:
            raise MemoryUnavailable(
                f"cannot open store lock {lock_path}: {exc}") from exc
        try:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX)
            except OSError as exc:
                raise MemoryUnavailable(
                    f"cannot lock store {db_path}: {exc}") from exc
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        finally:
            fh.close()

    def _all_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = self._call(self._db.list_memories, limit=200, offset=offset)
            batch = page.get("memories", []) if isinstance(page, dict) else []
            if not batch:
                break
            rows.extend(batch)
            offset += len(batch)
            if offset >= page.get("total", offset):
                break
        return rows

    def _hash_index(self) -> dict[str, dict[str, Any]]:
        # Hash the current text, never trust stored metadata (F9: a stale
        # metadata hash after correction created duplicates).
        return {_content_hash(r.get("text", "")): r for r in self._all_rows()}

    @staticmethod
    def _visible(tier: str, include_private: bool,
                 include_never_proactive: bool) -> bool:
        if tier == "normal":
            return True
        if tier == "private":
            return include_private
        return include_never_proactive  # never_proactive

    def _row_visible(self, row: dict[str, Any], include_private: bool,
                     include_never_proactive: bool) -> bool:
        return self._visible(_sensitivity(row), include_private,
                             include_never_proactive)

    def _rid_visible(self, rid: str | None, include_private: bool,
                     include_never_proactive: bool) -> bool:
        if not rid:
            return True
        try:
            row = self._call(self._db.get_memory, rid)
        except MemoryUnavailable:
            return False  # cannot prove visibility -> hide
        if not row:
            return True  # tombstoned/unknown: no text to leak via lookup
        return self._row_visible(row, include_private, include_never_proactive)

    @staticmethod
    def _validate_text(text: str, *, field: str = "memory") -> str:
        """Shared write validation for record/correct (F4). Returns text."""
        cleaned = text.strip()
        if not cleaned:
            raise ScrubbedInput(f"empty {field} text")
        if classify_runtime_message(cleaned):
            raise ScrubbedInput(
                f"refusing to store runtime/notification text as {field}")
        if scrub_text(cleaned)[1]:
            # Refuse rather than store redacted, and never persist a
            # fingerprint of the unscrubbed text (Hugo's constraint, F19).
            raise ScrubbedInput(
                f"refusing to store {field} containing a detected secret; "
                "store the fact without the credential value")
        return cleaned

    # -- core operations ---------------------------------------------------
    def record(self, text: str, *, importance: float = 0.6,
               sensitivity: str = "normal", source: str = "system",
               domain: str = "general") -> dict[str, Any]:
        """Store a durable fact. Returns {rid, deduplicated, sensitivity,
        previous_sensitivity}. Raises ScrubbedInput for secret/runtime/
        empty text.

        Provenance is honest by default: adapter writes are `system`,
        not `user` — a summary the agent stored is not a user statement
        (plugin #147 lesson). Pass source="user" only for verbatim user
        statements. Dedup uses the engine's native idempotency claim
        (key = content hash of the scrubbed, stored text) under the
        store lock; the hash index remains for sensitivity upgrades."""
        if sensitivity not in SENSITIVITY_TIERS:
            raise ValueError(f"sensitivity must be one of {SENSITIVITY_TIERS}")
        cleaned = self._validate_text(text)
        h = _content_hash(cleaned)
        with self._store_lock():
            existing = self._hash_index().get(h)
            if existing is not None:
                previous = _sensitivity(existing)
                tier = previous
                if _TIER_RANK[sensitivity] > _TIER_RANK[previous]:
                    # Dedup must not silently drop a stricter tier (F10).
                    self._call(self._db.correct, existing["rid"],
                               "sensitivity upgrade on duplicate record", None,
                               metadata_merge={"sensitivity": sensitivity,
                                               "content_hash": h})
                    tier = sensitivity
                return {"rid": existing["rid"], "deduplicated": True,
                        "sensitivity": tier, "previous_sensitivity": previous}
            rid = self._call(
                self._db.record, cleaned,
                importance=importance,
                metadata={"content_hash": h,
                          "sensitivity": sensitivity,
                          "adapter": "yantrikdb-muse"},
                source=source, domain=domain,
                idempotency_key=f"yantrikdb-muse:{h}")
        return {"rid": rid, "deduplicated": False, "sensitivity": sensitivity,
                "previous_sensitivity": None}

    def recall(self, query: str, *, limit: int = 5,
               include_private: bool = False,
               include_never_proactive: bool = False) -> list[dict[str, Any]]:
        # A recall query is a write: the engine logs it in recall_demand,
        # so scrub before it reaches the engine (F3).
        safe_query, _ = scrub_text(query)
        # Over-fetch before the privacy filter so filtered rows cannot
        # crowd out visible ones (F17); grow the window adaptively so
        # even dense private crowding cannot hide visible rows (B3).
        top_k = max(limit * 4, limit + 10)
        while True:
            rows = self._call(self._db.recall_text, safe_query,
                              top_k=top_k) or []
            visible = [r for r in rows if self._row_visible(
                r, include_private, include_never_proactive)]
            if len(visible) >= limit or len(rows) < top_k or top_k >= 2000:
                break
            top_k = min(top_k * 4, 2000)
        out = []
        for row in rows:
            if not self._row_visible(row, include_private,
                                     include_never_proactive):
                continue
            out.append({
                "rid": row.get("rid"), "text": row.get("text"),
                "score": round(float(row.get("score", 0.0)), 4),
                "why": row.get("why_retrieved"),
                "sensitivity": _sensitivity(row),
                "created_at": row.get("created_at"),
            })
            if len(out) >= limit:
                break
        return out

    def correct(self, rid: str, new_text: str, *, reason: str,
                sensitivity: str | None = None,
                include_private: bool = False,
                include_never_proactive: bool = False) -> dict[str, Any]:
        """Correct a memory in place; engine preserves revision history.
        The returned history obeys the privacy policy (F1)."""
        if sensitivity is not None and sensitivity not in SENSITIVITY_TIERS:
            raise ValueError(f"sensitivity must be one of {SENSITIVITY_TIERS}")
        cleaned = self._validate_text(new_text)
        if not reason.strip():
            raise ValueError("correction reason is required")
        if classify_runtime_message(reason):
            raise ScrubbedInput("refusing runtime/notification correction reason")
        safe_reason, reason_scrubbed = scrub_text(reason.strip())
        merge: dict[str, Any] = {"content_hash": _content_hash(cleaned)}
        if sensitivity is not None:
            merge["sensitivity"] = sensitivity
        with self._store_lock():
            clash = self._hash_index().get(_content_hash(cleaned))
            if clash is not None and clash.get("rid") != rid:
                raise ValueError(
                    "correction would duplicate existing memory "
                    f"{clash.get('rid')}; forget or merge one of them first")
            result = self._call(self._db.correct, rid, safe_reason, cleaned,
                                metadata_merge=merge)
        return {"result": result, "reason_scrubbed": reason_scrubbed,
                "history": self.history(
                    rid, include_private=include_private,
                    include_never_proactive=include_never_proactive)}

    def set_sensitivity(self, rid: str, sensitivity: str) -> dict[str, Any]:
        if sensitivity not in SENSITIVITY_TIERS:
            raise ValueError(f"sensitivity must be one of {SENSITIVITY_TIERS}")
        with self._store_lock():
            return self._call(self._db.correct, rid, "sensitivity change",
                              None, metadata_merge={"sensitivity": sensitivity})

    def history(self, rid: str, *, include_private: bool = False,
                include_never_proactive: bool = False) -> list[dict[str, Any]]:
        if not self._rid_visible(rid, include_private, include_never_proactive):
            return []
        rows = self._call(self._db.history, rid) or []
        # Prior revisions may carry a stricter tier than the current row.
        return [r for r in rows
                if self._visible(
                    (r.get("prior_metadata") or {}).get("sensitivity", "normal")
                    if (r.get("prior_metadata") or {}).get("sensitivity")
                    in SENSITIVITY_TIERS else "private",
                    include_private, include_never_proactive)]

    def forget(self, rid: str) -> bool:
        with self._store_lock():
            return bool(self._call(self._db.forget, rid))

    def think(self) -> dict[str, Any]:
        """State-changing maintenance pass. Only maintenance code and
        explicit user requests should call this — never digest (F12).
        Personality derivation stays off: engine ThinkConfig default
        enables it, its confidence counts calls not evidence (#356),
        and it is not a Muse-facing surface (Vela PR #1)."""
        return self._call(self._db.think, {"run_personality": False}) or {}

    def conflicts(self, *, include_private: bool = False,
                  include_never_proactive: bool = False) -> list[dict[str, Any]]:
        rows = self._call(self._db.get_conflicts) or []
        return [c for c in rows
                if self._rid_visible(c.get("memory_a"), include_private,
                                     include_never_proactive)
                and self._rid_visible(c.get("memory_b"), include_private,
                                      include_never_proactive)]

    def pending_triggers(self, *, include_private: bool = False,
                         include_never_proactive: bool = False
                         ) -> list[dict[str, Any]]:
        rows = self._call(self._db.get_pending_triggers, limit=1000) or []
        out = []
        for t in rows:
            rids = t.get("source_rids") or []
            if all(self._rid_visible(r, include_private,
                                     include_never_proactive) for r in rids):
                out.append(t)
        return out

    def entities(self, query: str = "") -> list[dict[str, Any]]:
        """Native entity search. Extraction runs during think()/maintenance,
        not on write, so fresh records may have no entities yet."""
        return self._call(self._db.search_entities, query) or []

    def memory_entities(self, rid: str, *, include_private: bool = False,
                        include_never_proactive: bool = False) -> list[str]:
        """Entities linked to a memory; privacy-gated like history."""
        if not self._rid_visible(rid, include_private,
                                 include_never_proactive):
            return []
        return self._call(self._db.memory_entities, rid) or []

    def entity_profile(self, name: str) -> dict[str, Any]:
        """Native entity profile. May reference memory rids; callers must
        apply the privacy policy before surfacing record text."""
        return self._call(self._db.entity_profile, name) or {}

    def stats(self) -> dict[str, Any]:
        s = dict(self._call(self._db.stats) or {})
        s["store_path"] = str(self.db_path)
        s["embedder"] = self._call(self._db.embedder_identity)
        return s

    def digest(self, *, include_private: bool = False,
               include_never_proactive: bool = False) -> dict[str, Any]:
        """Read-only session-start ritual: open conflicts, pending
        triggers (all types), stats. Never runs think() (F12/F13)."""
        all_conflicts = self._call(self._db.get_conflicts) or []
        visible_conflicts = self.conflicts(
            include_private=include_private,
            include_never_proactive=include_never_proactive)
        all_triggers = self._call(self._db.get_pending_triggers, limit=1000) or []
        visible_triggers = self.pending_triggers(
            include_private=include_private,
            include_never_proactive=include_never_proactive)
        return {
            "conflicts": visible_conflicts,
            "hidden_conflicts": len(all_conflicts) - len(visible_conflicts),
            "triggers": visible_triggers,
            "hidden_triggers": len(all_triggers) - len(visible_triggers),
            "stats": self.stats(),
        }

    # -- Markdown snapshot archive (export + additive import, F8) ----------
    def export_markdown(self, *, include_private: bool = False,
                        include_never_proactive: bool = False) -> str:
        """Snapshot of visible records. Default: normal tier only, so an
        export pasted into always-injected platform memory cannot leak
        private/never_proactive facts (F1)."""
        lines = [EXPORT_HEADING, "",
                 "Generated by yantrikdb-muse. Portable snapshot archive;",
                 "not a sync channel and not full cognitive state", ""]
        for row in self._all_rows():
            if not self._row_visible(row, include_private,
                                     include_never_proactive):
                continue
            # JSON-encoded bullet: multi-line/dash-leading facts round-trip
            # exactly (F6); sensitivity travels with its own bullet (F5).
            payload = json.dumps(
                {"text": row.get("text", ""), "rid": row["rid"],
                 "sensitivity": _sensitivity(row)},
                ensure_ascii=True)
            lines.append(f"- {payload}")
        return "\n".join(lines) + "\n"

    def import_markdown(self, markdown: str) -> dict[str, int]:
        """Additive import of an export snapshot. Only bullets inside the
        export section are read (F7); re-import is a no-op via dedup.
        Edits/deletions in Markdown do NOT propagate (honest scope, F8)."""
        imported = skipped = 0
        in_section = False
        for line in markdown.split("\n"):
            line = line.rstrip("\r")
            if line.startswith("# "):
                in_section = line.strip() == EXPORT_HEADING
                continue
            if not in_section or not line.startswith("- "):
                continue
            body = line[2:].strip()
            sensitivity, text = "normal", body
            try:
                payload = json.loads(body)
            except (ValueError, TypeError):
                payload = None
            if isinstance(payload, dict) and "text" in payload:
                text = str(payload["text"])
                if payload.get("sensitivity") in SENSITIVITY_TIERS:
                    sensitivity = payload["sensitivity"]
            if not text.strip():
                continue
            try:
                res = self.record(text, sensitivity=sensitivity)
            except ScrubbedInput:
                skipped += 1
                continue
            if res["deduplicated"]:
                skipped += 1
            else:
                imported += 1
        return {"imported": imported, "skipped": skipped}

    # -- backup / restore (F14) ---------------------------------------------
    @staticmethod
    def _integrity_ok(path: Path) -> bool:
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return False
        return bool(row) and row[0] == "ok"

    def backup(self, dest: str | Path) -> Path:
        """Consistent single-file snapshot via SQLite's online backup API
        (safe with a live WAL), verified with integrity_check."""
        self._check_current()
        dest = Path(dest).expanduser()
        if dest.resolve() == self.db_path.resolve():
            raise MemoryUnavailable(
                "backup destination must differ from the live store path")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(dest) + ".tmp")
        with self._store_lock():
            src = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            try:
                dst = sqlite3.connect(str(tmp))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            if not self._integrity_ok(tmp):
                tmp.unlink(missing_ok=True)
                raise MemoryUnavailable("backup failed integrity check")
            os.replace(tmp, dest)
            for suffix in ("-wal", "-shm"):
                Path(str(dest) + suffix).unlink(missing_ok=True)
        return dest

    # Tables/columns a file must have to count as a YantrikDB store.
    _REQUIRED_TABLES = {"memories", "meta", "trigger_log",
                        "record_revisions", "conflicts"}
    _REQUIRED_MEMORY_COLUMNS = {"rid", "text", "embedding", "metadata"}

    @classmethod
    def _embedder_dim(cls, path: Path) -> int | None:
        """Embedder dimension recorded in meta, if any (Vela PR #1).
        0.29 stores may not record it; absence is not a mismatch."""
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "SELECT value FROM meta WHERE key='embedder_dim'"
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return None
        try:
            dim = int(row[0]) if row else 0
        except (TypeError, ValueError):
            return None
        return dim if dim > 0 else None

    @classmethod
    def _is_yantrikdb_store(cls, path: Path) -> bool:
        """Schema validation before restore (B2): an integrity-clean but
        foreign SQLite file must never wipe the store."""
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not cls._REQUIRED_TABLES <= tables:
                    return False
                cols = {r[1] for r in conn.execute(
                    "PRAGMA table_info(memories)")}
                return cls._REQUIRED_MEMORY_COLUMNS <= cols
            finally:
                conn.close()
        except sqlite3.Error:
            return False

    @staticmethod
    def _online_copy(src_path: Path, dest_path: Path) -> None:
        """Consistent single-file copy via SQLite's online backup API
        (includes WAL content; produces no sidecars)."""
        src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(str(dest_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()

    @classmethod
    def restore(cls, backup_path: str | Path, db_path: str | Path) -> "MuseMemory":
        """Restore a backup over db_path, safely (B2):

        - Holds the store lock for the whole operation; adapter writers
          block instead of writing into a store being swapped.
        - Validates the backup is an integrity-clean YantrikDB store
          before touching the target; a failed restore leaves the
          existing store untouched.
        - Keeps the previous store as <db>.bak via the online backup API
          (WAL content included), removes stale sidecars, swaps
          atomically, and rolls back to .bak if the restored store
          cannot be opened.
        - Handles opened before the restore detect the replaced file
          and refuse further use (see _check_current); callers should
          still close handles / stop agents before restoring.
        """
        backup_path = Path(backup_path).expanduser()
        db_path = Path(db_path).expanduser()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if backup_path.resolve() == db_path.resolve():
            raise MemoryUnavailable(
                "backup source must differ from the target store path")
        if not backup_path.exists():
            raise MemoryUnavailable(f"backup not found: {backup_path}")
        if not cls._integrity_ok(backup_path):
            raise MemoryUnavailable(
                f"backup failed integrity check, refusing restore: {backup_path}")
        if not cls._is_yantrikdb_store(backup_path):
            raise MemoryUnavailable(
                "backup is not a YantrikDB store (schema check failed), "
                f"refusing restore: {backup_path}")
        tmp = Path(str(db_path) + ".restore-tmp")
        bak = Path(str(db_path) + ".bak")
        with cls._lock_for(db_path):
            backup_dim = cls._embedder_dim(backup_path)
            target_dim = cls._embedder_dim(db_path) if db_path.exists() else None
            if backup_dim and target_dim and backup_dim != target_dim:
                raise MemoryUnavailable(
                    "backup embedder dimension "
                    f"({backup_dim}) does not match target store "
                    f"({target_dim}), refusing restore")
            try:
                cls._online_copy(backup_path, tmp)
            except sqlite3.Error as exc:
                tmp.unlink(missing_ok=True)
                raise MemoryUnavailable(
                    f"cannot read backup {backup_path}: {exc}") from exc
            if not (cls._integrity_ok(tmp) and cls._is_yantrikdb_store(tmp)):
                tmp.unlink(missing_ok=True)
                raise MemoryUnavailable("restore copy failed verification")
            if db_path.exists():
                bak_tmp = Path(str(bak) + ".tmp")
                try:
                    cls._online_copy(db_path, bak_tmp)
                except sqlite3.Error as exc:
                    bak_tmp.unlink(missing_ok=True)
                    tmp.unlink(missing_ok=True)
                    raise MemoryUnavailable(
                        f"cannot snapshot current store to .bak: {exc}") from exc
                os.replace(bak_tmp, bak)
            for suffix in ("-wal", "-shm"):
                Path(str(db_path) + suffix).unlink(missing_ok=True)
                Path(str(tmp) + suffix).unlink(missing_ok=True)
                Path(str(bak) + suffix).unlink(missing_ok=True)
            os.replace(tmp, db_path)
            try:
                return cls(db_path)
            except MemoryUnavailable:
                # Roll back: a failed restore must not damage the store.
                if bak.exists():
                    for suffix in ("-wal", "-shm"):
                        Path(str(db_path) + suffix).unlink(missing_ok=True)
                    cls._online_copy(bak, tmp)
                    os.replace(tmp, db_path)
                raise

    def close(self) -> None:
        # Exempt from the stale-handle guard: closing a replaced handle
        # must always be possible.
        try:
            self._db.close()
        except Exception as exc:
            raise MemoryUnavailable(f"engine call failed: {exc}") from exc
