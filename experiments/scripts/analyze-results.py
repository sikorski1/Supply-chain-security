#!/usr/bin/env python3
"""Aggregate benchmark results.json artifacts into CSV tables and a Markdown summary.

Computes pooled and paired-by-round statistics (median, mean, std, IQR, min,
p95, max), Wilcoxon signed-rank p-values, direct security-stage breakdowns,
component SBOM/vulnerability metadata, and thesis-ready Markdown tables.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

try:
    from scipy.stats import wilcoxon as scipy_wilcoxon
except ImportError:
    scipy_wilcoxon = None

LEVEL_ORDER = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5')
LEVEL_DESCRIPTIONS = {
    'L0': 'Baseline CI/CD pipeline',
    'L1': 'L0 + Syft SBOMs (source & image)',
    'L2': 'L1 + Trivy SBOM vulnerability scan',
    'L3': 'L2 + Cosign image signing & verification',
    'L4': 'L3 + SLSA Provenance v1.0 attestation',
    'L5': 'L4 + OPA/Rego CLI & Gatekeeper policy',
}
COMPONENT_ORDER = (
    'inventory',
    'payments',
    'orders',
    'api-gateway',
    'notifications',
    'analytics',
    'frontend',
)
COMPONENT_STACKS = {
    'inventory': 'Go 1.27 / Alpine 3.22',
    'payments': 'Go 1.27 / Alpine 3.22',
    'orders': 'Go 1.27 / Alpine 3.22',
    'api-gateway': 'Go 1.27 / Alpine 3.22',
    'notifications': 'Node 24 + Bun / Debian Bookworm',
    'analytics': 'Python 3.12 + uv / Debian Bookworm',
    'frontend': 'React + Vite + Bun / Nginx Alpine',
}
STAGE_ORDER = (
    'checkout',
    'install',
    'test',
    'build',
    'push',
    'sbom_source',
    'sbom_image',
    'scan_source',
    'scan_image',
    'sign_image',
    'verify_image',
    'attest_provenance',
    'verify_provenance',
    'policy_eval',
    'deploy',
)
SECURITY_STAGES = (
    ('sbom_source', 'L1', 'Syft source SBOM'),
    ('sbom_image', 'L1', 'Syft image SBOM'),
    ('scan_source', 'L2', 'Trivy source SBOM scan'),
    ('scan_image', 'L2', 'Trivy image SBOM scan'),
    ('sign_image', 'L3', 'Cosign image sign'),
    ('verify_image', 'L3', 'Cosign image verify'),
    ('attest_provenance', 'L4', 'SLSA provenance attest'),
    ('verify_provenance', 'L4', 'SLSA provenance verify'),
    ('policy_eval', 'L5', 'OPA CLI policy evaluation'),
)


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolated percentile (matches numpy/pandas default 'linear')."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (p / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def summarize(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {'n': 0, 'median': None, 'mean': None, 'std': None, 'iqr': None, 'min': None, 'p95': None, 'max': None}
    q25 = percentile(values, 25.0)
    q75 = percentile(values, 75.0)
    return {
        'n': len(values),
        'median': round(statistics.median(values), 4),
        'mean': round(statistics.mean(values), 4),
        'std': round(statistics.stdev(values), 4) if len(values) > 1 else 0.0,
        'iqr': round(q75 - q25, 4),
        'min': round(min(values), 4),
        'p95': round(percentile(values, 95.0), 4),
        'max': round(max(values), 4),
    }


def wilcoxon_pvalue(diffs: list[float]) -> float | None:
    nonzero = [d for d in diffs if abs(d) > 1e-12]
    if len(nonzero) < 2:
        return None
    if scipy_wilcoxon is not None:
        res = scipy_wilcoxon(nonzero, alternative='two-sided')
        return float(res.pvalue)
    # Normal-approximation fallback if scipy is unavailable
    n = len(nonzero)
    ranked = sorted((abs(d), i, d > 0) for i, d in enumerate(nonzero))
    w_plus = sum((rank + 1) for rank, (_, _, pos) in enumerate(ranked) if pos)
    mean_w = n * (n + 1) / 4.0
    sd_w = math.sqrt(n * (n + 1) * (2 * n + 1) / 24.0)
    z = abs(w_plus - mean_w) / sd_w if sd_w > 0 else 0.0
    return math.erfc(z / math.sqrt(2.0))


def load_rows(exp_dir: Path, include_warmup: bool, include_failed: bool) -> tuple[list[dict], dict | None]:
    manifest_path = exp_dir / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    rows: list[dict] = []

    if manifest is not None:
        for step in manifest.get('steps', []):
            phase = step.get('phase', 'measured')
            if phase == 'warmup' and not include_warmup:
                continue
            art_rel = step.get('artifacts_dir')
            if not art_rel:
                continue
            step_dir = exp_dir / art_rel
            if not step_dir.exists():
                continue
            for res_file in sorted(step_dir.rglob('results.json')):
                row = json.loads(res_file.read_text())
                if row.get('status') != 'success' and not include_failed:
                    continue
                row['phase'] = phase
                row['round'] = step.get('round')
                row['position'] = step.get('position')
                rows.append(row)
    else:
        for res_file in sorted(exp_dir.rglob('results.json')):
            row = json.loads(res_file.read_text())
            if row.get('status') != 'success' and not include_failed:
                continue
            row.setdefault('phase', 'measured')
            row.setdefault('round', row.get('run_id'))
            row.setdefault('position', None)
            rows.append(row)

    return rows, manifest


def extract_component_artifact_metadata(exp_dir: Path, manifest: dict | None) -> dict[str, dict]:
    """Extract SBOM component counts & Trivy CVE counts from the latest measured L5 run."""
    meta: dict[str, dict] = {}
    search_dirs: list[Path] = []
    if manifest is not None:
        for step in reversed(manifest.get('steps', [])):
            if step.get('phase') == 'measured' and step.get('level') == 'L5' and step.get('artifacts_dir'):
                search_dirs.append(exp_dir / step['artifacts_dir'])
                break
    if not search_dirs:
        search_dirs = [exp_dir]

    for root in search_dirs:
        if not root.exists():
            continue
        for opa_file in sorted(root.rglob('opa-policy-result.json')):
            res_file = opa_file.with_name('results.json')
            if not res_file.exists():
                continue
            comp = json.loads(res_file.read_text()).get('component')
            if not comp or comp in meta:
                continue
            opa = json.loads(opa_file.read_text())
            s = opa.get('summary', {})
            v = s.get('vulnerabilities', {})
            src_v = v.get('source', {})
            img_v = v.get('image', {})
            meta[comp] = {
                'component': comp,
                'stack': COMPONENT_STACKS.get(comp, ''),
                'sbom_source_components': s.get('sbom_source_components'),
                'sbom_image_components': s.get('sbom_image_components'),
                'source_vulns_total': src_v.get('total'),
                'source_vulns_critical': src_v.get('CRITICAL'),
                'image_vulns_total': img_v.get('total'),
                'image_vulns_critical': img_v.get('CRITICAL'),
                'image_vulns_high': img_v.get('HIGH'),
                'opa_warnings': opa.get('warn_count'),
            }
    return meta


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='') as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def fmt(val: float | int | None, suffix: str = '') -> str:
    if val is None:
        return '-'
    if isinstance(val, int):
        return f'{val}{suffix}'
    return f'{val:.3f}{suffix}'


def fmt_pct(val: float | None) -> str:
    if val is None:
        return '-'
    return f'{val:+.2f}%'


def fmt_delta(val: float | None) -> str:
    if val is None:
        return '-'
    return f'{val:+.3f}s'


def fmt_p(val: float | None) -> str:
    if val is None:
        return '-'
    if val < 0.0001:
        return '<0.0001'
    return f'{val:.4f}'


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment_dir', type=Path, help='Experiment directory (e.g. experiments/results/exp-...)')
    parser.add_argument('--include-warmup', action='store_true', help='Include warmup phase rows in statistics')
    parser.add_argument('--include-failed', action='store_true', help='Include failed component rows in all-runs.csv')
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    exp_dir = args.experiment_dir.resolve()
    if not exp_dir.exists():
        sys.exit(f'Directory not found: {exp_dir}')

    rows, manifest = load_rows(exp_dir, args.include_warmup, args.include_failed)
    if not rows:
        sys.exit(f'No matching results.json files found under {exp_dir}')

    summary_dir = exp_dir / 'summary'
    summary_dir.mkdir(parents=True, exist_ok=True)

    # 1. Master tidy CSV (all-runs.csv)
    all_runs_fields = [
        'phase',
        'round',
        'position',
        'level',
        'component',
        'status',
        'commit_sha',
        'run_id',
        'run_attempt',
        'runner',
        'started_at_utc',
        'finished_at_utc',
        'image',
        'image_digest',
        'syft_version',
        'trivy_version',
        'trivy_db_updated_at',
        'cosign_version',
        'opa_version',
        *(f'{s}_seconds' for s in STAGE_ORDER),
        'total_seconds',
    ]
    rows.sort(
        key=lambda r: (
            str(r.get('phase', '')),
            int(r['round']) if str(r.get('round', '')).isdigit() else 0,
            LEVEL_ORDER.index(r['level']) if r.get('level') in LEVEL_ORDER else 99,
            COMPONENT_ORDER.index(r['component']) if r.get('component') in COMPONENT_ORDER else 99,
        )
    )
    write_csv(summary_dir / 'all-runs.csv', all_runs_fields, rows)

    present_levels = [lvl for lvl in LEVEL_ORDER if any(r.get('level') == lvl for r in rows)]
    success_rows = [r for r in rows if r.get('status') == 'success' and r.get('total_seconds') is not None]

    # 2. Per-(level, component) statistics (pooled + paired L5 vs L0 by round)
    comp_buckets: dict[tuple[str, str], list[float]] = defaultdict(list)
    comp_by_round: dict[tuple[str, str, int], float] = {}
    for r in success_rows:
        comp_buckets[(r['level'], r['component'])].append(float(r['total_seconds']))
        if str(r.get('round', '')).isdigit():
            comp_by_round[(r['level'], r['component'], int(r['round']))] = float(r['total_seconds'])

    comp_medians: dict[tuple[str, str], float] = {}
    comp_stat_rows: list[dict] = []
    for lvl in present_levels:
        for comp in COMPONENT_ORDER:
            vals = comp_buckets.get((lvl, comp), [])
            if not vals:
                continue
            stats = summarize(vals)
            med = stats['median']
            assert isinstance(med, float)
            comp_medians[(lvl, comp)] = med
            base = comp_medians.get(('L0', comp))
            prev_lvl = LEVEL_ORDER[LEVEL_ORDER.index(lvl) - 1] if lvl in LEVEL_ORDER and LEVEL_ORDER.index(lvl) > 0 else None
            prev = comp_medians.get((prev_lvl, comp)) if prev_lvl else None
            abs_vs_l0 = round(med - base, 4) if base is not None else None
            rel_vs_l0 = round(((med - base) / base) * 100.0, 2) if base and base > 0 else None
            delta_prev = round(med - prev, 4) if prev is not None else None

            # Paired within-round delta vs L0 for this component
            rounds_here = sorted(rnd for (l, c, rnd) in comp_by_round if l == lvl and c == comp and ('L0', comp, rnd) in comp_by_round)
            paired_diffs = [comp_by_round[(lvl, comp, rnd)] - comp_by_round[('L0', comp, rnd)] for rnd in rounds_here]
            paired_rels = [
                ((comp_by_round[(lvl, comp, rnd)] - comp_by_round[('L0', comp, rnd)]) / comp_by_round[('L0', comp, rnd)]) * 100.0
                for rnd in rounds_here
                if comp_by_round[('L0', comp, rnd)] > 0
            ]
            comp_stat_rows.append({
                'level': lvl,
                'component': comp,
                **stats,
                'abs_overhead_vs_l0_s': abs_vs_l0,
                'rel_overhead_vs_l0_pct': rel_vs_l0,
                'paired_vs_l0_median_s': round(statistics.median(paired_diffs), 4) if paired_diffs else None,
                'paired_vs_l0_rel_pct': round(statistics.median(paired_rels), 2) if paired_rels else None,
                'delta_vs_prev_level_s': delta_prev,
            })

    write_csv(
        summary_dir / 'component-stats.csv',
        [
            'level', 'component', 'n', 'median', 'mean', 'std', 'iqr', 'min', 'p95', 'max',
            'abs_overhead_vs_l0_s', 'rel_overhead_vs_l0_pct', 'paired_vs_l0_median_s',
            'paired_vs_l0_rel_pct', 'delta_vs_prev_level_s',
        ],
        comp_stat_rows,
    )

    # 3. Full 7-component application pipeline totals per (level, round, run_id)
    run_totals: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    run_round_map: dict[tuple[str, str], int | None] = {}
    for r in success_rows:
        key = (r['level'], str(r['run_id']))
        run_totals[key][r['component']] = float(r['total_seconds'])
        run_round_map[key] = int(r['round']) if str(r.get('round', '')).isdigit() else None

    pipeline_buckets: dict[str, list[float]] = defaultdict(list)
    pipeline_by_round: dict[tuple[str, int], float] = {}
    incomplete_runs: list[tuple[str, str, int]] = []
    for (lvl, run_id), comp_map in run_totals.items():
        if len(comp_map) == len(COMPONENT_ORDER):
            total = sum(comp_map.values())
            pipeline_buckets[lvl].append(total)
            rnd = run_round_map[(lvl, run_id)]
            if rnd is not None:
                pipeline_by_round[(lvl, rnd)] = total
        else:
            incomplete_runs.append((lvl, run_id, len(comp_map)))

    # Write per-round 7-component totals CSV (handy for Excel formulas & plotting!)
    all_rounds = sorted({rnd for (_lvl, rnd) in pipeline_by_round})
    round_total_rows: list[dict] = []
    for rnd in all_rounds:
        rrow: dict[str, object] = {'round': rnd}
        for lvl in present_levels:
            val = pipeline_by_round.get((lvl, rnd))
            rrow[lvl] = round(val, 4) if val is not None else None
        round_total_rows.append(rrow)
    write_csv(summary_dir / 'round-totals.csv', ['round', *present_levels], round_total_rows)

    pipeline_medians: dict[str, float] = {}
    pipeline_stat_rows: list[dict] = []
    paired_stat_rows: list[dict] = []
    for lvl in present_levels:
        vals = pipeline_buckets.get(lvl, [])
        if not vals:
            continue
        stats = summarize(vals)
        med = stats['median']
        assert isinstance(med, float)
        pipeline_medians[lvl] = med
        base = pipeline_medians.get('L0')
        prev_lvl = LEVEL_ORDER[LEVEL_ORDER.index(lvl) - 1] if lvl in LEVEL_ORDER and LEVEL_ORDER.index(lvl) > 0 else None
        prev = pipeline_medians.get(prev_lvl) if prev_lvl else None
        abs_vs_l0 = round(med - base, 4) if base is not None else None
        rel_vs_l0 = round(((med - base) / base) * 100.0, 2) if base and base > 0 else None
        delta_prev = round(med - prev, 4) if prev is not None else None
        pipeline_stat_rows.append({
            'level': lvl,
            **stats,
            'abs_overhead_vs_l0_s': abs_vs_l0,
            'rel_overhead_vs_l0_pct': rel_vs_l0,
            'delta_vs_prev_level_s': delta_prev,
        })

        # Paired-by-round stats (within-round diffs cancel session/environmental shifts)
        common_l0 = [rnd for rnd in all_rounds if (lvl, rnd) in pipeline_by_round and ('L0', rnd) in pipeline_by_round]
        diffs_l0 = [pipeline_by_round[(lvl, rnd)] - pipeline_by_round[('L0', rnd)] for rnd in common_l0]
        rels_l0 = [
            ((pipeline_by_round[(lvl, rnd)] - pipeline_by_round[('L0', rnd)]) / pipeline_by_round[('L0', rnd)]) * 100.0
            for rnd in common_l0
            if pipeline_by_round[('L0', rnd)] > 0
        ]
        s_l0 = summarize(diffs_l0)
        p_l0 = wilcoxon_pvalue(diffs_l0) if lvl != 'L0' else None

        diffs_prev: list[float] = []
        if prev_lvl:
            common_prev = [rnd for rnd in all_rounds if (lvl, rnd) in pipeline_by_round and (prev_lvl, rnd) in pipeline_by_round]
            diffs_prev = [pipeline_by_round[(lvl, rnd)] - pipeline_by_round[(prev_lvl, rnd)] for rnd in common_prev]
        s_prev = summarize(diffs_prev) if diffs_prev else {}
        p_prev = wilcoxon_pvalue(diffs_prev) if diffs_prev else None

        paired_stat_rows.append({
            'level': lvl,
            'description': LEVEL_DESCRIPTIONS.get(lvl, ''),
            'n_rounds': len(common_l0),
            'pooled_median_s': stats['median'],
            'pooled_mean_s': stats['mean'],
            'pooled_std_s': stats['std'],
            'pooled_p95_s': stats['p95'],
            'paired_vs_l0_median_s': s_l0['median'],
            'paired_vs_l0_mean_s': s_l0['mean'],
            'paired_vs_l0_std_s': s_l0['std'],
            'paired_vs_l0_iqr_s': s_l0['iqr'],
            'paired_vs_l0_p95_s': s_l0['p95'],
            'paired_vs_l0_rel_median_pct': round(statistics.median(rels_l0), 2) if rels_l0 else None,
            'wilcoxon_vs_l0_p': round(p_l0, 8) if p_l0 is not None else None,
            'paired_vs_prev_median_s': s_prev.get('median'),
            'paired_vs_prev_mean_s': s_prev.get('mean'),
            'paired_vs_prev_std_s': s_prev.get('std'),
            'wilcoxon_vs_prev_p': round(p_prev, 8) if p_prev is not None else None,
        })

    write_csv(
        summary_dir / 'pipeline-stats.csv',
        [
            'level', 'n', 'median', 'mean', 'std', 'iqr', 'min', 'p95', 'max',
            'abs_overhead_vs_l0_s', 'rel_overhead_vs_l0_pct', 'delta_vs_prev_level_s',
        ],
        pipeline_stat_rows,
    )
    write_csv(
        summary_dir / 'paired-stats.csv',
        [
            'level', 'description', 'n_rounds', 'pooled_median_s', 'pooled_mean_s',
            'pooled_std_s', 'pooled_p95_s', 'paired_vs_l0_median_s', 'paired_vs_l0_mean_s',
            'paired_vs_l0_std_s', 'paired_vs_l0_iqr_s', 'paired_vs_l0_p95_s',
            'paired_vs_l0_rel_median_pct', 'wilcoxon_vs_l0_p',
            'paired_vs_prev_median_s', 'paired_vs_prev_mean_s', 'paired_vs_prev_std_s',
            'wilcoxon_vs_prev_p',
        ],
        paired_stat_rows,
    )

    # 4. Per-(level, stage) statistics (summed across 7 components per complete run)
    run_stage_totals: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    stage_by_round: dict[tuple[str, int, str], float] = {}
    for r in success_rows:
        lvl = r['level']
        run_id = str(r['run_id'])
        if len(run_totals[(lvl, run_id)]) != len(COMPONENT_ORDER):
            continue
        for stage in STAGE_ORDER:
            val = r.get(f'{stage}_seconds')
            if val is not None:
                run_stage_totals[(lvl, run_id, stage)].append(float(val))

    stage_buckets: dict[tuple[str, str], list[float]] = defaultdict(list)
    for (lvl, run_id, stage), comp_vals in run_stage_totals.items():
        if len(comp_vals) == len(COMPONENT_ORDER):
            s_total = sum(comp_vals)
            stage_buckets[(lvl, stage)].append(s_total)
            rnd = run_round_map[(lvl, run_id)]
            if rnd is not None:
                stage_by_round[(lvl, rnd, stage)] = s_total

    stage_stat_rows: list[dict] = []
    for lvl in present_levels:
        for stage in STAGE_ORDER:
            vals = stage_buckets.get((lvl, stage), [])
            if not vals:
                continue
            stage_stat_rows.append({'level': lvl, 'stage': stage, **summarize(vals)})

    write_csv(
        summary_dir / 'stage-stats.csv',
        ['level', 'stage', 'n', 'median', 'mean', 'std', 'iqr', 'min', 'p95', 'max'],
        stage_stat_rows,
    )

    # 5. Direct security-stages-only breakdown (from L5 runs, plus paired Gatekeeper deploy delta)
    sec_rows: list[dict] = []
    target_lvl = 'L5' if 'L5' in present_levels else present_levels[-1]
    for stage, introduced_at, label in SECURITY_STAGES:
        vals = stage_buckets.get((target_lvl, stage), [])
        if not vals:
            continue
        sec_rows.append({
            'stage': stage,
            'introduced_at': introduced_at,
            'label': label,
            **summarize(vals),
        })

    # Compute share of direct security-stage median sum
    total_direct_sec_median = sum(float(r['median']) for r in sec_rows if r['median'] is not None)
    for r in sec_rows:
        r['share_of_security_pct'] = (
            round((float(r['median']) / total_direct_sec_median) * 100.0, 2)
            if total_direct_sec_median > 0 and r['median'] is not None
            else None
        )
    sec_rows.sort(key=lambda r: float(r['median'] or 0.0), reverse=True)
    write_csv(
        summary_dir / 'security-stages-stats.csv',
        ['stage', 'introduced_at', 'label', 'n', 'median', 'mean', 'std', 'iqr', 'min', 'p95', 'max', 'share_of_security_pct'],
        sec_rows,
    )

    # 6. Component SBOM / Vulnerability artifact metadata
    comp_meta = extract_component_artifact_metadata(exp_dir, manifest)
    comp_meta_rows = [comp_meta[c] for c in COMPONENT_ORDER if c in comp_meta]
    if comp_meta_rows:
        write_csv(
            summary_dir / 'component-metadata.csv',
            [
                'component', 'stack', 'sbom_source_components', 'sbom_image_components',
                'source_vulns_total', 'source_vulns_critical', 'image_vulns_total',
                'image_vulns_critical', 'image_vulns_high', 'opa_warnings',
            ],
            comp_meta_rows,
        )

    # 7. Consistency metadata & enriched Markdown report
    commits = sorted({str(r.get('commit_sha')) for r in success_rows if r.get('commit_sha')})
    trivy_dbs = sorted({str(r.get('trivy_db_updated_at')) for r in success_rows if r.get('trivy_db_updated_at')})

    md: list[str] = [
        f'# Benchmark Summary: `{exp_dir.name}`',
        '',
        f'- **Measured component rows:** {len(success_rows)} (warmup excluded: `{not args.include_warmup}`)',
        f'- **Commits observed:** {", ".join(f"`{c[:12]}`" for c in commits) or "-"}',
        f'- **Trivy DB snapshots:** {", ".join(f"`{d}`" for d in trivy_dbs) or "-"}',
    ]
    if manifest and manifest.get('host'):
        h = manifest['host']
        md.append(
            f'- **Host:** `{h.get("hostname")}` | {h.get("cpu_model")} ({h.get("cpu_count")} cores, {h.get("mem_total_gib")} GiB RAM) | Docker `{h.get("docker_version")}`'
        )
    if incomplete_runs:
        md.append(f'- **Incomplete workflow runs excluded from 7-component totals:** {len(incomplete_runs)}')

    md += [
        '',
        '## Table 1 — Cumulative End-to-End & Paired-by-Round Overhead (All 7 Components)',
        '',
        '| Level | Added Security Control | n | Pooled Median (s) | Mean ± SD (s) | p95 (s) | Paired vs L0 | Paired Rel vs L0 | Wilcoxon p (vs L0) | Paired Δ vs Prev | Wilcoxon p (vs Prev) |',
        '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for r in paired_stat_rows:
        mean_sd = f'{r["pooled_mean_s"]:.3f} ± {r["pooled_std_s"]:.3f}' if r['pooled_mean_s'] is not None else '-'
        md.append(
            f'| **{r["level"]}** | {r["description"]} | {r["n_rounds"]} | {fmt(r["pooled_median_s"])} | {mean_sd} | '
            f'{fmt(r["pooled_p95_s"])} | {fmt_delta(r["paired_vs_l0_median_s"])} | {fmt_pct(r["paired_vs_l0_rel_median_pct"])} | '
            f'{fmt_p(r["wilcoxon_vs_l0_p"])} | {fmt_delta(r["paired_vs_prev_median_s"])} | {fmt_p(r["wilcoxon_vs_prev_p"])} |'
        )

    if sec_rows:
        md += [
            '',
            f'## Table 2 — Direct Security-Stage Cost Breakdown ({target_lvl}, Ranked by 7-Component Median)',
            '',
            '| Stage | Level | Control | Median (s) | Mean (s) | p95 (s) | Share of Security Time |',
            '|---|---|---|---:|---:|---:|---:|',
        ]
        for r in sec_rows:
            share = f'{r["share_of_security_pct"]:.1f}%' if r['share_of_security_pct'] is not None else '-'
            md.append(
                f'| `{r["stage"]}` | {r["introduced_at"]} | {r["label"]} | {fmt(r["median"])} | '
                f'{fmt(r["mean"])} | {fmt(r["p95"])} | {share} |'
            )
        md.append(f'| **Total direct security stages** | — | Sum of 9 security stages | **{total_direct_sec_median:.3f}** | — | — | **100.0%** |')

    md += [
        '',
        '## Table 3 — Per-Stage Medians (Summed Across All 7 Components)',
        '',
        '| Stage | ' + ' | '.join(present_levels) + ' |',
        '|---|' + '|'.join('---:' for _ in present_levels) + '|',
    ]
    stage_med_lookup = {(r['level'], r['stage']): r['median'] for r in stage_stat_rows}
    for stage in STAGE_ORDER:
        if not any((lvl, stage) in stage_med_lookup for lvl in present_levels):
            continue
        cells = [fmt(stage_med_lookup.get((lvl, stage))) for lvl in present_levels]
        md.append(f'| `{stage}` | ' + ' | '.join(cells) + ' |')

    md += [
        '',
        '## Table 4 — Per-Component Medians & Ecosystem Characteristics',
        '',
        '| Component | Stack | Src / Img SBOM | ' + ' | '.join(present_levels) + ' | Paired L5 vs L0 |',
        '|---|---|---:|' + '|'.join('---:' for _ in present_levels) + '|---:|',
    ]
    paired_comp_l5 = {
        r['component']: (r['paired_vs_l0_median_s'], r['paired_vs_l0_rel_pct'])
        for r in comp_stat_rows
        if r['level'] == 'L5'
    }
    for comp in COMPONENT_ORDER:
        cells = [fmt(comp_medians.get((lvl, comp))) for lvl in present_levels]
        cm = comp_meta.get(comp, {})
        sbom_str = (
            f'{cm["sbom_source_components"]} / {cm["sbom_image_components"]}'
            if cm.get('sbom_source_components') is not None
            else '-'
        )
        p_abs, p_rel = paired_comp_l5.get(comp, (None, None))
        delta = f'{p_abs:+.3f}s ({p_rel:+.1f}%)' if (p_abs is not None and p_rel is not None) else '-'
        md.append(f'| `{comp}` | {COMPONENT_STACKS.get(comp, "")} | {sbom_str} | ' + ' | '.join(cells) + f' | {delta} |')

    summary_md_path = summary_dir / 'summary.md'
    summary_md_path.write_text('\n'.join(md) + '\n')

    print(f'Wrote aggregated results to {summary_dir}:')
    for fname in (
        'all-runs.csv',
        'round-totals.csv',
        'pipeline-stats.csv',
        'paired-stats.csv',
        'component-stats.csv',
        'stage-stats.csv',
        'security-stages-stats.csv',
        'component-metadata.csv',
        'summary.md',
    ):
        if (summary_dir / fname).exists():
            print(f'  - {summary_dir / fname}')


if __name__ == '__main__':
    main()
