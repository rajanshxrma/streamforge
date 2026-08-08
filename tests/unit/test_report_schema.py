"""Pure-function unit tests for results/report.json assembly -- no browser, no ffmpeg."""

import json

from streamforge.qos.harness import RunResult
from streamforge.report import rows_to_report, write_report


def _dummy_rows():
    rows = []
    for rendition in ["240p", "480p"]:
        for profile in ["unconstrained", "constrained"]:
            rows.append(
                RunResult(
                    rendition=rendition,
                    profile=profile,
                    level_index=0,
                    duration_s=52.2,
                    play_window_s=45.0,
                    startup_ms=500.0,
                    rebuffer_ratio=0.1 if profile == "constrained" else 0.0,
                    stall_count=1 if profile == "constrained" else 0,
                    events=[{"type": "playing", "t": 500.0}],
                )
            )
    return rows


def test_rows_to_report_has_expected_top_level_keys():
    report = rows_to_report(_dummy_rows())
    assert set(report.keys()) == {"generated_at", "matrix", "rows"}
    assert report["matrix"]["renditions"] == ["240p", "480p"]
    assert report["matrix"]["profiles"] == ["constrained", "unconstrained"]
    assert len(report["rows"]) == 4


def test_rows_to_report_row_shape():
    report = rows_to_report(_dummy_rows())
    row = report["rows"][0]
    for key in [
        "rendition",
        "profile",
        "level_index",
        "duration_s",
        "play_window_s",
        "startup_ms",
        "rebuffer_ratio",
        "stall_count",
        "events",
        "error",
    ]:
        assert key in row


def test_rows_to_report_is_json_serializable():
    report = rows_to_report(_dummy_rows())
    # round-trips cleanly, which is what actually matters for a committed report.json
    text = json.dumps(report)
    reloaded = json.loads(text)
    assert reloaded["rows"][0]["rendition"] in {"240p", "480p"}


def test_write_report_creates_valid_json_file(tmp_path):
    out_path = tmp_path / "nested" / "report.json"
    written = write_report(_dummy_rows(), out_path)
    assert written == out_path
    assert out_path.exists()
    data = json.loads(out_path.read_text())
    assert len(data["rows"]) == 4


def test_error_field_defaults_to_none():
    row = RunResult(
        rendition="240p",
        profile="unconstrained",
        level_index=0,
        duration_s=5.0,
        play_window_s=5.0,
        startup_ms=100.0,
        rebuffer_ratio=0.0,
        stall_count=0,
    )
    assert row.error is None
    assert row.events == []
