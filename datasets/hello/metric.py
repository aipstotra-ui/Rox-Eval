# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Mean of every reward key over trials; null lines (no reward) count as 0."""
import argparse
import json

ap = argparse.ArgumentParser()
ap.add_argument("-i", required=True)
ap.add_argument("-o", required=True)
a = ap.parse_args()
rows = [json.loads(line) for line in open(a.i) if line.strip()]
keys = sorted({k for r in rows if r for k in r}) or ["reward"]
out = {k: sum((r or {}).get(k, 0.0) for r in rows) / max(len(rows), 1) for k in keys}
out["n_trials"] = float(len(rows))
json.dump(out, open(a.o, "w"))
