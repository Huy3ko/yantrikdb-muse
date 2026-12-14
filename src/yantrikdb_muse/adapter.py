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

import fcntl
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

    # -- internals ---------------------------------------------------------
    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except MemoryUnavailable:
            raise
        except Exception as exc:
            raise MemoryUnavailable(f"engine call failed: {exc}") from exc

    @contextmanager
    def _store_lock(self) -> Iterator[None]:
        """Cross-process lock around check-then-write sequences (F11)."""
        lock_path = Path(str(self.db_path) + ".lock")
        with open(lock_path, "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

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
               sensitivity: str = "normal", source: str = "user",
               domain: str = "general") -> dict[str, Any]:
        """Store a durable fact. Returns {rid, deduplicated, sensitivity,
        previous_sensitivity}. Raises ScrubbedInput for secret/runtime/
        empty text."""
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
            rid = self._call(self._db.record_text, cleaned,
                             importance=importance,
                             metadata={"content_hash": h,
                                       "sensitivity": sensitivity,
                                       "adapter": "yantrikdb-muse"},
                             source=source, domain=domain)
        return {"rid": rid, "deduplicated": False, "sensitivity": sensitivity,
                "previous_sensitivity": None}

    def recall(self, query: str, *, limit: int = 5,
               include_private: bool = False,
               include_never_proactive: bool = False) -> list[dict[str, Any]]:
        # A recall query is a write: the engine logs it in recall_demand,
        # so scrub before it reaches the engine (F3).
        safe_query, _ = scrub_text(query)
        # Over-fetch before the privacy filter so filtered rows cannot
        # crowd out visible ones (F17).
        top_k = max(limit * 4, limit + 10)
        rows = self._call(self._db.recall_text, safe_query, top_k=top_k) or []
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
        explicit user requests should call this — never digest (F12)."""
        return self._call(self._db.think) or {}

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
        rows = self._call(self._db.get_pending_triggers) or []
        out = []
        for t in rows:
            rids = t.get("source_rids") or []
            if all(self._rid_visible(r, include_private,
                                     include_never_proactive) for r in rids):
                out.append(t)
        return out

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
        all_triggers = self._call(self._db.get_pending_triggers) or []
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
                ensure_ascii=False)
            lines.append(f"- {payload}")
        return "\n".join(lines) + "\n"

    def import_markdown(self, markdown: str) -> dict[str, int]:
        """Additive import of an export snapshot. Only bullets inside the
        export section are read (F7); re-import is a no-op via dedup.
        Edits/deletions in Markdown do NOT propagate (honest scope, F8)."""
        imported = skipped = 0
        in_section = False
        for line in markdown.splitlines():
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
        dest = Path(dest).expanduser()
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

    @classmethod
    def restore(cls, backup_path: str | Path, db_path: str | Path) -> "MuseMemory":
        """Verify, then atomically swap the backup in. Stale -wal/-shm
        sidecars of the target are removed so post-backup writes cannot
        replay; the previous store is kept as <db>.bak."""
        backup_path = Path(backup_path).expanduser()
        db_path = Path(db_path).expanduser()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if not backup_path.exists():
            raise MemoryUnavailable(f"backup not found: {backup_path}")
        if not cls._integrity_ok(backup_path):
            raise MemoryUnavailable(
                f"backup failed integrity check, refusing restore: {backup_path}")
        tmp = Path(str(db_path) + ".restore-tmp")
        shutil.copyfile(backup_path, tmp)
        if not cls._integrity_ok(tmp):
            tmp.unlink(missing_ok=True)
            raise MemoryUnavailable("restore copy failed integrity check")
        if db_path.exists():
            shutil.copyfile(db_path, Path(str(db_path) + ".bak"))
        for suffix in ("-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
        os.replace(tmp, db_path)
        return cls(db_path)

    def close(self) -> None:
        self._call(self._db.close)
