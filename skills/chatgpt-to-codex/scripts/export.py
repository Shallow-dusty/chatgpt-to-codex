"""Read exports as data. Never evaluate archive content or open paths supplied by messages."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from media import image_type
from platform_support import is_link
from references import label, residuals, sandbox_urls
from references import render as render_references

MIB = 1024**2
CHAT = re.compile(r"conversations(?:[-_]\d+)?\.json$")
MAX_JSON = 256 * MIB


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def sha(path):
    with path.open("rb") as f:
        return stream(f)[0]


def stream(src, dest=None, limit=4 * 1024 * MIB):
    h = hashlib.sha256()
    n = 0
    while chunk := src.read(MIB):
        n += len(chunk)
        if n > limit:
            raise ValueError("file exceeds size limit")
        if dest:
            dest.write(chunk)
        h.update(chunk)
    return h.hexdigest(), n


def safe(name):
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or any(
            s in ("", ".", "..")
            or ":" in s
            or "\x00" in s
            or (os.name == "nt" and os.path.isreserved(s))
            for s in name.split("/")
        )
    ):
        raise ValueError("unsafe archive path")
    return name


def child(root, name):
    path = root
    for part in safe(name).split("/"):
        path = path / part
        if is_link(path):
            raise ValueError("refusing symbolic link")
    return path


def publish(path, write, expected=None):
    """Publish without replacing existing files, including on interrupted retries."""
    if is_link(path):
        raise ValueError("refusing symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if expected and path.is_file() and sha(path) == expected:
            return
        raise ValueError("destination conflict: " + path.name)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(tmp.name)
    try:
        with tmp:
            write(tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        if expected and sha(temp) != expected:
            raise ValueError("bytes changed during copy")
        if os.name == "nt":
            # Windows rename never overwrites, even on filesystems without hard links.
            temp.rename(path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, body):
    data = body.encode()
    publish(path, lambda f, data=data: f.write(data), hashlib.sha256(data).hexdigest())


class Archive:
    """Directory, single JSON, or bounded ZIP. Index only the selected export root."""

    def __init__(self, src, stack):
        self.zip = None
        if isinstance(src, Path) and src.is_file() and src.suffix.lower() == ".json":
            self.sizes = {"conversations.json": src.stat().st_size}
            self.single = src
        elif isinstance(src, Path) and src.is_dir():
            self.root = src
            self.sizes = {}
            pending = [src]
            while pending:
                for f in pending.pop().iterdir():
                    if is_link(f):
                        raise ValueError("link or junction in source")
                    if f.is_dir():
                        pending.append(f)
                    elif f.is_file():
                        self.sizes[safe(f.relative_to(src).as_posix())] = (
                            f.stat().st_size
                        )
        else:
            z = self.zip = stack.enter_context(zipfile.ZipFile(src))
            if len(z.infolist()) > 50000:
                raise ValueError("too many entries")
            entries = {}
            for i in z.infolist():
                name = safe(i.filename.rstrip("/"))
                if (i.external_attr >> 16) & 0o170000 == 0o120000 or i.flag_bits & 1:
                    raise ValueError("symlink or encrypted ZIP member")
                if i.is_dir():
                    continue
                if name in entries:
                    raise ValueError("duplicate ZIP path")
                entries[name] = i.file_size
            roots = {
                str(PurePosixPath(n).parent)
                for n in entries
                if CHAT.fullmatch(PurePosixPath(n).name)
                and not n.startswith("__MACOSX/")
            }
            if len(roots) != 1:
                raise ValueError("expected one ChatGPT export root")
            root = roots.pop()
            self.prefix = "" if root == "." else root + "/"
            self.sizes = {
                n[len(self.prefix) :]: s
                for n, s in entries.items()
                if n.startswith(self.prefix)
            }
        if sum(self.sizes.values()) > 16 * 1024 * MIB or len(self.sizes) > 50000:
            raise ValueError("archive exceeds limits")
        self.chats = sorted(n for n in self.sizes if CHAT.fullmatch(n))
        if not self.chats:
            raise ValueError("no conversations.json or numbered shards")
        self.used = 0
        for item in self.read("export_manifest.json", {}).get("export_files", []):
            if self.sizes.get(safe(item["path"])) != item["size_bytes"]:
                raise ValueError("manifest file absent or size mismatch")

    def open(self, n):
        if n not in self.sizes:
            raise ValueError("missing source member")
        if self.zip:
            return self.zip.open(self.prefix + n)
        path = self.single if hasattr(self, "single") else child(self.root, n)
        return path.open("rb")

    def read(self, n, default=None):
        if n not in self.sizes:
            return default
        self.used += self.sizes[n]
        if self.sizes[n] > MAX_JSON or self.used > 1024 * MIB:
            raise ValueError("JSON input exceeds limits")
        with self.open(n) as f:
            return json.load(f)


def filename(name):
    name = unquote(name).replace("\\", "/").split("/")[-1]
    s = re.sub(
        r"[\x00-\x1f\x7f/:\\<>?*|#%()\[\]\u202a-\u202e\u2066-\u2069]", "_", name
    ).strip(" .")
    return (s if len(s.encode()) < 170 else s[:30] + "…" + s[-10:]) or "file"


def stamp(x):
    if isinstance(x, str):
        x = datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()
    x = float(x)
    if not math.isfinite(x) or not 0 < x < 4102444800:
        raise ValueError("invalid date")
    return x


def branch(c, leaf):
    d = c["mapping"]
    seen = set()
    chain = []
    while leaf is not None:
        if leaf in seen or leaf not in d:
            raise ValueError("broken parent chain")
        seen.add(leaf)
        node = d[leaf]
        if node.get("message"):
            chain.append(node["message"])
        leaf = node.get("parent")
    if not chain:
        raise ValueError("empty branch")
    return reversed(chain)


class Assets:
    def __init__(self, archive, counts, target=None):
        self.target = target
        self.files = {}
        self.lookup = {}
        self.images = set()
        self.generated = {}
        self.names = defaultdict(set)
        records = list(archive.read("library_files.json", []) or [])
        if not records:
            records = [
                {"file_id": n.removesuffix(".dat"), "file_name": v}
                for n, v in archive.read(
                    "conversation_asset_file_names.json", {}
                ).items()
            ]
        # Some personal exports put file-...-name.png next to the JSON and
        # omit the library table. Only accept uniquely identifiable members.
        known = {x.get("file_id") for x in records}
        extras = defaultdict(list)
        for member in getattr(archive, "sizes", {}):
            match = re.fullmatch(
                r"(file[-_][A-Za-z0-9]+)(?:[-_](.+)|(\.[a-zA-Z0-9]{2,5}))",
                PurePosixPath(member).name,
            )
            if match and match[1] not in known and not member.endswith(".dat"):
                extras[match[1]].append((member, match[2] or match[1] + match[3]))
        members = {}
        for fid, choices in extras.items():
            if len(choices) == 1:
                members[fid], name = choices[0]
                records.append({"file_id": fid, "file_name": name})
        for row in records:
            fid = row.get("file_id")
            if not fid:
                continue
            n = safe(members.get(fid, fid + ".dat"))
            if n not in archive.sizes:
                if row.get("state") == "ready":
                    raise ValueError("ready asset missing")
                counts["no_blob"] += 1
                continue
            if row.get("file_size_bytes") not in (None, archive.sizes[n]):
                raise ValueError("file size mismatch")
            if fid in self.files:
                raise ValueError("duplicate file ID")
            name = row.get("file_name") or fid
            with archive.open(n) as f:
                h, size = stream(f)
            with archive.open(n) as f:
                ext = image_type(f.read(16))
            if ext and not name.lower().endswith(
                (ext, ".jpeg" if ext == ".jpg" else ext)
            ):
                name += ext
            rel = "attachments/" + h[:20] + "-" + filename(name)
            if ext:
                self.images.add(rel)
            self.files[fid] = dict(path=rel, sha=h, size=size, member=n)
            lib = row.get("id")
            for key in [fid, lib.get("id") if isinstance(lib, dict) else lib]:
                if key:
                    self.lookup[key] = rel if self.lookup.get(key, rel) == rel else None
            self.names[name].add(rel)
            if row.get("file_name"):
                self.names[row["file_name"]].add(rel)
            counts["assets"] += 1

    def destination(self, rel):
        # Codex Desktop resolves local media from absolute workspace paths.
        return (self.target / rel).as_posix() if getattr(self, "target", None) else rel

    def render(self, m, counts):
        role = m["author"]["role"]
        con = m["content"]
        meta = m.get("metadata") or {}
        if meta.get("is_visually_hidden_from_conversation"):
            return
        # Only user-visible image outputs. Ignore raw text in tool records.
        generated = role == "tool" and (
            m["author"].get("name")
            in {"t2uay3k.sj1i4kz", "dalle.text2im", "image_gen.text2im"}
        )
        if generated:
            role = "assistant"
        if (
            role not in ("user", "assistant")
            or m.get("recipient") not in (None, "all")
            or m.get("channel") in ("analysis", "tool")
        ):
            return
        if con.get("content_type") not in ("text", "multimodal_text"):
            return
        text = []
        links = []
        missing = []
        audio = False
        for part in con.get("parts", []):
            if isinstance(part, str):
                if not generated:
                    text.append(part)
            elif isinstance(part, dict):
                kind = part.get("content_type", "")
                if kind == "audio_transcription":
                    text.append(part.get("text") or "")
                    counts["transcripts"] += 1
                elif kind == "image_asset_pointer":
                    key = part.get("asset_pointer", "").split("://")[-1]
                    if self.lookup.get(key):
                        links.append(self.lookup[key])
                    else:
                        missing.append(("生成图片 " if generated else "图片 ") + key)
                elif "audio" in kind:
                    audio = True
        attachments = meta.get("attachments") or []
        for a in attachments + (meta.get("content_references") or []):
            if not isinstance(a, dict):
                continue
            found = self.lookup.get(a.get("id")) or self.lookup.get(
                a.get("library_file_id")
            )
            if found:
                links.append(found)
            elif a in attachments:
                missing.append(a.get("name") or "附件")
        if generated and not links and not missing:
            return
        body = "\n".join(text)
        if role == "assistant" and not generated:
            body = render_references(
                body, meta, counts, media=self, attachments=links, missing=missing
            )
        for url in sandbox_urls(body) if role == "user" else []:
            name = unquote(url).rsplit("/", 1)[-1]
            choices = self.names.get(name, set())
            if len(choices) == 1:
                links.extend(choices)
            else:
                missing.append(name)
        if links:
            counts["linked"] += len(set(links))
            for p in dict.fromkeys(links):
                if "(<" + self.destination(p) + ">)" in body:
                    continue
                md = f"[{label(Path(p).name[21:])}](<{self.destination(p)}>)"
                if p in self.images:
                    body += "\n\n!" + md
                    counts["inline_images"] += 1
                else:
                    body += "\n\n本地附件　" + md
        if missing:
            counts["unresolved"] += len(set(missing))
            body += "\n\n〔未定位原件　" + "、".join(dict.fromkeys(missing)) + "〕"
        if not body.strip():
            if role == "assistant" and not audio:
                return
            body = "〔语音未附文字〕" if audio else "〔原记录无文字〕"
        return role, body


def convert(c, namespace, assets, group, counts):
    source = c.get("id") or c["conversation_id"]
    if not isinstance(source, str) or not source:
        raise ValueError("missing conversation ID")
    start = stamp(c["created_at"] if group else c["create_time"])
    end = stamp((c.get("last_action_at") if group else c.get("update_time")) or start)
    key = digest([namespace, source, "group" if group else "main"])
    title = (
        c.get("name" if group else "title") or "未命名对话"
    ).strip() or "未命名对话"
    alt = {}

    def path(leaf, stats):
        prev = start
        items = []
        for m in branch(c, leaf):
            msg = assets.render(m, stats)
            if msg:
                prev = max(prev, stamp(m.get("create_time") or prev))
                items.append([prev, *msg])
        return items

    if group:
        rows = []
        for m in sorted(reversed(c["messages"]), key=lambda m: stamp(m["created_at"])):
            role = m["role"]
            if role not in ("user", "assistant"):
                raise ValueError("unsupported group role")
            x = m.get("text") or ""
            if role == "assistant":
                x = render_references(x, m.get("metadata") or {}, counts)
            if m.get("attachments"):
                x += (
                    "\n〔群聊附件引用　"
                    + ", ".join(str(a.get("target_id")) for a in m["attachments"])
                    + "〕"
                )
            rows.append([stamp(m["created_at"]), role, x or "〔原记录无文字〕"])
        title += "（群聊原始记录）"
    else:
        rows = path(c["current_node"], counts)
        d = c["mapping"]
        # Validate disconnected subgraphs too, including cycles with no leaf.
        checked = set()
        for node in d:
            trace = set()
            while node is not None and node not in checked:
                if node in trace or node not in d:
                    raise ValueError("broken parent chain")
                trace.add(node)
                node = d[node].get("parent")
            checked.update(trace)
        for leaf in sorted(
            d.keys() - {v.get("parent") for v in d.values()} - {c["current_node"]}
        ):
            alt[digest(leaf)] = path(leaf, Counter())
    if not rows or rows[0][1] != "user":
        raise ValueError("no leading user message")
    return dict(
        key=key,
        source=source,
        title=title,
        start=start,
        end=max(end, start),
        rows=rows,
        fingerprint=digest(rows),
        alternates=alt,
        archived=bool(c.get("is_archived")),
        group=group,
    )


class Export:
    def __init__(self, src, nested, stack, target=None):
        self.target = target
        self.assets = []
        self.sources = {}
        self.records = {}
        self.counts = Counter()
        self.files = {}
        self.errors = []
        self.warnings = []
        self.generated = {}
        self.stack = stack
        self.scan(Archive(src, stack), nested)
        self.counts.update(
            threads=len(self.records),
            messages=sum(len(r["rows"]) for r in self.records.values()),
            turns=sum(m[1] == "user" for r in self.records.values() for m in r["rows"]),
            branches=sum(len(r["alternates"]) for r in self.records.values()),
            invalid=len(self.errors),
        )
        self.token = digest(
            [
                [
                    (
                        k,
                        r["fingerprint"],
                        r["title"],
                        digest(r["alternates"]),
                        r["archived"],
                        r["source_project"],
                        r["end"],
                    )
                    for k, r in sorted(self.records.items())
                ],
                sorted((n, v[1]["sha"]) for n, v in self.files.items()),
                self.assets,
                sorted(self.sources),
                sorted(self.generated),
                self.counts,
                self.warnings,
                self.errors,
            ]
        )

    def scan(self, a, nested):
        self.counts["exports"] += 1
        meta = a.read("metadata.json", {})
        user = a.read("user.json", {})
        ns = digest(
            [
                user.get("id") or meta.get("email") or "anonymous",
                meta.get("workspaceId"),
            ]
        )
        projects = {
            cid: p.get("name")
            for p in meta.get("projects", [])
            for cid in p.get("conversation_ids", [])
        }
        assets = Assets(a, self.counts, self.target)
        self.assets.extend(
            dict(namespace=ns, id=fid, **info) for fid, info in assets.files.items()
        )
        for file in assets.files.values():
            self.files[file["path"]] = (a, file)

        def add(c, group=False):
            try:
                stats = Counter()
                r = convert(c, ns, assets, group, stats)
                r["namespace"] = ns
                r["source_project"] = projects.get(r["source"]) or c.get(
                    "conversation_template_id"
                )
                old = self.records.get(r["key"])
                if old:
                    if old != r:
                        raise ValueError("conflicting duplicate")
                    self.counts["duplicates"] += 1
                else:
                    self.records[r["key"]] = r
                    self.counts.update(stats)
                    for route, rows in [("main", r["rows"]), *r["alternates"].items()]:
                        for i, (_, role, body) in enumerate(rows, 1):
                            count = residuals(body) if role == "assistant" else 0
                            if count:
                                self.counts["residual_markers"] += count
                                self.warnings.append(
                                    dict(
                                        record=r["key"][:12],
                                        branch=route[:12],
                                        message=i,
                                        kind="residual",
                                        count=count,
                                    )
                                )
                    for field in (
                        "unresolved",
                        "web_refs_unmapped",
                        "file_citations_unmapped",
                        "svg_fallback",
                    ):
                        if stats[field]:
                            self.warnings.append(
                                dict(
                                    record=r["key"][:12], kind=field, count=stats[field]
                                )
                            )
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
            ) as e:
                self.errors.append(
                    {
                        "key": digest(c.get("id") if isinstance(c, dict) else None),
                        "error": str(e)[:90],
                    }
                )

        # A single shared copy per source, never one complete export per thread.
        # Nested ZIPs are already present as attachments.
        if self.counts["exports"] == 1:
            for n in a.chats + [
                "group_chats.json",
                "library_files.json",
                "conversation_asset_file_names.json",
                "export_manifest.json",
            ]:
                if n in a.sizes:
                    with a.open(n) as f:
                        h, _ = stream(f, limit=MAX_JSON)
                    self.sources["source/" + h + "/" + n] = (a, dict(sha=h, member=n))
        for n in a.chats:
            data = a.read(n)
            for c in data if isinstance(data, list) else [data]:
                add(c)
        for c in a.read("group_chats.json", {}).get("chats", []):
            add(c, True)
        self.generated.update(assets.generated)
        for name, paths in sorted(assets.names.items()):
            if not re.match(r"^chatgpt[-_]export.*\.zip$", name, re.IGNORECASE):
                continue
            for rel in sorted(paths):
                self.counts["nested_candidates"] += 1
                if nested:
                    sub = self.stack.enter_context(tempfile.TemporaryFile())
                    with a.open(self.files[rel][1]["member"]) as f:
                        stream(f, sub, 1024 * MIB)
                    sub.seek(0)
                    self.scan(Archive(sub, self.stack), False)

    def materialize(self, root):
        for path, data in self.generated.items():
            publish(
                child(root, path),
                lambda f, data=data: f.write(data),
                hashlib.sha256(data).hexdigest(),
            )
        for name, (a, info) in (self.files | self.sources).items():
            with a.open(info["member"]) as f:
                publish(child(root, name), lambda out: stream(f, out), info["sha"])
