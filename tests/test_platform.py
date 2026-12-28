"""Filesystem, CLI and path tests for the Windows and POSIX adapters."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
from export import child, publish
from platform_support import lab_environment, windows_cli, windows_key
from restore import locked
from test_restore import sample

SCRIPT = (
    Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts/restore.py"
)


class Platforms(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_windows_directory_keys(self):
        self.assertEqual(
            windows_key(r"\\?\D:\目录\Codex"), windows_key("d:/目录/codex/")
        )
        self.assertEqual(
            windows_key(r"\\?\UNC\host\share\abc"), windows_key(r"\\HOST\share\Abc")
        )
        self.assertNotEqual(windows_key(r"D:\chat"), windows_key(r"C:\chat"))

    @patch("platform_support.cli_version", return_value="0.180.0")
    def test_npm_and_native_entrypoints(self, probe):
        (self.root / "codex.cmd").touch()
        js = self.root / "node_modules/@openai/codex/bin/codex.js"
        js.parent.mkdir(parents=True)
        js.touch()
        with patch("platform_support.shutil.which", return_value="node.exe"):
            self.assertEqual(windows_cli(str(self.root)), ["node.exe", str(js)])
        exe = self.root / "codex.exe"
        exe.touch()
        self.assertEqual(windows_cli(str(self.root)), [str(exe)])

    @patch("platform_support.store_cli", return_value=["bundle"])
    @patch(
        "platform_support.cli_version", side_effect=[OSError("broken shim"), "0.180.0"]
    )
    def test_falls_back_after_broken_shim(self, version, store):
        (self.root / "codex.exe").touch()
        self.assertEqual(windows_cli(str(self.root)), ["bundle"])
        self.assertEqual(version.call_count, 2)
        store.assert_called_once()

    @patch("platform_support.store_cli", return_value=None)
    def test_cwd_and_relative_path_entries_are_ignored(self, store):
        with self.assertRaises(FileNotFoundError):
            windows_cli(".;;relative")
        store.assert_called_once()

    def test_exclusive_cross_process_lock(self):
        code = "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from restore import locked\ntry:\n with locked(Path(sys.argv[2])):pass\nexcept OSError:sys.exit(42)"

        def attempt():
            return subprocess.run(
                [sys.executable, "-c", code, str(SCRIPT.parent), str(self.root)],
                timeout=15,
            ).returncode

        with locked(self.root):
            self.assertEqual(attempt(), 42)
        self.assertEqual(attempt(), 0)

    def test_publication_does_not_replace_racing_writer(self):
        dest = self.root / "other.txt"

        def race(out):
            out.write(b"new")
            dest.write_bytes(b"existing")

        with self.assertRaises(FileExistsError):
            publish(dest, race)
        self.assertEqual(dest.read_bytes(), b"existing")
        self.assertEqual(list(self.root.iterdir()), [dest])

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_windows_junction(self):
        dest = self.root / "dst"
        dest.mkdir()
        junction = self.root / "junction"
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(dest)],
            check=True,
        )
        with self.assertRaises(ValueError):
            child(self.root, "junction/file")

    def test_cli_from_zip_with_non_ascii_paths(self):
        src = self.root / "我的 对话.zip"
        data = sample()
        data["title"] = "学习资料 🔬"
        data["mapping"]["u"]["message"]["content"]["parts"] = ["你好，世界。"]
        with zipfile.ZipFile(src, "w") as z:
            z.writestr(
                "导出/conversations.json",
                json.dumps([data], ensure_ascii=False).encode(),
            )
            z.writestr("导出/file_1.dat", b"abc")
            z.writestr(
                "导出/library_files.json",
                json.dumps([{"file_id": "file_1", "file_name": "答疑 1.png"}]),
            )
        base = self.root / "新 项目"
        home = self.root / "测试 home"

        def invoke(action, *args):
            env = lab_environment(self.root)
            env.update(PYTHONUTF8="0", PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    action,
                    "--lab",
                    str(home),
                    "--target",
                    str(base),
                    *args,
                ],
                cwd=self.root,
                env=env,
                capture_output=True,
                timeout=140,
            )
            self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
            return json.loads(r.stdout.splitlines()[-1])

        plan = invoke("plan", "--source", str(src))
        opts = ["--source", str(src), "--expect", plan["plan"]]
        result = invoke("apply", *opts)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["bad_files"], 0)
        self.assertIn("学习资料 🔬", (base / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(invoke("apply", *opts)["operations"], {"skipped": 1})
        self.assertEqual(
            invoke("rollback", "--batch", result["batch"], "--execute")["removed"], 1
        )
        self.assertEqual(invoke("verify")["verified"], 0)
