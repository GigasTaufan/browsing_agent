"""Test validasi metadata rilis tanpa tag atau registry nyata."""

from pathlib import Path

import pytest

from scripts.check_release import check_release, main

_PYPROJECT = """[project]
name = "browsing-agent"
version = "2.1.0"
"""

_CHANGELOG = """# Changelog

## [Unreleased]

- belum rilis

## [2.1.0] - 2026-12-01

### Added

- Fitur rilis.
"""


def _files(tmp_path: Path, version: str = "2.1.0") -> tuple[Path, Path]:
    pyproject = tmp_path / "pyproject.toml"
    changelog = tmp_path / "CHANGELOG.md"
    pyproject.write_text(_PYPROJECT.replace('version = "2.1.0"', f'version = "{version}"'))
    changelog.write_text(_CHANGELOG)
    return pyproject, changelog


def test_valid_release_writes_notes(tmp_path):
    pyproject, changelog = _files(tmp_path)
    notes_path = tmp_path / "release-notes.md"

    notes = check_release("v2.1.0", pyproject, changelog, notes_path)

    assert "Fitur rilis." in notes
    assert notes_path.read_text(encoding="utf-8").strip() == notes
    assert (
        main(["--tag", "v2.1.0", "--pyproject", str(pyproject), "--changelog", str(changelog)]) == 0
    )


def test_version_mismatch_is_rejected(tmp_path):
    pyproject, changelog = _files(tmp_path, version="2.0.0")

    with pytest.raises(ValueError, match="tidak sama"):
        check_release("v2.1.0", pyproject, changelog)


def test_missing_changelog_section_is_rejected(tmp_path):
    pyproject, changelog = _files(tmp_path)
    changelog.write_text("# Changelog\n\n## [2.0.0]\n- lama\n")

    with pytest.raises(ValueError, match="section"):
        check_release("v2.1.0", pyproject, changelog)


def test_empty_changelog_section_is_rejected(tmp_path):
    pyproject, changelog = _files(tmp_path)
    changelog.write_text("## [2.1.0]\n\n## [2.0.0]\n- lama\n")

    with pytest.raises(ValueError, match="kosong"):
        check_release("v2.1.0", pyproject, changelog)


def test_invalid_tag_is_rejected(tmp_path):
    pyproject, changelog = _files(tmp_path)

    with pytest.raises(ValueError, match="vX.Y.Z"):
        check_release("2.1.0", pyproject, changelog)
