"""Batch restoration with local receipts. macOS and Windows."""

from __future__ import annotations

import argparse
import collections
import hashlib
import html
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

import adopt
import revisions
from codex import Client, encode, expected, identity, local_path, rollout, uid
from export import Export, canonical, child, digest, publish, save, sha
from platform_support import (
    check_python,
    cli_version,
    codex_command,
    exclusive,
    path_key,
    private_directory,
    same_path,
)
from references import residuals


def report(**kwargs):
    print(canonical(kwargs), flush=True)


def version():
    return cli_version(codex_command())


def prepare_root(root, init, binding="1"):
    if root == Path.home() or root == root.parent or not root.name:
        raise ValueError("choose a dedicated project")
    marker = child(root, ".chatgpt-restore")
    if init and not marker.exists():
        if root.exists() and not private_directory(root):
            raise ValueError("use an absent or private target")
        if root.exists() and any(root.iterdir()):
            raise ValueError("target must be new or empty")
        if os.name == "nt" and root.exists():
            raise ValueError(
                "choose a new Windows target so private permissions can be applied"
            )
        root.mkdir(parents=True, exist_ok=os.name != "nt", mode=0o700)
        save(root / ".gitignore", "*\n")
        save(marker, binding + "\n")
    if (
        marker.read_text(encoding="utf-8") != binding + "\n"
        or child(root, ".gitignore").read_text(encoding="utf-8") != "*\n"
    ):
        raise ValueError("unexpected target")
    if not private_directory(root):
        raise ValueError("use a private folder with mode 0700")


def lab_home(home, create):
    marker = child(home, ".chatgpt-lab")
    if create and not home.exists():
        home.mkdir(mode=0o700, parents=True)
        save(marker, "isolated v1\n")
    if (
        not marker.is_file()
        or marker.read_text(encoding="utf-8") != "isolated v1\n"
        or any((home / k).exists() for k in ("config.toml", "auth.json"))
    ):
        raise ValueError("lab must be a fresh path or an existing unconfigured lab")


class Journal:
    def __init__(self, path, root, project, scope):
        self.db = sqlite3.connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, data TEXT NOT NULL)"
        )
        info = dict(root=path_key(root), project=project, scope=digest(scope))
        if self.get("owner") is None:
            self.put("owner", info)
        if self.get("owner") != info:
            raise ValueError("wrong destination or active account")

    def put(self, k, v):
        with self.db:
            self.set_value(k, v)

    def set_value(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (k, canonical(v)))

    def get(self, k):
        r = self.db.execute("SELECT data FROM state WHERE key=?", (k,)).fetchone()
        return json.loads(r[0]) if r else None

    def rows(self):
        return [
            json.loads(d)
            for (d,) in self.db.execute(
                "SELECT data FROM state WHERE key LIKE 'thread:%' ORDER BY key"
            )
        ]

    def close(self):
        self.db.close()


def receipt(rec, batch, *, existing_id=None):
    return dict(
        key=rec["key"],
        source=rec["source"],
        title=rec["title"],
        id=existing_id or uid(rec["start"]),
        start=rec["start"],
        fingerprint=rec["fingerprint"],
        batch=batch,
        stage="prepared",
        display=expected(rec),
        model=digest([row[1:] for row in rec["rows"]]),
        count=len(rec["rows"]),
        group=rec["group"],
        archived=rec["archived"],
        source_project=rec.get("source_project"),
    )


def install(c, db, rec, root, project, scope, ver, batch, prefix="thread:"):
    key = prefix + rec["key"]
    row = db.get(key)
    if not row or row["stage"] == "removed":
        row = receipt(rec, batch)
        data = encode(rollout(rec, row["id"], root, scope, ver))
        row["raw"] = hashlib.sha256(data).hexdigest()
        db.put(key, row)
    elif revisions.changed(row, rec):
        return "source_changed"
    elif row["stage"] == "done":
        status = c.check(row, root, project)
        return "skipped" if status == "verified" else "protected_" + status
    elif row["stage"] in ("removing", "conflict"):
        return "protected_" + row["stage"]
    else:
        data = None
    path = child(c.home, local_path(row["id"], row["start"]))
    if path.exists():
        # Resume may already have appended settings before the host stopped.
        with path.open("rb") as f:
            original = hashlib.sha256()
            for line in f:
                obj = json.loads(line)
                if (
                    obj["type"] == "event_msg"
                    and obj["payload"].get("type") == "thread_settings_applied"
                ):
                    break
                original.update(line)
            extra = list(f)
        if original.hexdigest() != row["raw"] or any(
            json.loads(x)["payload"].get("type") != "thread_settings_applied"
            for x in extra
        ):
            return "protected_changed"
    else:
        if row["stage"] != "prepared":
            return "protected_missing"
        if data is None:
            data = encode(rollout(rec, row["id"], root, scope, ver))
            row["raw"] = hashlib.sha256(data).hexdigest()
            db.put(key, row)
        publish(path, lambda f: f.write(data), row["raw"])
        os.utime(path, (rec["end"], rec["end"]))
    row["stage"] = "written"
    db.put(key, row)
    c.register(row, root, project)
    row["stage"] = "done"
    db.put(key, row)
    return "created"


def display(rows):
    return (
        "\n\n".join(
            f"{role} · {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))}\n{x}"
            for t, role, x in rows
        )
        + "\n"
    )


def branch_files(row):
    """Keep branch IDs independent of their portable on-disk names."""
    return [
        f"b{i}.txt" if row.get("compact") else key + ".txt"
        for i, key in enumerate(row.get("branches", []), 1)
    ]


def sidecars(rec, root, row):
    branches = sorted(rec["alternates"])
    if not row.get("folder"):
        version = digest([rec["fingerprint"], rec["alternates"]])
        if os.name == "nt":
            # Three 64-character components already exceed MAX_PATH with
            # ordinary user temp directories. Keep the full identity in the
            # receipt and bind the directory to both conversation and version.
            row["compact"] = True
            row["alternate_digest"] = digest(rec["alternates"])
            folder = "records/v/" + digest([rec["key"], version])
        else:
            folder = "records/" + rec["key"] + "/" + version
        row.update(folder=folder, branches=branches)
    if row["branches"] != branches:
        raise ValueError("branch mapping mismatch")
    folder = child(root, row["folder"])
    save(child(folder, "main.txt"), display(rec["rows"]))
    for key, name in zip(branches, branch_files(row), strict=True):
        save(child(folder, name), display(rec["alternates"][key]))


def replace(root, name, body, db):
    p = child(root, name)
    previous = db.get("generated:" + name)
    checksum = hashlib.sha256(body.encode()).hexdigest()
    if p.exists():
        actual = sha(p)
        if actual == checksum:
            db.put("generated:" + name, checksum)
            return
        if not previous or actual != previous:
            raise ValueError("edited generated file: " + name)
    f = tempfile.NamedTemporaryFile(dir=root, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(body.encode())
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)
    db.put("generated:" + name, checksum)


def index(db, root, live):
    rows = sorted(
        (x for x in db.rows() if x["stage"] == "done"), key=lambda x: -x["start"]
    )
    page = [
        '<!doctype html><html lang="zh"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\';style-src \'unsafe-inline\'"><title>对话索引</title><style>body{font:16px/1.8 system-ui;max-width:920px;margin:4% auto;padding:12px}a{color:#126861}li{border-bottom:1px solid #ddd;padding:6px}</style><h1>对话索引</h1><ol>'
    ]
    for r in rows:
        title = html.escape(r["title"])
        tag = html.escape(str(r.get("source_project") or "")) + (
            " · 原归档" if r["archived"] else ""
        )
        if live:
            title = f'<a href="codex://threads/{r["id"]}">{title}</a>'
        links = (
            ['<a href="' + r["folder"] + '/main.txt">文字</a>']
            if r.get("folder")
            else []
        )
        for j, k in enumerate(branch_files(r) if r.get("folder") else [], 1):
            links.append(f'<a href="{r["folder"]}/{k}">分支 {j}</a>')
        if r.get("adopted"):
            links = [
                '<a href="' + html.escape(r["legacy_main"], quote=True) + '">文字</a>'
            ]
            for j, name in enumerate(r["legacy_branches"].values(), 1):
                links.append(f'<a href="{html.escape(name, quote=True)}">分支 {j}</a>')
        page.append(f"<li>{title} · {r['count']} 条　{tag}　{' · '.join(links)}</li>")
    replace(root, "index.html", "\n".join(page + ["</ol></html>"]), db)
    replace(root, "manifest.json", canonical(rows), db)


def write_assets(exp, db, root):
    exp.materialize(root)
    files = db.get("files") or {}
    files.update({p: f["sha"] for p, (_, f) in exp.files.items()})
    files.update(
        {n: hashlib.sha256(data).hexdigest() for n, data in exp.generated.items()}
    )
    db.put("files", files)
    report_path = "reports/" + exp.token + ".json"
    save(
        child(root, report_path),
        canonical(
            {"summary": exp.counts, "warnings": exp.warnings, "errors": exp.errors}
        ),
    )
    reports = db.get("reports") or {}
    reports[report_path] = sha(child(root, report_path))
    db.put("reports", reports)
    sources = db.get("sources") or {}
    sources.update({p: f["sha"] for p, (_, f) in exp.sources.items()})
    db.put("sources", sources)
    assets = db.get("mapping") or {}
    for item in exp.assets:
        assets[digest(item)] = item
    db.put("mapping", assets)
    replace(root, "attachments.json", canonical(list(assets.values())), db)


def verify(c, db, root, project):
    faults = []
    verified = messages = 0
    listed = {
        t["id"]
        for t in c.pages(
            "thread/list", projectId=project, cwd=str(root), useStateDbOnly=True
        )
    }
    for r in db.rows():
        if r["stage"] == "removed":
            continue
        result = r["stage"]
        if result == "done":
            result = c.check(r, root, project)
            if result == "verified" and r["id"] not in listed:
                result = "not_listed"
        if result != "verified":
            faults.append([r["id"], result])
        else:
            verified += 1
            messages += r["count"]
    files = db.get("files") or {}
    badfiles = 0
    for r in db.rows():
        if r["stage"] != "done":
            continue
        for name, checksum in r.get("copies", {}).items():
            path = child(root, name)
            if not path.is_file() or sha(path) != checksum:
                badfiles += 1
    for filename in ["index.html", "manifest.json", "attachments.json"]:
        expected_hash = db.get("generated:" + filename)
        p = child(root, filename)
        if expected_hash and (not p.is_file() or sha(p) != expected_hash):
            badfiles += 1
    for name, h in (
        files | (db.get("sources") or {}) | (db.get("reports") or {})
    ).items():
        path = child(root, name)
        if not path.is_file() or sha(path) != h:
            badfiles += 1
    return dict(
        verified=verified,
        messages=messages,
        issues=len(faults),
        sample=faults[:6],
        physical_files=len(files),
        bad_files=badfiles,
        attachment_records=len(db.get("mapping") or {}),
    )


def rollback(c, db, root, project, batch, execute):
    counts = collections.Counter()
    active = {
        x["id"]
        for x in c.pages(
            "thread/list", projectId=project, cwd=str(root), useStateDbOnly=True
        )
    }
    if not batch:
        raise ValueError("specify the exact batch")
    for row in db.rows():
        if row["batch"] != batch or row["stage"] == "removed":
            continue
        if row.get("adopted"):
            counts["protected"] += 1
            continue
        key = "thread:" + row["key"]
        if (
            row["stage"] != "done"
            or row["id"] not in active
            or not revisions.guard(c, row, root, project)
        ):
            counts["protected"] += 1
            continue
        if row.get("previous"):
            prior = db.get("history:" + row["previous"])
            if (
                not prior
                or not revisions.guard(c, prior, root, project, True)
                or not revisions.guard(c, row, root, project)
            ):
                counts["protected"] += 1
            elif not execute:
                counts["restorable"] += 1
            else:
                revisions.switch(c, db, root, project, row, prior, "undo")
                counts["pending" if c.live else "restored"] += 1
            continue
        if not execute:
            counts["eligible"] += 1
            continue
        row["stage"] = "removing"
        db.put(key, row)
        try:
            c.call("thread/delete", threadId=row["id"])
        except RuntimeError:
            if (
                revisions.location(c, row).is_file()
                and c.check(row, root, project) == "verified"
            ):
                row["stage"] = "done"
                db.put(key, row)
            raise
        if child(c.home, local_path(row["id"], row["start"])).exists():
            raise RuntimeError("delete result unclear")
        row["stage"] = "removed"
        db.put(key, row)
        counts["removed"] += 1
    if execute:
        removed = {
            r["id"]
            for r in db.rows()
            if r["batch"] == batch and r["stage"] == "removed"
        }
        if removed.intersection(
            t["id"]
            for t in c.pages("thread/list", projectId=project, useStateDbOnly=True)
        ):
            raise RuntimeError("deleted IDs still in project")
        index(db, root, c.live)
    return dict(counts)


def preflight(ver):
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp).resolve()
        home = folder / "lab"
        root = folder / "sample"
        lab_home(home, True)
        prepare_root(root, True)
        scope = identity(home, False)
        r = {
            "key": "test",
            "source": "test",
            "title": "Sample",
            "start": 1740000000,
            "end": 1740000003,
            "rows": [[1740000000, "user", "test"], [1740000001, "assistant", "reply"]],
            "group": False,
            "archived": False,
            "fingerprint": "sample",
        }
        with Client(home) as c:
            project = c.project(root, True)
            db = Journal(folder / "db", root, project, scope)
            try:
                install(c, db, r, root, project, scope, ver, "probe")
            finally:
                db.close()
        with Client(home) as c:
            db = Journal(folder / "db", root, project, scope)
            try:
                if verify(c, db, root, project)["verified"] != 1:
                    raise RuntimeError("failed isolated probe")
            finally:
                db.close()


@contextmanager
def locked(base):
    with child(base, "restore.lock").open("a+b") as lock, exclusive(lock):
        yield


def audit_legacy(root, home):
    # Only inspect. Older imports have no ownership receipt and can never be undone here.
    rows = json.loads(child(root, "清单.json").read_bytes())
    db = sqlite3.connect((home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True)
    stats = collections.Counter()
    projection = home / "thread_history_1.sqlite"
    cache = None
    try:
        if projection.is_file():
            cache = sqlite3.connect(projection.as_uri() + "?mode=ro", uri=True)
        for r in rows:
            t = db.execute(
                "SELECT cwd,name,project_id,rollout_path FROM threads WHERE id=?",
                (r["id"],),
            ).fetchone()
            if not t or not same_path(t[0], root) or t[1] != r["title"] or not t[2]:
                stats["unknown"] += 1
                continue
            f = Path(t[3])
            if not f.resolve().is_relative_to(home / "sessions"):
                stats["unknown"] += 1
                continue
            with f.open(encoding="utf-8") as fp:
                payloads = [
                    v["payload"]
                    for l in fp
                    if (v := json.loads(l))["type"] == "response_item"
                ]
            saved = child(root, "Codex JSONL/" + r["number"] + ".jsonl")
            with saved.open(encoding="utf-8") as stream:
                before = [
                    v["payload"]
                    for line in stream
                    if (v := json.loads(line))["type"] == "response_item"
                ]
            if payloads[: len(before)] != before or len(before) != r["messages"]:
                stats["changed"] += 1
            if cache:
                projected = []
                for (item,) in cache.execute(
                    "SELECT item_json FROM thread_items WHERE thread_id=? ORDER BY rollout_ordinal",
                    (r["id"],),
                ):
                    msg = json.loads(item)
                    if msg["type"] == "userMessage":
                        projected.append(["user", msg["content"][0]["text"]])
                    elif msg["type"] == "agentMessage":
                        projected.append(["assistant", msg["text"]])
                wanted = [[m["role"], m["content"][0]["text"]] for m in before]
                stats[
                    "projection_ok" if projected == wanted else "projection_diff"
                ] += 1
                stats["residual_markers"] += sum(
                    residuals(t) for role, t in projected if role == "assistant"
                )
            stats["checked"] += 1
            stats["history_ids"] += sum(
                bool(x.get("id")) for x in payloads[: r["messages"]]
            )
            stats["different_length"] += len(payloads) != r["messages"]
    finally:
        db.close()
        if cache:
            cache.close()
    report(read_only=True, desktop="pending_visual_check", **stats)
    return int(
        bool(
            stats["unknown"]
            or stats["different_length"]
            or stats["changed"]
            or stats["projection_diff"]
            or stats["residual_markers"]
        )
    )


def inspect_display(c, db, root, project, tid):
    """Compare persisted and projected text. Host observations are a separate layer."""
    rows = [
        r for r in db.rows() if r["stage"] == "done" and (not tid or tid == r["id"])
    ]
    if not rows:
        raise ValueError("no matching managed threads")
    findings = []
    for row in rows:
        status = c.check(row, root, project)
        path = revisions.location(c, row)
        residual = 0
        if status == "verified":
            with path.open(encoding="utf-8") as f:
                for line in f:
                    event = json.loads(line)
                    m = event["payload"]
                    if (
                        event["type"] == "response_item"
                        and m.get("role") == "assistant"
                    ):
                        residual += residuals(m["content"][0]["text"])
        if status != "verified" or residual:
            findings.append(dict(id=row["id"], status=status, residual=residual))
    report(checked=len(rows), findings=findings, desktop="pending_visual_check")
    return int(bool(findings))


def desktop_check(snapshot, rows, root):
    """Host and server project IDs are independent. Compare by exact local root."""
    projects = [
        p
        for p in snapshot["projects"]
        if p.get("hostId") == "local"
        and p.get("projectKind") == "local"
        and same_path(p.get("path"), root)
    ]
    if (
        len(projects) != 1
        or len(projects[0].get("rootPaths") or []) != 1
        or not same_path(projects[0]["rootPaths"][0], root)
    ):
        raise ValueError("expected exactly one desktop project at target root")
    pid = projects[0]["projectId"]
    wanted = {r["id"] for r in rows if r["stage"] == "done"}
    seen = {
        t["id"]: t
        for t in snapshot["threads"]
        if t.get("hostId") == "local" and t.get("kind") == "codex" and t["id"] in wanted
    }
    move = []
    conflict = []
    ok = 0
    for i, t in seen.items():
        if not same_path(t.get("cwd"), root) or t.get("projectId") not in (pid, None):
            conflict.append(i)
        elif t.get("projectId") == pid:
            ok += 1
        else:
            move.append(i)
    report(
        projectId=pid,
        verified=ok,
        move=move,
        conflicts=conflict,
        missing=sorted(wanted - seen.keys()),
    )
    return int(ok != len(wanted))


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "action",
        choices=[
            "plan",
            "prepare",
            "desktop",
            "refresh",
            "recover",
            "inspect",
            "apply",
            "verify",
            "rollback",
            "legacy-audit",
            "adopt",
            "probe",
            "doctor",
        ],
    )
    p.add_argument(
        "--sync",
        action="store_true",
        help="plan/apply checked version switches for changed sources",
    )
    p.add_argument(
        "--strict",
        action="store_true",
        help="reject residual component markers before import",
    )
    p.add_argument(
        "--repair-display",
        metavar="ID",
        help="with --sync, rebuild just one receipt-backed conversation as a reversible version",
    )
    p.add_argument("--thread", help="one exact thread ID for refresh")
    p.add_argument("--source", type=Path)
    p.add_argument("--target", type=Path)
    p.add_argument(
        "--nested",
        action="store_true",
        help="also import named chatgpt-export ZIPs one level deep",
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument(
        "--lab", type=Path, help="dedicated, initially nonexistent CODEX_HOME"
    )
    g.add_argument(
        "--live",
        action="store_true",
        help="current Codex account and existing desktop project",
    )
    p.add_argument("--expect", help="plan digest from plan")
    p.add_argument("--batch")
    p.add_argument(
        "--ids",
        action="store_true",
        help="include verified local IDs for the desktop host",
    )
    p.add_argument(
        "--execute",
        action="store_true",
        help="perform the requested rollback, recovery or refresh",
    )
    return p


def run(args, stack):
    check_python()
    ver = version()
    if args.action == "doctor":
        report(
            skill="0.3.1",
            python=sys.version.split()[0],
            python_executable=sys.executable,
            codex=ver,
            codex_command=codex_command(),
        )
        return 0
    if args.action == "probe":
        preflight(ver)
        report(probe="ok", codex=ver)
        return 0
    if not args.target:
        raise ValueError("--target required")
    root = args.target.expanduser().resolve()
    personal = (
        Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        .expanduser()
        .resolve()
    )
    home = args.lab.expanduser().resolve() if args.lab else personal
    if args.action == "legacy-audit":
        return audit_legacy(root, home)
    if not args.lab and not args.live:
        raise ValueError("choose --lab PATH or --live")
    if (
        (args.lab and (home.is_relative_to(personal) or root.is_relative_to(personal)))
        or home.is_relative_to(root)
        or root.is_relative_to(home)
        or (args.lab and home == personal)
    ):
        raise ValueError("use separate project and lab paths")
    apply = args.action == "apply"
    base = child(home, "chatgpt-to-codex")
    path = child(base, digest(path_key(root)) + ".sqlite")
    if args.repair_display and not args.sync:
        raise ValueError("use --repair-display with --sync")
    if args.sync and args.action not in ("plan", "apply", "prepare"):
        raise ValueError("--sync is a plan/apply option")
    scope = identity(home, args.live)
    binding = digest([path_key(home), path_key(root), scope, args.live])
    if args.action in ("plan", "apply", "prepare", "adopt"):
        if not args.source:
            raise ValueError("--source required")
        src = args.source.expanduser().resolve()
        if (
            root.is_relative_to(src)
            or src.is_relative_to(root)
            or home.is_relative_to(src)
            or src.is_relative_to(home)
        ):
            raise ValueError("source overlaps destination")
        exp = Export(src, args.nested, stack, root)
        if args.action == "adopt":
            if args.strict and exp.counts["residual_markers"]:
                raise ValueError("residual markers in adoption source")
            if not args.live:
                lab_home(home, False)
            if args.execute:
                base.mkdir(mode=0o700, exist_ok=True)
                stack.enter_context(locked(base))
            c = stack.enter_context(Client(home, args.live))
            project = c.project(root)
            return adopt.run(
                args,
                c,
                root,
                project,
                scope,
                exp,
                binding,
                path,
                journal=Journal,
                receipt=receipt,
                index=index,
                verify=verify,
                report=report,
            )
        adopt.normalize(exp, path, root, scope)
        extra = {}
        if args.sync:
            if not path.is_file():
                raise ValueError("sync needs an existing import receipt")
            token, extra = revisions.preview(
                home,
                root,
                path,
                exp.records,
                scope,
                ver,
                binding,
                exp.token,
                args.repair_display,
            )
        else:
            token = digest([exp.token, binding, ver])
        token = digest([token, args.strict])
        if args.strict and exp.counts.get("residual_markers"):
            raise ValueError(
                "residual widget markers; run plan without --strict to inspect"
            )
        if args.action == "plan":
            report(
                codex=ver,
                target=str(root),
                plan=token,
                summary=exp.counts,
                errors=exp.errors[:5],
                warnings=exp.warnings[:20],
                **extra,
            )
            return int(bool(exp.errors))
        if args.expect != token:
            raise ValueError("run plan first, then supply its matching --expect digest")
        if not exp.records:
            raise ValueError("no valid conversations")
        if args.action == "prepare":
            if not args.live:
                raise ValueError("prepare is for desktop only")
            prepare_root(root, True, binding)
            report(
                folder=str(root), next_step="open this directory once via Codex Desktop"
            )
            return 0
        preflight(ver)
    if not args.live:
        lab_home(home, apply)
    prepare_root(root, apply, binding)
    if apply:
        base.mkdir(exist_ok=True, mode=0o700)
    if not base.is_dir():
        raise ValueError("no journal")
    stack.enter_context(locked(base))
    c = stack.enter_context(Client(home, args.live))
    project = c.project(root, create=apply and not args.live)
    if args.sync:
        current, _ = revisions.preview(
            home,
            root,
            path,
            exp.records,
            scope,
            ver,
            binding,
            exp.token,
            args.repair_display,
        )
        if digest([current, args.strict]) != token:
            raise ValueError("sync plan changed while waiting for lock")
    if not path.exists() and (not apply or (root / "manifest.json").exists()):
        raise ValueError("unknown project")
    db = Journal(path, root, project, scope)
    stack.callback(db.close)
    adoption = db.get("adoption")
    if adoption and not adoption["ready"]:
        raise ValueError("incomplete adoption; repeat adopt with the original export")
    if adoption and (
        apply or (args.execute and args.action in ("recover", "refresh", "rollback"))
    ):
        adopt.validate_shared(root, db.get)
    pending = [
        k for (k,) in db.db.execute("SELECT key FROM state WHERE key LIKE 'switch:%'")
    ]
    drafts = [
        k for (k,) in db.db.execute("SELECT key FROM state WHERE key LIKE 'draft:%'")
    ]
    if args.action == "recover":
        if args.execute and c.live:
            actions = revisions.host_actions(c, db, root, project, observe=True)
            if actions:
                report(
                    pending=len(pending),
                    host_actions=actions,
                    desktop="pending_host_action",
                )
                return 1
        if args.execute:
            recovered = revisions.recover(c, db, root, project)
            index(db, root, c.live)
            remaining = db.db.execute(
                "SELECT count(*) FROM state WHERE key LIKE 'draft:%'"
            ).fetchone()[0]
            report(
                recovered=recovered,
                host_actions=revisions.host_actions(c, db, root, project),
                drafts=remaining,
                retry="replan --sync with the same source" if remaining else None,
            )
            return int(bool(remaining))
        else:
            report(
                pending=len(pending),
                drafts=len(drafts),
                host_actions=revisions.host_actions(c, db, root, project),
            )
        return 0
    if pending:
        raise ValueError("interrupted switch; preview recover, then recover --execute")
    if drafts and (args.action in ("refresh", "rollback") or (apply and not args.sync)):
        raise ValueError("pending update; replan with --sync and original source")
    if apply and args.repair_display:
        exp.records = {
            key: r
            for key, r in exp.records.items()
            if (db.get("thread:" + key) or {}).get("id") == args.repair_display
        }
        if len(exp.records) != 1:
            raise ValueError("repair target changed")
    if drafts and apply:
        for key in drafts:
            draft = db.get(key)
            rec = exp.records.get(draft["key"])
            if not rec or revisions.changed(draft, rec):
                report(
                    pending_drafts=len(drafts),
                    retry="recover or replan --sync with the same source",
                )
                return 1
    if args.action == "refresh":
        result = revisions.refresh(c, db, root, project, args.thread, args.execute)
        report(
            preview=not args.execute,
            **result,
            host_actions=revisions.host_actions(c, db, root, project),
            desktop="pending_visual_check",
        )
        return int(bool(result.get("protected") or result.get("pending")))
    if args.action == "inspect":
        return inspect_display(c, db, root, project, args.thread)
    if args.action == "desktop":
        snapshot = json.load(sys.stdin)
        return desktop_check(snapshot, db.rows(), root)
    if args.action == "rollback":
        result = rollback(c, db, root, project, args.batch, args.execute)
        report(
            preview=not args.execute,
            **result,
            host_actions=revisions.host_actions(c, db, root, project),
        )
        return int(bool(result.get("protected") or result.get("pending") or not result))
    counts = collections.Counter()
    if apply:
        for name in ["index.html", "manifest.json", "attachments.json"]:
            file = child(root, name)
            if file.exists() and db.get("generated:" + name) not in (None, sha(file)):
                raise ValueError("edited generated file: " + name)
        # A no-op sync on an adopted archive should not duplicate old source
        # files or issue a second set of generated transcripts.
        if (
            not adoption
            or args.repair_display
            or any(
                not (existing := db.get("thread:" + r["key"]))
                or existing["stage"] != "done"
                or revisions.changed(existing, r)
                for r in exp.records.values()
            )
        ):
            write_assets(exp, db, root)
        batch = str(uuid.uuid4())
        report_path = "reports/" + exp.token + ".json"
        report(
            batch=batch,
            summary=exp.counts,
            report=report_path if report_path in (db.get("reports") or {}) else None,
        )
        for j, rec in enumerate(exp.records.values(), 1):
            key = "thread:" + rec["key"]
            old = db.get(key)
            update = (
                args.sync
                and old
                and old["stage"] == "done"
                and (args.repair_display or revisions.changed(old, rec))
            )
            if args.repair_display and c.check(old, root, project) == "display":
                old = dict(old, stale_projection=True)
            storage = "draft:" + rec["key"] if update else key
            if update and not revisions.guard(c, old, root, project):
                status = "protected_target"
            else:
                status = install(
                    c,
                    db,
                    rec,
                    root,
                    project,
                    scope,
                    ver,
                    batch,
                    "draft:" if update else "thread:",
                )
            if status not in ("created", "skipped"):
                report(issue=status, record=rec["key"][:12])
            if status == "skipped" and old and old.get("adopted") and not update:
                counts[status] += 1
                continue
            if status in ("created", "skipped"):
                row = db.get(storage)
                sidecars(rec, root, row)
                row.update(
                    source_project=rec["source_project"],
                    archived=rec["archived"],
                )
                row["copies"] = {
                    row["folder"] + "/" + k: sha(child(root, row["folder"] + "/" + k))
                    for k in ["main.txt", *branch_files(row)]
                }
                db.put(storage, row)
                if update:
                    row["previous"] = old["id"]
                    row["batch"] = batch
                    db.put(storage, row)
                    revisions.switch(c, db, root, project, old, row, "update")
                    status = "pending" if c.live else "updated"
                    report(replaced=old["id"], replacement=row["id"])
            counts[status] += 1
            if j == 1 and status in ("created", "updated"):
                # Prove persistence after a fresh server before proceeding.
                c.close()
                c = stack.enter_context(Client(home, args.live))
                if c.check(row, root, project) != "verified":
                    raise RuntimeError("first record failed cold read")
            if j % 50 == 0:
                report(processed=j, total=len(exp.records))
        index(db, root, args.live)
        c.close()
        c = stack.enter_context(Client(home, args.live))
        if c.project(root) != project:
            raise ValueError("project identity changed")
    result = verify(c, db, root, project)
    remaining = db.db.execute(
        "SELECT count(*) FROM state WHERE key LIKE 'draft:%'"
    ).fetchone()[0]
    if args.ids and not result["issues"] and not remaining:
        result["ids"] = [r["id"] for r in db.rows() if r["stage"] == "done"]
    report(
        **result,
        operations=counts,
        host_actions=revisions.host_actions(c, db, root, project),
        pending_drafts=remaining,
        project=project,
        desktop="pending_host_verification" if args.live else "isolated",
        **({"batch": batch, "input_errors": len(exp.errors)} if apply else {}),
    )
    return int(
        bool(
            remaining
            or result["issues"]
            or result["bad_files"]
            or (apply and exp.errors)
            or set(counts) - {"created", "skipped", "updated"}
        )
    )


def main():
    if os.name == "nt":
        sys.stdin.reconfigure(encoding="utf-8-sig")
        sys.stdout.reconfigure(encoding="utf-8")
    else:
        os.umask(0o077)
    try:
        with ExitStack() as stack:
            return run(parser().parse_args(), stack)
    except (
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        OSError,
        sqlite3.Error,
        zipfile.BadZipFile,
        subprocess.SubprocessError,
    ) as e:
        if isinstance(e, RuntimeError) and "active writer" in str(e):
            report(
                error="active_writer",
                next_step="preview recover; check the desktop owner and idle state first",
            )
            return 1
        report(error=type(e).__name__, detail=str(e)[:250])
        return 2


if __name__ == "__main__":
    sys.exit(main())
