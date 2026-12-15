"""MuseMemory: a thin, honest adapter over the embedded YantrikDB engine.

Design rules (see docs/architecture.md):
- Pull-based: Muse has no lifecycle hooks, so every operation is explicit.
- Markdown is a portable snapshot archive (export + additive import),
  NOT a synchronisation channel. YantrikDB is the cognitive layer.
- Never store secrets (records containing detected secrets are refused;
  no fingerprint of unscrubbed text is ever persisted) or runtime text.
- One privacy policy gates every read path, including derived data
  (entities, entity profiles, triggers, conflicts, digest). Defaults
  are safe: `private` and `never_proactive` are excluded unless
  explicitly included. Derived data is filtered by the sensitivity of
  its source records; trigger/conflict text fields are never passed
  through verbatim.
- Never silently resolve identity conflicts; surface them.
- Dedup, idempotency and lifecycle are separate guarantees (F4):
  dedup = same live content returns the existing rid; idempotency =
  a fresh per-operation key, never a content-bound claim that survives
  forget/correct; lifecycle = record-after-forget creates a new live
  record. Every write is verified by reading the row back; a write
  that did not happen is never reported as success.
- Exclusive store contract (F1/F2/F6): every adapter operation —
  constructor, recall, think, writes, backup, restore, close — takes
  the same cross-process exclusive lock on the canonical (resolved)
  store path for its whole duration. Restore is therefore exclusive
  by construction, not by inode timing. Safety over comfort: reads
  serialise too.
- stdlib sqlite3 never touches the live store file/WAL (F6: two
  SQLite libraries against one live WAL are a SIGBUS suspect, engine
  #225). Backup/restore snapshot the store files under the exclusive
  lock first and run the online-backup API only against the snapshot
  copy. Validation reads run against backup/snapshot files, never
  against the live store.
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
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .scrub import scrub_text, classify_runtime_message

SENSITIVITY_TIERS = ("normal", "private", "never_proactive")
_TIER_RANK = {tier: i for i, tier in enumerate(SENSITIVITY_TIERS)}
EXPORT_HEADING = "# YantrikDB memory export"
# Schema versions this adapter will restore (engine 0.29/0.30 = v56).
# Anything else is refused, never silently migrated (F5).
SUPPORTED_SCHEMA_VERSIONS = frozenset({56})
# Trigger/conflict fields that embed record text verbatim (F3). They are
# stripped on every surface, even for visible records: the caller can
# fetch visible record text through the gated read paths.
_TEXT_BEARING_KEYS = frozenset({
    "text_a", "text_b", "snippet_a", "snippet_b", "text", "snippet",
    "detection_reason",
})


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


def _canonical(path: str | Path) -> Path:
    """Resolved absolute path: symlink aliases share one store and one
    lock file (F2)."""
    return Path(path).expanduser().resolve()


class MuseMemory:
    # Process-wide lock registry keyed by canonical lock path, so nested
    # operations (digest -> conflicts, import -> record, restore ->
    # constructor) re-enter instead of self-deadlocking on flock, and
    # threads serialise on the same lock as other processes.
    _lock_registry: dict[str, dict[str, Any]] = {}
    _lock_registry_guard = threading.Lock()

    def __init__(self, db_path: str | Path):
        self.db_path = _canonical(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._closed = False
        self._inode: int | None = None
        self._handle_file: Path | None = None
        try:
            from yantrikdb import YantrikDB
        except Exception as exc:
            raise MemoryUnavailable(f"yantrikdb engine unavailable: {exc}") from exc
        # Open under the exclusive lock (F2): a concurrent restore can
        # neither swap the file mid-open nor race engine migration.
        with self._store_lock():
            try:
                self._db = YantrikDB.with_default(str(self.db_path))
            except Exception as exc:
                raise MemoryUnavailable(
                    f"cannot open store {self.db_path}: {exc}") from exc
            self._inode = self._stat_inode()
            self._register_handle_locked()

    def _stat_inode(self) -> int | None:
        try:
            return os.stat(self.db_path).st_ino
        except OSError:
            return None

    def _check_current(self) -> None:
        """Refuse a stale handle after the store file was replaced
        outside the lock contract (e.g. manual file swap). Checked
        inside the lock before and after engine calls; adapter-mediated
        restore cannot interleave at all (F1/F2)."""
        if self._closed:
            raise MemoryUnavailable("this MuseMemory handle is closed")
        if self._stat_inode() != self._inode:
            raise MemoryUnavailable(
                "store file was replaced (restore?) since this handle was "
                "opened; reopen MuseMemory before further use")

    # -- locking ------------------------------------------------------------
    @classmethod
    @contextmanager
    def _lock_for(cls, db_path: Path) -> Iterator[None]:
        canonical = _canonical(db_path)
        lock_path = Path(str(canonical) + ".lock")
        key = str(lock_path)
        with cls._lock_registry_guard:
            state = cls._lock_registry.setdefault(
                key, {"rlock": threading.RLock(), "depth": 0, "fh": None})
        state["rlock"].acquire()
        try:
            if state["depth"] == 0 and fcntl is not None:
                try:
                    fh = open(lock_path, "a+")
                except OSError as exc:
                    raise MemoryUnavailable(
                        f"cannot open store lock {lock_path}: {exc}") from exc
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX)
                except OSError as exc:
                    fh.close()
                    raise MemoryUnavailable(
                        f"cannot lock store {canonical}: {exc}") from exc
                state["fh"] = fh
            state["depth"] += 1
            try:
                yield
            finally:
                state["depth"] -= 1
                if state["depth"] == 0 and state["fh"] is not None:
                    fh = state["fh"]
                    state["fh"] = None
                    try:
                        fcntl.flock(fh, fcntl.LOCK_UN)
                    finally:
                        fh.close()
        finally:
            state["rlock"].release()

    @contextmanager
    def _store_lock(self) -> Iterator[None]:
        """The exclusive store contract: every operation holds this for
        its whole duration (F1)."""
        with self._lock_for(self.db_path):
            yield

    # -- open-handle registry (exclusive restore, F6) ------------------------
    # Idle engine handles mmap the WAL -shm; deleting sidecars under
    # them during restore is the SIGBUS trigger. Restore therefore
    # refuses while any adapter handle is open, in any process.
    @staticmethod
    def _handles_dir(db_path: Path) -> Path:
        return Path(str(db_path) + ".handles")

    def _register_handle_locked(self) -> None:
        handles = self._handles_dir(self.db_path)
        handles.mkdir(parents=True, exist_ok=True)
        self._handle_file = handles / f"{os.getpid()}-{uuid.uuid4().hex}"
        self._handle_file.write_text(str(os.getpid()), encoding="utf-8")

    @classmethod
    def _live_handles_locked(cls, db_path: Path) -> int:
        handles = cls._handles_dir(db_path)
        if not handles.is_dir():
            return 0
        live = 0
        for entry in handles.iterdir():
            try:
                pid = int(entry.name.split("-", 1)[0])
            except ValueError:
                continue
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                entry.unlink(missing_ok=True)  # stale registration
            except PermissionError:
                live += 1
            else:
                live += 1
        return live

    # -- internals (call only with the store lock held) ----------------------
    def _call(self, fn, *args, **kwargs):
        self._check_current()
        try:
            result = fn(*args, **kwargs)
        except MemoryUnavailable:
            raise
        except Exception as exc:
            raise MemoryUnavailable(f"engine call failed: {exc}") from exc
        self._check_current()  # external swap mid-call: discard result
        return result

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
        return {_content_hash(r.get("text", "")): r
                for r in self._all_rows()
                if not (r.get("metadata") or {}).get("consolidated_from")}

    @staticmethod
    def _visible(tier: str, include_private: bool,
                 include_never_proactive: bool) -> bool:
        if tier == "normal":
            return True
        if tier == "private":
            return include_private
        return include_never_proactive  # never_proactive

    def _effective_sensitivity(self, row: dict[str, Any],
                               _depth: int = 0) -> str:
        """Sensitivity of a row, including engine-derived rows (F3):
        consolidation creates new active records copying source text
        WITHOUT sensitivity metadata. Such a row inherits the strictest
        tier of its evidence records; unknown evidence is private."""
        metadata = row.get("metadata") or {}
        evidence = metadata.get("evidence_ids") or \
            metadata.get("consolidated_from") or []
        if evidence:
            # Derived rows: evidence decides. An explicit tier on the
            # derived row must never bypass inheritance (acceptance P2);
            # it can only make the result stricter.
            if _depth >= 4:
                return "private"
            tiers = []
            for rid in evidence:
                source = self._raw_row_by_rid(rid)
                tiers.append(self._effective_sensitivity(source, _depth + 1)
                             if source else "private")
            if metadata.get("sensitivity") in SENSITIVITY_TIERS:
                tiers.append(metadata["sensitivity"])
            return max(tiers, key=lambda t: _TIER_RANK[t])
        return _sensitivity(row)

    def _row_visible(self, row: dict[str, Any], include_private: bool,
                     include_never_proactive: bool) -> bool:
        return self._visible(self._effective_sensitivity(row),
                             include_private, include_never_proactive)

    def _raw_row_by_rid(self, rid: str | None) -> dict[str, Any] | None:
        if not rid:
            return None
        try:
            return self._call(self._db.get_memory, rid)
        except MemoryUnavailable:
            return None

    def _row_by_rid(self, rid: str | None) -> dict[str, Any] | None:
        """Live row only: get_memory also returns tombstoned rows."""
        row = self._raw_row_by_rid(rid)
        if not row or row.get("consolidation_status") == "tombstoned":
            return None
        return row

    def _rid_visible(self, rid: str | None, include_private: bool,
                     include_never_proactive: bool) -> bool:
        """Visibility of a source record for derived data. Unknown or
        tombstoned rids are NOT visible: derived text about them must
        not leak (F3)."""
        row = self._row_by_rid(rid)
        if not row:
            return False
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
            # fingerprint of the unscrubbed text (operator privacy constraint, F19).
            raise ScrubbedInput(
                f"refusing to store {field} containing a detected secret; "
                "store the fact without the credential value")
        return cleaned

    def _verify_row(self, rid: str, *, expect_text: str | None = None,
                    expect_source: str | None = None) -> dict[str, Any]:
        """Read a just-written row back (F4). A write that did not
        happen — tombstoned claim, rewritten row — raises instead of
        being reported as success."""
        row = self._row_by_rid(rid)
        if not row:
            raise MemoryUnavailable(
                f"write verification failed: record {rid} is not a live "
                "row after writing; refusing to report success")
        if expect_text is not None and \
                _content_hash(row.get("text", "")) != _content_hash(expect_text):
            raise MemoryUnavailable(
                f"write verification failed: record {rid} holds different "
                "text than written; refusing to report success")
        if expect_source is not None and row.get("source") != expect_source:
            raise MemoryUnavailable(
                f"write verification failed: record {rid} provenance is "
                f"{row.get('source')!r}, expected {expect_source!r}")
        return row

    # -- derived-data sanitisation (F3) --------------------------------------
    def _sanitize_trigger(self, trigger: dict[str, Any],
                          include_private: bool,
                          include_never_proactive: bool
                          ) -> dict[str, Any] | None:
        """Return a trigger safe to surface, or None if it must be
        hidden entirely. Text-bearing fields are always stripped;
        reason/shared_entities survive only when every source record
        is visible at the requested tier."""
        context = trigger.get("context") or {}
        rids = list(trigger.get("source_rids") or [])
        for key in ("rid_a", "rid_b"):
            if context.get(key) and context[key] not in rids:
                rids.append(context[key])
        if not rids:
            # No provenance: cannot prove the text is safe to surface.
            return None
        if not all(self._rid_visible(r, include_private,
                                      include_never_proactive)
                   for r in rids):
            return None
        clean_context = {k: v for k, v in context.items()
                         if k not in _TEXT_BEARING_KEYS
                         and k != "shared_entities"}
        clean = {k: v for k, v in trigger.items()
                 if k not in _TEXT_BEARING_KEYS and k != "context"}
        clean["context"] = clean_context
        return clean

    def _visible_entity_links(self, include_private: bool,
                              include_never_proactive: bool
                              ) -> dict[str, list[dict[str, Any]]]:
        """Entity name -> visible source rows. The only basis on which
        entity data may be surfaced (F3): an entity mentioned solely by
        hidden or forgotten records does not exist for the caller."""
        links: dict[str, list[dict[str, Any]]] = {}
        for row in self._all_rows():
            if not self._row_visible(row, include_private,
                                     include_never_proactive):
                continue
            for name in self._call(self._db.memory_entities, row["rid"]) or []:
                links.setdefault(name, []).append(row)
        return links

    # -- core operations ---------------------------------------------------
    def record(self, text: str, *, importance: float = 0.6,
               sensitivity: str = "normal", source: str = "system",
               domain: str = "general") -> dict[str, Any]:
        """Store a durable fact. Returns {rid, deduplicated, sensitivity,
        previous_sensitivity, source, provenance_conflict}.

        Provenance is honest by default: adapter writes are `system`,
        not `user` — a summary the agent stored is not a user statement
        (plugin #147 lesson). Pass source="user" only for verbatim user
        statements.

        Dedup/idempotency/lifecycle (F4): same live content deduplicates
        to the existing rid (stricter sensitivity tier is upgraded; a
        provenance mismatch is reported in `provenance_conflict`, never
        silently dropped). A new write uses a fresh per-operation
        idempotency key — never a content-bound claim, which survives
        forget/correct in the engine and silently swallows re-records.
        Record-after-forget therefore creates a new live record. The
        written row is read back and verified before success is
        reported."""
        if sensitivity not in SENSITIVITY_TIERS:
            raise ValueError(f"sensitivity must be one of {SENSITIVITY_TIERS}")
        cleaned = self._validate_text(text)
        h = _content_hash(cleaned)
        with self._store_lock():
            existing = self._hash_index().get(h)
            if existing is not None:
                previous = self._effective_sensitivity(existing)
                tier = previous
                if _TIER_RANK[sensitivity] > _TIER_RANK[previous]:
                    # Dedup must not silently drop a stricter tier (F10).
                    self._call(self._db.correct, existing["rid"],
                               "sensitivity upgrade on duplicate record", None,
                               metadata_merge={"sensitivity": sensitivity,
                                               "content_hash": h})
                    tier = sensitivity
                existing_source = existing.get("source")
                conflict = None
                if existing_source != source:
                    conflict = {"existing_source": existing_source,
                                "requested_source": source}
                return {"rid": existing["rid"], "deduplicated": True,
                        "sensitivity": tier, "previous_sensitivity": previous,
                        "source": existing_source,
                        "provenance_conflict": conflict}
            rid = self._call(
                self._db.record, cleaned,
                importance=importance,
                metadata={"content_hash": h,
                          "sensitivity": sensitivity,
                          "adapter": "yantrikdb-muse"},
                source=source, domain=domain,
                idempotency_key=f"yantrikdb-muse:op:{uuid.uuid4().hex}")
            self._verify_row(rid, expect_text=cleaned, expect_source=source)
            return {"rid": rid, "deduplicated": False,
                    "sensitivity": sensitivity, "previous_sensitivity": None,
                    "source": source, "provenance_conflict": None}

    def recall(self, query: str, *, limit: int = 5,
               include_private: bool = False,
               include_never_proactive: bool = False) -> list[dict[str, Any]]:
        # Scrub the query before it reaches the engine: the engine may
        # log it (recall_demand), so a secret in a query must not be
        # persisted (F3).
        safe_query, _ = scrub_text(query)
        with self._store_lock():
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
                    "sensitivity": self._effective_sensitivity(row),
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
        The returned history obeys the privacy policy (F1). The
        corrected row is verified before success is reported (F4)."""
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
            self._verify_row(rid, expect_text=cleaned)
            history = self._history_locked(
                rid, include_private=include_private,
                include_never_proactive=include_never_proactive)
        return {"result": result, "reason_scrubbed": reason_scrubbed,
                "history": history}

    def set_sensitivity(self, rid: str, sensitivity: str) -> dict[str, Any]:
        if sensitivity not in SENSITIVITY_TIERS:
            raise ValueError(f"sensitivity must be one of {SENSITIVITY_TIERS}")
        with self._store_lock():
            result = self._call(self._db.correct, rid, "sensitivity change",
                                None, metadata_merge={"sensitivity": sensitivity})
            row = self._verify_row(rid)
            if self._effective_sensitivity(row) != sensitivity:
                raise MemoryUnavailable(
                    "write verification failed: sensitivity change did not "
                    "take effect; refusing to report success")
            return result

    def _history_locked(self, rid: str, *, include_private: bool,
                        include_never_proactive: bool) -> list[dict[str, Any]]:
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

    def history(self, rid: str, *, include_private: bool = False,
                include_never_proactive: bool = False) -> list[dict[str, Any]]:
        with self._store_lock():
            return self._history_locked(
                rid, include_private=include_private,
                include_never_proactive=include_never_proactive)

    def forget(self, rid: str) -> bool:
        """Forget a memory and verify it is no longer a live row (F4).
        Derived entity visibility follows from live rows, so forgotten
        records stop surfacing entities immediately (F3)."""
        with self._store_lock():
            result = bool(self._call(self._db.forget, rid))
            if result and self._row_by_rid(rid):
                raise MemoryUnavailable(
                    "write verification failed: record still live after "
                    "forget; refusing to report success")
            return result

    def think(self, *, include_private: bool = False,
              include_never_proactive: bool = False) -> dict[str, Any]:
        """State-changing maintenance pass. Only maintenance code and
        explicit user requests should call this — never digest (F12).
        Personality derivation stays off: engine ThinkConfig default
        enables it, its confidence counts calls not evidence (#356),
        and it is not a Muse-facing surface (Vela PR #1).

        Returned triggers are sanitised (F3): text-bearing fields are
        stripped, and triggers whose source records are hidden at the
        requested tier are replaced by redacted stubs that carry no
        reason, context, rids or entity names."""
        with self._store_lock():
            raw = self._call(self._db.think, {"run_personality": False}) or {}
            triggers = []
            hidden = 0
            for trigger in raw.get("triggers", []) or []:
                clean = self._sanitize_trigger(
                    trigger, include_private, include_never_proactive)
                if clean is None:
                    hidden += 1
                    triggers.append({
                        "trigger_type": trigger.get("trigger_type"),
                        "urgency": trigger.get("urgency"),
                        "suggested_action": trigger.get("suggested_action"),
                        "redacted": True,
                    })
                else:
                    triggers.append(clean)
            out = {k: v for k, v in raw.items() if k != "triggers"}
            out["triggers"] = triggers
            out["hidden_triggers"] = hidden
            return out

    def _conflicts_locked(self, include_private: bool,
                          include_never_proactive: bool
                          ) -> list[dict[str, Any]]:
        rows = self._call(self._db.get_conflicts) or []
        out = []
        for conflict in rows:
            if not (self._rid_visible(conflict.get("memory_a"),
                                      include_private,
                                      include_never_proactive)
                    and self._rid_visible(conflict.get("memory_b"),
                                          include_private,
                                          include_never_proactive)):
                continue
            # detection_reason embeds record values; strip it (F3).
            out.append({k: v for k, v in conflict.items()
                        if k not in _TEXT_BEARING_KEYS})
        return out

    def conflicts(self, *, include_private: bool = False,
                  include_never_proactive: bool = False) -> list[dict[str, Any]]:
        with self._store_lock():
            return self._conflicts_locked(include_private,
                                          include_never_proactive)

    def _pending_triggers_locked(self, include_private: bool,
                                 include_never_proactive: bool
                                 ) -> list[dict[str, Any]]:
        rows = self._call(self._db.get_pending_triggers, limit=1000) or []
        out = []
        for trigger in rows:
            clean = self._sanitize_trigger(
                trigger, include_private, include_never_proactive)
            if clean is not None:
                out.append(clean)
        return out

    def pending_triggers(self, *, include_private: bool = False,
                         include_never_proactive: bool = False
                         ) -> list[dict[str, Any]]:
        """Sanitised pending triggers. Intentional (acceptance P2):
        store-wide triggers without source rids are omitted here and
        counted as hidden in digest(), because their reason text
        cannot be proven free of private content."""
        with self._store_lock():
            return self._pending_triggers_locked(
                include_private, include_never_proactive)

    def entities(self, query: str = "", *, include_private: bool = False,
                 include_never_proactive: bool = False
                 ) -> list[dict[str, Any]]:
        """Entity search, privacy-filtered by source records (F3): only
        entities mentioned by records visible at the requested tier are
        returned, with mention counts recomputed from visible records
        only. Entities of hidden/forgotten records do not exist here."""
        with self._store_lock():
            links = self._visible_entity_links(include_private,
                                               include_never_proactive)
            native = {e.get("name"): e
                      for e in self._call(self._db.search_entities, query) or []}
            out = []
            for name, rows in links.items():
                if query and query.lower() not in name.lower():
                    continue
                base = native.get(name, {})
                stamps = [r["created_at"] for r in rows
                          if r.get("created_at") is not None]
                out.append({
                    "name": name,
                    "entity_type": base.get("entity_type", "unknown"),
                    "mention_count": len(rows),
                    "first_seen": min(stamps) if stamps else None,
                    "last_seen": max(stamps) if stamps else None,
                })
            out.sort(key=lambda e: e["name"].lower())
            return out

    def memory_entities(self, rid: str, *, include_private: bool = False,
                        include_never_proactive: bool = False) -> list[str]:
        """Entities linked to a memory; privacy-gated like history.
        Unknown/forgotten rids return [] (F3)."""
        with self._store_lock():
            if not self._rid_visible(rid, include_private,
                                     include_never_proactive):
                return []
            return self._call(self._db.memory_entities, rid) or []

    def entity_profile(self, name: str, *, include_private: bool = False,
                       include_never_proactive: bool = False
                       ) -> dict[str, Any]:
        """Entity profile computed from visible source records only
        (F3). Returns {} when no visible record mentions the entity —
        existence of hidden mentions is not confirmed. Native profile
        aggregates (valence, domains over all mentions) are not passed
        through: they are derived from hidden records too."""
        with self._store_lock():
            rows = self._visible_entity_links(
                include_private, include_never_proactive).get(name, [])
            if not rows:
                return {}
            domains: dict[str, int] = {}
            for row in rows:
                domain = row.get("domain", "general")
                domains[domain] = domains.get(domain, 0) + 1
            stamps = [r["created_at"] for r in rows
                      if r.get("created_at") is not None]
            return {
                "entity": name,
                "mention_count": len(rows),
                "domains": [{"domain": d, "count": c}
                            for d, c in sorted(domains.items())],
                "first_seen": min(stamps) if stamps else None,
                "last_seen": max(stamps) if stamps else None,
            }

    def _stats_locked(self) -> dict[str, Any]:
        s = dict(self._call(self._db.stats) or {})
        s["store_path"] = str(self.db_path)
        s["embedder"] = self._call(self._db.embedder_identity)
        return s

    def stats(self) -> dict[str, Any]:
        with self._store_lock():
            return self._stats_locked()

    def digest(self, *, include_private: bool = False,
               include_never_proactive: bool = False) -> dict[str, Any]:
        """Read-only session-start ritual: open conflicts, pending
        triggers (all types), stats. Never runs think() (F12/F13).
        Conflicts/triggers are sanitised like everywhere else (F3)."""
        with self._store_lock():
            all_conflicts = self._call(self._db.get_conflicts) or []
            visible_conflicts = self._conflicts_locked(
                include_private, include_never_proactive)
            all_triggers = self._call(self._db.get_pending_triggers,
                                      limit=1000) or []
            visible_triggers = self._pending_triggers_locked(
                include_private, include_never_proactive)
            return {
                "conflicts": visible_conflicts,
                "hidden_conflicts": len(all_conflicts) - len(visible_conflicts),
                "triggers": visible_triggers,
                "hidden_triggers": len(all_triggers) - len(visible_triggers),
                "stats": self._stats_locked(),
            }

    # -- Markdown snapshot archive (export + additive import, F8) ----------
    def export_markdown(self, *, include_private: bool = False,
                        include_never_proactive: bool = False) -> str:
        """Snapshot of visible records. Default: normal tier only, so an
        export pasted into always-injected platform memory cannot leak
        private/never_proactive facts (F1)."""
        with self._store_lock():
            lines = [EXPORT_HEADING, "",
                     "Generated by yantrikdb-muse. Portable snapshot archive;",
                     "not a sync channel and not full cognitive state", ""]
            for row in self._all_rows():
                if not self._row_visible(row, include_private,
                                         include_never_proactive):
                    continue
                # JSON-encoded bullet: multi-line/dash-leading facts
                # round-trip exactly (F6); sensitivity travels with its
                # own bullet (F5).
                payload = json.dumps(
                    {"text": row.get("text", ""), "rid": row["rid"],
                     "sensitivity": self._effective_sensitivity(row)},
                    ensure_ascii=True)
                lines.append(f"- {payload}")
            return "\n".join(lines) + "\n"

    def import_markdown(self, markdown: str) -> dict[str, int]:
        """Additive import of an export snapshot. Only bullets inside the
        export section are read (F7); re-import is a no-op via dedup.
        Edits/deletions in Markdown do NOT propagate (honest scope, F8).
        The whole import holds the store lock, so a restore cannot
        interleave mid-import (F1)."""
        imported = skipped = 0
        in_section = False
        with self._store_lock():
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

    # -- backup / restore -----------------------------------------------------
    # stdlib sqlite3 only ever opens snapshot/backup copies, never the
    # live store (F6). Live files are copied byte-wise under the
    # exclusive lock, when no adapter operation can be writing.
    _REQUIRED_TABLES = {"memories", "meta", "trigger_log",
                        "record_revisions", "conflicts"}
    _REQUIRED_MEMORY_COLUMNS = {"rid", "text", "embedding", "metadata"}

    @staticmethod
    def _snapshot_files(src: Path, dest: Path) -> None:
        """Byte-copy a store and its WAL sidecars. Caller must hold the
        exclusive lock for src if it is a live store."""
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(src) + suffix)
            target = Path(str(dest) + suffix)
            if source.exists():
                shutil.copy2(source, target)
            else:
                target.unlink(missing_ok=True)

    @staticmethod
    def _remove_store_files(path: Path) -> None:
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)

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

    @classmethod
    def _read_meta(cls, path: Path) -> dict[str, str] | None:
        """Meta table of a backup/snapshot file (never the live store)."""
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not cls._REQUIRED_TABLES <= tables:
                    return None
                cols = {r[1] for r in conn.execute(
                    "PRAGMA table_info(memories)")}
                if not cls._REQUIRED_MEMORY_COLUMNS <= cols:
                    return None
                return {str(k): str(v) for k, v in conn.execute(
                    "SELECT key, value FROM meta")}
            finally:
                conn.close()
        except sqlite3.Error:
            return None

    @classmethod
    def _validate_store_identity(cls, path: Path, *,
                                 what: str) -> dict[str, Any]:
        """Strict schema + embedder identity validation (F5): schema
        version must be present and supported; embedder name, digest
        and dimension must all be present. Unknown is refused, never
        repaired by opening the store."""
        meta = cls._read_meta(path)
        if meta is None:
            raise MemoryUnavailable(
                f"{what} is not a YantrikDB store (schema check failed), "
                f"refusing: {path}")
        raw_schema = meta.get("schema_version")
        try:
            schema = int(raw_schema) if raw_schema is not None else None
        except ValueError:
            schema = None
        if schema not in SUPPORTED_SCHEMA_VERSIONS:
            raise MemoryUnavailable(
                f"{what} schema_version {raw_schema!r} is not supported "
                f"(supported: {sorted(SUPPORTED_SCHEMA_VERSIONS)}), "
                f"refusing: {path}")
        name = meta.get("embedder_name") or None
        digest = meta.get("embedder_digest") or None
        try:
            dim = int(meta.get("embedder_dim") or 0)
        except ValueError:
            dim = 0
        if not name or not digest or dim <= 0:
            raise MemoryUnavailable(
                f"{what} embedder identity incomplete "
                f"(name={name!r}, digest={'set' if digest else None}, "
                f"dim={dim or None}), refusing: {path}")
        return {"schema_version": schema, "embedder_name": name,
                "embedder_digest": digest, "embedder_dim": dim}

    @staticmethod
    def _online_copy(src_path: Path, dest_path: Path) -> None:
        """Consistent single-file copy via SQLite's online backup API.
        src_path must be a snapshot/backup copy, never a live store."""
        src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(str(dest_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()

    def _single_file_snapshot_locked(self, dest: Path) -> None:
        """Write a verified single-file snapshot of the live store to
        dest. Lock must be held. The online-backup API runs against a
        byte-copy snapshot, not the live WAL (F6)."""
        snap = Path(str(dest) + f".snap-{uuid.uuid4().hex}")
        tmp = Path(str(dest) + f".tmp-{uuid.uuid4().hex}")
        try:
            self._snapshot_files(self.db_path, snap)
            self._online_copy(snap, tmp)
            if not self._integrity_ok(tmp):
                raise MemoryUnavailable("snapshot failed integrity check")
            self._validate_store_identity(tmp, what="snapshot")
            os.replace(tmp, dest)
            for suffix in ("-wal", "-shm"):
                Path(str(dest) + suffix).unlink(missing_ok=True)
        except (sqlite3.Error, OSError) as exc:
            raise MemoryUnavailable(f"snapshot failed: {exc}") from exc
        finally:
            self._remove_store_files(snap)
            self._remove_store_files(tmp)

    def backup(self, dest: str | Path) -> Path:
        """Consistent single-file snapshot, verified with
        integrity_check and strict identity validation. Destination
        identity is compared on resolved paths (F2)."""
        dest = _canonical(dest)
        if dest in {self.db_path,
                    Path(str(self.db_path) + "-wal"),
                    Path(str(self.db_path) + "-shm"),
                    Path(str(self.db_path) + ".lock")}:
            raise MemoryUnavailable(
                "backup destination must differ from the live store path")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with self._store_lock():
                self._check_current()
                self._single_file_snapshot_locked(dest)
        except MemoryUnavailable:
            raise
        except OSError as exc:
            raise MemoryUnavailable(f"backup failed: {exc}") from exc
        return dest

    @classmethod
    def restore(cls, backup_path: str | Path, db_path: str | Path) -> "MuseMemory":
        """Restore a backup over db_path under the exclusive contract:

        - Holds the store lock for the whole operation; every adapter
          operation (including recall/think/constructor) blocks, so no
          write can land in a store being swapped and no read can serve
          pre-swap results afterwards (F1).
        - Validates the backup strictly before touching the target:
          integrity, YantrikDB schema, supported schema_version, and
          complete embedder identity matching the existing target
          (F5). A failed restore leaves the existing store untouched.
        - Keeps the previous store as single-file <db>.bak, swaps
          atomically, verifies the restored store opens with the
          expected embedder identity, and rolls back to .bak otherwise.
        - stdlib sqlite3 never opens the live target or the backup
          source directly; both are byte-snapshotted under the lock
          first (F6).
        - Exclusive: refuses while any MuseMemory handle is open on
          the target in any process (open-handle registry). Idle
          handles mmap the WAL -shm; swapping/deleting sidecars under
          them is the F6 SIGBUS. Close all handles first.
        """
        backup_path = _canonical(backup_path)
        db_path = _canonical(db_path)
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise MemoryUnavailable(f"restore failed: {exc}") from exc
        if backup_path == db_path:
            raise MemoryUnavailable(
                "backup source must differ from the target store path")
        if not backup_path.exists():
            raise MemoryUnavailable(f"backup not found: {backup_path}")
        tmp = Path(str(db_path) + f".restore-tmp-{uuid.uuid4().hex}")
        src_snap = Path(str(db_path) + f".restore-src-{uuid.uuid4().hex}")
        bak = Path(str(db_path) + ".bak")
        with cls._lock_for(db_path):
            try:
                # Snapshot the backup source first: it may itself be a
                # live store elsewhere; never sqlite-open it in place.
                cls._snapshot_files(backup_path, src_snap)
                if not cls._integrity_ok(src_snap):
                    raise MemoryUnavailable(
                        "backup failed integrity check, refusing restore: "
                        f"{backup_path}")
                identity = cls._validate_store_identity(
                    src_snap, what="backup")
                if db_path.exists():
                    target_snap = Path(
                        str(db_path) + f".restore-target-{uuid.uuid4().hex}")
                    try:
                        cls._snapshot_files(db_path, target_snap)
                        target = cls._validate_store_identity(
                            target_snap, what="target store")
                    finally:
                        cls._remove_store_files(target_snap)
                    for field in ("embedder_name", "embedder_digest",
                                  "embedder_dim"):
                        if identity[field] != target[field]:
                            raise MemoryUnavailable(
                                f"backup {field} ({identity[field]!r}) does "
                                f"not match target store ({target[field]!r}), "
                                "refusing restore")
                try:
                    cls._online_copy(src_snap, tmp)
                except sqlite3.Error as exc:
                    raise MemoryUnavailable(
                        f"cannot read backup {backup_path}: {exc}") from exc
                if not cls._integrity_ok(tmp):
                    raise MemoryUnavailable("restore copy failed verification")
                cls._validate_store_identity(tmp, what="restore copy")
                live = cls._live_handles_locked(db_path)
                if live:
                    raise MemoryUnavailable(
                        f"exclusive restore refused: {live} MuseMemory "
                        "handle(s) still open on this store; close all "
                        "handles (all processes) before restoring")
                if db_path.exists():
                    # .bak via snapshot + online copy, never stdlib
                    # sqlite against the live target (F6 crash site).
                    bak_snap = Path(
                        str(db_path) + f".bak-snap-{uuid.uuid4().hex}")
                    bak_tmp = Path(
                        str(bak) + f".tmp-{uuid.uuid4().hex}")
                    try:
                        cls._snapshot_files(db_path, bak_snap)
                        cls._online_copy(bak_snap, bak_tmp)
                        if not cls._integrity_ok(bak_tmp):
                            raise MemoryUnavailable(
                                "cannot snapshot current store to .bak")
                        os.replace(bak_tmp, bak)
                        for suffix in ("-wal", "-shm"):
                            Path(str(bak) + suffix).unlink(missing_ok=True)
                    except sqlite3.Error as exc:
                        raise MemoryUnavailable(
                            f"cannot snapshot current store to .bak: {exc}"
                        ) from exc
                    finally:
                        cls._remove_store_files(bak_snap)
                        cls._remove_store_files(bak_tmp)
                # Sidecar removal is part of the exclusive contract:
                # no adapter operation can be in flight here (F2).
                for suffix in ("-wal", "-shm"):
                    Path(str(db_path) + suffix).unlink(missing_ok=True)
                    Path(str(tmp) + suffix).unlink(missing_ok=True)
                os.replace(tmp, db_path)
                restored = None
                try:
                    restored = cls(db_path)
                    actual = restored._call(
                        restored._db.embedder_identity) or {}
                    if (actual.get("name") != identity["embedder_name"]
                            or actual.get("digest")
                            != identity["embedder_digest"]
                            or actual.get("dim") != identity["embedder_dim"]):
                        raise MemoryUnavailable(
                            "restored store embedder identity does not "
                            "match backup, rolling back")
                    return restored
                except (MemoryUnavailable, OSError) as exc:
                    # Never leak the restored handle registration: a
                    # live handle file would block future restores
                    # until process exit (acceptance P2).
                    if restored is not None:
                        try:
                            restored.close()
                        except Exception:
                            pass
                    if isinstance(exc, OSError):
                        exc = MemoryUnavailable(
                            f"restore verification failed: {exc}")
                    # Roll back: a failed restore must not damage the
                    # store. .bak is a verified single file.
                    if bak.exists():
                        rollback = Path(
                            str(db_path) + f".rollback-{uuid.uuid4().hex}")
                        try:
                            cls._online_copy(bak, rollback)
                            for suffix in ("-wal", "-shm"):
                                Path(str(db_path) + suffix).unlink(
                                    missing_ok=True)
                            os.replace(rollback, db_path)
                        finally:
                            cls._remove_store_files(rollback)
                    raise exc
            except MemoryUnavailable:
                raise
            except OSError as exc:
                raise MemoryUnavailable(f"restore failed: {exc}") from exc
            finally:
                cls._remove_store_files(src_snap)
                cls._remove_store_files(tmp)

    def close(self) -> None:
        """Close under the exclusive lock. Exempt from the stale-handle
        guard: closing a replaced handle must always be possible."""
        with self._store_lock():
            if self._closed:
                return
            self._closed = True
            if self._handle_file is not None:
                self._handle_file.unlink(missing_ok=True)
                self._handle_file = None
            try:
                self._db.close()
            except Exception as exc:
                raise MemoryUnavailable(f"engine call failed: {exc}") from exc
