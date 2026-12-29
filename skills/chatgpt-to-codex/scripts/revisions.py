"""Versioned updates. Only Codex itself moves threads or builds display indexes."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path

from codex import local_path, original_or_settings
from export import child, digest, sha


def location(c, row, archived=False):
    rel = local_path(row["id"], row["start"])
    return child(c.home, "archived_sessions/" + Path(rel).name if archived else rel)


def branch_change(old, rec):
    if old.get("adopted") or old.get("compact"):
        return old["alternate_digest"] != digest(rec["alternates"])
    return bool(
        old.get("folder")
        and not old["folder"].endswith(
            "/" + digest([rec["fingerprint"], rec["alternates"]])
        )
        and old["fingerprint"] == rec["fingerprint"]
    )


def changed(old, rec):
    return (
        old["fingerprint"] != rec["fingerprint"]
        or old["title"] != rec["title"]
        or branch_change(old, rec)
    )


def intact(row, root):
    return all(
        child(root, n).is_file() and sha(child(root, n)) == h
        for n, h in row.get("copies", {}).items()
    )


def preview(home, root, path, records, scope, ver, binding, source, repair=None):
    """Bind a sync plan to the previous generation without creating a journal."""
    state = {}
    if path.exists():
        con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            state = {
                key: json.loads(data)
                for key, data in con.execute(
                    "SELECT key,data FROM state WHERE key='owner' OR key LIKE 'thread:%' OR key LIKE 'draft:%' OR key LIKE 'switch:%'"
                )
            }
        finally:
            con.close()
        if state["owner"]["scope"] != digest(scope):
            raise ValueError("wrong account for update")
    stats = Counter()
    diffs = []
    if repair:
        keys = [
            k
            for k in records
            if state.get("thread:" + k, {}).get("id") == repair
            and state["thread:" + k]["stage"] == "done"
        ]
        if len(keys) != 1:
            raise ValueError("display repair requires one matching managed ID")
        records = {keys[0]: records[keys[0]]}
    for key, rec in records.items():
        old = state.get("thread:" + key)
        if not old or old["stage"] == "removed":
            stats["new"] += 1
        elif old["stage"] != "done":
            stats["resume"] += 1
        elif changed(old, rec) or repair or old.get("adopted"):
            p = child(home, local_path(old["id"], old["start"]))
            guarded = (
                not p.is_file()
                or not original_or_settings(p, old["checksum"])
                or not intact(old, root)
            )
            if not guarded and not repair and not changed(old, rec):
                stats["same"] += 1
                continue
            stats["protected" if guarded else "update"] += 1
            diffs.append(
                dict(
                    id=old["id"],
                    repair=bool(repair),
                    before=old["count"],
                    after=len(rec["rows"]),
                    title_changed=rec["title"] != old["title"],
                    body_changed=rec["fingerprint"] != old["fingerprint"],
                    branches_only=branch_change(old, rec),
                    protected=guarded,
                )
            )
        else:
            stats["same"] += 1
    stats["absent_preserved"] = sum(
        k.startswith("thread:") and v["stage"] == "done" and v["key"] not in records
        for k, v in state.items()
    )
    return digest(["sync-v1", source, binding, ver, state, diffs, repair]), dict(
        changes=stats, differences=diffs
    )


def guard(c, row, root, project, archived=False):
    """Require the exact stored generation, sidecars and original ownership."""
    path = location(c, row, archived)
    if row["stage"] != "done" or not path.is_file() or path.stat().st_nlink != 1:
        return False
    if not intact(row, root):
        return False
    status = c.check(row, root, project, archived=archived)
    # An explicitly selected re-projection may retire a stale display only.
    # Source, model bytes and ownership must still match the exact receipt.
    if status != "verified" and not (
        row.get("stale_projection") and status == "display"
    ):
        return False
    state = sqlite3.connect((c.home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        saved = state.execute(
            "SELECT archived,is_pinned,thread_section_id FROM threads WHERE id=?",
            (row["id"],),
        ).fetchone()
    finally:
        state.close()
    return saved == (int(archived), 0, None)


def switched(c, db, root, project, key):
    """Finish one persisted transition. Re-read both locations after interruptions."""
    op = db.get("switch:" + key)
    if not op:
        return
    old, new = op["from"], op["to"]

    def ensure(row, archived):
        active = location(c, row).is_file()
        hidden = location(c, row, True).is_file()
        if active == hidden or not guard(c, row, root, project, hidden):
            raise ValueError("protected revision " + row["id"])
        if hidden != archived:
            if c.live:
                raise ValueError("desktop transition incomplete, preview recover")
            c.call(
                "thread/archive" if archived else "thread/unarchive", threadId=row["id"]
            )
            if not guard(c, row, root, project, archived):
                raise ValueError("check pending revision " + row["id"])

    if op["mode"] == "refresh":
        # An interrupted refresh must only restore visibility, never archive twice.
        ensure(old, False)
    else:
        ensure(new, False)
        ensure(old, True)
    with db.db:
        db.set_value("history:" + old["id"], old)
        db.set_value("thread:" + key, new)
        db.db.execute(
            "DELETE FROM state WHERE key IN (?,?)", ("switch:" + key, "draft:" + key)
        )


def switch(c, db, root, project, old, new, mode):
    key = old["key"]
    if db.get("switch:" + key):
        raise ValueError("pending switch, run recover")
    if not guard(c, old, root, project) or not guard(
        c, new, root, project, mode == "undo"
    ):
        raise ValueError("revision changed before switch")
    op = {"mode": mode, "from": old, "to": new}
    if c.live and mode == "refresh":
        op["host_refresh"] = True
    db.put("switch:" + key, op)
    if c.live:
        return
    if mode == "refresh":
        c.call("thread/archive", threadId=old["id"])
    switched(c, db, root, project, key)


def recover(c, db, root, project):
    keys = [
        k.split(":", 1)[1]
        for (k,) in db.db.execute("SELECT key FROM state WHERE key LIKE 'switch:%'")
    ]
    for key in keys:
        switched(c, db, root, project, key)
    drafts = [
        k for (k,) in db.db.execute("SELECT key FROM state WHERE key LIKE 'draft:%'")
    ]
    completed = 0
    for k in drafts:
        row = db.get(k)
        old = db.get("thread:" + row["key"])
        if (
            old
            and row.get("previous") == old["id"]
            and row.get("copies")
            and guard(c, row, root, project)
            and guard(c, old, root, project)
        ):
            switch(c, db, root, project, old, row, "update")
            completed += int(not c.live)
    return len(keys) + completed


def refresh(c, db, root, project, tid, execute):
    match = [r for r in db.rows() if r["id"] == tid and r["stage"] == "done"]
    if not match or not guard(c, match[0], root, project):
        return {"protected": 1}
    if not execute:
        return {"eligible": 1}
    switch(c, db, root, project, match[0], match[0], "refresh")
    return {"pending": 1} if c.live else {"reopened": 1}


def host_actions(c, db, root, project, observe=False):
    """List only validated transitions for a desktop that owns the writer."""
    actions = []
    for (name,) in db.db.execute("SELECT key FROM state WHERE key LIKE 'switch:%'"):
        op = db.get(name)
        old, new = op["from"], op["to"]
        changes = (
            [(old, False)] if op["mode"] == "refresh" else [(new, False), (old, True)]
        )
        for row, want_archived in changes:
            archived = location(c, row, True).is_file()
            if archived == location(c, row).is_file() or not guard(
                c, row, root, project, archived
            ):
                raise ValueError("manual verification required for " + row["id"])
            if archived and op.get("host_refresh") and observe:
                op["host_refresh"] = False
                db.put(name, op)
            if archived != want_archived:
                actions.append(
                    dict(threadId=row["id"], archived=want_archived, mode=op["mode"])
                )
            elif op["mode"] == "refresh" and not archived and op.get("host_refresh"):
                actions.append(dict(threadId=row["id"], archived=True, mode="refresh"))

    return actions
