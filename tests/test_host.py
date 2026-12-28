"""Exercise the desktop CLI protocol against an isolated project and synthetic host."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
import restore
from codex import Client
from test_restore import sample


class DesktopProtocol(unittest.TestCase):
    def test_bind_and_verify(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            home = base / "codex"
            home.mkdir()
            root = base / "folder"
            source = base / "conversations.json"
            source.write_text(json.dumps([sample()]))

            def run(action, *args, snapshot=None):
                opts = restore.parser().parse_args(
                    [
                        action,
                        "--live",
                        "--target",
                        str(root),
                        "--source",
                        str(source),
                        *args,
                    ]
                )
                output = io.StringIO()
                with (
                    contextlib.ExitStack() as stack,
                    patch("sys.stdin", io.StringIO(json.dumps(snapshot))),
                    contextlib.redirect_stdout(output),
                ):
                    status = restore.run(opts, stack)
                self.assertEqual(status, 0, output.getvalue())
                return json.loads(output.getvalue().splitlines()[-1])

            fake_env = {
                "HOME": td,
                "CODEX_HOME": str(home),
                "TMPDIR": td,
                "PATH": os.environ["PATH"],
            }
            with (
                patch.dict(os.environ, fake_env, clear=True),
                patch.object(
                    restore, "identity", return_value={"model_provider": "openai"}
                ),
            ):
                plan = run("plan")["plan"]
                run("prepare", "--expect", plan)
                with Client(home) as host:
                    server_id = host.project(root, True)
                result = run("apply", "--expect", plan, "--ids")
                self.assertEqual(result["project"], server_id)
                self.assertEqual(result["verified"], 1)
                snapshot = {
                    "projects": [
                        dict(
                            path=str(root),
                            rootPaths=[str(root)],
                            hostId="local",
                            projectKind="local",
                            projectId="desktop-id",
                        )
                    ],
                    "threads": [
                        dict(
                            id=result["ids"][0],
                            projectId="desktop-id",
                            kind="codex",
                            hostId="local",
                            cwd=str(root),
                        )
                    ],
                }
                self.assertEqual(run("desktop", snapshot=snapshot)["verified"], 1)
                self.assertIn(
                    "codex://threads/" + result["ids"][0],
                    (root / "index.html").read_text(),
                )
