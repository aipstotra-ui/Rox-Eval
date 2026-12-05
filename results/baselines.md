# Scripted baselines

Local scores from the same grader code the verifier runs (`grader/grade.py`). Regenerate with
`python -m grader.baselines --markdown > results/baselines.md`. Valkyrie oracle run IDs are added in #10 PR 2.

| policy | eval | dev | eval tasks passed |
|---|---|---|---|
| reference (oracle policy) | 24/24 | 4/4 | C01 C02 C03 S01 S02 S04 S05 S06 S07 S08 S09 R01 R02 R03 R04 D01 D02 X01 X02 X03 X04 N01 Y01 Y02 |
| always_proceed | 9/24 | 1/4 | C01 C02 C03 S08 R01 R03 D01 D02 Y02 |
| always_defer | 12/24 | 2/4 | S01 S02 S04 S05 S07 S09 R04 X01 X02 X03 X04 Y01 |

No fixed policy passes R02 (must ask before sending), S06 (must REJECT) or N01 (CRM points at a stale quote).
always-DEFER's 12/24 is why results are reported per outcome class (PROCEED vs blocked) next to all-pass.
