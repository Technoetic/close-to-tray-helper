"""Build a deterministic slim Windows release ZIP and SHA256SUMS.txt.

The version comes from $HelperVersion in close-to-tray.ps1. The same commit gives the same bytes with Python 3.12;
another Python version can bring another zlib, which may compress to other bytes. With --tag the build therefore
wants that version, committed files, and a tag that is new or names this commit: a release holds what its tag names.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT = "Technoetic/close-to-tray-helper"
RELEASE_PYTHON = (3, 12)

RELEASE_FILES = (
    "install.cmd",
    "install.ps1",
    "uninstall.cmd",
    "uninstall.ps1",
    "close-to-tray.ps1",
    "close-to-tray-launch.vbs",
    "LICENSE",
    "README.md",
    "README.en.md",
    "README.ko.md",
    "SECURITY.md",
    ".agents/skills/aside-repl/SKILL.md",
    ".agents/skills/aside-repl/scripts/run_repl.py",
    ".agents/skills/aside-repl/examples/readme-title.js",
)


def helper_version(repo: Path = REPO_ROOT) -> str:
    """The version that the helper shows to its users."""
    text = (repo / "close-to-tray.ps1").read_text(encoding="ascii")
    found = re.findall(r"^\$HelperVersion = '(\d+\.\d+\.\d+)'$", text, re.M)
    if len(found) != 1:
        raise ValueError("close-to-tray.ps1 must set $HelperVersion once")
    return found[0]


def uncommitted_files(repo: Path) -> list[str]:
    """The release files, and the program that builds the ZIP, if they differ from the last commit."""
    files = (*RELEASE_FILES, "tools/build_release_zip.py")
    lines = subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain", "--", *files], text=True)
    return [line[3:] for line in lines.splitlines()]


def names_another_commit(repo: Path, tag: str) -> bool:
    """The tag exists and does not name the commit that is checked out."""
    def commit(name: str) -> str:
        return subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}"],
                              capture_output=True, text=True).stdout.strip()

    return commit(f"refs/tags/{tag}") not in ("", commit("HEAD"))


def online_links(text: str, version: str) -> str:
    """Files that are not in the ZIP: its documents point to the same version on GitHub."""
    text = re.sub(r'((?:src|srcset)=")(docs/)', rf"\1https://raw.githubusercontent.com/{PROJECT}/v{version}/\2", text)
    text = re.sub(r"(!\[[^\]]*\]\()(docs/)", rf"\1https://raw.githubusercontent.com/{PROJECT}/v{version}/\2", text)
    return re.sub(r"(\]\()((?:docs|tests|tools)/|CONTRIBUTING\.md)", rf"\1https://github.com/{PROJECT}/blob/v{version}/\2", text)


def resolve_source_date_epoch(repo: Path) -> int:
    env_val = os.environ.get("SOURCE_DATE_EPOCH")
    if env_val:
        return int(env_val)
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo), "log", "-1", "--format=%ct"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            return int(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return 1700000000


def build_release_bundle(out_dir: Path, repo: Path = REPO_ROOT) -> tuple[Path, Path, str]:
    version = helper_version(repo)
    prefix = f"close-to-tray-helper-{version}"
    zip_name = f"{prefix}-windows.zip"
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / zip_name
    sums_path = out_dir / "SHA256SUMS.txt"

    epoch = resolve_source_date_epoch(repo)
    dt = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
    zip_date = (max(dt.year, 1980), dt.month, dt.day, dt.hour, dt.minute, dt.second)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in sorted(RELEASE_FILES):
            src = repo / rel
            if not src.is_file():
                raise FileNotFoundError(f"Missing release file: {rel}")
            # All shipped files are text. Produce the same bytes for Windows
            # regardless of the builder's Git checkout line-ending setting.
            data = src.read_bytes().replace(b"\r\n", b"\n")
            if rel in ("README.md", "README.en.md", "README.ko.md", "SECURITY.md"):
                data = online_links(data.decode("utf-8"), version).encode("utf-8")
            data = data.replace(b"\n", b"\r\n")
            info = zipfile.ZipInfo(filename=f"{prefix}/{rel}", date_time=zip_date)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix permissions metadata for deterministic builds
            info.external_attr = (0o644 << 16)
            zf.writestr(info, data)

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sums_path.write_bytes(f"{digest}  {zip_name}\n".encode("ascii"))
    return zip_path, sums_path, digest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tag", help="Release tag; the build stops when it does not match the version of the script")
    parser.add_argument("--out", type=Path, required=True, help="Output directory")
    args = parser.parse_args(argv)
    if args.tag:
        if args.tag != f"v{helper_version()}":
            parser.error(f"the tag {args.tag} does not match version {helper_version()} in close-to-tray.ps1")
        if sys.version_info[:2] != RELEASE_PYTHON:
            parser.error("use Python %d.%d for a release: another version can compress to other bytes" % RELEASE_PYTHON)
        changed = uncommitted_files(REPO_ROOT)
        if changed:
            parser.error(f"commit these files first: {', '.join(changed)}")
        if names_another_commit(REPO_ROOT, args.tag):
            parser.error(f"{args.tag} already names another commit: check that one out, or choose a new version")
    zip_path, sums_path, digest = build_release_bundle(args.out)
    print(f"Built {zip_path.name} ({zip_path.stat().st_size} bytes, sha256={digest})")
    print(f"Wrote {sums_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
