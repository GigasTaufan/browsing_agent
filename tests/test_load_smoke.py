"""Test helper statistik load smoke tanpa network/LLM."""

from scripts.load_smoke import percentile, summarize


def test_percentile_nearest_rank():
    assert percentile([0.1, 0.2, 0.3, 0.4], 50) == 0.2
    assert percentile([0.1, 0.2, 0.3, 0.4], 95) == 0.4
    assert percentile([], 95) is None


def test_summarize_counts_and_latency():
    result = summarize([0.2, 0.4, 0.6], [200, 429, 200])

    assert result["requests"] == 3
    assert result["status_counts"] == {200: 2, 429: 1}
    assert result["latency_median"] == 0.4
    assert result["latency_p95"] == 0.6
    assert result["latency_max"] == 0.6
