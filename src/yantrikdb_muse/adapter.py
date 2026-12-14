"""MuseMemory: a thin, honest adapter over the embedded YantrikDB engine.

Design rules (see docs/architecture.md):
- Pull-based: Muse has no lifecycle hooks, so every operation is explicit.
- Markdown stays the archive/fallback; YantrikDB is the cognitive layer.
- Never store secrets or runtime/notification text.
- Never silently resolve identity conflicts; surface them.
- Idempotent ingestion via content hashes in metadata.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Iterable, Optional

from .scrub import scrub_text, classify_runtime_message

SENSITIVITY_TIERS = ("normal", "private", "never_proactive")


class MemoryUnavailable(RuntimeError):
    """Raised when the engine cannot be opened or used. Callers must fall
    back to platform Markdown memory and tell the user memory is degraded."""


class ScrubbedInput(ValueError):
    """Raised when input is refused (runtime pollution or empty)."""


def _content_hash(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class MuseMemory:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            from yantrikdb import YantrikDB
        except Exception as exc:  # engine not installed
            raise MemoryUnavailable(f"yantrikdb engine unavailable: {exc}") from exc
        try:
            self._db = YantrikDB.with_default(str(self.db_path))
        except Exception as exc:
            raise MemoryUnavailable(f"cannot open store {self.db_path}: {exc}") from exc
        self._hash_index: dict[str, str] = {}
        self._rebuild_hash_index()

    # -- internals ---------------------------------------------------------
    def _rebuild_hash_index(self) -> None:
        self._hash_index = {}
        try:
            offset = 0
            while True:
                page = self._db.list_memories(limit=200, offset=offset)
                rows = page.get("memories", []) if isinstance(page, dict) else []
                if not rows:
                    break
                for row in rows:
                    meta = row.get("metadata") or {}
                    h = meta.get("content_hash") or _content_hash(row.get("text", ""))
                    self._hash_index[h] = row["rid"]
                offset += len(rows)
                if offset >= page.get("total", offset):
                    break
        except Exception:
            # Index rebuild is best-effort; record() still checks live.
            pass

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except MemoryUnavailable:
            raise
        except Exception as exc:
            raise MemoryUnavailable(f"engine call failed: {exc}") from exc

    # -- core operations ---------------------------------------------------
    def record(self, text: str, *, importance: float = 0.6,
               sensitivity: str = "normal", source: str = "user",
               domain: str = "general") -> dict[str, Any]:
        """Store a durable fact. Returns {rid, deduplicated, scrubbed}."""
        if sensitivity not in SENSITIVITY_TIERS:
            raise ValueError(f"sensitivity must be one of {SENSITIVITY_TIERS}")
        if classify_runtime_message(text):
            raise ScrubbedInput("refusing to store runtime/notification text as memory")
        cleaned, scrubbed = scrub_text(text.strip())
        if not cleaned:
            raise ScrubbedInput("empty memory text")
        h = _content_hash(cleaned)
        if h in self._hash_index:
            return {"rid": self._hash_index[h], "deduplicated": True, "scrubbed": scrubbed}
        rid = self._call(self._db.record_text, cleaned, importance=importance,
                         metadata={"content_hash": h, "sensitivity": sensitivity,
                                   "adapter": "yantrikdb-muse"},
                         source=source, domain=domain)
        self._hash_index[h] = rid
        return {"rid": rid, "deduplicated": False, "scrubbed": scrubbed}

    def recall(self, query: str, *, limit: int = 5,
               include_private: bool = True) -> list[dict[str, Any]]:
        rows = self._call(self._db.recall_text, query) or []
        out = []
        for row in rows:
            meta = row.get("metadata") or {}
            if not include_private and meta.get("sensitivity") in ("private", "never_proactive"):
                continue
            out.append({
                "rid": row.get("rid"), "text": row.get("text"),
                "score": round(float(row.get("score", 0.0)), 4),
                "why": row.get("why_retrieved"),
                "sensitivity": meta.get("sensitivity", "normal"),
                "created_at": row.get("created_at"),
            })
            if len(out) >= limit:
                break
        return out

    def correct(self, rid: str, new_text: str, *, reason: str) -> dict[str, Any]:
        """Correct a memory in place; engine preserves revision history."""
        if not reason.strip():
            raise ValueError("correction reason is required")
        cleaned, scrubbed = scrub_text(new_text.strip())
        result = self._call(self._db.correct, rid, reason, cleaned)
        self._rebuild_hash_index()
        return {"result": result, "scrubbed": scrubbed,
                "history": self.history(rid)}

    def history(self, rid: str) -> list[dict[str, Any]]:
        return self._call(self._db.history, rid) or []

    def forget(self, rid: str) -> bool:
        ok = bool(self._call(self._db.forget, rid))
        self._rebuild_hash_index()
        return ok

    def think(self) -> dict[str, Any]:
        return self._call(self._db.think) or {}

    def conflicts(self) -> list[dict[str, Any]]:
        return self._call(self._db.get_conflicts) or []

    def stats(self) -> dict[str, Any]:
        s = self._call(self._db.stats) or {}
        s = dict(s)
        s["store_path"] = str(self.db_path)
        try:
            s["embedder"] = self._db.embedder_identity()
        except Exception:
            s["embedder"] = None
        return s

    def digest(self) -> dict[str, Any]:
        """One-call session-start ritual: conflicts, triggers, stats."""
        think = self.think()
        return {
            "conflicts": self.conflicts(),
            "triggers": [t for t in think.get("triggers", [])
                         if t.get("trigger_type") == "potential_conflict"],
            "consolidation_count": think.get("consolidation_count", 0),
            "stats": self.stats(),
        }

    # -- Markdown sync ------------------------------------------------------
    def export_markdown(self) -> str:
        lines = ["# YantrikDB memory export", "",
                 "Generated by yantrikdb-muse. Markdown is the portable archive;",
                 "it does not capture full cognitive state (graph, decay, scores).", ""]
        offset = 0
        while True:
            page = self._db.list_memories(limit=200, offset=offset)
            rows = page.get("memories", []) if isinstance(page, dict) else []
            if not rows:
                break
            for row in rows:
                meta = row.get("metadata") or {}
                lines.append(f"- {row.get('text','').strip()}")
                lines.append(f"  <!-- rid={row['rid']} sensitivity={meta.get('sensitivity','normal')} "
                             f"hash={meta.get('content_hash') or _content_hash(row.get('text',''))} -->")
            offset += len(rows)
            if offset >= page.get("total", offset):
                break
        return "\n".join(lines) + "\n"

    def import_markdown(self, markdown: str) -> dict[str, int]:
        """Idempotent import of '- fact' bullet lines. Re-import is a no-op."""
        imported = skipped = 0
        pending_sensitivity = "normal"
        for line in markdown.splitlines():
            m = re.search(r"sensitivity=(\w+)", line)
            if "<!--" in line and m and m.group(1) in SENSITIVITY_TIERS:
                pending_sensitivity = m.group(1)
                continue
            if line.startswith("- "):
                text = line[2:].strip()
                if not text:
                    continue
                try:
                    res = self.record(text, sensitivity=pending_sensitivity)
                except ScrubbedInput:
                    skipped += 1
                    pending_sensitivity = "normal"
                    continue
                if res["deduplicated"]:
                    skipped += 1
                else:
                    imported += 1
                pending_sensitivity = "normal"
        return {"imported": imported, "skipped": skipped}

    # -- backup -------------------------------------------------------------
    def backup(self, dest: str | Path) -> Path:
        """Copy the store safely. The engine keeps recent writes in a WAL
        sidecar, so a naive file copy loses them (found in testing);
        close, copy db+wal+shm, then reopen."""
        dest = Path(dest).expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        from yantrikdb import YantrikDB
        try:
            self._db.close()
        except Exception:
            pass
        try:
            shutil.copyfile(self.db_path, dest)
            for suffix in ("-wal", "-shm"):
                side = Path(str(self.db_path) + suffix)
                if side.exists():
                    shutil.copyfile(side, Path(str(dest) + suffix))
        finally:
            self._db = YantrikDB.with_default(str(self.db_path))
            self._rebuild_hash_index()
        return dest

    @classmethod
    def restore(cls, backup_path: str | Path, db_path: str | Path) -> "MuseMemory":
        db_path = Path(db_path).expanduser()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup_path, db_path)
        return cls(db_path)
