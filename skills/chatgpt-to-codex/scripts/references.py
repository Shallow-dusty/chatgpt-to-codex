"""Render exported assistant annotations using only message-local evidence."""

from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import urlsplit

from media import resolve_links, svg_images
from widgets import ROOT, literal, render_widgets, static_block

MARKER = re.compile(
    r"\ue202codex-file-citation\ue202[^\ue201]*\ue201|"
    r"\ue200[^\ue200\ue201]*\ue201|[\ue203\ue204\ue206]"
    r"|<(?:Cite|FileCite|Entity|AsyncImage|Link|MemoryCite|SuggestAutomation)\b"
    r'(?:[^"<>]|"(?:[^"\\]|\\.)*")*/>'
    r"|【\d+†[^【】\n]+】"
)
ATTR = re.compile(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|\{[^{}]*\})')
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[^\n]*$", re.MULTILINE)
CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)
BLOCK = re.compile(
    r'<CodeBlock language="([\w.+-]*)"(?: editable)?>(.*?)</CodeBlock>', re.DOTALL
)
TOKEN = re.compile(r"turn\d+[a-z_]+\d+|file[_-][\w-]+")


def objects(values):
    if isinstance(values, list):
        yield from (v for v in values if isinstance(v, dict))


def label(s):
    return re.sub(r"([\\\[\]*_`|<>])", r"\\\1", " ".join(s.split()))


def link(url, title=None):
    if not isinstance(url, str) or re.search(r"[\s<>\\\x00-\x1f\x7f]", url):
        return None
    try:
        u = urlsplit(url)
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username is not None
        ):
            return None
        host = u.hostname.removeprefix("www.")
    except ValueError:
        return None
    return f"[{label(title if isinstance(title, str) and title.strip() else host)}](<{url}>)"


def ref_id(ref):
    if isinstance(ref, str):
        return ref
    if isinstance(ref, dict):
        return "turn{}{}{}".format(
            ref.get("turn_index"), ref.get("ref_type"), ref.get("ref_index")
        )


START = re.compile(r"^ {0,3}(?:`{3,}|~{3,})|<CodeBlock |(?<!`)`+", re.MULTILINE)
INDENT = re.compile(r"(?m)^(?:    |\t)[^\n]+")
SANDBOX = re.compile(r"sandbox:[^\n)\x00]+")
WIDGETS = {
    "forecast": "天气",
    "finance": "金融行情",
    "sports": "赛事",
    "image_group": "图组",
    "map": "地图",
    "product_query": "商品",
    "schedule": "赛程",
    "standings": "排名",
    "weather": "天气",
}


def outside_code(text, edit):
    """Mask each literal once, from left to right. A card can enclose a fence."""
    spans = {}
    prefix = "\x00" * (1 + max(map(len, re.findall(r"\x00+", text)), default=0))

    def hold(value):
        key = prefix + str(len(spans)) + prefix
        spans[key] = value
        return key

    pos = 0
    parts = []
    while start := START.search(text, pos):
        i = start.start()
        parts.append(text[pos:i])
        if m := FENCE.match(text, i):
            fence = m[1]
            end = re.compile(
                r"^ {0,3}" + fence[0] + "{" + str(len(fence)) + r",}[ \t]*\r?$",
                re.MULTILINE,
            ).search(text, m.end())
            pos = end.end() if end else len(text)
            parts.append(hold(text[i:pos]))
        elif m := BLOCK.match(text, i):
            fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", m[2])), default=0))
            parts.append(hold(fence + m[1] + "\n" + m[2].strip("\n") + "\n" + fence))
            pos = m.end()
        elif m := CODE.match(text, i):
            parts.append(hold(m[0]))
            pos = m.end()
        else:
            parts.append(start[0])
            pos = start.end()
    parts.append(text[pos:])
    masked = "".join(parts)
    # Preserve four-space examples only outside actual layout spans, even
    # when the same reply mixes examples, widgets and nested fences.
    out = []
    start = 0
    for m in ROOT.finditer(masked):
        if m.start() < start:
            continue
        span = static_block(masked, m)
        if span:
            out.append(
                INDENT.sub(lambda line: hold(line[0]), masked[start : m.start()])
            )
            start_index = m.start()
            start = span[0]
            out.append(masked[start_index:start])
    out.append(INDENT.sub(lambda line: hold(line[0]), masked[start:]))
    masked = "".join(out)
    result = edit(masked)
    # Restore inner literals before substituting a masked indented line.
    if spans:
        key_pattern = re.compile(prefix + r"\d+" + prefix)

        def expand(value):
            def restore(m):
                span = spans.get(m[0], m[0])
                if value[max(0, m.start() - 2) : m.start()] == "> " and "\n" in span:
                    return span.replace("\n", "\n> ")
                return span

            return key_pattern.sub(restore, value)

        for key, value in spans.items():
            if prefix in value:
                spans[key] = expand(value)
        return expand(result)
    return result


def sandbox_urls(text):
    urls = []

    def collect(segment):
        urls.extend(SANDBOX.findall(segment))
        return segment

    if "sandbox:" in text:
        outside_code(text, collect)
    return urls


def render(text, meta, counts, *, media=None, attachments=(), missing=None):
    if not any(
        k in text
        for k in (
            "sandbox:",
            r"\(",
            r"\[",
            "<",
            "\ue200",
            "\ue202",
            "\ue203",
            "【",
            ":::writing",
            "{@body",
        )
    ):
        return text
    exact = defaultdict(dict)
    tokens = defaultdict(set)
    sources = {}
    filenames = defaultdict(set)
    for r in objects(meta.get("content_references")):
        matched = r.get("matched_text")
        if not isinstance(matched, str) or not MARKER.fullmatch(matched):
            matched = None
        if (
            r.get("type") == "file"
            and matched
            and isinstance(r.get("name"), str)
            and r["name"]
        ):
            exact[matched][None] = label(r["name"])
        if r.get("type") == "file" and isinstance(r.get("name"), str):
            refs = r.get("refs")
            for token in [r.get("id"), r.get("ref_id")] + (
                refs if isinstance(refs, list) else []
            ):
                if ref_id(token):
                    filenames[ref_id(token)].add(label(r["name"]))
        if r.get("type") == "sources_footnote":
            for item in objects(r.get("sources")):
                if md := link(item.get("url")):
                    sources[item["url"]] = md
        items = list(objects(r.get("items"))) or list(objects(r.get("fallback_items")))
        if isinstance(r.get("item"), dict):
            items.append(r["item"])
        if not items and r.get("url"):
            items = [r]
        for item in items:
            url = item.get("url")
            if not (md := link(url)):
                continue
            if matched:
                exact[matched][url] = md
            ids = item.get("refs") or (r.get("refs") if len(items) == 1 else [])
            for ref in ids if isinstance(ids, list) else []:
                tokens[ref_id(ref)].add(url)
    for group in objects(meta.get("search_result_groups")):
        for item in objects(group.get("entries")):
            ref = ref_id(item.get("ref_id"))
            if ref and link(item.get("url")):
                tokens[ref].add(item["url"])

    unmapped = 0

    def cite(raw, refs):
        nonlocal unmapped
        resolved = dict(exact.get(raw, {}))
        if not resolved:
            for token in refs:
                urls = tokens.get(token)
                if urls and len(urls) == 1:
                    url = next(iter(urls))
                    resolved[url] = link(url)
                else:
                    unmapped += 1
        if not resolved and not refs:
            unmapped += 1
        if resolved:
            counts["web_citations"] += 1
        return " · ".join(resolved.values())

    def replace(m):
        raw = m[0]
        if raw in ("\ue203", "\ue204", "\ue206"):
            return ""
        if raw.startswith("\ue202codex-file-citation"):
            file = literal(raw.split("\ue202", 2)[2][:-1])
            path = file.get("path") if isinstance(file, dict) else None
            return (
                "〔" + label(path.rsplit("/", 1)[-1]) + "〕"
                if isinstance(path, str)
                else "〔原文件〕"
            )
        if raw.startswith("【"):
            return cite(raw, []) if raw in exact else raw
        if raw.startswith("<"):
            kind = raw[1:-2].split()[0].lower()
            attrs = {
                k: literal(v[1:-1] if v.startswith("{") else v)
                for k, v in ATTR.findall(raw)
            }
            args = []
        else:
            kind, *args = raw[1:-1].split("\ue202")
            attrs = {}
        if kind == "genui" and args:
            widget = literal(args[0])
            if not isinstance(widget, dict):
                return "〔原交互组件〕"
            if "citation" in widget:
                kind = "cite"
            elif "suggest_automation" in widget:
                kind = "suggestautomation"
                attrs = widget["suggest_automation"]
                if not isinstance(attrs, dict):
                    return raw
            elif "ask_user_input" in widget and isinstance(
                widget["ask_user_input"], dict
            ):
                return "\n".join(
                    str(q.get("question", ""))
                    + "　"
                    + (
                        " / ".join(map(str, q["options"]))
                        if isinstance(q.get("options"), list)
                        else ""
                    )
                    for q in objects(widget["ask_user_input"].get("questions"))
                )
            else:
                return "〔原交互组件〕"
        if kind == "navlist":
            title = args[0] if args and not TOKEN.fullmatch(args[0]) else ""
            return title + " " + cite(raw, TOKEN.findall(raw))
        if kind == "cite":
            refs = TOKEN.findall(raw)
            if (
                raw.startswith("<")
                and not refs
                and raw not in exact
                and not ({"ref", "refs"} & attrs.keys())
            ):
                return raw
            return cite(raw, refs)
        if kind == "filecite":
            name = exact.get(raw, {}).get(None)
            if not name:
                candidates = set().union(*(filenames[x] for x in TOKEN.findall(raw)))
                if len(candidates) == 1:
                    name = next(iter(candidates))
            if not name:
                counts["file_citations_unmapped"] += 1
            lines = re.search(r"\bL(\d+)-L(\d+)", raw)
            a, b = (
                lines.groups()
                if lines
                else (attrs.get("line_range_start"), attrs.get("line_range_end"))
            )
            suffix = f"，第 {a}–{b} 行" if str(a).isdigit() and str(b).isdigit() else ""
            return "〔" + (name or "原文件") + suffix + "〕"
        if kind in ("memcite", "memorycite"):
            return "〔原对话记忆〕"
        if kind == "entity":
            data = literal(args[0]) if args else None
            value = (
                data[1]
                if isinstance(data, list) and len(data) > 1
                else attrs.get("value")
            )
            return value if isinstance(value, str) else raw
        if kind in ("url", "link"):
            title, url = (
                args[:2] if len(args) >= 2 else (attrs.get("title"), attrs.get("url"))
            )
            return link(url, title) or (
                label(title) if isinstance(title, str) else "〔无效链接〕"
            )
        if kind in ("asyncimage", "suggestautomation"):
            value = attrs.get("query" if kind == "asyncimage" else "label")
            return (
                ("〔配图：" if kind == "asyncimage" else "〔建议：")
                + label(value)
                + "〕"
                if isinstance(value, str)
                else raw
            )
        if kind == "products" and args:
            data = literal(args[0])
            if isinstance(data, dict) and isinstance(data.get("selections"), list):
                return "、".join(
                    str(x[1])
                    for x in data["selections"]
                    if isinstance(x, list) and len(x) > 1
                )
        if kind in WIDGETS:
            return "〔原" + WIDGETS[kind] + "组件〕"
        return raw

    def editable(s):
        if media and "<svg" in s:
            s = svg_images(s, media.generated, counts, media.destination)
        s = render_widgets(s, counts)
        s = normalize_math(s, counts)
        if media and "sandbox:" in s:
            s = resolve_links(
                s,
                media.names,
                media.images,
                attachments,
                missing,
                counts,
                media.destination,
            )
        return MARKER.sub(replace, s)

    result = outside_code(text, editable)
    if unmapped:
        counts["web_refs_unmapped"] += unmapped
        note = "〔部分引用缺少来源链接〕"
        if sources:
            note += "\n\n原回答所列来源　" + " · ".join(sources.values())
        result = result.rstrip() + "\n\n" + note
    return result


MATH = re.compile(r"(?<!\\)\\\(([^\n\x00]+?)\\\)|(?<!\\)\\\[([^\x00]+?)\\\]")
RESIDUAL = re.compile(
    r"[\ue200-\ue206]|</?(?:Cite|MemoryCite|FileCite|Entity|AsyncImage|WritingBlock|CodeBlock|MapWidgetV2|SuggestAutomation|card|grid|box|row|grid-item)\b"
    r"|\bturn\d+(?:search|news|file|view|image|forecast|product|finance)\d+\b|:::writing\{|\{(?:#each|@body)\b"
)


def normalize_math(s, counts):
    if not MATH.search(s):
        return s
    # Leave existing dollar math intact. Only escape obvious standalone prices.
    s = re.sub(
        r"(?<![\w$\\])\$(?=\d+(?:[.,]\d+)*(?:[ \t]|[,，。]|$))", lambda m: r"\$", s
    )

    def convert(m):
        expr = (m[1] or m[2]).strip()
        if not expr or "$" in expr:
            return m[0]
        counts["formulas"] += 1
        if m[1]:
            return "$" + expr + "$"
        return "\n\n$$\n" + expr + "\n$$\n\n"

    return MATH.sub(convert, s)


def residuals(text):
    found = []

    def scan(segment):
        found.extend(RESIDUAL.finditer(segment))
        return segment

    # CodeBlock is an input widget, not a valid Markdown fence in the output.
    if RESIDUAL.search(text):
        outside_code(text.replace("<CodeBlock ", "<CodeBlock\t"), scan)
    return len(found)
