"""Ringkas riwayat `summary.json` evaluasi menjadi tabel tren Markdown."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} bukan objek JSON.")
    return payload


def collect_runs(results_dir: Path) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for summary_path in sorted(results_dir.glob("*/summary.json")):
        run_dir = summary_path.parent
        summary = _read_json(summary_path)
        manifest_path = run_dir / "manifest.json"
        manifest = _read_json(manifest_path) if manifest_path.exists() else {}
        generation = manifest.get("generation", {})
        backends = summary.get("backends", {})
        runs.append(
            {
                "run": run_dir.name,
                "status": summary.get("status", "unknown"),
                "model": generation.get("model") or generation.get("model_name") or "?",
                "started": manifest.get("started_at", "?"),
                "baseline": backends.get("baseline", {}).get("mean_score"),
                "optimized": backends.get("dspy_optimized", {}).get("mean_score"),
                "citation_valid": backends.get("dspy_optimized", {}).get("citation_valid_rate"),
                "unsupported": backends.get("dspy_optimized", {}).get("unsupported_rate"),
            }
        )
    return runs


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def render_markdown(runs: list[dict[str, Any]]) -> str:
    lines = [
        "| Run | Tanggal | Model | Status | Baseline | Optimized | Citation valid | Unsupported |",
        "|---|---|---|---|---:|---:|---:|---:|",
    ]
    for run in runs:
        baseline = run["baseline"]
        optimized = run["optimized"]
        delta = (
            f"{optimized:.3f} ({optimized - baseline:+.3f})"
            if isinstance(baseline, (int, float)) and isinstance(optimized, (int, float))
            else _fmt(optimized)
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    str(run["run"]),
                    str(run["started"]),
                    str(run["model"]),
                    str(run["status"]),
                    _fmt(baseline),
                    delta,
                    _fmt(run["citation_valid"]),
                    _fmt(run["unsupported"]),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ringkas tren evaluasi offline.")
    parser.add_argument("--results-dir", type=Path, default=Path("eval-results"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        runs = collect_runs(args.results_dir)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not runs:
        print(f"Tidak ada summary.json di {args.results_dir}.", file=sys.stderr)
        return 1
    report = render_markdown(runs)
    if args.output is not None:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
