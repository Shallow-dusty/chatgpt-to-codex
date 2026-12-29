"""Local image discovery, safe SVG snapshots, and message-scoped sandbox links."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import unquote
from xml.etree import ElementTree as ET

# Only inert presentation primitives. No links, external resources, CSS, scripts or events.
NODES = set(
    "svg g path rect circle ellipse line polyline polygon text tspan title desc".split()
)
ATTRS = set(
    (
        "viewBox width height preserveAspectRatio x y x1 y1 x2 y2 cx cy r rx ry d points "
        "transform fill stroke stroke-width stroke-opacity stroke-linecap stroke-linejoin "
        "stroke-dasharray opacity fill-opacity fill-rule font-size font-weight font-family "
        "text-anchor dominant-baseline dx dy"
    ).split()
)
SVG = re.compile(r"<svg\b[^<>]*>.*?</svg>", re.DOTALL)
LINK = re.compile(
    r'(!?)\[((?:[^\[\]\\\n]|\\.|\[[^\[\]\n]*\])*)\]\(\s*(?:<(sandbox:[^<>\n]+)>|(sandbox:(?:[^\s()\\]|\\.|\([^()\n]*\))+))(?:\s+"[^"\n]*")?\s*\)'
)
URL = re.compile(r"sandbox:(?:[^\s()<>\x00\"']|\([^()\n]*\))+")


def clean_svg(raw):
    if len(raw) > 512000 or "<!" in raw or "<?" in raw:
        return
    try:
        tree = ET.fromstring(raw)
    except (ET.ParseError, ValueError):
        return
    pending = [(tree, 1)]
    while pending:
        node, depth = pending.pop()
        if depth > 48:
            return
        node.tag = node.tag.removeprefix("{http://www.w3.org/2000/svg}")
        if node.tag not in NODES:
            return
        pending.extend((ch, depth + 1) for ch in node)
        for key, v in list(node.attrib.items()):
            if key not in ATTRS or re.search(r"[^\w\s.,+#%()\-]|url\s*\(", v, re.I):
                del node.attrib[key]
    tree.set("xmlns", "http://www.w3.org/2000/svg")
    return ET.tostring(tree, encoding="utf-8")


def svg_images(text, generated, counts, destination=str):
    def image(m):
        data = clean_svg(m[0])
        if not data:
            counts["svg_fallback"] += 1
            # Let the static card parser keep the labels on dynamic diagrams.
            if "{" in m[0] and "xmlns=" not in m[0]:
                return m[0]
            return "〔原 SVG 无法安全预览，已保留在导出中〕"
        path = "attachments/" + hashlib.sha256(data).hexdigest()[:24] + "-diagram.svg"
        generated[path] = data
        counts["svg_images"] += 1
        return f"![图示](<{destination(path)}>)"

    return SVG.sub(image, text)


def image_type(head):
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return ""


def resolve_links(text, names, images, attached, missing, counts, destination=str):
    """Prefer the ID-backed attachment in this message to an archive-wide name."""

    def resolve(url):
        name = unquote(url).replace("\\(", "(").replace("\\)", ")").rsplit("/", 1)[-1]
        candidates = names.get(name, set())
        specific = candidates.intersection(attached)
        if len(specific) == 1:
            return next(iter(specific))
        if len(candidates) == 1:
            return next(iter(candidates))
        if name:
            missing.append(name)

    def replace(m):
        url = m[3] or m[4]
        path = resolve(url)
        name = m[2] or "附件"
        if not path:
            return name
        counts["inline_files"] += 1
        prefix = "!" if m[1] and path in images else ""
        return f"{prefix}[{name}](<{destination(path)}>)"

    result = LINK.sub(replace, text)

    def bare(m):
        path = resolve(m[0])
        if path:
            counts["inline_files"] += 1
            return f"[本地文件](<{destination(path)}>)"
        return "〔原文件〕"

    return URL.sub(bare, result)
