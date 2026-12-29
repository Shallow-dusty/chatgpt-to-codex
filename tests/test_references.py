"""Offline examples of assistant text, with synthetic metadata only."""

import json
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
from export import Assets, convert
from references import render, sandbox_urls

MULTI = '<Cite refs={["turn12search4","turn12search8"]}/>'
SINGLE = '<Cite ref="turn12search4"/>'
URL = "https://news.example/page_(one)"


def item(n, url=URL):
    return {
        "url": url,
        "refs": [{"turn_index": 12, "ref_type": "search", "ref_index": n}],
    }


def meta(*refs):
    return {"content_references": list(refs)}


class References(unittest.TestCase):
    def test_exact_text_dedup_and_unrelated_metadata(self):
        token = "\ue200cite\ue202turn0search1\ue201"
        data = meta(
            {"matched_text": token, "items": [item(6), item(7)]},
            {"matched_text": "普通文本", "url": URL},
        )
        self.assertEqual(
            render("普通文本" + token, data, Counter()),
            "普通文本[news.example](<" + URL + ">)",
        )

    def test_multiref_order(self):
        data = meta({"items": [item(8, "https://two.example"), item(4)]})
        counts = Counter()
        result = render(MULTI, data, counts)
        self.assertLess(result.index(URL), result.index("two.example"))
        self.assertEqual(counts, {"web_citations": 1})

    def test_unordered_results_are_not_citations(self):
        counts = Counter()
        result = render(
            "结论。" + MULTI + "\n\n## 标题" + SINGLE,
            {"search_result_groups": [{"entries": [{"url": URL}]}]},
            counts,
        )
        self.assertTrue(result.startswith("结论。\n\n## 标题"))
        self.assertNotIn(URL, result)
        self.assertNotIn("turn", result)
        self.assertEqual(result.count("缺少来源"), 1)
        self.assertEqual(counts["web_refs_unmapped"], 3)

    def test_partial_ambiguous_and_unsafe(self):
        data = meta(
            {
                "items": [
                    item(4),
                    item(8, "javascript:alert(1)"),
                    item(8, "https://a.example"),
                    item(8, "https://b.example"),
                ]
            }
        )
        counts = Counter()
        result = render(MULTI, data, counts)
        self.assertEqual(result.count("https:"), 1)
        self.assertIn(URL, result)
        self.assertNotIn("javascript", result)
        self.assertEqual(counts["web_refs_unmapped"], 1)

    def test_widget_and_old_file_refs(self):
        file = "\ue200filecite\ue202turn0file1\ue202L2-L8\ue201"
        genui = '\ue200genui\ue202{"citation":{"ref":"turn12search4"}}\ue201'
        data = meta(
            {"type": "file", "name": "demo.pdf", "matched_text": file},
            {"fallback_items": [item(4)]},
        )
        s = render(file + genui, data, Counter())
        self.assertIn("demo.pdf，第 2–8 行", s)
        self.assertIn(URL, s)
        self.assertNotIn("turn", s)

    def test_new_file_and_entity(self):
        t = '<Entity value="R" category="tool"/><FileCite ref_id="turn0file0" line_range_start={1} line_range_end={4}/>'
        self.assertEqual(render(t, {}, Counter()), "R〔原文件，第 1–4 行〕")

    def test_code_and_user_content(self):
        code = '<CodeBlock language="py">x=1</CodeBlock>'
        for example in [
            "`" + code + "`",
            "``" + SINGLE + "``",
            "    " + SINGLE,
            "~~~~text\n" + MULTI + "\n~~~~",
            "````\n```xml\n" + MULTI + "\n```\n````",
            "```xml\n" + SINGLE,
        ]:
            self.assertEqual(render(example, {}, Counter()), example)
        self.assertEqual(render(code, {}, Counter()), "```py\nx=1\n```")
        self.assertEqual(
            sandbox_urls('```py\nprint("sandbox:/fake")\n```\n[ok](sandbox:/real)'),
            ["sandbox:/real"],
        )
        user = {
            "author": {"role": "user"},
            "content": {"content_type": "text", "parts": [MULTI]},
        }
        self.assertEqual(
            Assets.__new__(Assets).render(user, Counter()), ("user", MULTI)
        )

    def test_static_and_code_mix(self):
        s = '<card gap={2}>\n<title>统计</title>\n<box gap={1}>`a`</box>\n{#each ["甲","乙"] as p}<text>{p}</text>{/each}\n```py\nx=1\n```\n</card>'
        out = render(s, {}, Counter())
        for token in ("统计", "`a`", "甲", "乙", "> x=1", "> ```py"):
            self.assertIn(token, out)
        self.assertNotIn("each", out)
        self.assertNotIn("\x00", out)

    def test_untouched_markup_and_unknown_tags(self):
        for s in (
            "<table><tr><td>表格</td></tr></table>",
            "<BOS>示例<EOS>",
            "<card gap={3}>不完整",
            '<CustomProduct id="1"/>',
            "\ue000",
        ):
            self.assertEqual(render(s, {}, Counter()), s)

    def test_branch_and_group(self):
        def node(role, text, parent=None):
            return {
                "parent": parent,
                "message": {
                    "author": {"role": role},
                    "content": {"content_type": "text", "parts": [text]},
                    "metadata": meta({"items": [item(4)]}),
                },
            }

        tree = {
            "id": "id",
            "create_time": 1,
            "current_node": "a",
            "mapping": {
                "u": node("user", SINGLE),
                "a": node("assistant", SINGLE, "u"),
                "b": node("assistant", SINGLE, "u"),
            },
        }
        original = json.dumps(tree)
        counts = Counter()
        assets = Assets.__new__(Assets)
        assets.lookup = {}
        record = convert(tree, "ns", assets, False, counts)
        self.assertEqual(json.dumps(tree), original)
        self.assertEqual(record["rows"][0][2], SINGLE)
        self.assertIn(URL, record["rows"][1][2])
        self.assertEqual(next(iter(record["alternates"].values())), record["rows"])
        self.assertEqual(counts["web_citations"], 1)
        group = {
            "id": "id",
            "created_at": 1,
            "messages": [
                {"role": "assistant", "text": SINGLE, "created_at": 2},
                {"role": "user", "text": SINGLE, "created_at": 1},
            ],
        }
        rows = convert(group, "ns", None, True, Counter())["rows"]
        self.assertEqual(rows[0][2], SINGLE)
        self.assertNotIn("turn", rows[1][2])
