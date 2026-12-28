"""All writes use disposable directories. No credentials or real history required."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
import restore
from codex import Client, local_path
from export import Export


def sample(key="first"):
    chain = {"root": dict(parent=None, message=None)}

    def add(k, p, r, text, **kwargs):
        msg = dict(
            id=k,
            author=dict(role=r),
            content=dict(content_type="text", parts=[text]),
            create_time=1740000000 + len(chain),
            **kwargs,
        )
        chain[k] = dict(parent=p, message=msg)
        return msg

    add("system", "root", "system", "do-not-use-1")
    add("u", "system", "user", "Q_ONE")
    add("a", "u", "assistant", "A_ONE")
    add("alt", "a", "assistant", "ALT")
    add(
        "hidden",
        "a",
        "assistant",
        "do-not-use-2",
        metadata={"is_visually_hidden_from_conversation": True},
    )
    add("route", "hidden", "assistant", "do-not-use-3", recipient="web.run")
    add("x", "route", "user", "Q_TWO")
    add("y", "x", "assistant", "A_TWO")
    return dict(
        id=key,
        title="同名<script>X</script>",
        mapping=chain,
        current_node="y",
        create_time=1740000000,
        update_time=1740000020,
    )


class Cases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "conversations.json"
        self.source.write_text(json.dumps([sample()]))
        self.home = self.base / "lab"
        self.root = self.base / "project"

    def load(self, p=None, nested=False):
        with contextlib.ExitStack() as stack:
            return Export(p or self.source, nested, stack)

    def runcli(self, *args, code=0, snapshot=None):
        options = restore.parser().parse_args(
            [*args, "--lab", str(self.home), "--target", str(self.root)]
        )
        f = io.StringIO()
        with (
            contextlib.ExitStack() as stack,
            contextlib.redirect_stdout(f),
            patch("sys.stdin", io.StringIO(json.dumps(snapshot))),
        ):
            status = restore.run(options, stack)
        self.assertEqual(code, status, f.getvalue())
        return json.loads(f.getvalue().splitlines()[-1])

    def apply(self, code=0):
        p = self.runcli("plan", "--source", str(self.source))
        return self.runcli(
            "apply", "--expect", p["plan"], "--source", str(self.source), code=code
        )

    def test_chain(self):
        rec = next(iter(self.load().records.values()))
        self.assertEqual(
            [x[-1] for x in rec["rows"]], ["Q_ONE", "A_ONE", "Q_TWO", "A_TWO"]
        )
        self.assertEqual(next(iter(rec["alternates"].values()))[-1][-1], "ALT")

    def test_corrupt(self):
        a = sample()
        a["mapping"]["u"]["parent"] = "y"
        b = sample("other")
        b["mapping"]["y"]["parent"] = "gone"
        self.source.write_text(json.dumps([a, b, sample("ok")]))
        self.assertEqual(self.load().counts["invalid"], 2)

    def test_same_title(self):
        self.source.write_text(json.dumps([sample(), sample("2"), sample()]))
        e = self.load()
        self.assertEqual((len(e.records), e.counts["duplicates"]), (2, 1))

    def test_symlink(self):
        try:
            (self.base / "bad").symlink_to(self.source)
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows symlink privilege unavailable")
            raise
        with self.assertRaises(ValueError):
            self.load(self.base)

    def test_zip_slip(self):
        f = self.base / "archive.zip"
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("conversations.json", self.source.read_bytes())
            z.writestr("../escape", "never")
        with self.assertRaises(ValueError):
            self.load(f)

    def test_integrity(self):
        (self.base / "export_manifest.json").write_text(
            json.dumps({"export_files": [{"path": "gone", "size_bytes": 78}]})
        )
        with self.assertRaises(ValueError):
            self.load(self.base)

    def test_nested_zip_shards_and_voice(self):
        f = self.base / "archive.zip"
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("old/conversations.json", self.source.read_bytes())
        with zipfile.ZipFile(f, "w") as z:
            a = sample("voice")
            a["mapping"]["u"]["message"]["content"] = {
                "content_type": "multimodal_text",
                "parts": [
                    {"content_type": "audio_transcription", "text": "转写"},
                    {
                        "content_type": "image_asset_pointer",
                        "asset_pointer": "sediment://img",
                    },
                ],
            }
            z.writestr("x/conversations-001.json", json.dumps([a]))
            z.writestr("x/conversations-002.json", json.dumps([sample("other")]))
            z.writestr(
                "x/library_files.json",
                json.dumps(
                    [
                        dict(file_id="z", file_name="chatgpt-export-test.zip"),
                        dict(file_id="img", file_name="../../a.jpg"),
                    ]
                ),
            )
            z.writestr("x/z.dat", inner.getvalue())
            z.writestr("x/img.dat", b"JPG")
        self.assertEqual(len(self.load(f).records), 2)
        e = self.load(f, True)
        self.assertEqual(
            (len(e.records), e.counts["transcripts"], e.counts["linked"]), (3, 1, 1)
        )
        self.assertNotIn("..", str(e.files.keys()))

    def test_plan_lock(self):
        p = self.runcli("plan", "--source", str(self.source))
        self.source.write_text(json.dumps([sample("changed")]))
        with self.assertRaises(ValueError):
            self.runcli("apply", "--source", str(self.source), "--expect", p["plan"])
        self.assertFalse(self.root.exists())
        self.assertFalse(self.home.exists())

    def test_unrelated_directory(self):
        self.root.mkdir()
        (self.root / "existing").write_text("do not touch")
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(
            (self.root / "existing").read_text(encoding="utf-8"), "do not touch"
        )

    def test_recovery_after_registration(self):
        original = Client.register

        def crash(c, *args):
            original(c, *args)
            raise InterruptedError

        with (
            patch.object(Client, "register", crash),
            self.assertRaises(InterruptedError),
        ):
            self.apply()
        self.assertEqual(self.apply()["verified"], 1)
        self.assertEqual(len(list(self.home.glob("sessions/**/*.jsonl"))), 1)

    def test_restart_and_undo(self):
        self.source.write_text(json.dumps([sample(), sample("2")]))
        a = self.apply()
        self.assertEqual(a["operations"], {"created": 2})
        self.assertNotIn(
            "<script>", (self.root / "index.html").read_text(encoding="utf-8")
        )
        rows = json.loads((self.root / "manifest.json").read_bytes())
        self.assertEqual(self.apply()["operations"], {"skipped": 2})
        self.assertEqual(self.runcli("verify")["verified"], 2)
        self.assertEqual(self.runcli("rollback", "--batch", a["batch"])["eligible"], 2)
        f = self.home / local_path(rows[0]["id"], rows[0]["start"])
        with f.open("a") as stream:
            stream.write("\n")
        result = self.runcli("rollback", "--batch", a["batch"], "--execute", code=1)
        self.assertEqual((result["protected"], result["removed"]), (1, 1))
        self.assertTrue(f.exists())

    def test_update_only_one(self):
        self.source.write_text(json.dumps([sample(), sample("2")]))
        self.apply()
        b = sample("2")
        b["title"] = "changed"
        self.source.write_text(json.dumps([sample(), b]))
        self.assertEqual(
            self.apply(code=1)["operations"], {"skipped": 1, "source_changed": 1}
        )

    def test_desktop_differences(self):
        rows = [dict(id=k, stage="done") for k in "abcd"]
        snapshot = dict(
            projects=[
                dict(
                    hostId="local",
                    projectKind="local",
                    projectId="desktop",
                    path=str(self.root),
                    rootPaths=[str(self.root)],
                )
            ],
            threads=[
                dict(
                    id=k, kind="codex", hostId="local", projectId=p, cwd=str(self.root)
                )
                for k, p in zip("abc", ["desktop", None, "other"])
            ],
        )
        f = io.StringIO()
        with contextlib.redirect_stdout(f):
            self.assertEqual(restore.desktop_check(snapshot, rows, self.root), 1)
        r = json.loads(f.getvalue())
        self.assertEqual(
            [r[k] for k in ["verified", "move", "conflicts", "missing"]],
            [1, ["b"], ["c"], ["d"]],
        )


if __name__ == "__main__":
    unittest.main()
