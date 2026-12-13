#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "openpyxl>=3.1.5",
# ]
# ///
"""Export benchmark summary tables, live Excel formulas, raw data, and native
Excel charts into a formatted multi-sheet workbook (benchmark-results.xlsx).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill(start_color='1E293B', end_color='1E293B', fill_type='solid')
HEADER_FONT = Font(name='Calibri', size=10.5, bold=True, color='FFFFFF')
TITLE_FONT = Font(name='Calibri', size=14, bold=True, color='0F172A')
SUBTITLE_FONT = Font(name='Calibri', size=11, bold=True, color='1E293B')
BOLD_FONT = Font(name='Calibri', size=10.5, bold=True, color='0F172A')
BODY_FONT = Font(name='Calibri', size=10.5, color='0F172A')
ZEBRA_FILL = PatternFill(start_color='F8FAFC', end_color='F8FAFC', fill_type='solid')
TOTAL_FILL = PatternFill(start_color='E2E8F0', end_color='E2E8F0', fill_type='solid')
THIN_BORDER = Border(
    left=Side(style='thin', color='CBD5E1'),
    right=Side(style='thin', color='CBD5E1'),
    top=Side(style='thin', color='CBD5E1'),
    bottom=Side(style='thin', color='CBD5E1'),
)


def read_csv_rows(path: Path) -> tuple[list[str], list[dict]]:
    with path.open() as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def coerce(value: str | None):
    if value is None or value == '':
        return None
    try:
        if '.' not in value and 'e' not in value.lower():
            return int(value)
        return float(value)
    except ValueError:
        return value


def style_table_header(ws, row_idx: int, col_count: int) -> None:
    ws.row_dimensions[row_idx].height = 24
    for c in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=c)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = THIN_BORDER


def style_data_rows(ws, start_row: int, end_row: int, col_count: int, number_formats: dict[int, str] | None = None) -> None:
    number_formats = number_formats or {}
    for r in range(start_row, end_row + 1):
        fill = ZEBRA_FILL if (r - start_row) % 2 == 1 else None
        for c in range(1, col_count + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = BODY_FONT
            cell.border = THIN_BORDER
            if fill is not None:
                cell.fill = fill
            if c in number_formats and cell.value is not None:
                cell.number_format = number_formats[c]
            if isinstance(cell.value, (int, float)) or (isinstance(cell.value, str) and cell.value.startswith('=')):
                cell.alignment = Alignment(horizontal='right', vertical='center')
            else:
                cell.alignment = Alignment(horizontal='left', vertical='center')


def auto_fit_columns(ws, min_width: int = 10, max_width: int = 42) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = min_width
        for cell in col:
            val = '' if cell.value is None else str(cell.value)
            if val.startswith('='):
                longest = max(longest, 12)
            else:
                longest = max(longest, len(val) + 3)
        ws.column_dimensions[col_letter].width = min(longest, max_width)


def build_overview_sheet(wb: Workbook, exp_dir: Path, summary_dir: Path) -> None:
    ws = wb.active
    ws.title = 'Overview'
    ws.views.sheetView[0].showGridLines = True

    manifest_path = exp_dir / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    host = manifest.get('host', {})

    ws['A1'] = f'CI/CD Supply Chain Security Benchmark — {exp_dir.name}'
    ws['A1'].font = TITLE_FONT

    meta_rows = [
        ('Repository', f"{manifest.get('repo', '-')}@{manifest.get('ref', '-')}"),
        ('Commit SHA', host.get('git_commit_sha', '-')),
        ('Host', f"{host.get('hostname', '-')} | {host.get('cpu_model', '-')} ({host.get('cpu_count', '-')} cores, {host.get('mem_total_gib', '-')} GiB RAM)"),
        ('Container Runtime', f"Docker {host.get('docker_version', '-')} | {host.get('kind_version', '-')}"),
        ('Design', f"N={manifest.get('repetitions', '-')} rounds × {len(manifest.get('levels', []))} levels ({manifest.get('order', '-')} order, warmup={manifest.get('warmup_level', '-')})"),
        ('Window (UTC)', f"{manifest.get('created_at_utc', '-')} → {manifest.get('finished_at_utc', '-')}"),
    ]
    for idx, (k, v) in enumerate(meta_rows, start=3):
        ws.cell(row=idx, column=1, value=k).font = BOLD_FONT
        ws.cell(row=idx, column=2, value=v).font = BODY_FONT

    start_row = 11
    ws.cell(row=start_row - 1, column=1, value='Table 1 — Cumulative End-to-End & Paired-by-Round Overhead (7-Component Totals)').font = SUBTITLE_FONT
    headers = [
        'Level', 'Security Control Added', 'Rounds (n)', 'Pooled Median (s)', 'Pooled Mean (s)',
        'Pooled SD (s)', 'Pooled p95 (s)', 'Paired Overhead vs L0 (s)', 'Paired Overhead vs L0 (%)',
        'Wilcoxon p (vs L0)', 'Paired Delta vs Prev (s)', 'Wilcoxon p (vs Prev)',
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=start_row, column=c, value=h)
    style_table_header(ws, start_row, len(headers))

    _, paired_rows = read_csv_rows(summary_dir / 'paired-stats.csv')
    for offset, r in enumerate(paired_rows, start=1):
        row_idx = start_row + offset
        rel_frac = (float(r['paired_vs_l0_rel_median_pct']) / 100.0) if r.get('paired_vs_l0_rel_median_pct') else 0.0
        vals = [
            r['level'],
            r['description'],
            coerce(r['n_rounds']),
            coerce(r['pooled_median_s']),
            coerce(r['pooled_mean_s']),
            coerce(r['pooled_std_s']),
            coerce(r['pooled_p95_s']),
            coerce(r['paired_vs_l0_median_s']),
            rel_frac,
            coerce(r['wilcoxon_vs_l0_p']),
            coerce(r['paired_vs_prev_median_s']),
            coerce(r['wilcoxon_vs_prev_p']),
        ]
        for c, v in enumerate(vals, start=1):
            ws.cell(row=row_idx, column=c, value=v)

    end_row = start_row + len(paired_rows)
    style_data_rows(
        ws,
        start_row + 1,
        end_row,
        len(headers),
        {
            3: '0',
            4: '0.000',
            5: '0.000',
            6: '0.000',
            7: '0.000',
            8: '+0.000;-0.000;0.000',
            9: '+0.0%;-0.0%;0.0%',
            10: '0.0000',
            11: '+0.000;-0.000;0.000',
            12: '0.0000',
        },
    )

    # Native Excel chart: Paired Overhead vs L0 (seconds)
    chart = BarChart()
    chart.type = 'col'
    chart.title = 'Paired Median Security Overhead vs. L0 (Seconds)'
    chart.y_axis.title = 'Added Seconds (7-Component Sum)'
    chart.x_axis.title = 'Security Level'
    chart.legend = None
    data_ref = Reference(ws, min_col=8, min_row=start_row, max_row=end_row)
    cats_ref = Reference(ws, min_col=1, min_row=start_row + 1, max_row=end_row)
    chart.add_data(data_ref, titles_from_data=True)
    chart.set_categories(cats_ref)
    chart.width = 16
    chart.height = 10
    ws.add_chart(chart, f'A{end_row + 3}')

    auto_fit_columns(ws)
    ws.column_dimensions['B'].width = 40


def build_security_stages_sheet(wb: Workbook, summary_dir: Path) -> None:
    ws = wb.create_sheet('Security Stages')
    headers = ['Stage', 'Introduced At', 'Control', 'Runs (n)', 'Median (s)', 'Mean (s)', 'SD (s)', 'IQR (s)', 'p95 (s)', 'Min (s)', 'Max (s)', 'Share of Security Time']
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    style_table_header(ws, 1, len(headers))

    _, rows = read_csv_rows(summary_dir / 'security-stages-stats.csv')
    for idx, r in enumerate(rows, start=2):
        share_frac = (float(r['share_of_security_pct']) / 100.0) if r.get('share_of_security_pct') else None
        vals = [
            r['stage'], r['introduced_at'], r['label'], coerce(r['n']),
            coerce(r['median']), coerce(r['mean']), coerce(r['std']), coerce(r['iqr']),
            coerce(r['p95']), coerce(r['min']), coerce(r['max']), share_frac,
        ]
        for c, v in enumerate(vals, start=1):
            ws.cell(row=idx, column=c, value=v)

    end_row = 1 + len(rows)
    style_data_rows(
        ws, 2, end_row, len(headers),
        {4: '0', 5: '0.000', 6: '0.000', 7: '0.000', 8: '0.000', 9: '0.000', 10: '0.000', 11: '0.000', 12: '0.0%'},
    )
    # Total row with live Excel SUM formulas
    tot_row = end_row + 1
    ws.cell(row=tot_row, column=1, value='TOTAL')
    ws.cell(row=tot_row, column=3, value='Sum of direct L5 security stages')
    ws.cell(row=tot_row, column=5, value=f'=SUM(E2:E{end_row})').number_format = '0.000'
    ws.cell(row=tot_row, column=6, value=f'=SUM(F2:F{end_row})').number_format = '0.000'
    ws.cell(row=tot_row, column=12, value=f'=SUM(L2:L{end_row})').number_format = '0.0%'
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=tot_row, column=c)
        cell.fill = TOTAL_FILL
        cell.font = BOLD_FONT
        cell.border = THIN_BORDER

    chart = BarChart()
    chart.type = 'bar'
    chart.title = 'L5 Security Stage Medians (7 Components Summed)'
    chart.x_axis.title = 'Seconds'
    chart.legend = None
    chart.add_data(Reference(ws, min_col=5, min_row=1, max_row=end_row), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=3, min_row=2, max_row=end_row))
    chart.width = 16
    chart.height = 10
    ws.add_chart(chart, f'A{tot_row + 2}')

    ws.freeze_panes = 'A2'
    auto_fit_columns(ws)


def build_per_component_sheet(wb: Workbook, summary_dir: Path) -> None:
    ws = wb.create_sheet('Per-Component')
    _, comp_rows = read_csv_rows(summary_dir / 'component-stats.csv')
    meta_path = summary_dir / 'component-metadata.csv'
    meta = {r['component']: r for r in read_csv_rows(meta_path)[1]} if meta_path.exists() else {}

    levels = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5')
    med_map = {(r['level'], r['component']): coerce(r['median']) for r in comp_rows}
    l5_paired = {r['component']: (coerce(r['paired_vs_l0_median_s']), coerce(r['paired_vs_l0_rel_pct'])) for r in comp_rows if r['level'] == 'L5'}

    headers = [
        'Component', 'Stack / Base Image', 'Source SBOM Pkgs', 'Image SBOM Pkgs', 'Image CVEs (Crit/High)',
        *levels, 'Paired L5 vs L0 (s)', 'Paired L5 vs L0 (%)',
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    style_table_header(ws, 1, len(headers))

    comps = ('inventory', 'payments', 'orders', 'api-gateway', 'notifications', 'analytics', 'frontend')
    for idx, comp in enumerate(comps, start=2):
        cm = meta.get(comp, {})
        cves = f"{cm.get('image_vulns_total', '-')} ({cm.get('image_vulns_critical', '-')}/{cm.get('image_vulns_high', '-')})" if cm else '-'
        p_abs, p_rel = l5_paired.get(comp, (None, None))
        vals = [
            comp,
            cm.get('stack', ''),
            coerce(cm.get('sbom_source_components')),
            coerce(cm.get('sbom_image_components')),
            cves,
            *(med_map.get((lvl, comp)) for lvl in levels),
            p_abs,
            (p_rel / 100.0) if isinstance(p_rel, (int, float)) else None,
        ]
        for c, v in enumerate(vals, start=1):
            ws.cell(row=idx, column=c, value=v)

    end_row = 1 + len(comps)
    style_data_rows(
        ws, 2, end_row, len(headers),
        {
            3: '#,##0', 4: '#,##0',
            6: '0.000', 7: '0.000', 8: '0.000', 9: '0.000', 10: '0.000', 11: '0.000',
            12: '+0.000;-0.000;0.000', 13: '+0.0%;-0.0%;0.0%',
        },
    )

    chart = BarChart()
    chart.type = 'col'
    chart.grouping = 'clustered'
    chart.title = 'Median Component Pipeline Time: L0 vs. L5'
    chart.y_axis.title = 'Seconds'
    chart.add_data(Reference(ws, min_col=6, min_row=1, max_row=end_row), titles_from_data=True)
    chart.add_data(Reference(ws, min_col=11, min_row=1, max_row=end_row), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=end_row))
    chart.width = 16
    chart.height = 10
    ws.add_chart(chart, f'A{end_row + 3}')

    ws.freeze_panes = 'A2'
    auto_fit_columns(ws)


def build_stage_matrix_sheet(wb: Workbook, summary_dir: Path) -> None:
    ws = wb.create_sheet('Stage Matrix')
    _, rows = read_csv_rows(summary_dir / 'stage-stats.csv')
    levels = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5')
    stages = (
        'checkout', 'install', 'test', 'build', 'push',
        'sbom_source', 'sbom_image', 'scan_source', 'scan_image',
        'sign_image', 'verify_image', 'attest_provenance', 'verify_provenance',
        'policy_eval', 'deploy',
    )
    med = {(r['level'], r['stage']): coerce(r['median']) for r in rows}

    headers = ['Stage', *levels]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    style_table_header(ws, 1, len(headers))

    for idx, st in enumerate(stages, start=2):
        ws.cell(row=idx, column=1, value=st)
        for c, lvl in enumerate(levels, start=2):
            ws.cell(row=idx, column=c, value=med.get((lvl, st)))

    end_row = 1 + len(stages)
    style_data_rows(ws, 2, end_row, len(headers), {c: '0.000' for c in range(2, 8)})

    tot_row = end_row + 1
    ws.cell(row=tot_row, column=1, value='Sum of Stage Medians')
    for c in range(2, 8):
        col_let = get_column_letter(c)
        cell = ws.cell(row=tot_row, column=c, value=f'=SUM({col_let}2:{col_let}{end_row})')
        cell.number_format = '0.000'
    for c in range(1, 8):
        cell = ws.cell(row=tot_row, column=c)
        cell.fill = TOTAL_FILL
        cell.font = BOLD_FONT
        cell.border = THIN_BORDER

    ws.freeze_panes = 'A2'
    auto_fit_columns(ws)


def build_round_totals_sheet(wb: Workbook, summary_dir: Path) -> None:
    ws = wb.create_sheet('Round Totals')
    _, rows = read_csv_rows(summary_dir / 'round-totals.csv')
    headers = [
        'Round', 'L0 (s)', 'L1 (s)', 'L2 (s)', 'L3 (s)', 'L4 (s)', 'L5 (s)',
        'L1-L0 (s)', 'L2-L0 (s)', 'L3-L0 (s)', 'L4-L0 (s)', 'L5-L0 (s)', 'L5 vs L0 (%)',
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    style_table_header(ws, 1, len(headers))

    for idx, r in enumerate(rows, start=2):
        ws.cell(row=idx, column=1, value=coerce(r['round']))
        for c, lvl in enumerate(('L0', 'L1', 'L2', 'L3', 'L4', 'L5'), start=2):
            ws.cell(row=idx, column=c, value=coerce(r.get(lvl)))
        # Live Excel formulas for paired-by-round overhead!
        ws.cell(row=idx, column=8, value=f'=C{idx}-B{idx}')
        ws.cell(row=idx, column=9, value=f'=D{idx}-B{idx}')
        ws.cell(row=idx, column=10, value=f'=E{idx}-B{idx}')
        ws.cell(row=idx, column=11, value=f'=F{idx}-B{idx}')
        ws.cell(row=idx, column=12, value=f'=G{idx}-B{idx}')
        ws.cell(row=idx, column=13, value=f'=(G{idx}-B{idx})/B{idx}')

    end_row = 1 + len(rows)
    num_fmts = {1: '0', **{c: '0.000' for c in range(2, 13)}, 13: '+0.0%;-0.0%;0.0%'}
    style_data_rows(ws, 2, end_row, len(headers), num_fmts)

    # Summary formula rows: Median, Mean, SD, p95
    formulas = [
        ('MEDIAN', lambda col: f'=MEDIAN({col}2:{col}{end_row})'),
        ('MEAN', lambda col: f'=AVERAGE({col}2:{col}{end_row})'),
        ('STD DEV', lambda col: f'=STDEV.S({col}2:{col}{end_row})'),
        ('P95', lambda col: f'=PERCENTILE.INC({col}2:{col}{end_row},0.95)'),
    ]
    for offset, (label, fn) in enumerate(formulas, start=1):
        r_idx = end_row + offset
        ws.cell(row=r_idx, column=1, value=label)
        for c in range(2, len(headers) + 1):
            col_let = get_column_letter(c)
            cell = ws.cell(row=r_idx, column=c, value=fn(col_let))
            cell.number_format = '+0.0%;-0.0%;0.0%' if c == 13 else '0.000'
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=r_idx, column=c)
            cell.fill = TOTAL_FILL
            cell.font = BOLD_FONT
            cell.border = THIN_BORDER

    ws.freeze_panes = 'A2'
    auto_fit_columns(ws)


def build_csv_sheet(wb: Workbook, title: str, csv_path: Path, autofilter: bool = True) -> None:
    ws = wb.create_sheet(title)
    headers, rows = read_csv_rows(csv_path)
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    style_table_header(ws, 1, len(headers))

    num_fmts: dict[int, str] = {}
    for c, h in enumerate(headers, start=1):
        if h.endswith('_seconds') or h in {'median', 'mean', 'std', 'iqr', 'min', 'p95', 'max', 'abs_overhead_vs_l0_s', 'paired_vs_l0_median_s', 'delta_vs_prev_level_s'}:
            num_fmts[c] = '0.000'
        elif h.endswith('_pct'):
            num_fmts[c] = '0.00'

    for idx, r in enumerate(rows, start=2):
        for c, h in enumerate(headers, start=1):
            ws.cell(row=idx, column=c, value=coerce(r.get(h)))

    end_row = 1 + len(rows)
    style_data_rows(ws, 2, end_row, len(headers), num_fmts)
    ws.freeze_panes = 'A2'
    if autofilter and end_row >= 2:
        ws.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{end_row}'
    auto_fit_columns(ws, max_width=32)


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

    wb = Workbook()
    build_overview_sheet(wb, exp_dir, summary_dir)
    build_security_stages_sheet(wb, summary_dir)
    build_per_component_sheet(wb, summary_dir)
    build_stage_matrix_sheet(wb, summary_dir)
    build_round_totals_sheet(wb, summary_dir)
    build_csv_sheet(wb, 'Component Stats', summary_dir / 'component-stats.csv')
    build_csv_sheet(wb, 'All Runs (Raw)', summary_dir / 'all-runs.csv')

    out_path = summary_dir / 'benchmark-results.xlsx'
    wb.save(out_path)
    print(f'Wrote Excel workbook: {out_path}')


if __name__ == '__main__':
    main()
