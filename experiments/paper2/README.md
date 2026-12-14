# Paper 2: evaluation on HeASe's data

Results and method: section 3 of `docs/paper-2-results.md`. Folder names match the original run folders, because the scripts load each other by relative path.

Data: HeASe's released files (not copied, 209 MB) go in `paper2-hummus-2026-12-03/data/`; checksums in `paper2-hummus-2026-12-03/SHA256SUMS`. Here it is a link to the local copy.

| Script (run with `uv run python`) | Produces | Paid calls |
|---|---|---|
| `paper2-hease-coursetags-2026-12-07/run.py` | HeASe retrieval and B, their ranking | no |
| `paper2-hease-ladder-2026-12-07/run.py` | A and C | no |
| `paper2-hease-ladder-2026-12-07/run_titlefirst.py` | the reported mechanism | no |
| `*/score*.py`, `joint.py`, `checks.py` | tables from saved judge answers | no |
| `*/judge*.py main <model> <cap>` | judge answers (already saved; refuses to rerun) | yes |

Recipe search (section 6 of `docs/paper-2-results.md`): `pfoodreq/` (`ingest.py`, `replay_gold.py`, `run.py`; `run.py` makes paid calls).
