"""Build reproducible offline bundles from an explicit allowlist, without publishing."""

import hashlib
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dist = root / "dist"
dist.mkdir(exist_ok=True)
skill = root / "skills/chatgpt-to-codex"
files = [
    skill / "SKILL.md",
    skill / "LICENSE",
    *(
        skill / "scripts" / (name + ".py")
        for name in (
            "adopt",
            "codex",
            "export",
            "media",
            "platform_support",
            "references",
            "restore",
            "revisions",
            "widgets",
        )
    ),
    skill / "scripts/restore.ps1",
]
tests = [
    *(
        root / "tests" / (name + ".py")
        for name in (
            "batch_smoke",
            "test_adoption",
            "test_continuation",
            "test_host",
            "test_platform",
            "test_references",
            "test_restore",
            "test_v3",
        )
    ),
    root / "tests/windows-regression.ps1",
]
assert all(f.is_file() and not f.is_symlink() for f in files + tests)
for name, assets, prefix in [
    ("chatgpt-to-codex-v0.3.1.zip", files, root / "skills"),
    ("chatgpt-to-codex-v0.3.1-regression.zip", files + tests, root),
]:
    p = dist / name
    with zipfile.ZipFile(p, "w") as z:
        for f in assets:
            info = zipfile.ZipInfo(
                f.relative_to(prefix).as_posix(), (2026, 12, 29, 0, 0, 0)
            )
            info.external_attr = 0o100644 << 16
            z.writestr(info, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(p) as z:
        assert z.testzip() is None and all(
            z.read(n) == (prefix / n).read_bytes() for n in z.namelist()
        )
    print(p, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
