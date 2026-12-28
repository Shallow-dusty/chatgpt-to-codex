"""Exercise the installed CLI at scale with synthetic, disposable data only."""

import argparse
import io
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def example(i):
    mapping = {"root": {"parent": None, "message": None}}
    parent = "root"
    for j in range(8):
        key = f"m-{j}"
        role = "user" if j % 2 == 0 else "assistant"
        message = {
            "author": {"role": role},
            "content": {"content_type": "text", "parts": [f"示例 {i} · {j} 🌙"]},
            "create_time": 1740000000 + i * 60 + j,
        }
        mapping[key] = {"parent": parent, "message": message}
        parent = key
    return {
        "id": f"synthetic-{i}",
        "title": f"模拟对话 {i}",
        "create_time": 1740000000 + i * 60,
        "update_time": 1740000007 + i * 60,
        "current_node": parent,
        "mapping": mapping,
    }


def build(path):
    nested = io.BytesIO()
    with zipfile.ZipFile(nested, "w") as z:
        z.writestr(
            "archive/conversations.json",
            json.dumps([example(i) for i in range(200)], ensure_ascii=False).encode(),
        )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "conversations.json",
            json.dumps(
                [example(i) for i in range(200, 261)], ensure_ascii=False
            ).encode(),
        )
        z.writestr(
            "library_files.json",
            json.dumps(
                [dict(file_name="chatgpt-export-synthetic.zip", file_id="archive")]
            ),
        )
        z.writestr("archive.dat", nested.getvalue())


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("script", type=Path)
    script = parser.parse_args().script.resolve()
    command = (
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script)]
        if script.suffix.lower() == ".ps1"
        else [sys.executable, str(script)]
    )
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        src = base / "合成 示例.zip"
        dst = base / "测试项目"
        build(src)

        def run(action, *extra):
            args = [
                *command,
                action,
                "--lab",
                str(base / "home"),
                "--target",
                str(dst),
                *extra,
            ]
            r = subprocess.run(args, cwd=base, capture_output=True, timeout=360)
            print(action, r.stdout.decode("utf-8", errors="replace"), flush=True)
            if r.returncode:
                raise RuntimeError(r.stderr.decode("utf-8", errors="replace"))
            return json.loads(r.stdout.splitlines()[-1])

        opts = ["--source", str(src), "--nested"]
        plan = run("plan", *opts)
        opts.extend(["--expect", plan["plan"]])
        first = run("apply", *opts)
        assert first["operations"] == {"created": 261}
        assert (
            len({x["id"] for x in json.loads((dst / "manifest.json").read_bytes())})
            == 261
        )
        checked = run("verify")
        assert checked["verified"] == 261 and checked["messages"] == 2088
        second = run("apply", *opts)
        assert second["operations"] == {"skipped": 261}
        undo = ["--batch", first["batch"]]
        assert run("rollback", *undo)["eligible"] == 261
        assert run("rollback", *undo, "--execute")["removed"] == 261
        assert run("verify")["verified"] == 0


if __name__ == "__main__":
    main()
