"""Validate legacy projects before binding them to a local sync journal.

Adoption never registers, rewrites or deletes a Codex thread. Only the Skill's
own receipt and previously absent control files are created.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import tempfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from codex import local_path, original_or_settings
from export import child, digest, filename, publish, save, sha
from media import image_type
from platform_support import path_key, private_directory, same_path
from references import label

HEADER = re.compile(r"(?m)^## (用户|助手)　\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\r?\n\r?\n")
MISSING = "〔未定位原件　"
LINK = re.compile(r"(!|本地附件　)\[(.*)\]\(<([^<>\n]+)>\)")
RESERVED = (".chatgpt-restore", "manifest.json", "index.html", "attachments.json")


def require(ok, reason):
    if not ok:
        raise ValueError("adopt: " + reason)


def read_state(path, key):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as con:
        row = con.execute("SELECT data FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def markdown(path):
    parts = HEADER.split(path.read_bytes().decode("utf-8"))
    return [
        ("user" if parts[i] == "用户" else "assistant", parts[i + 1].strip())
        for i in range(1, len(parts), 2)
    ]


def decorate(text, name, suffix):
    if text.endswith("〕") and MISSING in text:
        prefix, items = text.rsplit(MISSING, 1)
        values = items[:-1].split("、")
        if name in values:
            values.remove(name)
            text = prefix.rstrip() + (
                "\n\n" + MISSING + "、".join(values) + "〕" if values else ""
            )
    return text + "\n\n" + suffix


class LegacyLinks:
    """Retain only already-linked, digest-verified local files on unchanged messages."""

    def __init__(self, root, exp):
        self.root = root
        self.files = {}
        self.extra = defaultdict(dict)
        self.names = defaultdict(set)
        self.targets = defaultdict(set)
        for path in exp.files:
            self.targets[Path(path).name[21:]].add(path)
        self.expected = {rel: info["sha"] for rel, (_, info) in exp.files.items()}
        self.expected.update(
            {
                rel: hashlib.sha256(data).hexdigest()
                for rel, data in exp.generated.items()
            }
        )
        inventory = child(root, "附件索引.json")
        if inventory.is_file():
            for item in json.loads(inventory.read_bytes()):
                name = item.get("name")
                if isinstance(name, str) and name:
                    self.names[label(name)].add(name)

    def verify(self, rel):
        if rel not in self.files:
            path = child(self.root, rel)
            require(
                rel in self.expected
                and path.is_file()
                and sha(path) == self.expected[rel],
                "missing or altered media",
            )
            self.files[rel] = self.expected[rel]
        return child(self.root, rel)

    def reconcile(self, key, row, actual, *, trim=False):
        text = row[2]
        plain = text.strip() if trim else text
        prefix = self.root.as_posix() + "/"
        if plain != actual:
            suffix = actual.rsplit("\n\n", 1)[-1]
            m = LINK.fullmatch(suffix)
            require(
                m and m[3].startswith(prefix + "attachments/"), "source text mismatch"
            )
            path = self.verify(m[3][len(prefix) :])
            names = self.names.get(m[2], set())
            require(len(names) == 1, "ambiguous local attachment")
            name = next(iter(names))
            require(
                self.targets[filename(name)] == {m[3][len(prefix) :]},
                "attachment name and digest disagree",
            )
            with path.open("rb") as f:
                require(
                    bool(image_type(f.read(16))) == (m[1] == "!"),
                    "attachment type mismatch",
                )
            # Accept an extra only when the old export referenced its name
            # and every other byte of the message is accounted for.
            rendered = decorate(text, name, suffix)
            require(
                name in text and (rendered.strip() if trim else rendered) == actual,
                "unrelated local attachment",
            )
            rule = [name, suffix]
            mark = digest(row)
            require(
                self.extra[key].setdefault(mark, rule) == rule,
                "conflicting attachment overrides",
            )
            row[2] = rendered
        for rel in re.findall(
            r"\]\(<" + re.escape(prefix) + r"(attachments/[^>\n]+)>\)", row[2]
        ):
            self.verify(rel)


def validate_shared(root, lookup):
    for table in ("sources", "files", "reports"):
        for rel, checksum in (lookup(table) or {}).items():
            p = child(root, rel)
            require(p.is_file() and sha(p) == checksum, "shared file changed: " + table)
    for name in ("index.html", "manifest.json", "attachments.json"):
        checksum = lookup("generated:" + name)
        p = child(root, name)
        if checksum or p.exists():
            require(
                checksum and p.is_file() and sha(p) == checksum,
                "generated file changed: " + name,
            )


def normalize(exp, path, root, scope):
    """Reapply a baseline mapping before preview AND execution, scoped to source keys."""
    if not path.is_file():
        return
    meta = read_state(path, "adoption")
    if not meta:
        return
    owner = read_state(path, "owner")
    require(
        owner["root"] == path_key(root) and owner["scope"] == digest(scope),
        "wrong owner",
    )
    require(meta["ready"], "incomplete adoption; repeat adopt with the original export")
    validate_shared(root, lambda k: read_state(path, k))
    known = meta["namespaces"]
    for key, rec in exp.records.items():
        require(
            rec["namespace"] in known,
            "unrecognized export account; use the original account and export format",
        )
        require(
            meta["sources"].get(rec["source"], key) == key,
            "source account or thread kind changed",
        )
        rules = meta["links"].get(key, {})
        if not rules:
            continue
        for route in [rec["rows"], *rec["alternates"].values()]:
            for row in route:
                extra = rules.get(digest(row))
                if extra:
                    row[2] = decorate(row[2], *extra)
        rec["fingerprint"] = digest(rec["rows"])
    exp.token = digest([exp.token, meta["token"]])


def snapshot_rows(path, tid, root, scope):
    with path.open(encoding="utf-8") as f:
        header = json.loads(next(f, "{}"))
        info = header.get("payload", {})
        require(
            header.get("type") == "session_meta"
            and info.get("id") == tid
            and same_path(info.get("cwd"), root),
            "snapshot owner or root mismatch",
        )
        require(
            all(info.get(k) == v for k, v in scope.items()), "snapshot account mismatch"
        )
        rows = []
        for line in f:
            event = json.loads(line)
            if event["type"] == "response_item":
                item = event["payload"]
                require(
                    item.get("type") == "message"
                    and not item.get("id")
                    and len(item["content"]) == 1,
                    "unsupported legacy model message",
                )
                rows.append((item["role"], item["content"][0]["text"]))
    return rows


def check_record(c, root, project, scope, item, rec, links, receipt, state):
    tid = item["id"]
    num = item["number"]
    require(
        isinstance(num, str) and re.fullmatch(r"[0-9]{1,12}", num),
        "invalid legacy number",
    )
    require(
        rec["title"] == item["title"] and rec["start"] == item["start"],
        "title or timestamp mismatch",
    )
    rel = local_path(tid, rec["start"])
    path = child(c.home, rel)
    saved = state.execute(
        "SELECT cwd,name,project_id,rollout_path,archived,is_pinned,thread_section_id,creator_user_id,creator_account_id,model_provider FROM threads WHERE id=?",
        (tid,),
    ).fetchone()
    require(
        saved
        and same_path(saved[0], root)
        and saved[1] == rec["title"]
        and saved[2] == project
        and same_path(saved[3], path)
        and not any(saved[4:7]),
        "moved, pinned, archived or missing thread",
    )
    for col, k in enumerate(
        ("creator_user_id", "creator_account_id", "model_provider"), 7
    ):
        if k in scope:
            require(saved[col] == scope[k], "thread account mismatch")
    snap = f"Codex JSONL/{num}.jsonl"
    md = f"记录/{num}.md"
    original = child(root, snap)
    copies = {n: sha(child(root, n)) for n in [md, snap]}
    require(
        path.is_file()
        and path.stat().st_nlink == 1
        and original_or_settings(path, copies[snap]),
        "continued or edited legacy history",
    )
    rows = snapshot_rows(original, tid, root, scope)
    require(len(rows) == item["messages"] == len(rec["rows"]), "message count mismatch")
    require(
        markdown(child(root, md)) == [(role, text.strip()) for role, text in rows],
        "edited transcript",
    )
    for row, (role, body) in zip(rec["rows"], rows):
        require(role == row[1], "role mismatch")
        links.reconcile(rec["key"], row, body)
    rec["fingerprint"] = digest(rec["rows"])
    branches = {}
    for b in item.get("branches", []):
        k = digest(b["node"])
        name = b["path"]
        require(
            re.fullmatch(r"分支/" + num + r"-[0-9]+\.md", name)
            and k in rec["alternates"]
            and k not in branches
            and name not in copies,
            "unexpected branch mapping",
        )
        branches[k] = name
        f = child(root, name)
        copies[name] = sha(f)
        branch = markdown(f)
        require(len(branch) == len(rec["alternates"][k]), "branch length mismatch")
        for row, (role, body) in zip(rec["alternates"][k], branch):
            require(role == row[1], "branch role mismatch")
            links.reconcile(rec["key"], row, body, trim=True)
    require(set(branches) == set(rec["alternates"]), "missing branch")
    row = receipt(rec, None, existing_id=tid)
    row.update(
        stage="done",
        adopted=True,
        legacy_main=md,
        legacy_branches=branches,
        branches=sorted(branches),
        alternate_digest=digest(rec["alternates"]),
        copies=copies,
        checksum=copies[snap],
        raw=copies[snap],
    )
    require(
        c.check(row, root, project) == "verified", "model or display history mismatch"
    )
    return row


def prepare(c, root, project, scope, exp, binding, receipt):
    require(
        private_directory(root)
        and child(root, ".gitignore").read_bytes() in (b"*\n", b"*\r\n"),
        "expected private legacy project",
    )
    require(not exp.errors and exp.records, "invalid export")
    manifest = child(root, "清单.json")
    content = manifest.read_bytes()
    items = json.loads(content)
    require(
        isinstance(items, list) and len(items) == len(exp.records),
        "need original full export, including nested backups",
    )
    records = {v["source"]: v for v in exp.records.values()}
    require(len(records) == len(items), "duplicate source identities")
    for field in ("source", "id", "number"):
        require(
            len({i[field] for i in items}) == len(items), "duplicate legacy " + field
        )
    require(
        set(records) == {i["source"] for i in items}, "export does not match legacy IDs"
    )
    links = LegacyLinks(root, exp)
    with closing(
        sqlite3.connect((c.home / "state_5.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as state:
        rows = [
            check_record(
                c, root, project, scope, i, records[i["source"]], links, receipt, state
            )
            for i in items
        ]
    sources = {"清单.json": hashlib.sha256(content).hexdigest()}
    for name in ("附件索引.json", "v0.3.0-升级记录.json"):
        p = child(root, name)
        if p.is_file():
            sources[name] = sha(p)
    token = digest(
        [
            "adopt-1",
            binding,
            project,
            exp.token,
            rows,
            links.extra,
            links.files,
            sources,
        ]
    )
    meta = dict(
        token=token,
        ready=False,
        namespaces=sorted({r["namespace"] for r in records.values()}),
        sources={r["source"]: r["key"] for r in records.values()},
        links=links.extra,
    )
    return rows, meta, links.files, sources


def run(
    args,
    c,
    root,
    project,
    scope,
    exp,
    binding,
    path,
    *,
    journal,
    receipt,
    index,
    verify,
    report,
):
    """Publish the receipt atomically. Interrupted metadata creation is resumable."""
    upgrade = child(root, "v0.3.0-升级记录.json")
    if upgrade.is_file():
        saved = json.loads(upgrade.read_bytes()).get("export_sha256")
        if saved:
            require(
                args.source.expanduser().is_file()
                and sha(args.source.expanduser()) == saved,
                "use original verified export ZIP",
            )
    rows, meta, files, sources = prepare(c, root, project, scope, exp, binding, receipt)
    prior = read_state(path, "adoption") if path.is_file() else None
    if path.exists():
        require(
            prior and prior["token"] == meta["token"],
            "existing journal or changed baseline; use plan --sync",
        )
    else:
        require(
            not any(child(root, k).exists() for k in RESERVED),
            "target already contains management files",
        )
    summary = dict(
        plan=meta["token"],
        threads=len(rows),
        messages=sum(r["count"] for r in rows),
        branches=sum(len(r["branches"]) for r in rows),
        local_media=len(files),
        linked_exceptions=sum(len(x) for x in meta["links"].values()),
    )
    if not args.execute:
        report(preview=True, already_managed=bool(prior and prior["ready"]), **summary)
        return 0
    require(args.expect == meta["token"], "preview again and supply matching --expect")
    if not prior:
        # Recheck mutable inputs immediately before publishing the receipt.
        for name, h in {
            **files,
            **sources,
            **{n: v for r in rows for n, v in r["copies"].items()},
        }.items():
            require(sha(child(root, name)) == h, "baseline file changed")
        require(
            all(
                original_or_settings(
                    child(c.home, local_path(r["id"], r["start"])), r["checksum"]
                )
                for r in rows
            ),
            "session changed during adoption",
        )
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            temp = Path(tmp) / "adoption.sqlite"
            with closing(journal(temp, root, project, scope)) as staged:
                with staged.db:
                    staged.set_value("adoption", meta)
                    staged.set_value("sources", sources)
                    staged.set_value("files", files)
                    for row in rows:
                        staged.set_value("thread:" + row["key"], row)
            publish(path, lambda f: f.write(temp.read_bytes()), sha(temp))
    with closing(journal(path, root, project, scope)) as db:
        require(
            db.rows() == sorted(rows, key=lambda x: x["key"]),
            "managed history changed; use plan --sync",
        )
        if not prior or not prior["ready"]:
            save(child(root, ".chatgpt-restore"), binding + "\n")
            index(db, root, c.live)
        require(
            child(root, ".chatgpt-restore").read_text(encoding="utf-8")
            == binding + "\n",
            "target binding mismatch",
        )
        verdict = verify(c, db, root, project)
        if verdict["issues"] or verdict["bad_files"]:
            report(**verdict, adopted=0)
            return 1
        if not prior or not prior["ready"]:
            meta["ready"] = True
            db.put("adoption", meta)
        report(
            **summary,
            verified=verdict["verified"],
            adopted=0 if prior and prior["ready"] else len(rows),
            already_managed=bool(prior and prior["ready"]),
            project=project,
            ids=[r["id"] for r in rows] if args.ids else [],
        )
        return 0
