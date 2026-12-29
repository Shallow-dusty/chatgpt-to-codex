"""Static transcription of ChatGPT layout blocks. Never interpret JSX or JS."""

import json
import re

ROOT = re.compile(
    r"(?m)^(?:<(box|card|grid|row|list|table|svg)(?=[ >])|\{@body\s|<MapWidgetV2\s)"
)
DESTINATION = re.compile(r"\]\(<[^<>\n\r]+>\)")
OPEN = re.compile(r"<(/?)([a-zA-Z][\w-]*)\b")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
WRITING = re.compile(r'<WritingBlock\b[^<>]*\bid="\d+"[^<>]*>|</WritingBlock>')
DIRECTIVE = re.compile(r"(?m)^:::writing\{([^\n}]*)\}\n(.*?)^:::[ \t]*$", re.DOTALL)


def balanced(s, i):
    depth = 0
    quote = None
    while i < len(s):
        c = s[i]
        i += 1
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def tag_end(s, i):
    while i < len(s):
        if s[i] == ">":
            return i + 1
        if s[i] == "{":
            i = balanced(s, i)
            if not i:
                return None
        elif s[i] == '"':
            m = STRING.match(s, i)
            if not m:
                return None
            i = m.end()
        else:
            i += 1
    return None


def literal(s):
    try:
        return json.loads(s)
    except (ValueError, RecursionError):
        return None


def rows(expr):
    """Keep data from declarative lists without evaluating templates."""
    start = expr.find("[")
    if start < 0:
        return []
    data = expr[start : expr.rfind("]") + 1]
    values = literal(data)
    if not isinstance(values, list):
        return [
            v
            for x in STRING.findall(data)
            if isinstance(v := literal(x), str)
            and len(v) > 1
            and not v.startswith(("turn", "#"))
        ]
    result = []
    for v in values:
        if isinstance(v, dict):
            parts = [
                x
                for k, x in v.items()
                if k not in ("id", "ref", "icon", "color", "value")
                and isinstance(x, str)
            ]
        elif isinstance(v, list):
            parts = [str(x) for x in v if isinstance(x, (str, int, float))]
        else:
            parts = [v] if isinstance(v, str) else []
        if parts:
            result.append(" · ".join(parts))
    return result


def static_block(s, m):
    root = m[1]
    i = m.start()
    depth = 0
    out = []
    if s.startswith("{@body", i):
        end = balanced(s, i)
        if not end:
            return None
        expr = s[i:end]
        if re.match(r"\{@body\s+const\s+\w+\s*=\s*\[", expr):
            out = rows(expr)
        return end, out
    if root == "svg" and (
        "xmlns=" in s[i : s.find(">", i)] or "class=" in s[i : s.find(">", i)]
    ):
        return None
    while i < len(s):
        if s[i] == "{":
            end = balanced(s, i)
            if end is None:
                return None
            expr = s[i:end]
            if expr.startswith("{#each [") or re.match(
                r"\{@body\s+const\s+\w+\s*=\s*\[", expr
            ):
                out.extend(rows(expr))
            elif "?" in expr and not expr.startswith("{@"):
                out.extend(
                    v
                    for x in STRING.findall(expr)
                    if isinstance(v := literal(x), str)
                    and len(v) > 5
                    and not v.startswith("#")
                )
            i = end
        elif tag := OPEN.match(s, i):
            end = tag_end(s, tag.end())
            if not end:
                return None
            raw = s[i:end]
            close, name = tag.groups()
            if (
                i == m.start()
                and not re.search(
                    r"\b(?:gap|align|columns|border|padding|radius|viewBox|points|justify|width|variant|size)\b",
                    raw,
                )
                and name not in ("card", "list")
                and not (name == "table" and s[end:].lstrip().startswith("<table-row>"))
            ):
                return None
            if name == root:
                depth += -1 if close else int(not raw.endswith("/>"))
            if name in (
                "Cite",
                "FileCite",
                "Entity",
                "Link",
                "AsyncImage",
                "MemoryCite",
                "SuggestAutomation",
            ) and raw.endswith("/>"):
                out.append(raw)
            if name in ("MapWidgetV2", "segmented-control"):
                out.extend(rows(raw))
            if name == "math" and (
                value := re.search(r'\bvalue=("(?:[^"\\]|\\.)*")', raw)
            ):
                out.append("$" + (literal(value[1]) or value[1][1:-1]) + "$")
            i = end
            if depth == 0:
                return i, out
        else:
            end = i + 1
            # Keep Markdown destinations intact inside a card. In particular,
            # </absolute/path> is an image target, not a closing layout tag.
            while end < len(s) and s[end] not in "<{":
                link = DESTINATION.match(s, end) if s[end] == "]" else None
                end = link.end() if link else end + 1
            out.extend(x.strip() for x in s[i:end].splitlines() if x.strip())
            i = end
    return None


def render_widgets(text, counts):
    def writing(m):
        fields = re.findall(r'(?:subject|recipient|title)="([^"]+)"', m[1])
        return "\n".join(fields + [m[2].rstrip("\n")])

    text = DIRECTIVE.sub(writing, text)
    text = WRITING.sub("", text)
    pos = 0
    result = []
    for match in ROOT.finditer(text):
        if match.start() < pos:
            continue
        block = static_block(text, match)
        if not block:
            continue
        end, lines = block
        result.append(text[pos : match.start()])
        if lines:
            result.append("\n".join("> " + line for line in lines))
        elif match[1]:
            result.append("〔原图表或交互组件〕")
        counts["static_blocks"] += 1
        pos = end
    rendered = "".join(result) + text[pos:]
    rendered = re.sub(
        r'<(text|badge|caption) (?:color|weight|size|textAlign)="[^"<>]+"[^<>]*>([^\n]*?)</\1>',
        r"\2",
        rendered,
    )
    rendered = re.sub(r"<(caption|badge)>([^\n]*?)</\1>", r"\2", rendered)
    rendered = re.sub(r"(?m)^<divider/>$", "", rendered)
    return re.sub(r'<icon name="[^"<>]+"[^<>]* inline/>', "", rendered)
