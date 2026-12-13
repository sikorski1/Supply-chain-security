# Running Repeated CI/CD Benchmark Experiments (L0–L5)

This directory contains the orchestration and analysis scripts used to run
reproducible, interleaved benchmark experiments across security levels L0–L5.

## Prerequisites

1. Commit and push your repository changes to `main` (GitHub Actions runs the pushed commit).
2. Ensure the local benchmark infrastructure is running:
   ```bash
   bash deploy/setup-kind.sh
   bash deploy/setup-gatekeeper.sh   # required when L5 is included
   ```
3. Start the self-hosted GitHub Actions runner (`actions-runner/run.sh`).
4. Stop unrelated containers on the host to avoid CPU/disk jitter during formal measurements.
5. Export a GitHub fine-grained Personal Access Token with **Actions: Read and write** on this repository:
   ```bash
   export GITHUB_TOKEN="github_pat_..."
   ```

## Running an Experiment

Preview the schedule and run pre-flight checks without dispatching anything:

```bash
python3 experiments/scripts/run-benchmark.py --repetitions 24 --delete-remote-artifacts --dry-run
```

Run an interleaved 24-round experiment (1 untimed `L5` warm-up pass + 24 rotated rounds = 4 balanced cycles of `L0`–`L5`, 145 workflow runs total):

```bash
python3 experiments/scripts/run-benchmark.py --repetitions 24 --delete-remote-artifacts
```

Useful options:

* `--repetitions N` (`-n N`) — number of measured repetitions per security level (default: `5`).
* `--levels L0 L1 L2 ...` — subset of security levels to run (default: `L0 L1 L2 L3 L4 L5`).
* `--order rotated|sequential|random` — per-round ordering (default: `rotated` to balance sequence/thermal drift across levels).
* `--warmup-level L5|none` — untimed warm-up pass before Round 1 (default: `L5`, excluded from statistics).
* `--experiment-id <id> --resume` — resume an interrupted experiment from its saved `manifest.json`.
* `--continue-on-failure` — keep running remaining rounds if a single workflow fails.
* `--delete-remote-artifacts` — delete each GitHub Actions artifact after it is downloaded and extracted locally (recommended for `--repetitions 30` to avoid GitHub Free's 500 MB artifact storage quota).

## Analysis, Charts, and Excel Workbook

`run-benchmark.py` runs `analyze-results.py` automatically at the end. You can also re-run analysis, generate all 5 publication-ready figures, and build the formatted Excel workbook at any time:

```bash
python3 experiments/scripts/analyze-results.py experiments/results/<experiment-id>
python3 experiments/scripts/plot-results.py experiments/results/<experiment-id>
uv run experiments/scripts/export-excel.py experiments/results/<experiment-id>
```

Outputs in `experiments/results/<experiment-id>/`:

* `summary/benchmark-results.xlsx` — multi-sheet Excel workbook (`Overview`, `Security Stages`, `Per-Component`, `Stage Matrix`, `Round Totals` with live formulas, `Component Stats`, and `All Runs (Raw)`) with embedded native charts.
* `summary/paired-stats.csv`, `summary/security-stages-stats.csv`, `summary/round-totals.csv`, `summary/pipeline-stats.csv`, `summary/component-stats.csv`, `summary/stage-stats.csv`, `summary/component-metadata.csv`, `summary/all-runs.csv`, and `summary/summary.md`.
* `figures/fig1_cumulative_stages.{png,pdf,svg}` through `figures/fig5_stability_across_rounds.{png,pdf,svg}` (300 DPI PNG + vector PDF/SVG).
