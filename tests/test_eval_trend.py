"""Test ringkasan tren evaluasi tanpa menjalankan inference."""

import json
from pathlib import Path

from scripts.eval_trend import collect_runs, main, render_markdown


def _run(root: Path, name: str, baseline: float, optimized: float) -> None:
    run = root / name
    run.mkdir()
    (run / "summary.json").write_text(
        json.dumps(
            {
                "status": "complete",
                "backends": {
                    "baseline": {"mean_score": baseline},
                    "dspy_optimized": {
                        "mean_score": optimized,
                        "citation_valid_rate": 1.0,
                        "unsupported_rate": 0.0,
                    },
                },
            }
        )
    )
    (run / "manifest.json").write_text(
        json.dumps(
            {
                "started_at": "2026-12-01T00:00:00Z",
                "generation": {"model": "test-model"},
            }
        )
    )


def test_collect_and_render_trend(tmp_path, capsys):
    _run(tmp_path, "2026-Q4", 0.5, 0.7)
    _run(tmp_path, "2027-Q1", 0.6, 0.65)

    runs = collect_runs(tmp_path)
    report = render_markdown(runs)

    assert [run["run"] for run in runs] == ["2026-Q4", "2027-Q1"]
    assert "0.700 (+0.200)" in report
    assert "test-model" in report
    assert main(["--results-dir", str(tmp_path)]) == 0
    assert "2027-Q1" in capsys.readouterr().out


def test_empty_results_are_reported(tmp_path):
    assert main(["--results-dir", str(tmp_path)]) == 1
