#!/usr/bin/env python3
"""Generate publication-ready thesis figures (PNG 300 DPI + vector PDF & SVG)
from an analyzed benchmark experiment directory.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

LEVEL_ORDER = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5')
COMPONENT_ORDER = (
    'inventory',
    'payments',
    'orders',
    'api-gateway',
    'notifications',
    'analytics',
    'frontend',
)
SECURITY_GROUPS = [
    ('Baseline CI/CD', ('checkout', 'install', 'test', 'build', 'push', 'deploy'), '#64748B'),
    ('L1: Syft SBOMs', ('sbom_source', 'sbom_image'), '#E69F00'),
    ('L2: Trivy Scan', ('scan_source', 'scan_image'), '#56B4E9'),
    ('L3: Cosign Sign/Verify', ('sign_image', 'verify_image'), '#009E73'),
    ('L4: SLSA Provenance', ('attest_provenance', 'verify_provenance'), '#CC79A7'),
    ('L5: OPA Policy', ('policy_eval',), '#D55E00'),
]
LEVEL_COLORS = {
    'L0': '#64748B',
    'L1': '#E69F00',
    'L2': '#56B4E9',
    'L3': '#009E73',
    'L4': '#CC79A7',
    'L5': '#D55E00',
}


def setup_style() -> None:
    plt.rcParams.update({
        'font.family': 'DejaVu Sans',
        'font.size': 10,
        'axes.titlesize': 12,
        'axes.titleweight': 'bold',
        'axes.labelsize': 10.5,
        'axes.spines.top': False,
        'axes.spines.right': False,
        'axes.grid': True,
        'grid.alpha': 0.25,
        'grid.linestyle': '--',
        'legend.frameon': True,
        'legend.framealpha': 0.9,
        'legend.edgecolor': '#CBD5E1',
        'figure.facecolor': 'white',
        'axes.facecolor': 'white',
    })


def save_fig(fig: plt.Figure, out_dir: Path, stem: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for ext in ('png', 'pdf', 'svg'):
        kwargs = {'dpi': 300} if ext == 'png' else {}
        fig.savefig(out_dir / f'{stem}.{ext}', bbox_inches='tight', **kwargs)
    plt.close(fig)


def read_csv_rows(path: Path) -> list[dict]:
    with path.open() as fh:
        return list(csv.DictReader(fh))


def plot_fig1_cumulative_stages(summary_dir: Path, fig_dir: Path) -> None:
    stage_rows = read_csv_rows(summary_dir / 'stage-stats.csv')
    paired_rows = {r['level']: r for r in read_csv_rows(summary_dir / 'paired-stats.csv')}
    stage_med = {(r['level'], r['stage']): float(r['median']) for r in stage_rows if r['median']}

    levels = [lvl for lvl in LEVEL_ORDER if lvl in paired_rows]
    x = np.arange(len(levels))

    fig, ax = plt.subplots(figsize=(10.2, 5.6))
    bottoms = np.zeros(len(levels))
    for label, stages, color in SECURITY_GROUPS:
        heights = np.array([sum(stage_med.get((lvl, s), 0.0) for s in stages) for lvl in levels])
        ax.bar(x, heights, width=0.56, bottom=bottoms, label=label, color=color, edgecolor='white', linewidth=0.6)
        bottoms += heights

    for i, lvl in enumerate(levels):
        pr = paired_rows[lvl]
        rel = float(pr['paired_vs_l0_rel_median_pct']) if pr['paired_vs_l0_rel_median_pct'] else 0.0
        delta = float(pr['paired_vs_l0_median_s']) if pr['paired_vs_l0_median_s'] else 0.0
        top_txt = f'{bottoms[i]:.1f}s' if lvl == 'L0' else f'{bottoms[i]:.1f}s\n({delta:+.1f}s\n{rel:+.1f}%)'
        ax.text(x[i], bottoms[i] + 0.9, top_txt, ha='center', va='bottom', fontsize=8.4, fontweight='bold', color='#1E293B')

    ax.set_xticks(x)
    ax.set_xticklabels(levels, fontweight='bold')
    ax.set_ylabel('7-Component Summed Stage Medians (seconds)')
    ax.set_title('Cumulative CI/CD Pipeline Time by Security Level (L0–L5)', pad=36)
    ax.set_ylim(0, max(bottoms) * 1.24)
    ax.set_axisbelow(True)
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, 1.12), ncol=3, fontsize=8.8)
    save_fig(fig, fig_dir, 'fig1_cumulative_stages')


def plot_fig2_paired_boxplot(summary_dir: Path, fig_dir: Path) -> None:
    round_rows = read_csv_rows(summary_dir / 'round-totals.csv')
    paired_rows = {r['level']: r for r in read_csv_rows(summary_dir / 'paired-stats.csv')}
    levels = [lvl for lvl in ('L1', 'L2', 'L3', 'L4', 'L5') if lvl in paired_rows]

    data = []
    for lvl in levels:
        diffs = [float(r[lvl]) - float(r['L0']) for r in round_rows if r.get(lvl) and r.get('L0')]
        data.append(diffs)

    fig, ax = plt.subplots(figsize=(9.2, 5.2))
    bp = ax.boxplot(
        data,
        positions=np.arange(len(levels)),
        widths=0.45,
        patch_artist=True,
        showfliers=False,
        medianprops={'color': '#0F172A', 'linewidth': 2.0},
        whiskerprops={'color': '#475569', 'linewidth': 1.2},
        capprops={'color': '#475569', 'linewidth': 1.2},
    )
    rng = np.random.default_rng(7)
    for i, (patch, lvl, vals) in enumerate(zip(bp['boxes'], levels, data)):
        patch.set_facecolor(LEVEL_COLORS[lvl])
        patch.set_alpha(0.65)
        patch.set_edgecolor('#1E293B')
        jitter = rng.uniform(-0.14, 0.14, size=len(vals))
        ax.scatter(np.full(len(vals), i) + jitter, vals, color='#1E293B', alpha=0.55, s=18, zorder=3)
        med = statistics.median(vals)
        rel = float(paired_rows[lvl]['paired_vs_l0_rel_median_pct'])
        ax.text(i, max(vals) + 0.65, f'{med:+.2f}s\n({rel:+.1f}%)', ha='center', va='bottom', fontsize=8.8, fontweight='bold')

    ax.set_xticks(np.arange(len(levels)))
    ax.set_xticklabels([f'{lvl}\n(n={len(v)})' for lvl, v in zip(levels, data)], fontweight='bold')
    ax.set_ylabel('Paired Overhead vs. L0 per Round: L_k[r] − L0[r] (seconds)')
    ax.set_title('Within-Round Paired Security Overhead Distribution Across L1–L5')
    all_vals = [v for sub in data for v in sub]
    ax.set_ylim(min(all_vals) - 2.0, max(all_vals) + 3.8)
    ax.set_axisbelow(True)
    save_fig(fig, fig_dir, 'fig2_paired_overhead_boxplot')


def plot_fig3_per_component(summary_dir: Path, fig_dir: Path) -> None:
    comp_rows = read_csv_rows(summary_dir / 'component-stats.csv')
    meta_path = summary_dir / 'component-metadata.csv'
    meta = {r['component']: r for r in read_csv_rows(meta_path)} if meta_path.exists() else {}

    l0_med = {r['component']: float(r['median']) for r in comp_rows if r['level'] == 'L0'}
    l5_med = {r['component']: float(r['median']) for r in comp_rows if r['level'] == 'L5'}
    l5_p_abs = {r['component']: float(r['paired_vs_l0_median_s']) for r in comp_rows if r['level'] == 'L5'}
    l5_p_rel = {r['component']: float(r['paired_vs_l0_rel_pct']) for r in comp_rows if r['level'] == 'L5'}

    comps = [c for c in COMPONENT_ORDER if c in l0_med and c in l5_med]
    y = np.arange(len(comps))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 5.2), sharey=True)

    h = 0.36
    ax1.barh(y - h / 2, [l0_med[c] for c in comps], height=h, color='#64748B', label='L0 (Baseline)')
    ax1.barh(y + h / 2, [l5_med[c] for c in comps], height=h, color='#D55E00', label='L5 (Full Security)')
    for i, c in enumerate(comps):
        ax1.text(l5_med[c] + 0.18, y[i] + h / 2, f'+{l5_p_abs[c]:.2f}s', va='center', fontsize=8.8, fontweight='bold', color='#9A3412')
    ax1.set_xlabel('Median Component Pipeline Time (seconds)')
    ax1.set_title('A. Baseline (L0) vs. Full Security (L5)')
    ax1.set_xlim(0, max(l5_med.values()) * 1.28)
    ax1.legend(loc='upper right', fontsize=9)
    ax1.set_axisbelow(True)

    rels = [l5_p_rel[c] for c in comps]
    bars = ax2.barh(y, rels, height=0.54, color='#0072B2', alpha=0.85)
    for bar, c, rel in zip(bars, comps, rels):
        sbom_img = meta.get(c, {}).get('sbom_image_components')
        note = f' ({sbom_img} img pkgs)' if sbom_img else ''
        ax2.text(rel + 2.2, bar.get_y() + bar.get_height() / 2, f'+{rel:.1f}%{note}', va='center', fontsize=8.5, fontweight='bold')
    ax2.set_xlabel('Paired Relative Overhead: L5 vs. L0 (%)')
    ax2.set_title('B. Relative Security Overhead & Image Complexity')
    ax2.set_xlim(0, max(rels) * 1.58)
    ax2.set_axisbelow(True)

    ax1.set_yticks(y)
    ax1.set_yticklabels(comps, fontweight='bold')
    ax1.invert_yaxis()
    fig.suptitle('Per-Component CI/CD Security Overhead Across Application Ecosystems', fontsize=13, fontweight='bold', y=1.02)
    fig.tight_layout()
    save_fig(fig, fig_dir, 'fig3_per_component_overhead')


def plot_fig4_security_stages_ranked(summary_dir: Path, fig_dir: Path) -> None:
    sec_rows = read_csv_rows(summary_dir / 'security-stages-stats.csv')
    if not sec_rows:
        return
    sec_rows.sort(key=lambda r: float(r['median']), reverse=True)

    labels = [f"{r['label']}\n({r['introduced_at']}: {r['stage']})" for r in sec_rows]
    medians = [float(r['median']) for r in sec_rows]
    p95s = [float(r['p95']) for r in sec_rows]
    shares = [float(r['share_of_security_pct']) for r in sec_rows]
    colors = [LEVEL_COLORS[r['introduced_at']] for r in sec_rows]

    y = np.arange(len(sec_rows))
    fig, ax = plt.subplots(figsize=(9.8, 5.6))
    ax.barh(y, medians, height=0.6, color=colors, alpha=0.85, edgecolor='#1E293B', linewidth=0.5, label='Median (7-comp sum)')
    ax.scatter(p95s, y, color='#0F172A', marker='D', s=28, zorder=4, label='p95 (7-comp sum)')

    for i, (med, p95, share) in enumerate(zip(medians, p95s, shares)):
        ax.text(max(med, p95) + 0.16, y[i], f'{med:.2f}s ({share:.1f}%)', va='center', fontsize=8.8, fontweight='bold')

    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=9)
    ax.invert_yaxis()
    ax.set_xlabel('Time Across All 7 Components (seconds)')
    ax.set_title('Ranked L5 Security-Stage Costs (Median & p95, Share of Total Security Time)')
    ax.set_xlim(0, max(p95s) * 1.24)
    ax.legend(loc='lower right', fontsize=9)
    ax.set_axisbelow(True)
    save_fig(fig, fig_dir, 'fig4_security_stages_ranked')


def plot_fig5_stability(summary_dir: Path, fig_dir: Path) -> None:
    all_rows = read_csv_rows(summary_dir / 'all-runs.csv')
    round_rows = read_csv_rows(summary_dir / 'round-totals.csv')
    rounds = [int(r['round']) for r in round_rows]

    # Sum L5 security groups per round
    l5_groups: dict[str, dict[int, float]] = {name: defaultdict(float) for name, _, _ in SECURITY_GROUPS if name != 'Baseline CI/CD'}
    for r in all_rows:
        if r['level'] != 'L5' or r['status'] != 'success':
            continue
        rnd = int(r['round'])
        for name, stages, _ in SECURITY_GROUPS:
            if name == 'Baseline CI/CD':
                continue
            for s in stages:
                v = r.get(f'{s}_seconds')
                if v:
                    l5_groups[name][rnd] += float(v)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10.5, 6.8), sharex=True)

    # Panel A: Security stages stability across R1..R24
    for name, _stages, color in SECURITY_GROUPS:
        if name == 'Baseline CI/CD':
            continue
        ys = [l5_groups[name].get(rnd, np.nan) for rnd in rounds]
        ax1.plot(rounds, ys, marker='o', markersize=4, linewidth=1.6, label=name, color=color)
    ax1.set_ylabel('7-Component Stage Sum (s)')
    ax1.set_title('A. Security-Control Stage Stability Across Rounds 1–24 (L5)')
    ax1.set_ylim(0, max(max(v.values()) for v in l5_groups.values() if v) * 1.12)
    ax1.legend(loc='center left', bbox_to_anchor=(0.01, 0.52), ncol=3, fontsize=8.5)
    ax1.set_axisbelow(True)

    # Panel B: End-to-end L0 vs L5 + paired delta (showing R16 session shift cancels cleanly!)
    l0_y = [float(r['L0']) for r in round_rows]
    l5_y = [float(r['L5']) for r in round_rows]
    diff_y = [a - b for a, b in zip(l5_y, l0_y)]

    ax2.plot(rounds, l0_y, marker='s', markersize=4, linewidth=1.6, color='#64748B', label='L0 Total (Baseline)')
    ax2.plot(rounds, l5_y, marker='o', markersize=4, linewidth=1.6, color='#D55E00', label='L5 Total (Full Security)')
    ax2.plot(rounds, diff_y, marker='^', markersize=4, linewidth=1.8, linestyle='--', color='#0072B2', label='Paired Delta (L5 − L0)')
    if max(rounds) >= 16:
        ax2.axvline(15.5, color='#94A3B8', linestyle=':', linewidth=1.4)
        ax2.text(15.7, max(l5_y) * 0.90, 'Post-resume session\n(test stage +7.1s on all levels)', fontsize=8.2, color='#475569', va='top')
    ax2.set_xlabel('Benchmark Round (Rotated Level Order)')
    ax2.set_ylabel('7-Component Pipeline Time (s)')
    ax2.set_title('B. End-to-End L0 vs. L5 Totals and Paired Delta Stability')
    ax2.set_xticks(rounds)
    ax2.set_ylim(max(0, min(diff_y) - 9), max(l5_y) * 1.08)
    ax2.legend(loc='lower right', ncol=3, fontsize=8.5)
    ax2.set_axisbelow(True)

    fig.tight_layout()
    save_fig(fig, fig_dir, 'fig5_stability_across_rounds')


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment_dir', type=Path, help='Experiment directory (e.g. experiments/results/exp-...)')
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    exp_dir = args.experiment_dir.resolve()
    summary_dir = exp_dir / 'summary'
    if not (summary_dir / 'paired-stats.csv').exists():
        sys.exit(f'Missing {summary_dir / "paired-stats.csv"}. Run analyze-results.py first.')

    setup_style()
    fig_dir = exp_dir / 'figures'
    plot_fig1_cumulative_stages(summary_dir, fig_dir)
    plot_fig2_paired_boxplot(summary_dir, fig_dir)
    plot_fig3_per_component(summary_dir, fig_dir)
    plot_fig4_security_stages_ranked(summary_dir, fig_dir)
    plot_fig5_stability(summary_dir, fig_dir)

    print(f'Generated 5 publication-ready figures (PNG/PDF/SVG) in {fig_dir}:')
    for f in sorted(fig_dir.glob('*.png')):
        print(f'  - {f.name} (+ .pdf, .svg)')


if __name__ == '__main__':
    main()
