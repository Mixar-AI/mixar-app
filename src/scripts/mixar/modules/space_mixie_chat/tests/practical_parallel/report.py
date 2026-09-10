# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline HTML report: timings are always qualified by independent scene parity."""
from html import escape
from pathlib import Path


def render_report(report,path):
    out=Path(path).parent
    matched_report=report.get('schema_version')==2
    def link(target,label):
        if not target: return ''
        relative=Path(target).relative_to(out).as_posix()
        return f'<a href="{escape(relative,quote=True)}">{escape(label)}</a>'
    def number(value,suffix='s'):
        return '—' if value is None else f'{value:.3f}{suffix}'
    status='PREPARED — NOT RUN' if report['prepared_only'] else 'PASS' if report['ok'] else 'FAIL / INCOMPLETE'
    parts=[f'''<!doctype html><html><meta charset="utf-8"><title>Practical parallel bpy benchmark</title>
<style>body{{font:16px system-ui;max-width:1150px;margin:40px auto;padding:0 24px;background:#101720;color:#e6edf3}}
table{{border-collapse:collapse;width:100%;margin:24px 0}}td,th{{text-align:left;padding:12px;border-bottom:1px solid #344252}}
a{{color:#83caff}}small,p{{color:#b6c6d7}}img{{width:360px;max-width:100%}}.images{{display:flex;gap:16px;flex-wrap:wrap}}
.tag{{padding:8px 12px;background:#23384b;border-radius:6px}}code{{overflow-wrap:anywhere}}</style>
<h1>Practical parallel bpy benchmark</h1><span class="tag">{status}</span>
<p>Fixed modeling work. Matched comparison: the same scripts and worker count in the same isolated Mixar runner, with the GIL enabled (gil) versus disabled (nogil).</p>
<p>Worker time uses the same native timer in both modes: worker launch through join and change publication, before the final undo checkpoint. Process time includes identical startup, scene load, undo, save and shutdown paths. Verification and review renders are excluded. GIL-enabled workers may still overlap native operations; this measures the effect of removing the GIL, not one-worker versus many-worker scaling.</p>
<p>Main-thread execution (main) and optional stock Blender are separate references. Their script and startup boundaries differ; no speedup ratio uses them. Worker CPU/wall overlap is not a modeling speedup.</p>''']
    if not matched_report:
        parts.append('<p><strong>Legacy / unmatched timing evidence: speedup ratios suppressed. Rerun with schema version 2.</strong></p>')
    if report.get('error'): parts.append('<p>'+escape(report['error'])+'</p>')
    if report['config']['profile']=='smoke' or report['config']['repeats']<3:
        parts.append('<p><strong>Smoke evidence only:</strong> small workloads or fewer than three repetitions cannot support a reliable performance claim.</p>')
    parts.append('<table><tr><th>Workload</th><th>Parity + timing contract</th><th>GIL worker time</th><th>No-GIL worker time</th><th>Worker ratio GIL/no-GIL</th><th>Process ratio GIL/no-GIL</th></tr>')
    for s in report['summaries']:
        seq=s['modes'].get('gil',{});par=s['modes'].get('nogil',{})
        comparable=matched_report and s.get('matched_runtime') and s['ok']
        parts.append('<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in [s['case'],
            'PASS' if s['ok'] else 'FAIL',number(seq.get('script_median')),number(par.get('script_median')),
            number(s.get('worker_speedup') if comparable else None,'×') if s['performance_case'] else 'Correctness case',
            number(s.get('process_speedup') if comparable else None,'×') if s['performance_case'] else 'Correctness case'])+'</tr>')
    parts.append('</table><h2>Individual measured runs</h2><p>Stock Blender results, when supplied, are a separate cross-build comparison. Version-dependent shader defaults can differ; inspect the recorded equivalence result. PASS here is a scoped benchmark result, not certification of general bpy thread safety.</p>')
    parts.append('<table><tr><th>Case / mode / repeat</th><th>Result</th><th>Worker or reference script / process</th><th>Main calls / conflicts</th><th>Artifacts</th></tr>')
    for row in report['rows']:
        if row['warmup']: continue
        state='PASS' if row['ok'] and row.get('equivalent') else row.get('error','Scene mismatch')
        parts.append(f'<tr><td>{escape(row["case"])} / {row["mode"]} / {row["repetition"]}</td><td>{escape(state)}</td>'
                     f'<td>{number(row.get("script_seconds"))} / {number(row.get("process_seconds"))}</td>'
                     f'<td>{row.get("main_calls","—")} / {row.get("conflicts","—")}</td><td>'+
                     link(row.get('scene'),'Scene')+' '+link(row.get('verification'),'Verification')+' '+
                     link(str(Path(row['path'])/'run.json'),'Run details')+'</td></tr>')
    parts.append('</table><h2>Review renders</h2><div class="images">')
    for row in report['rows']:
        preview=row.get('preview')
        if preview and Path(preview).exists():
            relative=Path(preview).relative_to(out).as_posix()
            parts.append(f'<figure><img src="{escape(relative,quote=True)}"><figcaption>{escape(row["case"])} / {row["mode"]}</figcaption></figure>')
    parts.append('</div><p>Run on an otherwise idle machine. Order rotates across repetitions; warm-ups are excluded. Inspect raw samples and ranges in report.json. No automatic retry of crashes or timeouts.</p></html>')
    Path(path).write_text('\n'.join(parts))
