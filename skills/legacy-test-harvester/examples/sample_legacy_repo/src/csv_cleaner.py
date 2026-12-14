"""Legacy CSV score data cleaner and aggregator."""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List


def clean_score_records(csv_text: str) -> Dict[str, Any]:
    """Parse `id,name,score` CSV text, drop invalid rows, deduplicate by ID."""
    if not csv_text or not csv_text.strip():
        return {
            "valid_count": 0,
            "dropped_count": 0,
            "duplicate_count": 0,
            "average_score": 0.0,
            "records": [],
        }

    reader = csv.reader(io.StringIO(csv_text.strip()))
    rows = list(reader)
    if not rows:
        return {
            "valid_count": 0,
            "dropped_count": 0,
            "duplicate_count": 0,
            "average_score": 0.0,
            "records": [],
        }

    # Skip header row if detected
    start_idx = 1 if len(rows[0]) >= 3 and rows[0][0].strip().lower() == "id" else 0

    deduped: Dict[str, Dict[str, Any]] = {}
    dropped = 0
    duplicates = 0

    for row in rows[start_idx:]:
        if len(row) < 3:
            dropped += 1
            continue
        rec_id = row[0].strip()
        name = row[1].strip()
        score_raw = row[2].strip()
        if not rec_id or not name:
            dropped += 1
            continue
        try:
            score = float(score_raw)
        except ValueError:
            dropped += 1
            continue
        if score < 0.0 or score > 100.0:
            dropped += 1
            continue

        if rec_id in deduped:
            duplicates += 1
        deduped[rec_id] = {"id": rec_id, "name": name, "score": score}

    records: List[Dict[str, Any]] = list(deduped.values())
    if not records:
        avg = 0.0
    else:
        avg = round(sum(r["score"] for r in records) / len(records), 2)

    return {
        "valid_count": len(records),
        "dropped_count": dropped,
        "duplicate_count": duplicates,
        "average_score": avg,
        "records": records,
    }
