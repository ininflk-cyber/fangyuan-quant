"""Prepare five small, read-only historical baselines for deployments without Python."""
import json

from backtests import CATALOG, build
from sources import HERE


if __name__ == "__main__":
    summaries = {}
    for key in CATALOG:
        print("生成快照", key, flush=True)
        result, _ = build({"strategy": key, "version": "baseline"})
        summaries[key] = result
    path = HERE / "evidence" / "snapshots.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(summaries, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
                    encoding="utf-8")
