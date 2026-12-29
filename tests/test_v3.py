"""End-to-end release checks. No login, external services or private fixtures."""

from __future__ import annotations

import json
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
import test_restore as fixtures
from codex import Client, local_path
from media import clean_svg, resolve_links
from references import render, residuals

CITE = '<Cite ref="turn42search4"/>'


class Markup(unittest.TestCase):
    def test_mixed_indentation(self):
        raw = (
            "<card gap={2}>\n    <text>First</text>\n</card>\n\n    "
            + CITE
            + "\n\n`"
            + CITE
            + "`\n"
            + CITE
        )
        result = render(raw, {}, Counter())
        self.assertIn("> First", result)
        self.assertEqual(result.count(CITE), 2)
        self.assertEqual(residuals(result), 0)
        self.assertEqual(residuals("a " + CITE), 2)

    def test_currency_math_and_fence(self):
        raw = (
            r"Price $12 and \(x^2\). "
            + r"`\(y\)`"
            + "\n~~~\n"
            + r"\[z\]"
            + "\n~~~\n"
            + r"\[a+b\]"
        )
        result = render(raw, {}, Counter())
        self.assertIn(r"Price \$12 and $x^2$.", result)
        self.assertIn(r"`\(y\)`", result)
        self.assertIn(r"\[z\]", result)
        self.assertIn("$$\na+b\n$$", result)
        self.assertEqual(render(result, {}, Counter()), result)

    def test_safe_svg(self):
        data = clean_svg(
            '<svg viewBox="0 0 40 40" onload="oops"><circle cx="20" cy="20" r="10" fill="url(https://example.net)"/></svg>'
        )
        self.assertIn(b"circle", data)
        self.assertNotIn(b"onload", data)
        self.assertNotIn(b"example.net", data)
        self.assertIsNone(clean_svg("<svg><script>bad()</script></svg>"))
        self.assertIsNone(clean_svg('<svg><image href="https://example.net"/></svg>'))

    def test_attachment_names(self):
        name = "a (2).jpg"
        paths = {name: {"one", "two"}}
        raw = "![a [b]](<sandbox:/mnt/data/a (2).jpg>)"
        missing = []
        self.assertEqual(
            resolve_links(raw, paths, {"two"}, ["two"], missing, Counter()),
            "![a [b]](<two>)",
        )
        self.assertEqual(
            resolve_links(
                "[link](sandbox:/mnt/data/a%20(2).jpg)",
                paths,
                set(),
                [],
                missing,
                Counter(),
            ),
            "link",
        )
        self.assertEqual(missing, [name])

    def test_file_ref_name_and_line_range(self):
        raw = '<FileCite ref="turn3file2" line_range_start={4} line_range_end={9}/>'
        meta = {
            "content_references": [
                {"type": "file", "name": "sample.pdf", "refs": ["turn3file2"]}
            ]
        }
        self.assertIn("sample.pdf，第 4–9 行", render(raw, meta, Counter()))


class Managed(unittest.TestCase):
    setUp = fixtures.Cases.setUp
    runcli = fixtures.Cases.runcli
    apply = fixtures.Cases.apply

    def save(self, items):
        self.source.write_text(json.dumps(items), encoding="utf-8")

    def manifest(self):
        return json.loads((self.root / "manifest.json").read_bytes())

    def preview(self):
        return self.runcli("plan", "--source", str(self.source), "--sync")

    def sync(self, code=0):
        plan = self.preview()
        return self.runcli(
            "apply",
            "--sync",
            "--source",
            str(self.source),
            "--expect",
            plan["plan"],
            code=code,
        )

    def changed(self):
        value = fixtures.sample()
        value["mapping"]["y"]["message"]["content"]["parts"] = ["Fresh reply. " + CITE]
        self.save([value])

    def test_generated_media_and_reports(self):
        value = fixtures.sample()
        value["mapping"]["y"]["message"]["content"]["parts"] = [
            '<svg viewBox="0 0 4 4"><path d="M0 0 L3 3"/></svg>\n' + CITE
        ]
        self.save([value])
        self.assertEqual(self.apply()["verified"], 1)
        path = next((self.root / "attachments").glob("*-diagram.svg"))
        report = json.loads(next((self.root / "reports").glob("*.json")).read_bytes())
        self.assertEqual(report["summary"]["web_refs_unmapped"], 1)
        self.assertNotIn("Fresh reply", str(report))
        path.write_bytes(b"changed")
        self.assertEqual(self.runcli("verify", code=1)["bad_files"], 1)

    def test_svg_in_nested_card_preserves_destination(self):
        value = fixtures.sample()
        self.root = self.base / "project with spaces"
        value["mapping"]["y"]["message"]["content"]["parts"] = [
            "<card gap={1}>\n  <box gap={1}>\n"
            '    <svg width="40" height="10"><rect width="20" height="8"/></svg>\n'
            "  </box>\n</card>"
        ]
        self.save([value])
        self.assertEqual(self.apply()["verified"], 1)
        path = next((self.root / "attachments").glob("*-diagram.svg"))
        body = (self.root / self.manifest()[0]["folder"] / "main.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn(f"![图示](<{path.as_posix()}>)", body)
        self.assertNotIn("<card", body)

    def test_strict_and_inspection(self):
        value = fixtures.sample()
        value["mapping"]["y"]["message"]["content"]["parts"] = [
            "<card gap={3}>unfinished"
        ]
        self.save([value])
        with self.assertRaisesRegex(ValueError, "residual"):
            self.runcli("plan", "--strict", "--source", str(self.source))
        self.apply()
        result = self.runcli("inspect", code=1)
        self.assertEqual(result["findings"][0]["residual"], 1)
        self.assertEqual(result["desktop"], "pending_visual_check")

    def test_sync_rollback(self):
        self.save([fixtures.sample(), fixtures.sample("second")])
        first = self.apply()
        prior = {r["source"]: r for r in self.manifest()}
        self.changed()
        plan = self.preview()
        self.assertEqual(plan["changes"], {"update": 1, "absent_preserved": 1})
        self.assertTrue(plan["differences"][0]["body_changed"])
        second = self.sync()
        self.assertEqual(second["operations"], {"updated": 1})
        self.assertEqual(second["verified"], 2)
        active = {r["source"]: r for r in self.manifest()}
        self.assertNotEqual(active["first"]["id"], prior["first"]["id"])
        self.assertEqual(active["second"], prior["second"])
        self.assertEqual(self.sync()["operations"], {"skipped": 1})
        self.assertEqual(
            self.runcli("rollback", "--batch", second["batch"])["restorable"], 1
        )
        self.assertEqual(
            self.runcli("rollback", "--batch", second["batch"], "--execute")[
                "restored"
            ],
            1,
        )
        self.assertEqual({r["source"]: r for r in self.manifest()}, prior)
        self.assertEqual(self.runcli("verify")["verified"], 2)
        self.assertEqual(
            self.runcli("rollback", "--batch", first["batch"])["eligible"], 2
        )

    def test_protect_edited_session(self):
        self.apply()
        old = self.manifest()[0]
        p = self.home / local_path(old["id"], old["start"])
        with p.open("ab") as f:
            f.write(b"\n")
        self.changed()
        self.assertEqual(self.preview()["changes"]["protected"], 1)
        self.assertEqual(self.sync(1)["operations"], {"protected_target": 1})
        self.assertEqual(
            self.runcli("refresh", "--execute", "--thread", old["id"], code=1)[
                "protected"
            ],
            1,
        )
        self.assertEqual(self.manifest()[0], old)

    def test_refresh_interrupted(self):
        self.apply()
        row = self.manifest()[0]
        tid = row["id"]
        self.assertEqual(self.runcli("refresh", "--thread", tid)["eligible"], 1)
        orig = Client.call

        def crash(c, method, **params):
            result = orig(c, method, **params)
            if method == "thread/archive":
                raise InterruptedError
            return result

        with patch.object(Client, "call", crash), self.assertRaises(InterruptedError):
            self.runcli("refresh", "--execute", "--thread", tid)
        self.assertEqual(self.runcli("recover")["pending"], 1)
        self.assertEqual(self.runcli("recover", "--execute")["recovered"], 1)
        self.assertEqual(self.runcli("verify")["verified"], 1)
        self.assertEqual(self.manifest()[0], row)
        self.assertEqual(
            self.runcli("refresh", "--execute", "--thread", tid)["reopened"], 1
        )

    def test_sync_interruption(self):
        self.apply()
        self.changed()
        orig = Client.call

        def crash(c, method, **params):
            result = orig(c, method, **params)
            if method == "thread/archive":
                raise InterruptedError
            return result

        with patch.object(Client, "call", crash), self.assertRaises(InterruptedError):
            self.sync()
        self.assertEqual(self.runcli("recover", "--execute")["recovered"], 1)
        self.assertEqual(self.sync()["operations"], {"skipped": 1})
        self.assertEqual(self.runcli("verify")["verified"], 1)
        self.assertEqual(len(list(self.home.glob("sessions/**/*.jsonl"))), 1)
        self.assertEqual(len(list(self.home.glob("archived_sessions/*.jsonl"))), 1)

    def test_draft_before_switch(self):
        self.apply()
        self.changed()
        with (
            patch("revisions.switch", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            self.sync()
        self.assertEqual(self.runcli("verify", code=1)["pending_drafts"], 1)
        self.save([fixtures.sample()])
        self.assertEqual(self.sync(code=1)["pending_drafts"], 1)
        self.assertEqual(self.runcli("recover", "--execute")["recovered"], 1)
        self.assertEqual(self.runcli("verify")["verified"], 1)

    def test_preview_protects_edited_copy(self):
        self.apply()
        before = self.manifest()[0]
        self.changed()
        token = self.preview()["plan"]
        (self.root / before["folder"] / "main.txt").write_text("hand edited")
        self.assertEqual(self.preview()["changes"]["protected"], 1)
        with self.assertRaisesRegex(ValueError, "plan"):
            self.runcli(
                "apply", "--sync", "--source", str(self.source), "--expect", token
            )
        self.assertEqual(self.sync(1)["operations"], {"protected_target": 1})

    def test_alternate_only_sync_and_rollback(self):
        self.apply()
        before = self.manifest()
        data = fixtures.sample()
        data["mapping"]["alt"]["message"]["content"]["parts"] = ["changed branch only"]
        self.save([data])
        self.assertTrue(self.preview()["differences"][0]["branches_only"])
        new = self.sync()
        self.assertEqual(new["operations"], {"updated": 1})
        self.runcli("rollback", "--batch", new["batch"], "--execute")
        self.assertEqual(self.manifest(), before)

    def test_settings_suffix_and_edited_item(self):
        import hashlib

        from codex import original_or_settings

        p = self.base / "session.jsonl"
        body = b'{"type":"session_meta"}\n'
        checksum = hashlib.sha256(body).hexdigest()
        note = b'{"type":"event_msg","payload":{"type":"thread_settings_applied"}}\n'
        p.write_bytes(body + note + note)
        self.assertTrue(original_or_settings(p, checksum))
        p.write_bytes(body + note + b'{"type":"response_item"}\n')
        self.assertFalse(original_or_settings(p, checksum))
        p.write_bytes(b" " + body + note)
        self.assertFalse(original_or_settings(p, checksum))

    def test_scoped_display_repair(self):
        self.save([fixtures.sample(), fixtures.sample("other")])
        self.apply()
        before = {r["source"]: r["id"] for r in self.manifest()}
        tid = before["first"]
        args = ["--sync", "--source", str(self.source), "--repair-display", tid]
        plan = self.runcli("plan", *args)
        self.assertEqual(len(plan["differences"]), 1)
        original = Client.check

        def stale(client, row, *a, **kw):
            status = original(client, row, *a, **kw)
            return "display" if row["id"] == tid and status == "verified" else status

        with patch.object(Client, "check", stale):
            self.assertEqual(
                self.runcli("inspect", "--thread", tid, code=1)["findings"][0][
                    "status"
                ],
                "display",
            )
            result = self.runcli("apply", *args, "--expect", plan["plan"])
        self.assertEqual(result["operations"], {"updated": 1})
        after = {r["source"]: r["id"] for r in self.manifest()}
        self.assertEqual(before["other"], after["other"])
        self.assertNotEqual(tid, after["first"])
        self.assertEqual(
            self.runcli("rollback", "--batch", result["batch"], "--execute")[
                "restored"
            ],
            1,
        )
        with self.assertRaisesRegex(ValueError, "matching managed ID"):
            self.runcli("plan", *args[:-1], "no-such-thread")

    def test_long_windows_branch_paths_and_index(self):
        # The original folder/key/version/branch layout exceeded 260 chars.
        self.root = self.base / ("example-" + "x" * 54)
        data = fixtures.sample()
        data["mapping"]["extra"] = {
            "parent": "a",
            "message": {
                "author": {"role": "assistant"},
                "content": {"content_type": "text", "parts": ["EXTRA"]},
            },
        }
        self.save([data])
        self.assertEqual(self.apply()["verified"], 1)
        row = self.manifest()[0]
        page = (self.root / "index.html").read_text(encoding="utf-8")
        paths = [n for n in row["copies"] if not n.endswith("/main.txt")]
        self.assertEqual(len(paths), 2)
        self.assertEqual(len(row["branches"]), 2)
        self.assertTrue(all(len(key) == 64 for key in row["branches"]))
        for path in paths:
            self.assertIn(f'href="{path}"', page)
            self.assertTrue((self.root / path).is_file())
            if sys.platform == "win32":
                self.assertLess(
                    len(str(self.root / path).encode("utf-16-le")) // 2, 260
                )
        self.assertEqual(self.sync()["operations"], {"skipped": 1})
        self.assertEqual(self.manifest()[0], row)
        data["mapping"]["extra"]["message"]["content"]["parts"] = ["REVISED"]
        self.save([data])
        self.assertTrue(self.preview()["differences"][0]["branches_only"])
        updated = self.sync()
        self.assertEqual(updated["operations"], {"updated": 1})
        self.assertEqual(
            self.runcli("rollback", "--batch", updated["batch"], "--execute")[
                "restored"
            ],
            1,
        )
        self.assertEqual(self.manifest()[0], row)
        self.assertEqual(self.runcli("verify")["bad_files"], 0)
