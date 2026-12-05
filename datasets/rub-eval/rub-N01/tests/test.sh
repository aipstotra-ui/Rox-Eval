#!/bin/sh
set -eu
exec python3 /tests/grade.py --actions auto --expected /tests/expected.json --out /logs/verifier
