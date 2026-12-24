# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Inventory selection loops and their potential global work. A review aid, not a proof."""
import argparse
import ast
import collections
from pathlib import Path
import re

EDITORS = 'object mesh space_outliner animation space_view3d scene render'.split()
GLOBAL = re.compile(
    r'FOREACH_(?:MAIN_ID|SCENE_(?:OBJECT|COLLECTION)|COLLECTION_OBJECT_RECURSIVE)_BEGIN|'
    r'\b(?:bmain|main)(?:->|\.)(?:objects|collections|scenes|meshes|materials|libraries)\b|'
    r'BKE_(?:main_lists_get|main_id_tag_\w+|main_collection_sync|id_delete|libblock_remap|library_ID_is_\w+|'
    r'view_layer_synced_ensure|scene_collections_object_remove|collection_object_find)\b')
CALL = re.compile(r'\b(\w+)\s*\(')
FUNCTION = re.compile(r'^(?:[\w:*&<>]+[ *&]+)+(\w+)\s*\([^;{}]*\)\s*(?:const\s*)?\n?\{', re.M)
LOOP = re.compile(r'\b(?:for|while|CTX_DATA_BEGIN|FOREACH_\w+_BEGIN|LISTBASE_FOREACH\w*)\s*\(')
COMMENT = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:[^"\\]|\\.)*"', re.S)


def sources(roots, folders, suffix):
    files = {}
    for root in roots:
        for folder in folders:
            for path in (root / folder).rglob('*' + suffix):
                files[path.relative_to(root)] = path
    for key, path in sorted(files.items()):
        yield str(key), path.read_text(encoding='utf8')


def cpp(roots):
    folders = ['source/blender/editors/' + name for name in EDITORS]
    folders.append('source/blender/blenkernel/intern')
    functions = collections.defaultdict(set)
    paths = {}
    loops = []
    files = 0
    for file, source in sources(roots, folders, '.cc'):
        files += 1
        code = COMMENT.sub(lambda m: '\n' * m[0].count('\n'), source)
        stack, ends = [], {}
        for mark in re.finditer('[{}]', code):
            if mark[0] == '{':
                stack.append(mark.start())
            elif stack:
                ends[stack.pop()] = mark.start()
        for m in FUNCTION.finditer(code):
            body = code[m.end():ends.get(m.end()-1, m.end())]
            functions[m[1]].update(CALL.findall(body))
            if work := GLOBAL.search(body):
                paths[m[1]] = work[0]
        if '/editors/' not in file:
            continue
        for m in LOOP.finditer(code):
            start = code.find('{', m.end())
            if start not in ends or start - m.end() > 400:
                continue
            body = code[start+1:ends[start]]
            loops.append((file, code.count('\n', 0, m.start()) + 1, body))
    for _ in range(4):
        found = {}
        for name, calls in functions.items():
            if name not in paths:
                for call in sorted(calls & paths.keys()):
                    found[name] = call + ' > ' + paths[call]
                    break
        paths.update(found)
    print(files, 'C++ files,', len(functions), 'functions,', len(loops), 'loop candidates')
    for file, line, body in loops:
        sites = set(GLOBAL.findall(body))
        sites.update(c + ' > ' + paths[c] for c in CALL.findall(body) if c in paths)
        if sites:
            print(f'{file}:{line}', *sorted(sites), sep=' | ')


def python(roots):
    files = 0
    for file, source in sources(roots, ['scripts/mixar', 'scripts/addons_core', 'scripts/addons'], '.py'):
        files += 1
        tree = ast.parse(source, file)
        parents = {child: n for n in ast.walk(tree) for child in ast.iter_child_nodes(n)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call = ast.unparse(node.func)
                if not re.search(r'\.user_remap$|\.batch_remove$|\.remove$|\bbpy\.ops\.', call):
                    continue
            elif isinstance(node, (ast.For, ast.comprehension)):
                call = ast.unparse(node.iter)
                if not re.search(r'(data|scene)\.(objects|collections|scenes|materials)', call):
                    continue
            else:
                continue
            parent = parents[node]
            while not isinstance(parent, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
                if isinstance(parent, (ast.For, ast.While, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)):
                    print(f'{file}:{getattr(node, "lineno", parent.lineno)} | {call}')
                    break
                parent = parents[parent]
    print(files, 'Python files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('upstream', type=Path)
    parser.add_argument('--overlay', type=Path, action='append')
    args = parser.parse_args()
    roots = [args.upstream, *(args.overlay or [Path('src')])]
    cpp(roots)
    python(roots)
