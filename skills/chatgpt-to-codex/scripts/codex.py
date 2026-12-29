"""Local Codex history adapter. No model requests or direct writes to Codex databases."""

from __future__ import annotations

import hashlib
import json
import os
import queue
import sqlite3
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

from export import canonical, child, digest, sha
from platform_support import codex_command, lab_environment, same_path


def uid(t):
    return str(
        uuid.UUID(
            int=(int(t * 1000) << 80) | (7 << 76) | (uuid.uuid4().int & ((1 << 76) - 1))
        )
    )


def iso(t):
    return (
        datetime.fromtimestamp(t, UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def local_path(i, start):
    when = datetime.fromtimestamp(start)
    if str(uuid.UUID(i)) != i:
        raise ValueError("invalid ID")
    return when.strftime("sessions/%Y/%m/%d/rollout-%Y-%m-%dT%H-%M-%S-") + i + ".jsonl"


def groups(rows):
    turn = []
    for row in rows:
        if turn and row[1] == "user":
            yield turn
            turn = []
        turn.append(row)
    if turn:
        yield turn


def rollout(rec, i, root, scope, version):
    start = rec["start"]

    def record(t, kind, body, **extra):
        return dict(timestamp=iso(t), type=kind, payload=body, **extra)

    def event(t, kind, **kw):
        return record(t, "event_msg", dict(type=kind, **kw))

    yield record(
        start,
        "session_meta",
        dict(
            id=i,
            session_id=i,
            timestamp=iso(start),
            cwd=str(root),
            runtime_workspace_roots=[str(root)],
            source="vscode",
            originator="Codex Desktop",
            thread_source="user",
            cli_version=version,
            history_mode="paginated",
            memory_mode="disabled",
            **scope,
        ),
    )
    seq = 0
    for turn in groups(rec["rows"]):
        first = turn[0][0]
        tid = uid(first)
        last = None
        yield event(
            first,
            "task_started",
            turn_id=tid,
            root_turn_id=tid,
            started_at=int(first),
            collaboration_mode_kind="default",
        )
        for j, (t, role, text) in enumerate(turn):
            user = role == "user"
            seq += 1
            phase = "final_answer" if j == len(turn) - 1 else "commentary"
            # Display identities stay in events. Never invent provider message IDs.
            msg = dict(
                type="message",
                role=role,
                content=[dict(type="input_text" if user else "output_text", text=text)],
            )
            if user:
                item = dict(
                    type="UserMessage",
                    id=uid(t),
                    content=[dict(type="text", text=text, text_elements=[])],
                )
            else:
                msg.update(status="completed", phase=phase)
                item = dict(
                    type="AgentMessage",
                    id="msg_" + uid(t),
                    content=[dict(type="Text", text=text)],
                    phase=phase,
                )
                last = text
            yield record(
                t,
                "response_item",
                msg,
                metadata=dict(
                    history_sequence=seq,
                    sampled_through_sequence=seq - 1,
                    client_authored=False,
                ),
            )
            yield event(
                t,
                "item_completed",
                thread_id=i,
                turn_id=tid,
                item=item,
                started_at_ms=int(t * 1000),
                completed_at_ms=int(t * 1000),
            )
        yield event(
            t,
            "task_complete",
            turn_id=tid,
            root_turn_id=tid,
            started_at=int(first),
            completed_at=int(t),
            last_agent_message=last,
            duration_ms=max(0, int((t - first) * 1000)),
        )


def encode(rows):
    return "".join(
        canonical(dict(row, ordinal=n)) + "\n" for n, row in enumerate(rows)
    ).encode()


def display_digest(turns):
    result = []
    for turn in turns:
        if turn["status"] != "completed":
            raise ValueError("unfinished turn")
        items = []
        for item in turn["items"]:
            if item["type"] == "userMessage":
                if len(item["content"]) != 1:
                    raise ValueError("unexpected user content")
                items.append(["user", item["content"][0]["text"]])
            elif item["type"] == "agentMessage":
                items.append(["assistant", item["text"]])
            else:
                raise ValueError("unexpected item")
        result.append(items)
    return digest(result)


def expected(rec):
    return digest([[row[1:] for row in group] for group in groups(rec["rows"])])


def model_digest(path):
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r["type"] != "response_item":
                continue
            m = r["payload"]
            if m["type"] != "message" or m.get("id") or len(m["content"]) != 1:
                raise ValueError("unexpected model item")
            out.append([m["role"], m["content"][0]["text"]])
    return digest(out)


def identity(home, live):
    if not live:
        return {"model_provider": "openai"}
    current = os.environ.get("CODEX_THREAD_ID")
    if not current:
        raise ValueError("run live import inside the intended Codex account")
    db = sqlite3.connect((home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        row = db.execute(
            "SELECT creator_user_id,creator_account_id,model_provider FROM threads WHERE id=?",
            (current,),
        ).fetchone()
    finally:
        db.close()
    if not row or not all(row):
        raise ValueError("unknown active Codex identity")
    return dict(
        account_scoped=True,
        creator_user_id=row[0],
        creator_account_id=row[1],
        model_provider=row[2],
    )


def original_or_settings(path, checksum):
    """Only accept a byte-identical receipt prefix and trailing settings events."""
    if sha(path) == checksum:
        return True
    h = hashlib.sha256()
    found = False
    try:
        with path.open("rb") as stream:
            for line in stream:
                if found:
                    item = json.loads(line)
                    if (
                        not isinstance(item, dict)
                        or item.get("type") != "event_msg"
                        or (item.get("payload") or {}).get("type")
                        != "thread_settings_applied"
                    ):
                        return False
                else:
                    h.update(line)
                    found = h.hexdigest() == checksum
    except (ValueError, AttributeError):
        return False
    return found


class Client:
    def __init__(self, home, live=False):
        self.home = home
        self.live = live
        self.closed = False
        env = dict(os.environ) if live else lab_environment(home)
        env["CODEX_HOME"] = str(home)
        self.p = subprocess.Popen(
            [*codex_command(), "app-server", "--stdio"],
            env=env,
            cwd=home.parent,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.queue = queue.Queue()
        self.seq = 0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            response = self.call(
                "initialize",
                clientInfo=dict(name="chatgpt_to_codex", version="0.3.1"),
                capabilities={"experimentalApi": True},
            )
            self._write({"method": "initialized"})
            if (
                response.get("codexHome")
                and not same_path(response["codexHome"], home)
                and Path(response["codexHome"]).resolve() != home
            ):
                raise RuntimeError("Codex home mismatch")
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.p.stdout:
                obj = json.loads(line)
                if "id" in obj:
                    self.queue.put(obj)
        finally:
            self.queue.put(None)

    def _write(self, obj):
        self.p.stdin.write((canonical(obj) + "\n").encode())
        self.p.stdin.flush()

    def call(self, method, **params):
        if method not in {
            "initialize",
            "project/list",
            "project/create",
            "thread/read",
            "thread/resume",
            "thread/name/set",
            "thread/metadata/update",
            "thread/unsubscribe",
            "thread/delete",
            "thread/archive",
            "thread/unarchive",
            "thread/list",
        }:
            raise ValueError("not a storage operation")
        self.seq += 1
        self._write(dict(id=self.seq, method=method, params=params))
        try:
            r = self.queue.get(timeout=60)
        except queue.Empty:
            raise TimeoutError(method + " timed out; verify before retry")
        if r is None or r.get("id") != self.seq or "method" in r:
            raise RuntimeError("unexpected server response at " + method)
        if "error" in r:
            raise RuntimeError(
                f"{method} failed: {r['error']['code']} {r['error']['message'][:200]}"
            )
        return r["result"]

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.p.stdin.close()
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.reader.join(timeout=2)
        self.p.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def pages(self, method, **params):
        cursor = None
        while True:
            r = self.call(method, limit=100, cursor=cursor, **params)
            yield from r["data"]
            cursor = r.get("nextCursor")
            if not cursor:
                break

    def project(self, root, create=False):
        matches = [
            p
            for p in self.pages("project/list")
            if any(
                same_path(v["path"], root) or Path(v["path"]).resolve() == root
                for v in p["roots"]
            )
        ]
        if not matches and create:
            self.call(
                "project/create",
                name=root.name,
                roots=[{"path": str(root)}],
                idempotencyKey=str(uuid.uuid5(uuid.NAMESPACE_URL, root.as_uri())),
            )
            return self.project(root)
        if len(matches) != 1 or len(matches[0]["roots"]) != 1:
            raise ValueError(
                "open the exact target folder once in Codex; missing or ambiguous project"
            )
        return matches[0]["id"]

    def check(self, row, root, project, archived=False):
        path = child(self.home, local_path(row["id"], row["start"]))
        if archived:
            path = child(self.home, "archived_sessions/" + path.name)
        if not path.is_file():
            return "missing"
        if not original_or_settings(path, row["checksum"]):
            return "changed"
        if model_digest(path) != row["model"]:
            return "model"
        t = self.call("thread/read", threadId=row["id"], includeTurns=True)["thread"]
        if (
            t["id"] != row["id"]
            or not same_path(t["cwd"], root)
            or t.get("projectId") != project
            or t.get("name") != row["title"]
            or t.get("section")
            or not t.get("preview")
        ):
            return "metadata"
        if display_digest(t["turns"]) != row["display"]:
            return "display"
        return "verified"

    def register(self, row, root, project):
        i = row["id"]
        path = child(self.home, local_path(i, row["start"]))
        t = self.call("thread/resume", threadId=i, path=str(path), cwd=str(root))[
            "thread"
        ]
        try:
            if (
                t["id"] != i
                or not same_path(t["cwd"], root)
                or display_digest(t["turns"]) != row["display"]
            ):
                raise ValueError("resume verification failed")
            if t.get("name") not in (None, row["title"]):
                raise ValueError("title conflict")
            if t.get("projectId") not in (None, project):
                raise ValueError("project conflict")
            if t.get("projectId") != project:
                self.call("thread/metadata/update", threadId=i, projectId=project)
            if t.get("name") != row["title"]:
                self.call("thread/name/set", threadId=i, name=row["title"])
        finally:
            self.call("thread/unsubscribe", threadId=i)
        if model_digest(path) != row["model"]:
            raise ValueError("model history mismatch")
        row["checksum"] = sha(path)
        if self.check(row, root, project) != "verified":
            raise ValueError("post-write verification failed")
