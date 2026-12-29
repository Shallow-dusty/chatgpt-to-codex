"""Exercise adoption against fresh, real App Server history in a private lab."""

import contextlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
import restore
import test_restore as fixtures
from codex import Client, encode, local_path, rollout
from export import Export, digest, sha
from platform_support import path_key


def md(rows):
    return (
        "# History\n\n"
        + "\n\n".join(
            f"## {'用户' if role == 'user' else '助手'}　2025-02-20 11:00:00\n\n{body}"
            for _, role, body in rows
        )
        + "\n"
    )


class Adoption(unittest.TestCase):
    setUp = fixtures.Cases.setUp
    runcli = fixtures.Cases.runcli

    def seed(self, values=None, adjust=None):
        self.src = self.base / "export"
        self.src.mkdir()
        self.source = self.src / "conversations.json"
        self.save(values or [fixtures.sample()])
        self.root.mkdir(mode=0o700)
        (self.root / ".gitignore").write_bytes(b"*\n")
        restore.lab_home(self.home, True)
        self.entries = []
        self.path = (
            self.home / "chatgpt-to-codex" / (digest(path_key(self.root)) + ".sqlite")
        )
        with contextlib.ExitStack() as stack, Client(self.home) as c:
            project = c.project(self.root, True)
            scope = restore.identity(self.home, False)
            exp = Export(self.src, False, stack, self.root)
            if adjust:
                adjust(exp)
            for num, rec in enumerate(exp.records.values(), 1):
                number = f"{num:03d}"
                row = restore.receipt(rec, None)
                payload = encode(
                    rollout(rec, row["id"], self.root, scope, restore.version())
                )
                live = self.home / local_path(row["id"], row["start"])
                live.parent.mkdir(parents=True, exist_ok=True)
                live.write_bytes(payload)
                c.register(row, self.root, project)
                self.live = live

                def write(name, data):
                    p = self.root / name
                    p.parent.mkdir(exist_ok=True)
                    p.write_bytes(data)

                write(f"Codex JSONL/{number}.jsonl", payload)
                write(f"记录/{number}.md", md(rec["rows"]).encode())
                alternate = f"分支/{number}-1.md"
                write(alternate, md(rec["alternates"][digest("alt")]).encode())
                self.entries.append(
                    dict(
                        id=row["id"],
                        source=rec["source"],
                        number=number,
                        title=rec["title"],
                        start=rec["start"],
                        messages=len(rec["rows"]),
                        branches=[dict(node="alt", path=alternate)],
                    )
                )
        self.original = self.root / "清单.json"
        self.original.write_bytes(json.dumps(self.entries).encode())
        self.initial = {
            p: sha(p)
            for top in [self.root, self.home / "sessions"]
            for p in top.rglob("*")
            if p.is_file()
        }

    def save(self, items):
        self.source.write_bytes(json.dumps(items).encode())

    def preview(self):
        return self.runcli("adopt", "--source", str(self.src))

    def adopt(self, plan=None):
        return self.runcli(
            "adopt",
            "--source",
            str(self.src),
            "--execute",
            "--expect",
            plan or self.preview()["plan"],
            "--ids",
        )

    def plan(self):
        return self.runcli("plan", "--sync", "--source", str(self.src))

    def sync(self, code=0):
        return self.runcli(
            "apply",
            "--sync",
            "--source",
            str(self.src),
            "--expect",
            self.plan()["plan"],
            "--ids",
            code=code,
        )

    def assert_intact(self):
        self.assertTrue(
            all(p.is_file() and sha(p) == h for p, h in self.initial.items())
        )

    def test_preview_idempotence_and_protected_baseline(self):
        self.seed()
        p = self.preview()
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root / ".chatgpt-restore").exists())
        with self.assertRaisesRegex(ValueError, "preview again"):
            self.adopt("invalid")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.adopt(p["plan"])["adopted"], 1)
        self.assertEqual(self.adopt()["adopted"], 0)
        self.assertEqual(self.plan()["changes"], {"same": 1, "absent_preserved": 0})
        self.assertEqual(self.sync()["operations"], {"skipped": 1})
        self.assertFalse((self.root / "records").exists())
        self.assertFalse((self.root / "source").exists())
        self.assertEqual(self.runcli("verify", "--ids")["ids"], [self.entries[0]["id"]])
        self.assertEqual(
            self.runcli("rollback", "--batch", "adopt", "--execute", code=1).get(
                "removed", 0
            ),
            0,
        )
        self.assertIn(
            "分支/001-1.md", (self.root / "index.html").read_text(encoding="utf-8")
        )
        self.assert_intact()

    def test_append_new_absent_undo(self):
        self.seed([fixtures.sample(), fixtures.sample("absent")])
        self.adopt()
        item = fixtures.sample()
        for i, role, parent in [("u2", "user", "y"), ("a2", "assistant", "u2")]:
            item["mapping"][i] = dict(
                parent=parent,
                message=dict(
                    author=dict(role=role),
                    content=dict(content_type="text", parts=[i]),
                    create_time=1740000099,
                ),
            )
        item["current_node"] = "a2"
        self.save([item, fixtures.sample("new")])
        p = self.plan()
        self.assertEqual(p["changes"], {"update": 1, "absent_preserved": 1, "new": 1})
        self.assertEqual(p["differences"][0]["after"], 6)
        a = self.sync()
        self.assertEqual(a["operations"], {"updated": 1, "created": 1})
        self.assertEqual(self.sync()["operations"], {"skipped": 2})
        b = self.runcli("rollback", "--batch", a["batch"], "--execute")
        self.assertEqual((b["restored"], b["removed"]), (1, 1))
        self.assertEqual(
            set(self.runcli("verify", "--ids")["ids"]), {m["id"] for m in self.entries}
        )
        self.assert_intact()

    def test_abort_on_incomplete_or_duplicate_mapping(self):
        self.seed([fixtures.sample(), fixtures.sample("second")])
        for field in ("number", "source", "id"):
            bad = [dict(x) for x in self.entries]
            bad[1][field] = bad[0][field]
            self.original.write_bytes(json.dumps(bad).encode())
            with self.assertRaisesRegex(ValueError, "duplicate"):
                self.preview()
        self.original.write_bytes(json.dumps(self.entries).encode())
        self.save([fixtures.sample()])
        with self.assertRaisesRegex(ValueError, "full export"):
            self.preview()
        self.assertFalse(self.path.exists())

    def test_protect_after_adoption_and_no_foreign_import(self):
        self.seed()
        self.adopt()
        with self.live.open("ab") as f:
            f.write(b"\n")
        self.assertEqual(self.plan()["changes"]["protected"], 1)
        self.assertEqual(self.sync(code=1)["operations"], {"protected_changed": 1})
        (self.src / "user.json").write_bytes(b'{"id":"other"}')
        with self.assertRaisesRegex(ValueError, "account"):
            self.plan()

    def test_edited_or_untrusted_inputs(self):
        self.seed()
        for name in ("记录/001.md", "分支/001-1.md", "Codex JSONL/001.jsonl"):
            p = self.root / name
            orig = p.read_bytes()
            p.write_bytes(orig + b"edit")
            with self.assertRaises(ValueError):
                self.preview()
            p.write_bytes(orig)
        (self.root / "index.html").write_bytes(b"personal file")
        with self.assertRaisesRegex(ValueError, "already contains"):
            self.preview()
        self.assertFalse(self.path.exists())

    def test_interrupted_receipt_and_retry(self):
        self.seed()
        token = self.preview()["plan"]
        with (
            patch.object(restore, "index", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            self.adopt(token)
        self.assertTrue(self.path.is_file())
        with self.assertRaisesRegex(ValueError, "incomplete adoption"):
            self.plan()
        self.assertEqual(self.adopt(token)["adopted"], 1)
        self.assertEqual(self.sync()["verified"], 1)
        self.assert_intact()

    def test_legacy_attachment_decoration_persists(self):
        item = fixtures.sample()
        item["mapping"]["y"]["message"]["content"]["parts"] = ["study.pdf"]

        def extra(exp):
            f = self.src / "file_1.dat"
            f.write_bytes(b"study")
            (self.src / "library_files.json").write_bytes(
                b'[{"file_id":"file_1","file_name":"study.pdf"}]'
            )
            (self.root / "附件索引.json").write_bytes(b'[{"name":"study.pdf"}]')
            remote = "attachments/" + sha(f)[:20] + "-study.pdf"
            p = self.root / remote
            p.parent.mkdir()
            p.write_bytes(f.read_bytes())
            next(iter(exp.records.values()))["rows"][-1][2] += (
                "\n\n本地附件　[study.pdf](<" + p.as_posix() + ">)"
            )

        self.seed([item], extra)
        self.assertEqual(self.adopt()["linked_exceptions"], 1)
        self.assertEqual(self.sync()["operations"], {"skipped": 1})
        item["mapping"]["a"]["message"]["content"]["parts"] = ["new"]
        self.save([item])
        self.assertEqual(self.sync()["operations"], {"updated": 1})
        doc = next((self.root / "records").glob("*/*/main.txt"))
        self.assertIn("本地附件", doc.read_text(encoding="utf-8"))

    def test_changed_inventory_blocks_before_writing(self):
        self.seed()
        self.adopt()
        item = fixtures.sample()
        item["title"] = "Changed source title"
        self.save([item])
        token = self.plan()["plan"]
        self.original.write_bytes(self.original.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "shared file changed"):
            self.plan()
        with self.assertRaisesRegex(ValueError, "shared file changed"):
            self.runcli("apply", "--sync", "--source", str(self.src), "--expect", token)
        self.assertEqual(len(list(self.home.glob("sessions/**/*.jsonl"))), 1)
        self.assertFalse(any(self.home.glob("archived_sessions/*.jsonl")))

    def test_incorrect_attachment_path_protected(self):
        item = fixtures.sample()
        item["mapping"]["y"]["message"]["content"]["parts"] = ["read A.txt"]

        def extra(exp):
            for name in ("A", "B"):
                (self.src / f"file-{name}-{name}.txt").write_bytes(name.encode())
            (self.root / "附件索引.json").write_bytes(
                b'[{"name":"A.txt"},{"name":"B.txt"}]'
            )
            a = self.src / "file-B-B.txt"
            p = self.root / "attachments" / (sha(a)[:20] + "-B.txt")
            p.parent.mkdir()
            p.write_bytes(a.read_bytes())
            rec = next(iter(exp.records.values()))
            rec["rows"][-1][2] += "\n\n本地附件　[A.txt](<" + p.as_posix() + ">)"

        self.seed([item], extra)
        with self.assertRaisesRegex(ValueError, "name and digest"):
            self.preview()
        self.assertFalse(self.path.exists())

    def test_legacy_title_or_mapping_does_not_grant_authority(self):
        self.seed([fixtures.sample(), fixtures.sample("other")])
        # Same titles, different thread IDs. Swapping them must not work.
        items = [dict(x) for x in self.entries]
        items[0]["id"], items[1]["id"] = items[1]["id"], items[0]["id"]
        self.original.write_bytes(json.dumps(items).encode())
        with self.assertRaises(ValueError):
            self.preview()
        self.assertFalse(self.path.exists())

    def test_replayed_preview_rejects_changed_source(self):
        self.seed()
        plan = self.preview()
        item = fixtures.sample()
        item["mapping"]["y"]["message"]["content"]["parts"] = ["unexpected edit"]
        self.save([item])
        with self.assertRaisesRegex(ValueError, "source text mismatch"):
            self.adopt(plan["plan"])
        self.assertFalse(self.path.exists())
        self.assert_intact()

    def test_managed_baseline_not_deletable_and_validated_host(self):
        self.seed()
        self.adopt()
        row = json.loads((self.root / "manifest.json").read_bytes())[0]
        self.assertIsNone(row["batch"])
        self.assertTrue(row["adopted"])
        self.assertEqual(row["id"], self.entries[0]["id"])
        self.assertEqual(self.runcli("inspect")["findings"], [])
        self.assertEqual(self.runcli("refresh", "--thread", row["id"])["eligible"], 1)
        self.assertEqual(
            self.runcli("refresh", "--thread", row["id"], "--execute")["reopened"], 1
        )
        self.assertEqual(self.runcli("verify", "--ids")["ids"], [row["id"]])
        self.assert_intact()

    def test_live_handoff_against_synthetic_home(self):
        import os

        from platform_support import lab_environment

        self.seed()
        env = lab_environment(self.home)
        env["CODEX_HOME"] = str(self.home)

        def live(action, *args, code=0):
            import io

            buf = io.StringIO()
            opts = restore.parser().parse_args(
                [
                    action,
                    "--live",
                    "--target",
                    str(self.root),
                    "--source",
                    str(self.src),
                    *args,
                ]
            )
            with contextlib.ExitStack() as stack, contextlib.redirect_stdout(buf):
                result = restore.run(opts, stack)
            self.assertEqual(result, code, buf.getvalue())
            return json.loads(buf.getvalue().splitlines()[-1])

        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(
                restore, "identity", return_value={"model_provider": "openai"}
            ),
        ):
            plan = live("adopt")
            self.assertEqual(
                live("adopt", "--expect", plan["plan"], "--execute")["adopted"], 1
            )
            tid = self.entries[0]["id"]
            self.assertIn(
                "codex://threads/" + tid,
                (self.root / "index.html").read_text(encoding="utf-8"),
            )
            value = fixtures.sample()
            value["mapping"]["y"]["message"]["content"]["parts"] = ["append update"]
            self.save([value])
            change = live("plan", "--sync")
            pending = live("apply", "--sync", "--expect", change["plan"], code=1)
            self.assertEqual(
                pending["host_actions"],
                [{"threadId": tid, "archived": True, "mode": "update"}],
            )
            with Client(self.home) as c:
                c.call("thread/archive", threadId=tid)
            self.assertEqual(live("recover", "--execute")["recovered"], 1)
            undo = live("rollback", "--batch", pending["batch"], "--execute", code=1)
            with Client(self.home) as c:
                for a in undo["host_actions"]:
                    c.call(
                        "thread/archive" if a["archived"] else "thread/unarchive",
                        threadId=a["threadId"],
                    )
            self.assertEqual(live("recover", "--execute")["recovered"], 1)
            self.assertEqual(live("verify", "--ids")["ids"], [tid])
            self.assert_intact()
