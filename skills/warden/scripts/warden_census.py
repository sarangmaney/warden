#!/usr/bin/env python3
"""Warden census: a read-only register of every code file (cell) and every function/class in it (prisoner).

For each prisoner it records what it does, when it arrived, where it works (who calls it and whether anything
that really runs reaches it), and it lists the problems a vibe-coded build hides:
  idle      code nothing uses
  twins     two prisoners doing the same job (same body, or same name in several cells)
  cracks    syntax errors, imports of local files that do not exist, failing tests (--run-tests)
  promises  unticked plan items and TODO/FIXME notes, for the warden to check against the register ("escaped")
Each run is compared with the previous one ("roll call"), so drift shows the moment it happens.

It changes no code. Output goes to <out>/<repo-name>/ : latest.json, register.md, cells.csv, prisoners.csv,
rollcall.md, cells.tsv (stable cell numbers) and a dated copy of the JSON. Python 3.9+, standard library only.

    python3 warden_census.py [REPO] [--out DIR] [--no-blame] [--run-tests] [--plan FILE ...] [--runners DIR ...]
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

LANG = {  # extension -> language family
    'py': 'py', 'js': 'js', 'mjs': 'js', 'cjs': 'js', 'jsx': 'js', 'ts': 'js', 'tsx': 'js', 'vue': 'js', 'svelte': 'js',
    'html': 'html', 'css': 'asset', 'scss': 'asset', 'go': 'go', 'rb': 'rb', 'sh': 'sh', 'bash': 'sh', 'zsh': 'sh',
    'swift': 'swift', 'kt': 'kt', 'java': 'java', 'rs': 'rs', 'php': 'php', 'sql': 'asset', 'dart': 'dart',
    'plist': 'config', 'toml': 'config',
}
SKIP = re.compile(r'(^|/)(node_modules|\.git|\.venv|venv|env|site-packages|__pycache__|dist|build|\.next|\.nuxt|'
                  r'coverage|vendor|Pods|DerivedData|\.turbo|\.cache|target|out)(/|$)|\.min\.(js|css)$|\.d\.ts$')
TEST = re.compile(r'(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$|Tests?\.(swift|kt|java)$')
DEF = {  # regex definitions for languages without a parser here; group 1 = name
    'js': re.compile(r'(?:^|[\s;{}(,])(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s*\*?\s*([A-Za-z_$][\w$]*)\s*[(<]|'
                     r'class\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?'
                     r'(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|[A-Za-z_$][\w$]*\s*=>))'),
    'go': re.compile(r'^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)|^type\s+([A-Za-z_]\w*)\s+(?:struct|interface)'),
    'rb': re.compile(r'^\s*(?:def\s+(?:self\.)?([A-Za-z_]\w*[?!]?)|class\s+([A-Z]\w*)|module\s+([A-Z]\w*))'),
    'sh': re.compile(r'^\s*(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\)\s*\{?'),
    'swift': re.compile(r'(?:func\s+([A-Za-z_]\w*)|(?:class|struct|enum|protocol|actor)\s+([A-Za-z_]\w*))'),
    'kt': re.compile(r'(?:fun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)|(?:class|object|interface)\s+([A-Za-z_]\w*))'),
    'java': re.compile(r'(?:(?:class|interface|enum|record)\s+([A-Za-z_]\w*)|(?:public|private|protected|static)[\w\s<>\[\],]*\s([a-z_]\w*)\s*\([^;]*$)'),
    'rs': re.compile(r'(?:fn\s+([A-Za-z_]\w*)|(?:struct|enum|trait)\s+([A-Za-z_]\w*))'),
    'php': re.compile(r'(?:function\s+([A-Za-z_]\w*)|class\s+([A-Za-z_]\w*))'),
    'dart': re.compile(r'(?:class\s+([A-Za-z_]\w*)|^\s*(?:[\w<>?]+\s+)+([a-z_]\w*)\s*\([^;]*\)\s*(?:async\s*)?\{)'),
}
ROUTE_PY = re.compile(r'^(app|router|api|bp|blueprint|_?[a-z_]*router)\.(get|post|put|patch|delete|head|route|api_route|websocket)$')
ROUTE_JS = re.compile(r'\b(?:app|router|server)\.(get|post|put|patch|delete|all|use)\(\s*[\'"`]([^\'"`]+)')
PROMISE_MD = re.compile(r'^\s*[-*]\s+\[( |x|X)\]\s+(.+)$')
PROMISE_CODE = re.compile(r'(?:#|//|/\*|<!--)\s*(TODO|FIXME|XXX|HACK)\b[:\s-]*(.{0,200})')
ROOT_DIR = '.'
COMMON = {'main', 'init', 'setup', 'run', 'start', 'stop', 'render', 'handler', 'handle', 'get', 'post', 'put', 'delete',
          'update', 'create', 'load', 'save', 'build', 'parse', 'test', 'index', 'default', 'App', 'Home', 'Page',
          'Layout', 'Config', 'Meta', 'Props', 'State', 'helper', 'cli', 'log', 'error', 'close', 'open', 'read', 'write'}


def sh(root: Path, *args: str, timeout: int = 120) -> str:
    try:
        return subprocess.run(list(args), cwd=root, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.is_git = bool(sh(root, 'git', 'rev-parse', '--is-inside-work-tree').strip())

    def git(self, *args: str) -> str:
        return sh(self.root, 'git', *args) if self.is_git else ''

    def files(self) -> tuple[list[str], set[str]]:
        if self.is_git:
            tracked = self.git('ls-files').splitlines()
            untracked = self.git('ls-files', '--others', '--exclude-standard').splitlines()
        else:
            tracked, untracked = [], [str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file()]
        ignore = []
        wi = self.root / '.wardenignore'
        if wi.exists():
            ignore = [re.compile(l.strip()) for l in wi.read_text().splitlines() if l.strip() and not l.startswith('#')]
        keep = lambda f: (f.rsplit('.', 1)[-1].lower() in LANG and not SKIP.search(f) and (self.root / f).is_file()
                          and not any(r.search(f) for r in ignore))
        return sorted({f for f in tracked + untracked if keep(f)}), {f for f in untracked if keep(f)}

    def dates(self, first: bool) -> dict[str, str]:
        out, date = {}, None
        args = ['log', '--format=@@%as', '--name-only'] + (['--reverse', '--diff-filter=A'] if first else [])
        for line in self.git(*args).splitlines():
            if line.startswith('@@'):
                date = line[2:]
            elif line and line not in out:
                out[line] = date
        return out

    def blame(self, path: str) -> dict[int, str]:
        out, cur, times = {}, None, {}
        for line in self.git('blame', '--porcelain', '-w', '--', path).splitlines():
            m = re.match(r'^([0-9a-f]{40}) \d+ (\d+)', line)
            if m:
                cur = (m.group(1), int(m.group(2)))
                continue
            if line.startswith('author-time ') and cur:
                times[cur[0]] = dt.date.fromtimestamp(int(line.split()[1])).isoformat()
            if line.startswith('\t') and cur:
                out[cur[1]] = 'uncommitted' if cur[0] == '0' * 40 else times.get(cur[0], '')
        return out


def first_line(text: str | None) -> str:
    for l in (text or '').strip().splitlines():
        if l.strip():
            return l.strip()[:300]
    return ''


PLATE = re.compile(r'\bcell [a-z]+\d\d\b', re.I)


def comment_near(lines: list[str], i: int) -> str:
    """A trailing comment on the definition line, or the comment/docblock just above it."""
    for mark in ('#', '//'):
        if i < len(lines) and mark in lines[i] and not lines[i].strip().startswith(mark):
            c = lines[i].split(mark, 1)[1].strip()
            if len(c) > 8:
                return c[:300]
    j = i - 1
    while j >= 0 and lines[j].strip().startswith(('#', '//', '@', '*', '/*', '///')):
        s = lines[j].strip()
        if s.startswith(('#', '//', '*', '/*')) and not PLATE.search(s) and len(s.strip('#/* ')) > 3 and not s.startswith('#!'):
            text = s.lstrip('#/* ').strip()
            if not text.startswith('@') and text not in ('*/',):
                return text[:300]
        j -= 1
    return ''


def module_of(path: str) -> str | None:
    if not path.endswith('.py'):
        return None
    parts = path[:-3].split('/')
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def body_hash(node) -> str:
    body = getattr(node, 'body', [])
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]                                     # ignore the docstring
    text = ''.join(ast.dump(b, annotate_fields=False) for b in body)
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def py_cell(path: str, src: str) -> dict:
    lines = src.splitlines()
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return {'error': f'syntax error line {e.lineno}: {e.msg}', 'imports': [], 'strings': [], 'prisoners': [], 'doc': ''}
    imports, strings, prisoners, aliases = set(), set(), [], {}
    mod = module_of(path) or ''
    pkg = mod.split('.') if path.endswith('__init__.py') else mod.split('.')[:-1]
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imports.update(a.name for a in n.names)
            for a in n.names:
                aliases[a.asname or a.name.split('.')[0]] = a.name if a.asname else a.name.split('.')[0]
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ''
            if n.level:
                base = '.'.join(pkg[:len(pkg) - n.level + 1] + ([n.module] if n.module else []))
            imports.add(base)
            imports.update(f'{base}.{a.name}' for a in n.names)
            for a in n.names:
                aliases[a.asname or a.name] = f'{base}.{a.name}'
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and 3 < len(n.value) < 200:
            strings.add(n.value)

    def visit(body, owner=None):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                routes = []
                for d in n.decorator_list:
                    f = d.func if isinstance(d, ast.Call) else d
                    name = ast.unparse(f)
                    if ROUTE_PY.match(name) and isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant):
                        routes.append(f'{name.split(".")[-1].upper()} {d.args[0].value}')
                end = getattr(n, 'end_lineno', n.lineno)
                prisoners.append({'name': n.name, 'qual': f'{owner}.{n.name}' if owner else n.name,
                                  'kind': 'class' if isinstance(n, ast.ClassDef) else ('method' if owner else 'function'),
                                  'line': n.lineno, 'end': end, 'routes': routes,
                                  'does': first_line(ast.get_docstring(n)) or comment_near(lines, n.lineno - 1),
                                  'hash': body_hash(n) if end - n.lineno >= 4 and not isinstance(n, ast.ClassDef) else ''})
                if isinstance(n, ast.ClassDef):
                    visit(n.body, n.name)
    visit(tree.body)
    doc = first_line(ast.get_docstring(tree)) or next(
        (l.lstrip('# ').strip()[:300] for l in lines[:6] if l.startswith('#') and not l.startswith('#!')
         and not PLATE.search(l) and 'coding' not in l), '')
    main = bool(re.search(r'__name__\s*==\s*[\'"]__main__[\'"]', src)) or path.endswith('__main__.py') \
        or 'ArgumentParser(' in src or src.startswith('#!')
    return {'doc': doc, 'imports': sorted(imports), 'strings': sorted(strings), 'prisoners': prisoners, 'main': main,
            'aliases': aliases}


def end_of_block(lines: list[str], i: int) -> int:
    """Rough end line of a brace block starting at line i (1-based result)."""
    depth, opened = 0, False
    for j in range(i, min(len(lines), i + 2000)):
        depth += lines[j].count('{') - lines[j].count('}')
        opened = opened or '{' in lines[j]
        if opened and depth <= 0:
            return j + 1
    return i + 1


def regex_cell(path: str, src: str, lang: str) -> dict:
    lines = src.splitlines()
    prisoners, imports = [], set()
    rx = DEF.get(lang)
    if rx:
        seen = set()
        for i, l in enumerate(lines):
            for m in rx.finditer(l):
                name = next((g for g in m.groups() if g), None)
                if not name or len(name) < 2 or (name, i) in seen or name in ('if', 'for', 'while', 'switch', 'catch', 'return'):
                    continue
                seen.add((name, i))
                end = end_of_block(lines, i) if '{' in ''.join(lines[i:i + 3]) else i + 1
                block = re.sub(r'\s+', '', '\n'.join(lines[i + 1:end - 1]))
                prisoners.append({'name': name, 'qual': name, 'kind': 'class' if re.search(r'\b(class|struct|type|module|interface|enum)\b', l[:m.end()]) else 'function',
                                  'line': i + 1, 'end': end, 'routes': [], 'does': comment_near(lines, i),
                                  'hash': hashlib.sha1(block.encode()).hexdigest()[:12] if end - i >= 5 and len(block) > 80 else ''})
    routes = [f'{m.group(1).upper()} {m.group(2)}' for m in ROUTE_JS.finditer(src)] if lang == 'js' else []
    if routes and prisoners:
        prisoners[0].setdefault('file_routes', routes)
    if lang == 'js':
        imports.update(re.findall(r'''(?:from\s+|import\s*\(\s*|require\s*\(\s*|import\s+)['"]([^'"]+)['"]''', src))
    if lang in ('html',):
        imports.update(re.findall(r'''(?:src|href)\s*=\s*['"]([^'"#?]+\.(?:js|mjs|css|ts))['"]''', src))
    head = next((l.strip().lstrip('/*<!-#').strip() for l in lines[:6]
                 if l.strip().startswith(('//', '/*', '<!--', '#')) and not l.startswith('#!') and not PLATE.search(l)), '')
    title = re.search(r'<title>([^<]+)</title>', src)
    main = src.startswith('#!') or (lang == 'js' and 'process.argv' in src) or (lang == 'go' and 'func main()' in src) \
        or lang == 'sh'
    return {'doc': head[:300] or (title.group(1).strip() if title else ''), 'imports': sorted(imports), 'strings': [],
            'prisoners': prisoners, 'main': main, 'routes': routes}


def resolve_js(f: str, spec: str, files: set[str]) -> str | None:
    if not spec.startswith(('.', '/')):
        return None
    base = os.path.normpath(os.path.join(os.path.dirname(f), spec)) if spec.startswith('.') else spec.lstrip('/')
    for cand in [base] + [base + e for e in ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.vue', '.svelte', '.css')] + \
            [base + '/index' + e for e in ('.ts', '.tsx', '.js', '.jsx', '.mjs')]:
        if cand in files:
            return cand
    return None if any(os.path.exists(os.path.join(ROOT_DIR, c)) for c in (base, base + '.js', base + '.ts')) else 'MISSING'


def cell_numbers(out_dir: Path, files: list[str], repo: Path) -> dict[str, str]:
    """Stable plates: keep every number ever given (from the repo's docs/CELL_NUMBERS.tsv or the warden's own
    cells.tsv), give new cells the next free one. a01..a99, b01..z99, then aa01..."""
    known = {}
    for tsv in (repo / 'docs' / 'CELL_NUMBERS.tsv', out_dir / 'cells.tsv'):
        if tsv.exists():
            for r in tsv.read_text().splitlines()[1:]:
                p = r.split('\t')
                if len(p) >= 2 and p[1] not in known:
                    known[p[1]] = p[0]

    def plate(n: int) -> str:
        block, num = divmod(n, 99)
        letters, b = '', block
        while True:
            letters = chr(97 + b % 26) + letters
            b = b // 26 - 1
            if b < 0:
                break
        return f'{letters}{num + 1:02d}'

    used = set(known.values())
    n = 0
    for f in files:
        if f in known:
            continue
        while plate(n) in used:
            n += 1
        known[f] = plate(n)
        used.add(plate(n))
    (out_dir / 'cells.tsv').write_text('cell\tpath\n' + ''.join(f'{known[f]}\t{f}\n' for f in sorted(known, key=lambda x: (len(known[x]), known[x]))))
    return known


def run_tests(root: Path) -> dict:
    """Run the project's own test command once, if one is obvious. Returns {command, ok, tail}."""
    cmd = None
    pkg = root / 'package.json'
    if pkg.exists():
        try:
            if 'test' in json.loads(pkg.read_text()).get('scripts', {}):
                cmd = ['npm', 'test', '--silent']
        except ValueError:
            pass
    if not cmd and (list(root.glob('tests')) or list(root.glob('test_*.py')) or (root / 'pytest.ini').exists() or (root / 'pyproject.toml').exists()):
        py = next((str(p) for p in (root / '.venv/bin/python', root / 'venv/bin/python') if p.exists()), sys.executable)
        cmd = [py, '-m', 'pytest', '-q', '-x', '--no-header', '-p', 'no:cacheprovider']
    if not cmd and (root / 'go.mod').exists():
        cmd = ['go', 'test', './...']
    if not cmd and (root / 'Cargo.toml').exists():
        cmd = ['cargo', 'test', '-q']
    if not cmd:
        return {'command': '', 'ok': None, 'tail': 'no obvious test command'}
    try:
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=900)
        tail = '\n'.join((r.stdout + r.stderr).strip().splitlines()[-15:])
        return {'command': ' '.join(cmd), 'ok': r.returncode == 0, 'tail': tail}
    except (OSError, subprocess.TimeoutExpired) as e:
        return {'command': ' '.join(cmd), 'ok': False, 'tail': f'could not finish: {e}'}


HTTP_MARK = re.compile(r'BaseHTTPRequestHandler|def do_(?:GET|POST|PUT|DELETE)|http\.server|Flask\(|FastAPI\(|APIRouter\(|'
                       r'express\(|aiohttp|Starlette|createServer|socketserver|web\.Application')
ROUTE_CMP = re.compile(r"(?:\bpath|\.path|\burl|\broute|\bpathname)\s*(?:==|\.startswith\(\(?|\s+in\s*[(\[{])\s*(['\"])(/[^'\"\s]*)\1")
PATH_LIT = re.compile(r"(['\"])(/[A-Za-z0-9_.\-/]*)\1")
CALL = re.compile(r'([A-Za-z_][\w.]*)\s*\(')
DICT_ROUTE = re.compile(r"^\s*(['\"])(/[A-Za-z0-9_.\-/{}]+)\1\s*:\s*\S")
API_LIKE = re.compile(r"^/(?:api|v\d)/")


def route_prefix(r: str) -> str:
    seg = [x for x in r.split('?')[0].strip('/').split('/') if x]
    if not seg:
        return '/'
    if seg[0] in ('api', 'v1', 'v2', 'v3') and len(seg) > 1:
        return '/' + '/'.join(seg[:2])
    return '/' + seg[0]


def route_blocks(src: str, server: bool) -> list:
    """Routes a hand-written dispatcher compares against (`if u.path == '/api/x': ...`) or lists in a dispatch
    table (`'/api/x': handler,`), each with its handler block. Outside obvious servers only /api/ and /vN/ paths count."""
    lines, out = src.splitlines(), []
    openapi_doc = bool(re.search(r"['\"]openapi['\"]\s*:", src))   # an API description lists paths it does not serve
    for i, l in enumerate(lines):
        d = None if openapi_doc else DICT_ROUTE.match(l)
        if d and re.search(r":\s*\{\s*['\"](?:get|post|put|patch|delete|summary|description|parameters)['\"]", l, re.I):
            continue                                    # an OpenAPI description, not a route that serves anything
        if d and (server or API_LIKE.match(d.group(2))):
            j = i + 1
            while j < len(lines) and j - i < 15 and not DICT_ROUTE.match(lines[j]) and not lines[j].strip().startswith(('}', ')')):
                j += 1
            out.append({'routes': [d.group(2)], 'line': i + 1, 'block': '\n'.join(lines[i:j])})
            continue
        m = ROUTE_CMP.search(l)
        if not m or not (server or API_LIKE.match(m.group(2))):
            continue
        ind, j = len(l) - len(l.lstrip()), i + 1
        while j < len(lines) and j - i < 80:
            t = lines[j]
            if t.strip() and len(t) - len(t.lstrip()) <= ind:
                break
            j += 1
        routes = [m.group(2) for m in PATH_LIT.finditer(l)]
        out.append({'routes': routes or ['/'], 'line': i + 1, 'block': '\n'.join(lines[i:j])})
    return out


def feature_register(files, texts, info, mods, uses, reach, employers, plates, tests, added, changed, status, twins):
    def body_of(f, name):
        p = next((p for p in info[f]['prisoners'] if p['name'] == name), None)
        return '\n'.join(texts[f].splitlines()[p['line'] - 1:p['end']]) if p else ''

    def resolve(f, block, depth=3):
        """Cells and same-file helpers a block of code calls (helpers followed up to `depth` levels)."""
        al, own = info[f].get('aliases', {}), {p['name'] for p in info[f]['prisoners']}
        hits, helpers, todo = set(), [], [block]
        for _ in range(depth):
            nxt = []
            for b in todo:
                for name in CALL.findall(b):
                    parts = name.split('.')
                    head = parts[1] if parts[0] in ('self', 'cls') and len(parts) > 1 else parts[0]
                    if head in al:
                        full = al[head].split('.') + parts[1:]
                        for k in range(len(full), 0, -1):
                            m = '.'.join(full[:k])
                            if m in mods:
                                if mods[m] != f:
                                    hits.add(mods[m])
                                break
                    elif head in own and head not in helpers:
                        helpers.append(head)
                        nxt.append(body_of(f, head))
            todo = nxt
        return hits, helpers

    feats, seen_entry = [], set()

    def add(kind, name, entries, start_cells, does, routes=(), line=0, calls=(), api_calls=()):
        cells = set(entries) | (reach(start_cells) if start_cells else set())
        cells -= tests
        tw = sum(1 for t in twins if t['kind'] != 'same name' and set(t['cells']) & cells)
        entry_dates = [added.get(e, '') for e in entries if added.get(e)]
        first = sorted(entries)[0]
        if kind == 'command':
            st = 'by hand'
        else:
            st = ('live' if any(status.get(e) == 'working' for e in entries) else
                  'by hand' if any(status.get(e, '').startswith('on call') for e in entries) else status.get(first, ''))
        feats.append({'id': 'F%03d' % (len(feats) + 1), 'kind': kind, 'name': name,
                      'entry': ', '.join('%s %s' % (plates[e], e) for e in sorted(entries)), 'line': line,
                      'status': st, 'does': does, 'routes': sorted(set(routes)), 'calls': list(calls)[:25],
                      'api_calls': sorted(set(api_calls))[:60], 'uses_features': [],
                      'cells': sorted(cells), 'cell_count': len(cells),
                      'prisoner_count': sum(len(info[c]['prisoners']) for c in cells if c in info),
                      'arrived': min(entry_dates) if entry_dates else 'uncommitted',
                      'last_changed': max((changed.get(e, '') or '' for e in entries), default=''),
                      'code_last_changed': max((changed.get(c, '') or '' for c in cells), default=''),
                      'copied_code_groups': tw})

    # services and runner scripts, grouped by what starts them
    groups = collections.defaultdict(set)
    for f, es in employers.items():
        for e in es:
            if not e.startswith(('command', 'HTTP routes', 'page', 'web route')):
                groups[e].add(f)
    kinds = {'launchd': 'service', 'runner': 'runner script', 'cron': 'scheduled job', 'CI': 'CI job', 'npm': 'npm script'}
    for e, fs in sorted(groups.items()):
        add(kinds.get(e.split(' ', 1)[0], e.split(' ', 1)[0]), e, fs, fs,
            '; '.join(filter(None, (info[f].get('doc', '') for f in sorted(fs))))[:300])
        seen_entry |= fs

    # HTTP route groups: hand-written dispatchers and decorator routes, handler code followed into other files
    route_feats = {}
    for f in files:
        if info[f]['lang'] not in ('py', 'js') or f in tests:
            continue
        blocks = route_blocks(texts[f], bool(HTTP_MARK.search(texts[f]))) if info[f]['lang'] == 'py' or HTTP_MARK.search(texts[f]) else []
        for p in info[f]['prisoners']:
            if p['routes']:
                blocks.append({'routes': [r.split(' ', 1)[1] for r in p['routes']], 'line': p['line'], 'block': body_of(f, p['name'])})
        if info[f]['lang'] == 'js':
            for m in ROUTE_JS.finditer(texts[f]):
                ln = texts[f].count('\n', 0, m.start())
                blocks.append({'routes': [m.group(2)], 'line': ln + 1, 'block': '\n'.join(texts[f].splitlines()[ln:ln + 40])})
        for b in blocks:
            hits, helpers = resolve(f, b['block']) if info[f]['lang'] == 'py' else (set(), [])
            for r in b['routes']:
                g = route_feats.setdefault((f, route_prefix(r)), {'routes': set(), 'hits': set(), 'calls': [], 'line': 0})
                g['routes'].add(r)
                g['hits'] |= hits
                g['calls'] += [h for h in helpers if h not in g['calls']]
                g['line'] = g['line'] or b['line']
    for (f, pref), g in sorted(route_feats.items()):
        docs = '; '.join(filter(None, (info[h].get('doc', '') for h in sorted(g['hits'])[:3])))
        add('API route group', pref + ('*' if len(g['routes']) > 1 else ''), {f}, g['hits'], docs[:300],
            routes=g['routes'], line=g['line'], calls=g['calls'])

    # pages: each HTML page, the scripts and styles it loads, and the API routes it calls
    for f in files:
        if info[f]['lang'] != 'html' or f in tests or re.match(r'(docs?|documentation)/', f):
            continue
        cells = reach({f})
        api = [m.group(2) for c in cells if c in texts and info[c]['lang'] in ('html', 'js')
               for m in PATH_LIT.finditer(texts[c]) if m.group(2).startswith(('/api/', '/v1/', '/v2/'))]
        add('page', f, {f}, {f}, info[f].get('doc', ''), api_calls=api)

    # commands someone runs by hand (not already counted as a service)
    for f in files:
        if 'command' in employers.get(f, ()) and f not in seen_entry and f not in tests:
            m = module_of(f)
            name = ('python -m ' + m[:-len('.__main__')] if m and m.endswith('.__main__') else
                    'python -m ' + m if m else f)
            add('command', name, {f}, {f}, info[f].get('doc', ''))

    # pages call route groups: link them
    by_prefix = collections.defaultdict(list)
    for ft in feats:
        if ft['kind'] == 'API route group':
            by_prefix[ft['name'].rstrip('*')].append(ft['id'])
    for ft in feats:
        if ft['kind'] == 'page':
            ft['uses_features'] = sorted({i for r in ft['api_calls'] for i in by_prefix.get(route_prefix(r), [])})
    return feats


def feature_numbers(out_dir: Path, feats: list) -> None:
    """Stable feature ids (F001 ...): a feature keeps its number for ever, keyed by kind + name + entry file;
    new ones get the next free number."""
    tsv, known = out_dir / 'features.tsv', {}
    if tsv.exists():
        for r in tsv.read_text().splitlines()[1:]:
            p = r.split('\t')
            if len(p) >= 4:
                known[(p[1], p[2], p[3])] = p[0]
    nxt = max([int(v[1:]) for v in known.values()] or [0]) + 1
    old_to_new = {}
    key_of = lambda f: (f['kind'], f['name'], f['entry'].split(', ')[0].split(' ', 1)[-1])
    for f in feats:
        key = key_of(f)
        if key not in known:
            known[key] = 'F%03d' % nxt
            nxt += 1
        old_to_new[f['id']] = known[key]
    for f in feats:
        f['id'] = old_to_new[f['id']]
        f['uses_features'] = sorted(old_to_new.get(i, i) for i in f.get('uses_features', []))
    feats.sort(key=lambda f: f['id'])
    live = {key_of(f) for f in feats}
    tsv.write_text('id\tkind\tname\tentry\tpresent\n' + ''.join(
        f'{v}\t{k[0]}\t{k[1]}\t{k[2]}\t{"yes" if k in live else "gone"}\n' for k, v in sorted(known.items(), key=lambda kv: kv[1])))


def census(a) -> dict:
    global ROOT_DIR
    root = Path(a.repo).expanduser().resolve()
    ROOT_DIR = str(root)
    repo = Repo(root)
    out_dir = Path(a.out).expanduser() / (a.name or root.name)
    out_dir.mkdir(parents=True, exist_ok=True)
    files, untracked = repo.files()
    fileset = set(files)
    added, changed = repo.dates(True), repo.dates(False)
    texts = {f: (root / f).read_text(errors='replace') for f in files}
    info = {}
    for f in files:
        lang = LANG[f.rsplit('.', 1)[-1].lower()]
        info[f] = py_cell(f, texts[f]) if lang == 'py' else regex_cell(f, texts[f], lang) if lang not in ('asset', 'config') else \
            {'doc': '', 'imports': [], 'strings': [], 'prisoners': [], 'main': False}
        info[f]['lang'] = lang
    plates = cell_numbers(out_dir, files, root)
    cracks = []

    # ---- who uses each cell
    mods = {module_of(f): f for f in files if module_of(f)}
    mains = {m[:-len('.__main__')]: f for m, f in mods.items() if m.endswith('.__main__')}
    top_pkgs = {m.split('.')[0] for m in mods}
    used_by = collections.defaultdict(set)
    for f, c in info.items():
        for imp in c.get('imports', []):
            if c['lang'] == 'py':
                parts, hit = imp.split('.'), False
                for k in range(len(parts), 0, -1):
                    m = '.'.join(parts[:k])
                    if m in mods:
                        hit = True
                        if mods[m] != f:
                            used_by[mods[m]].add(f)
                        break
                on_disk = any((root / '/'.join(parts[:k])).with_suffix('.py').exists() or (root / '/'.join(parts[:k])).is_dir()
                              for k in range(len(parts), 1, -1))
                if not hit and not on_disk and parts[0] in top_pkgs and len(parts) > 1 and '.'.join(parts[:-1]) not in mods:
                    cracks.append({'kind': 'broken import', 'cell': f, 'detail': f'imports {imp}, which is not in the repo'})
            else:
                t = resolve_js(f, imp, fileset)
                if t == 'MISSING' and not re.search(r'\.(svg|png|jpe?g|gif|webp|json|woff2?|ico)$', imp) and not imp.startswith('/'):
                    cracks.append({'kind': 'broken import', 'cell': f, 'detail': f'imports {imp}, which does not exist'})
                elif t and t != 'MISSING' and t != f:
                    used_by[t].add(f)
        for s in c.get('strings', []):
            for t in (mods.get(s), mains.get(s)):
                if t and t != f:
                    used_by[t].add(f)
        if c.get('error'):
            cracks.append({'kind': 'cannot parse', 'cell': f, 'detail': c['error']})
    base_of = collections.defaultdict(list)
    for f in files:
        base_of[os.path.basename(f)].append(f)
    exts = '|'.join(sorted(LANG))
    for f, text in texts.items():
        for b in set(re.findall(r'[\w.-]+\.(?:' + exts + r')\b', text)):
            cands = base_of.get(b, [])
            if len(cands) > 1:
                same = [x for x in cands if os.path.dirname(x) == os.path.dirname(f)]
                cands = same
            for t in cands:
                if t != f:
                    used_by[t].add(f)

    # ---- employers: things that really run
    employers = collections.defaultdict(set)

    def employ(target_text: str, why: str):
        for m in re.findall(r'-m\s+([A-Za-z_][\w.]*)', target_text):
            for t in (mods.get(m), mains.get(m)):
                if t:
                    employers[t].add(why)
        for m in re.findall(r'[\w./-]+\.(?:' + exts + r')\b', target_text):
            m = m.lstrip('./')
            if m.startswith(str(root).lstrip('/')):
                m = m[len(str(root).lstrip('/')):].lstrip('/')
            for t in ([m] if m in fileset else base_of.get(os.path.basename(m), [])[:1]):
                employers[t].add(why)

    pkg = root / 'package.json'
    if pkg.exists():
        try:
            pj = json.loads(pkg.read_text())
            for k, v in pj.get('scripts', {}).items():
                employ(v, f'npm script {k}')
            for k in ('main', 'module', 'bin'):
                v = pj.get(k)
                for x in (v.values() if isinstance(v, dict) else [v] if v else []):
                    employ(str(x), f'package.json {k}')
        except ValueError:
            pass
    for extra in ['Procfile', 'Dockerfile', 'docker-compose.yml', 'docker-compose.yaml', 'Makefile', 'justfile', 'vercel.json',
                  'netlify.toml', 'fly.toml', 'render.yaml', 'pyproject.toml', 'setup.cfg']:
        p = root / extra
        if p.exists():
            employ(p.read_text(errors='replace'), extra)
            if extra in ('pyproject.toml', 'setup.cfg'):
                for m in re.findall(r'=\s*["\']?([A-Za-z_][\w.]*):', p.read_text(errors='replace')):
                    if m in mods:
                        employers[mods[m]].add(f'{extra} entry point')
    for wf in (root / '.github' / 'workflows').glob('*.y*ml'):
        employ(wf.read_text(errors='replace'), f'CI {wf.name}')
    for pl in list((Path.home() / 'Library/LaunchAgents').glob('*.plist')):
        t = pl.read_text(errors='replace')
        if str(root) in t:
            employ(t, f'launchd {pl.stem}')
            for m in re.findall(r'<string>([a-z_][a-z0-9_.]*)</string>', t):
                for x in (mods.get(m), mains.get(m)):
                    if x:
                        employers[x].add(f'launchd {pl.stem}')
    crontab = sh(root, 'crontab', '-l', timeout=10)
    if str(root) in crontab:
        employ('\n'.join(l for l in crontab.splitlines() if str(root) in l), 'cron')
    for d in a.runners or []:
        for s in Path(d).expanduser().glob('*.sh'):
            employ(s.read_text(errors='replace'), f'runner {s.name}')
    for f, c in info.items():
        if any(p['routes'] for p in c['prisoners']) or c.get('routes'):
            employers[f].add('HTTP routes')
        if re.search(r'(^|/)(app|pages|routes)/.*(page|layout|route|\+page|\+server|index)\.(tsx|ts|jsx|js|svelte|vue)$', f) \
                or re.search(r'(^|/)pages/[^/]+\.(tsx|jsx|vue)$', f) or re.search(r'(^|/)api/.*\.(ts|js)$', f):
            employers[f].add('web route (by file name)')
        if f.endswith('.html') and not used_by.get(f):
            employers[f].add('page')
        if c.get('main') and not TEST.search(f):
            employers[f].add('command')
    tests = {f for f in files if TEST.search(f)}
    uses = collections.defaultdict(set)
    for t, us in used_by.items():
        for u in us:
            uses[u].add(t)

    def reach(seeds):
        seen, stack = set(), list(seeds)
        while stack:
            f = stack.pop()
            if f in seen:
                continue
            seen.add(f)
            stack.extend(uses.get(f, ()))
            parts = f.split('/')
            for k in range(1, len(parts)):
                init = '/'.join(parts[:k]) + '/__init__.py'
                if init in info:
                    stack.append(init)
        return seen
    auto = ('launchd', 'runner', 'cron', 'HTTP', 'web route', 'page', 'npm script', 'package.json', 'Procfile',
            'Dockerfile', 'docker-compose', 'CI', 'vercel', 'netlify', 'fly', 'render', 'pyproject', 'setup.cfg')
    service = reach(f for f in files if any(e.startswith(auto) for e in employers.get(f, ())))
    command = reach(f for f in files if 'command' in employers.get(f, ()) and f not in tests) - service
    tested = reach(tests) - service - command

    def status(f):
        if info[f]['lang'] == 'config':
            return 'orders (config)'
        if f in tests:
            return 'guard (test)'
        if f in service:
            return 'working'
        if f in command:
            return 'on call (run by hand)'
        if f in tested:
            return 'only tests use it'
        return 'idle'

    # ---- prisoners
    words, where = collections.Counter(), collections.defaultdict(set)
    for f, text in texts.items():
        toks = re.findall(r'[A-Za-z_$][\w$]*', text)
        words.update(toks)
        for w in set(toks):
            where[w].add(f)
    defs = collections.Counter(p['name'] for c in info.values() for p in c['prisoners'])
    out_cells, out_prisoners = [], []
    untracked_s = set(untracked)
    for f in files:
        c = info[f]
        blame = {} if a.no_blame or not repo.is_git or f in untracked_s or c['lang'] in ('asset', 'config') else repo.blame(f)
        st = status(f)
        out_cells.append({'cell_no': plates[f], 'cell': f, 'wing': f.split('/')[0] if '/' in f else '(root)',
                          'lang': c['lang'], 'lines': texts[f].count('\n') + 1, 'does': c.get('doc', ''),
                          'arrived': 'uncommitted' if f in untracked_s else added.get(f, ''),
                          'last_changed': changed.get(f, ''), 'status': st,
                          'employed_by': sorted(employers.get(f, ())), 'used_by': sorted(used_by.get(f, ()))[:40],
                          'used_by_count': len(used_by.get(f, ())), 'prisoners': len(c['prisoners']), 'error': c.get('error', '')})
        for p in c['prisoners']:
            n = p['name']
            refs = words[n] - defs[n]
            callers = sorted(x for x in where[n] if x != f)
            if p['routes'] or p.get('file_routes'):
                pst = 'working (HTTP route)'
            elif n.startswith('test') or f in tests:
                pst = 'guard (test)'
            elif n.startswith('__') and n.endswith('__'):
                pst = 'built-in duty'
            elif refs <= 0 and not callers:
                pst = 'idle (never called by name)'
            else:
                pst = st if st != 'idle' else 'idle (its cell is idle)'
            out_prisoners.append({'cell_no': plates[f], 'location': f"{plates[f]}:L{p['line']}", 'cell': f, 'prisoner': p['qual'],
                                  'kind': p['kind'], 'line': p['line'], 'size_lines': p['end'] - p['line'] + 1,
                                  'does': p['does'], 'arrived': blame.get(p['line'], 'uncommitted' if f in untracked_s else ''),
                                  'status': pst, 'routes': p['routes'], 'mentions_elsewhere': max(refs, 0),
                                  'mentioned_in': callers[:15], 'same_name_defs': defs[n], 'hash': p.get('hash', '')})

    # ---- twins
    twins = []
    by_file = collections.defaultdict(list)
    for f, text in texts.items():
        body = re.sub(r'\s+', '', '\n'.join(l for l in text.splitlines() if not PLATE.search(l)))
        if len(body) > 200:
            by_file[hashlib.sha1(body.encode()).hexdigest()].append(f)
    whole = set()
    for fs in by_file.values():
        if len(fs) > 1:
            whole.update(fs)
            twins.append({'kind': 'same file', 'prisoners': [f'{plates[f]} {f}' for f in fs], 'cells': fs,
                          'size_lines': texts[fs[0]].count('\n') + 1})
    by_hash = collections.defaultdict(list)
    for p in out_prisoners:
        if p['hash'] and p['status'] != 'guard (test)' and p['cell'] not in whole:
            by_hash[p['hash']].append(p)
    for h, ps in by_hash.items():
        if len({p['cell'] for p in ps}) > 1 or len(ps) > 1:
            twins.append({'kind': 'same body', 'prisoners': [p['location'] + ' ' + p['prisoner'] for p in ps],
                          'cells': sorted({p['cell'] for p in ps}), 'size_lines': ps[0]['size_lines']})
    by_name = collections.defaultdict(list)
    for p in out_prisoners:
        if p['kind'] != 'method' and p['status'] != 'guard (test)' and p['prisoner'] not in COMMON and len(p['prisoner']) > 3 \
                and not p['prisoner'].startswith('_'):
            by_name[p['prisoner']].append(p)
    hashed = {x for t in twins for x in t['prisoners']}
    for n, ps in by_name.items():
        cells_ = {p['cell'] for p in ps}
        if len(cells_) > 1 and not cells_ <= whole and not all(p['location'] + ' ' + p['prisoner'] in hashed for p in ps):
            twins.append({'kind': 'same name', 'prisoners': [p['location'] + ' ' + p['prisoner'] for p in ps],
                          'cells': sorted(cells_), 'size_lines': max(p['size_lines'] for p in ps)})
    rank = {'same file': 0, 'same body': 1, 'same name': 2}
    twins.sort(key=lambda t: (rank[t['kind']], -t['size_lines']))

    # ---- features: every entry point (service, route group, page, command, runner) and the code it reaches
    features = feature_register(files, texts, info, mods, uses, reach, employers, plates, tests, added, changed,
                                {c['cell']: c['status'] for c in out_cells}, twins)
    feature_numbers(out_dir, features)
    in_feature = collections.defaultdict(list)
    for ft in features:
        for c in ft['cells']:
            in_feature[c].append(ft['id'])
    for c in out_cells:
        c['features'] = len(in_feature.get(c['cell'], ()))
        c['feature_ids'] = in_feature.get(c['cell'], [])[:30]

    # ---- promises (for the warden to match against the register)
    promises = []
    plan_files = [Path(p).expanduser() for p in (a.plan or [])]
    for p in plan_files:
        if p.exists():
            for i, l in enumerate(p.read_text(errors='replace').splitlines(), 1):
                m = PROMISE_MD.match(l)
                if m:
                    promises.append({'source': str(p), 'line': i, 'done': m.group(1) != ' ', 'text': m.group(2).strip()[:300]})
    md = sh(root, 'git', 'ls-files', '*.md', timeout=30).splitlines() if repo.is_git else [str(x.relative_to(root)) for x in root.rglob('*.md') if not SKIP.search(str(x))]
    for f in md:
        if SKIP.search(f) or len(promises) > 3000:
            continue
        try:
            for i, l in enumerate((root / f).read_text(errors='replace').splitlines(), 1):
                m = PROMISE_MD.match(l)
                if m and m.group(1) == ' ':
                    promises.append({'source': f, 'line': i, 'done': False, 'text': m.group(2).strip()[:300]})
        except OSError:
            pass
    for f, text in texts.items():
        for i, l in enumerate(text.splitlines(), 1):
            m = PROMISE_CODE.search(l)
            if m:
                promises.append({'source': f'{plates[f]} {f}', 'line': i, 'done': False, 'text': f'{m.group(1)}: {m.group(2).strip()}'})

    tests_result = run_tests(root) if a.run_tests else None
    if tests_result and tests_result['ok'] is False:
        cracks.append({'kind': 'tests fail', 'cell': tests_result['command'], 'detail': tests_result['tail'][-600:]})
    return {'made': dt.datetime.now().isoformat(timespec='seconds'), 'repo': str(root),
            'head': repo.git('rev-parse', '--short', 'HEAD').strip(), 'out_dir': str(out_dir),
            'cells': out_cells, 'prisoners': out_prisoners, 'twins': twins, 'cracks': cracks, 'promises': promises,
            'features': features,
            'tests': tests_result}


def roll_call(prev: dict | None, cur: dict) -> str:
    if not prev:
        return '# Roll call\n\nFirst census: nothing to compare with yet.\n'
    pc, cc = {c['cell']: c for c in prev['cells']}, {c['cell']: c for c in cur['cells']}
    key = lambda p: (p['cell'], p['prisoner'])
    pp, cp = {key(p): p for p in prev['prisoners']}, {key(p): p for p in cur['prisoners']}
    out = [f"# Roll call\n\nFrom census {prev['made']} ({prev.get('head') or 'no git'}) to {cur['made']} ({cur.get('head') or 'no git'}).\n"]

    def section(title, rows):
        out.append(f'\n## {title} ({len(rows)})\n')
        out.extend(f'- {r}\n' for r in rows[:150]) if rows else out.append('- none\n')
        if len(rows) > 150:
            out.append(f'- ... and {len(rows) - 150} more (see latest.json)\n')
    section('New cells', [f"{cc[f]['cell_no']} `{f}` - {cc[f]['status']}" for f in sorted(set(cc) - set(pc))])
    section('Cells gone', [f"{pc[f]['cell_no']} `{f}`" for f in sorted(set(pc) - set(cc))])
    section('Cells that changed status', [f"{cc[f]['cell_no']} `{f}`: {pc[f]['status']} -> {cc[f]['status']}"
                                          for f in sorted(set(pc) & set(cc)) if pc[f]['status'] != cc[f]['status']])
    section('New prisoners', [f"{cp[k]['location']} `{k[1]}` - {cp[k]['status']}" for k in sorted(set(cp) - set(pp))])
    section('Prisoners gone', [f"{pp[k]['location']} `{k[1]}`" for k in sorted(set(pp) - set(cp))])
    section('Prisoners that changed status', [f"{cp[k]['location']} `{k[1]}`: {pp[k]['status']} -> {cp[k]['status']}"
                                              for k in sorted(set(pp) & set(cp)) if pp[k]['status'] != cp[k]['status']])
    pk = {(c['kind'], c['cell'], c['detail']) for c in prev.get('cracks', [])}
    section('New cracks', [f"{c['kind']}: `{c['cell']}` - {c['detail'][:200]}" for c in cur['cracks'] if (c['kind'], c['cell'], c['detail']) not in pk])
    section('Cracks mended', [f"{c[0]}: `{c[1]}`" for c in pk - {(c['kind'], c['cell'], c['detail']) for c in cur['cracks']}])
    pt = {tuple(t['prisoners']) for t in prev.get('twins', [])}
    section('New twins', [f"{t['kind']}: " + ', '.join(t['prisoners']) for t in cur['twins'] if tuple(t['prisoners']) not in pt])
    return ''.join(out)


def register_md(r: dict) -> str:
    cs, ps = collections.Counter(c['status'] for c in r['cells']), collections.Counter(p['status'] for p in r['prisoners'])
    open_promises = [p for p in r['promises'] if not p['done']]
    L = [f"# Warden's register: {Path(r['repo']).name}\n\n",
         f"Census {r['made']}, commit {r['head'] or '(not a git repo)'}. Read-only: no code was changed.\n\n",
         '## Headcount\n\n| | count |\n|---|---|\n',
         f"| Cells (code files) | {len(r['cells'])} |\n| Prisoners (functions, classes) | {len(r['prisoners'])} |\n",
         f"| Twins | {len(r['twins'])} |\n| Cracks | {len(r['cracks'])} |\n| Open promises to check | {len(open_promises)} |\n",
         '\n### Cells by status\n\n' + ''.join(f'- {k}: {v}\n' for k, v in cs.most_common()),
         '\n### Prisoners by status\n\n' + ''.join(f'- {k}: {v}\n' for k, v in ps.most_common())]
    if r.get('tests'):
        t = r['tests']
        L.append(f"\n## Tests\n\n`{t['command'] or '-'}`: {'pass' if t['ok'] else 'FAIL' if t['ok'] is False else 'not run'}\n")
    L.append('\n## Cracks\n\n')
    L += [f"- **{c['kind']}** `{c['cell']}`: {c['detail'][:300]}\n" for c in r['cracks'][:200]] or ['- none found\n']
    L.append('\n## Idle cells (nothing that runs reaches them)\n\n| cell | file | lines | arrived | does |\n|---|---|---|---|---|\n')
    L += [f"| {c['cell_no']} | `{c['cell']}` | {c['lines']} | {c['arrived']} | {c['does'][:120]} |\n"
          for c in r['cells'] if c['status'] in ('idle', 'only tests use it')]
    L.append('\n## Idle prisoners (never called by name)\n\n| location | prisoner | cell | arrived | does |\n|---|---|---|---|---|\n')
    L += [f"| {p['location']} | `{p['prisoner']}` | `{p['cell']}` | {p['arrived']} | {p['does'][:120]} |\n"
          for p in r['prisoners'] if p['status'] == 'idle (never called by name)'][:400]
    L.append('\n## Twins\n\n')
    strong = [t for t in r['twins'] if t['kind'] != 'same name']
    named = [t for t in r['twins'] if t['kind'] == 'same name']
    L += [f"- **{t['kind']}** ({t['size_lines']} lines): " + ', '.join(f'`{x}`' for x in t['prisoners'][:8]) + '\n' for t in strong[:150]] or ['- no copied code found\n']
    if named:
        L.append(f'\nSame name in several cells ({len(named)}; often fine, check the biggest): '
                 + '; '.join(', '.join(f'`{x}`' for x in t['prisoners'][:4]) for t in named[:40]) + '\n')
    fk = collections.Counter(f['kind'] for f in r.get('features', []))
    L.append('\n## Features (entry points and the code they reach)\n\n' + ''.join(f'- {k}: {v}\n' for k, v in fk.most_common()))
    L.append('\n| id | kind | name | status | files | arrived | last changed |\n|---|---|---|---|---|---|---|\n')
    L += [f"| {f['id']} | {f['kind']} | `{f['name']}` | {f['status']} | {f['cell_count']} | {f['arrived']} | {f['last_changed']} |\n"
          for f in r.get('features', [])]
    orphans = [c for c in r['cells'] if not c.get('features') and c['status'] not in ('guard (test)', 'orders (config)')]
    L.append(f'\nFiles that belong to no feature: {len(orphans)} (see cells.csv, column features = 0).\n')
    L.append('\n## Wings (top-level folders)\n\n| wing | cells | working | on call | idle |\n|---|---|---|---|---|\n')
    wings = collections.defaultdict(collections.Counter)
    for c in r['cells']:
        wings[c['wing']][c['status']] += 1
    for w, cnt in sorted(wings.items()):
        L.append(f"| `{w}` | {sum(cnt.values())} | {cnt['working']} | {cnt['on call (run by hand)']} | {cnt['idle'] + cnt['only tests use it']} |\n")
    L.append('\nFull lists: `cells.csv`, `prisoners.csv`, `latest.json` (twins, cracks, promises). Changes since last census: `rollcall.md`.\n')
    return ''.join(L)


def write_csv(path: Path, rows: list[dict], cols: list[str]):
    with path.open('w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow(['; '.join(map(str, r.get(c))) if isinstance(r.get(c), list) else r.get(c, '') for c in cols])


def newer_python(repo: str) -> str | None:
    """A Python 3.12+ to re-run under, so newer syntax (3.12 f-strings) is read, not reported as a crack."""
    root = Path(repo).expanduser().resolve()
    cands = [os.environ.get('WARDEN_PYTHON', '')] + [str(p) for p in (root / '.venv/bin/python', root / 'venv/bin/python')]
    cands += [str(p) for p in sorted(root.parent.glob('venvs/*/bin/python'))]
    cands += [str(Path(d) / n) for d in os.environ.get('PATH', '').split(':') for n in ('python3.14', 'python3.13', 'python3.12')]
    cands += [f'/opt/homebrew/bin/python3.{v}' for v in (14, 13, 12)] + [f'/usr/local/bin/python3.{v}' for v in (14, 13, 12)]
    for c in cands:
        if c and os.path.exists(c):
            v = sh(root, c, '-c', 'import sys;print(sys.version_info[:2]>=(3,12))', timeout=20).strip()
            if v == 'True':
                return c
    return None


def main(argv=None):
    if sys.version_info < (3, 12) and not os.environ.get('WARDEN_REEXEC'):
        args = argv if argv is not None else sys.argv[1:]
        repo = next((x for x in args if not x.startswith('-')), '.')
        py = newer_python(repo)
        if py:
            os.environ['WARDEN_REEXEC'] = '1'
            os.execv(py, [py, '-I', os.path.abspath(__file__), *args])
    ap = argparse.ArgumentParser(description='Warden census: read-only register of code cells and prisoners.')
    ap.add_argument('repo', nargs='?', default='.', help='project folder (default: current folder)')
    ap.add_argument('--out', default='~/Documents/warden', help='register folder; a sub-folder per project is made')
    ap.add_argument('--name', help='sub-folder name (default: the project folder name)')
    ap.add_argument('--no-blame', action='store_true', help='skip per-line git blame (faster on big repos)')
    ap.add_argument('--run-tests', action='store_true', help="run the project's own tests once and record pass/fail")
    ap.add_argument('--plan', nargs='*', help='plan / to-do files whose checklist items are promises')
    ap.add_argument('--runners', nargs='*', help='extra folders of .sh scripts that start real work')
    a = ap.parse_args(argv)
    r = census(a)
    out_dir = Path(r['out_dir'])
    latest = out_dir / 'latest.json'
    prev = json.loads(latest.read_text()) if latest.exists() else None
    (out_dir / 'rollcall.md').write_text(roll_call(prev, r))
    if prev:
        (out_dir / 'previous.json').write_text(latest.read_text())
    latest.write_text(json.dumps(r, indent=1))
    (out_dir / 'history').mkdir(exist_ok=True)
    (out_dir / 'history' / f"census-{r['made'].replace(':', '')}.json").write_text(json.dumps(r))
    (out_dir / 'register.md').write_text(register_md(r))
    write_csv(out_dir / 'cells.csv', r['cells'], ['cell_no', 'cell', 'wing', 'lang', 'lines', 'status', 'does', 'arrived',
                                                  'last_changed', 'employed_by', 'used_by_count', 'used_by', 'prisoners', 'features', 'feature_ids', 'error'])
    write_csv(out_dir / 'features.csv', [dict(f, cells=[c for c in f['cells']][:200]) for f in r['features']],
              ['id', 'kind', 'name', 'status', 'entry', 'line', 'does', 'routes', 'calls', 'api_calls', 'uses_features',
               'cell_count', 'prisoner_count', 'arrived', 'last_changed', 'copied_code_groups', 'cells'])
    write_csv(out_dir / 'prisoners.csv', r['prisoners'], ['location', 'cell_no', 'cell', 'prisoner', 'kind', 'line', 'size_lines',
                                                          'status', 'does', 'arrived', 'routes', 'mentions_elsewhere', 'mentioned_in', 'same_name_defs'])
    print(json.dumps({'register': str(out_dir), 'cells': len(r['cells']), 'prisoners': len(r['prisoners']),
                      'cell_status': collections.Counter(c['status'] for c in r['cells']),
                      'prisoner_status': collections.Counter(p['status'] for p in r['prisoners']),
                      'twins': len(r['twins']), 'cracks': len(r['cracks']),
                      'features': collections.Counter(f['kind'] for f in r['features']),
                      'open_promises': sum(not p['done'] for p in r['promises']),
                      'roll_call': 'first census' if not prev else 'see rollcall.md'}, indent=1))


if __name__ == '__main__':
    sys.exit(main())
