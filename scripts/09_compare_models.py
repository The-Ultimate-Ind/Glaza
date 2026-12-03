"""Compare archived scores (another model) with the current ones, measure by measure."""

from __future__ import annotations

import sys
from collections import defaultdict

from glaza.jobs import Paths, load_verified, read_json


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    paths = Paths()
    root = paths.scoring / "archive"
    if not root.exists() or not any(root.iterdir()):
        print("No archived model runs found under data/scoring/archive/.")
        return 0
    name = sys.argv[1] if len(sys.argv) > 1 else sorted(p.name for p in root.iterdir())[-1]
    diffs, by_measure, waiting = [], defaultdict(list), []
    for f in sorted((root / name / "verified").glob("*/*.json")):
        ticker, year = f.parent.name, int(f.stem)
        now = load_verified(ticker, year, paths)
        old = {k: r for k, r in read_json(f)["results"].items() if r["runner"] != "rule"}
        if not any(k in now for k in old):
            waiting.append(f"{ticker} FY{year}")
            continue
        for mid, a in old.items():
            b = now.get(mid)
            if not b or a["status"] != "scored" or b["status"] != "scored":
                print(
                    f"  not comparable: {ticker} FY{year} {mid}: {a['status']} vs "
                    f"{b['status'] if b else 'missing'}"
                )
                continue
            d = b["score"] - a["score"]
            diffs.append(d)
            by_measure[mid].append(d)
            if abs(d) > 1:
                print(
                    f"  {ticker} FY{year} {mid}: {a['model']} {a['score']}, "
                    f"{b['model']} {b['score']}"
                )
    if waiting:
        print("not scored again yet:", ", ".join(waiting))
    if not diffs:
        return 0
    n = len(diffs)
    print(
        f"{n} scores compared: {sum(d == 0 for d in diffs) / n:.0%} identical, "
        f"{sum(abs(d) <= 1 for d in diffs) / n:.0%} within 1 point, average shift "
        f"{sum(diffs) / n:+.2f}"
    )
    worst = sorted(by_measure.items(), key=lambda kv: -sum(map(abs, kv[1])) / len(kv[1]))[:3]
    print(
        "largest average gaps:",
        ", ".join(f"{k} {sum(map(abs, v)) / len(v):.1f}" for k, v in worst),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
