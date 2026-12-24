# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare stock and bare Mixar on identical inputs, including a stock round-trip."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

import extended

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'large_scene'))
from run import executable, flags, launch  # noqa: E402

CASES = ('delete', 'global', 'duplicate', 'move', 'join', 'paste', 'parent_clear', 'parent_set', 'single', 'remove_all',
         'link_data', 'link_material', 'link_groups', 'edit_mode', 'paste_instances', 'append', 'link', 'batch_remove', 'remove', 'instance', 'linked_scene',
         'full_scene', *extended.CASES, *extended.LINKED, 'linked_delete')


def difference(a, b, path=''):
    if type(a) is not type(b):
        return f'{path} type mismatch'
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f'{path} keys differ {a.keys() ^ b.keys()}'
        for k in a:
            if diff := difference(a[k], b[k], path + '/' + k):
                return diff
    elif isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            if diff := difference(x, y, f'{path}/{i}'):
                return diff
        if len(a) != len(b):
            return f'{path} lengths {len(a)} vs {len(b)}'
    elif a != b:
        return f'{path} {a!r} vs {b!r}'
    return None


def reports(log):
    _, sep, rest = log.partition('BEGIN OPERATOR')
    body, end, _ = rest.partition('END OPERATOR')
    if not sep or not end:
        raise ValueError('incomplete operator log')
    return re.findall(r'(?:Info:|Warning:|Error:|WARNING, undeletable object)[^\r\n]*', body)


def run(args):
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=False)

    def invoke(job, mode, action, case='-', scene=None):
        binary = args.stock if mode == 'stock' else args.mixar
        windowed = case in extended.WINDOWED and action in ('op', 'timing')
        command = [binary, *([] if windowed else ['-b']), *flags()]
        if windowed:
            command.extend(['-p', '10', '10', '1280', '800'])
            if sys.platform.startswith('linux'):
                command.extend(['--gpu-backend', 'opengl'])
                if not os.environ.get('DISPLAY'):
                    command = ['xvfb-run', '-a', '-s', '-screen 0 1440x900x24', *command]
        if scene:
            command.append(str(root / scene))
        command += ['--python', str(HERE / 'worker.py'), '--', action, str(root), case,
                    str(args.count), str(args.filler), str(int(args.linked))]
        # A stock self-comparison must also use stock's safe scene removal API.
        profile = 'stock' if args.stock == args.mixar else mode
        try:
            launch(root / job, profile, command, args.timeout)
        except RuntimeError as exc:
            log = root / job / 'app.log'
            if not log.is_file():
                raise
            with log.open('rb') as stream:
                stream.seek(max(0, log.stat().st_size - 4096))
                tail = stream.read().decode('utf8', errors='replace').strip()
            raise RuntimeError(f'{job} {exc}\n{tail}') from exc
        if action == 'create':
            if not (root / 'start.blend').stat().st_size:
                raise ValueError('empty fixture')
            return
        state = json.loads((root / job / 'state.json').read_text(encoding='utf8'))
        if action in ('op', 'timing'):
            state['reports'] = reports((root / job / 'app.log').read_text(encoding='utf8', errors='replace'))
        return state

    if not args.scene or {'append', 'link', *extended.LIBRARY}.intersection(args.cases):
        invoke('fixture', 'stock', 'create')
    results = {}
    for case in args.cases:
        row = results[case] = {}
        try:
            ref = None
            for mode in ('stock', 'bare'):
                job = f'{case}-{mode}'
                action = 'timing' if args.scene else 'op'
                state = invoke(job, mode, action, case, args.scene or 'start.blend')
                row[mode] = {k: state.pop(k) for k in ('ms', 'update_ms')}
                if not args.scene:
                    state.update(invoke(job + '-read', 'stock', 'read', case, 'result.blend'))
                if ref is not None:
                    detail = state.pop('block_difference', None)
                    error = difference(ref, state)
                    if detail:
                        error = f'{error} | {detail}' if error and not error.startswith('/blocks') else detail
                    row['error'] = error
                ref = state
                if args.scene:
                    continue
                for file in ('result.blend', 'canonical.blend'):
                    path = root / file
                    # Keep the stock canonical file until the second reader can diagnose differences.
                    if args.keep or (mode == 'stock' and file == 'canonical.blend'):
                        path.rename(root / job / file)
                    else:
                        path.unlink()
            if not args.scene and not args.keep:
                (root / f'{case}-stock' / 'canonical.blend').unlink()
            if args.enforce and case in ('delete', 'join', 'paste', 'parent_clear'):
                budget = {200: 300, 800: 1000}[args.count]
                if row['bare']['ms'] >= budget:
                    row['error'] = row.get('error') or f'operator exceeded {budget} ms'
        except Exception as exc:
            row['error'] = repr(exc)
        print(case, json.dumps(row), flush=True)
        (root / 'results.json').write_text(json.dumps(results, indent=2), encoding='utf8')
    return int(any(r.get('error') for r in results.values()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stock', required=True, type=executable)
    p.add_argument('--mixar', required=True, type=executable)
    p.add_argument('--out', required=True, type=Path)
    p.add_argument('--count', type=int, default=10)
    p.add_argument('--filler', type=int, default=30)
    p.add_argument('--cases', choices=CASES, nargs='+')
    p.add_argument('--scene', type=Path, help='existing scene, timing and live counts only, no saves')
    p.add_argument('--linked', action='store_true')
    p.add_argument('--enforce', action='store_true')
    p.add_argument('--keep', action='store_true')
    p.add_argument('--timeout', type=float, default=600)
    args = p.parse_args()
    if args.count < 7 or args.filler < 0 or (args.enforce and args.count not in (200, 800)):
        p.error('need >=7 targets, >=0 filler, and 200 or 800 targets for --enforce')
    if args.scene:
        args.scene = args.scene.resolve(strict=True)
        if args.linked or 'paste_instances' in (args.cases or []):
            p.error('linked fixtures and paste_instances require generated inputs')
        args.cases = args.cases or ['delete', 'join', 'paste', 'parent_clear', 'append', 'link']
    if not args.cases:
        args.cases = CASES if args.linked else CASES[:-(1 + len(extended.LINKED))]
    if set(args.cases).intersection({'linked_delete', *extended.LINKED}) and not args.linked:
        p.error('linked cases require --linked')
    if len(set(args.cases)) != len(args.cases):
        p.error('repeated case')
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
