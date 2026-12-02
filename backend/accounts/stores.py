"""Per-user conversation and report persistence. EVERY lookup is scoped by user_id: another user's id behaves like 'not found'."""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from backend.accounts.db import AppDB

ACTIVE_STATES = ("queued", "collecting", "narrating", "rendering")


def _uid() -> str:
    return uuid.uuid4().hex[:16]


class ConversationStore:
    def __init__(self, db: AppDB):
        self.db = db

    def create(self, user_id: int, title: str = "Yeni söhbət") -> dict:
        cid, now = _uid(), time.time()
        with self.db.conn() as c:
            c.execute("INSERT INTO conversations(id,user_id,title,created_at,updated_at) VALUES(?,?,?,?,?)", (cid, user_id, title[:120], now, now))
        return {"id": cid, "title": title[:120], "createdAt": now * 1000, "updatedAt": now * 1000, "messages": []}

    def list(self, user_id: int) -> list[dict]:
        with self.db.conn() as c:
            rows = c.execute("SELECT id,title,created_at,updated_at,(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=conversations.id) n "
                             "FROM conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 200", (user_id,)).fetchall()
        return [{"id": r["id"], "title": r["title"], "createdAt": r["created_at"] * 1000, "updatedAt": r["updated_at"] * 1000, "messageCount": r["n"]} for r in rows]

    def _owned(self, c, user_id: int, cid: str):
        return c.execute("SELECT * FROM conversations WHERE id=? AND user_id=?", (cid, user_id)).fetchone()

    def get(self, user_id: int, cid: str) -> dict | None:
        with self.db.conn() as c:
            r = self._owned(c, user_id, cid)
            if not r:
                return None
            msgs = c.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY seq", (cid,)).fetchall()
        return {"id": r["id"], "title": r["title"], "createdAt": r["created_at"] * 1000, "updatedAt": r["updated_at"] * 1000,
                "messages": [{"id": m["id"], "kind": m["kind"], "text": m["text"], "createdAt": m["created_at"] * 1000,
                              "response": json.loads(m["response_json"]) if m["response_json"] else None,
                              "error": json.loads(m["error_json"]) if m["error_json"] else None,
                              "elapsedMs": m["elapsed_ms"], "question": m["question"]} for m in msgs]}

    def rename(self, user_id: int, cid: str, title: str) -> bool:
        with self.db.conn() as c:
            return c.execute("UPDATE conversations SET title=? WHERE id=? AND user_id=?", (title.strip()[:120] or "Söhbət", cid, user_id)).rowcount > 0

    def delete(self, user_id: int, cid: str) -> bool:
        with self.db.conn() as c:
            return c.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (cid, user_id)).rowcount > 0

    def append(self, user_id: int, cid: str, *, kind: str, text: str = "", response: dict | None = None, error: dict | None = None,
               elapsed_ms: float | None = None, question: str | None = None) -> dict | None:
        mid, now = _uid(), time.time()
        with self.db.conn() as c:
            if not self._owned(c, user_id, cid):
                return None
            seq = c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM messages WHERE conversation_id=?", (cid,)).fetchone()[0]
            c.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (mid, cid, seq, kind, text, json.dumps(response, ensure_ascii=False) if response else None,
                       json.dumps(error, ensure_ascii=False) if error else None, elapsed_ms, question, now))
            c.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))
        return {"id": mid, "kind": kind, "text": text, "createdAt": now * 1000, "response": response, "error": error, "elapsedMs": elapsed_ms, "question": question}

    def get_state(self, user_id: int, cid: str) -> dict:
        with self.db.conn() as c:
            r = self._owned(c, user_id, cid)
            return json.loads(r["state_json"]) if r else {}

    def set_state(self, user_id: int, cid: str, state: dict) -> None:
        with self.db.conn() as c:
            c.execute("UPDATE conversations SET state_json=? WHERE id=? AND user_id=?", (json.dumps(state, ensure_ascii=False), cid, user_id))

    def recent_turns(self, user_id: int, cid: str, n: int) -> list[dict]:
        """Bounded history: only the last n (question, answer-text) pairs; never the full history, never raw citations."""
        if n <= 0:
            return []
        with self.db.conn() as c:
            if not self._owned(c, user_id, cid):
                return []
            rows = c.execute("SELECT kind,text,question FROM messages WHERE conversation_id=? AND (kind='user' OR (kind='assistant' AND error_json IS NULL)) "
                             "ORDER BY seq DESC LIMIT ?", (cid, n * 2)).fetchall()
        return [{"kind": r["kind"], "text": (r["text"] or "")[:600]} for r in reversed(rows)]


def request_key(user_id: int, text: str) -> str:
    return hashlib.sha256(f"{user_id}|{' '.join(text.lower().split())}".encode()).hexdigest()[:32]


class ReportStore:
    def __init__(self, db: AppDB, reports_dir: Path):
        self.db, self.dir = db, Path(reports_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def create(self, user_id: int, request_text: str, conversation_id: str | None) -> tuple[str, bool]:
        """-> (report_id, duplicate). An identical in-flight request by the same user returns the existing job."""
        key, now = request_key(user_id, request_text), time.time()
        with self.db.conn() as c:
            dup = c.execute(f"SELECT id FROM reports WHERE user_id=? AND request_key=? AND status IN ({','.join('?' * len(ACTIVE_STATES))})",
                            (user_id, key, *ACTIVE_STATES)).fetchone()
            if dup:
                return dup["id"], True
            rid = _uid()
            c.execute("INSERT INTO reports(id,user_id,conversation_id,request_text,request_key,status,stage,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                      (rid, user_id, conversation_id, request_text, key, "queued", "queued", now, now))
            return rid, False

    def set_stage(self, rid: str, status: str, **fields) -> None:
        cols = {"title": "title", "error": "error", "content": "content_json", "pdf_path": "pdf_path", "timings": "timings_json"}
        sets, vals = ["status=?", "stage=?", "updated_at=?"], [status, status, time.time()]
        for k, v in fields.items():
            sets.append(f"{cols[k]}=?")
            vals.append(json.dumps(v, ensure_ascii=False) if k in ("content", "timings") else v)
        if status in ("completed", "failed"):
            sets.append("finished_at=?")
            vals.append(time.time())
        with self.db.conn() as c:
            c.execute(f"UPDATE reports SET {','.join(sets)} WHERE id=?", (*vals, rid))

    @staticmethod
    def _row(r, with_content: bool) -> dict:
        d = {"id": r["id"], "title": r["title"], "status": r["status"], "stage": r["stage"], "error": r["error"], "request": r["request_text"],
             "conversationId": r["conversation_id"], "createdAt": r["created_at"] * 1000, "updatedAt": r["updated_at"] * 1000,
             "finishedAt": r["finished_at"] * 1000 if r["finished_at"] else None, "pdfAvailable": bool(r["pdf_path"]),
             "timings": json.loads(r["timings_json"]) if r["timings_json"] else None}
        if with_content:
            d["content"] = json.loads(r["content_json"]) if r["content_json"] else None
        return d

    def get(self, user_id: int, rid: str, with_content: bool = True) -> dict | None:
        with self.db.conn() as c:
            r = c.execute("SELECT * FROM reports WHERE id=? AND user_id=?", (rid, user_id)).fetchone()
        return self._row(r, with_content) if r else None

    def list(self, user_id: int) -> list[dict]:
        with self.db.conn() as c:
            return [self._row(r, False) for r in c.execute("SELECT * FROM reports WHERE user_id=? ORDER BY created_at DESC LIMIT 200", (user_id,))]

    def pdf_path(self, user_id: int, rid: str) -> Path | None:
        with self.db.conn() as c:
            r = c.execute("SELECT pdf_path FROM reports WHERE id=? AND user_id=? AND status='completed'", (rid, user_id)).fetchone()
        if not r or not r["pdf_path"]:
            return None
        p = (self.dir / Path(r["pdf_path"]).name).resolve()      # server-built name only; never a user-controlled path
        return p if p.is_file() and p.parent == self.dir.resolve() else None

    def delete(self, user_id: int, rid: str) -> bool:
        with self.db.conn() as c:
            r = c.execute("SELECT pdf_path,status FROM reports WHERE id=? AND user_id=?", (rid, user_id)).fetchone()
            if not r or r["status"] in ACTIVE_STATES:
                return False
            c.execute("DELETE FROM reports WHERE id=? AND user_id=?", (rid, user_id))
        if r["pdf_path"]:
            try:
                os.remove(self.dir / Path(r["pdf_path"]).name)
            except OSError:
                pass
        return True

    def fail_stale(self) -> int:
        """After a restart no worker owns active jobs: mark them failed instead of leaving them 'running' forever."""
        with self.db.conn() as c:
            return c.execute(f"UPDATE reports SET status='failed', stage='failed', error='Server yenidən başladığı üçün yarımçıq qaldı', updated_at=? "
                             f"WHERE status IN ({','.join('?' * len(ACTIVE_STATES))})", (time.time(), *ACTIVE_STATES)).rowcount
