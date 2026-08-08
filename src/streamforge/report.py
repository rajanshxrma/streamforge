"""Assembles the QoS matrix's results/report.json from a list of harness runs."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from streamforge.qos.harness import RunResult


def rows_to_report(rows: list[RunResult]) -> dict:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "matrix": {
            "renditions": sorted({r.rendition for r in rows}),
            "profiles": sorted({r.profile for r in rows}),
        },
        "rows": [asdict(r) for r in rows],
    }


def write_report(rows: list[RunResult], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report = rows_to_report(rows)
    out_path.write_text(json.dumps(report, indent=2) + "\n")
    return out_path
