"""Validasi metadata rilis: tag, versi pyproject, dan section CHANGELOG harus cocok."""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

_TAG = re.compile(r"^v(?P<version>\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$")


def _project_version(path: Path) -> str:
    with path.open("rb") as handle:
        payload = tomllib.load(handle)
    try:
        return str(payload["project"]["version"])
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{path} tidak memiliki project.version.") from exc


def _changelog_notes(path: Path, version: str) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    heading = re.compile(rf"^## \[{re.escape(version)}\](?:\s+-\s+.*)?$")
    start = next((index for index, line in enumerate(lines) if heading.match(line)), None)
    if start is None:
        raise ValueError(f"CHANGELOG tidak memiliki section [{version}].")
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    notes = "\n".join(lines[start + 1 : end]).strip()
    if not notes:
        raise ValueError(f"Section CHANGELOG [{version}] kosong.")
    return notes


def check_release(
    tag: str,
    pyproject: Path,
    changelog: Path,
    notes_out: Path | None = None,
) -> str:
    """Kembalikan catatan rilis bila tag/versi/section valid; raise ValueError jika tidak."""
    match = _TAG.match(tag)
    if match is None:
        raise ValueError(f"Tag rilis harus berformat vX.Y.Z, ditemukan: {tag!r}.")
    version = match.group("version")
    project_version = _project_version(pyproject)
    if project_version != version:
        raise ValueError(f"Versi pyproject ({project_version}) tidak sama dengan tag ({version}).")
    notes = _changelog_notes(changelog, version)
    if notes_out is not None:
        notes_out.write_text(notes + "\n", encoding="utf-8")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validasi metadata rilis.")
    parser.add_argument("--tag", required=True, help="Tag rilis, misalnya v2.1.0.")
    parser.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
    parser.add_argument("--changelog", type=Path, default=Path("CHANGELOG.md"))
    parser.add_argument("--notes-out", type=Path, help="Tulis catatan rilis ke file ini.")
    args = parser.parse_args(argv)
    try:
        check_release(args.tag, args.pyproject, args.changelog, args.notes_out)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Release {args.tag} valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
