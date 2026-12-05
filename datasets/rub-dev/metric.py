# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Dataset metric: pass rate over trials (a trial with no reward counts as a failure)."""
import argparse
import json

ap = argparse.ArgumentParser()
ap.add_argument("-i", "--input", required=True)
ap.add_argument("-o", "--output", required=True)
a = ap.parse_args()
rewards = []
with open(a.input, encoding="utf-8") as f:
    for line in f:
        if line.strip():
            r = json.loads(line)
            rewards.append(float(r.get("reward", 0.0)) if isinstance(r, dict) else 0.0)
n = len(rewards)
with open(a.output, "w", encoding="utf-8") as f:
    json.dump({"pass_rate": sum(rewards) / n if n else 0.0, "n_trials": float(n)}, f)
