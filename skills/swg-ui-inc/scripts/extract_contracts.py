#!/usr/bin/env python3
"""
extract_contracts.py - scan SWG client C++ for CodeData lookups.

Every UI mediator (CuiMediator subclass) finds its widgets with
    getCodeDataObject(TUIType, var, "name" [, optional])
If a required lookup fails, or finds the wrong widget type, the client
FATALs (crashes).  This script records every lookup so validate.py can check
an edited .inc against them.

Usage:
    extract_contracts.py SRC_DIR [SRC_DIR...] -o contracts.json

SRC_DIR is typically a checkout of github.com/SWG-Source/client-tools:
    src/game/client/library/swgClientUserInterface
    src/engine/client/library/clientUserInterface

Output: {"ClassName": [{"type": "TUIPage", "name": "RadarPage", "optional": false,
                         "via_hud": false, "file": "...", "line": 61}, ...], ...}
Names whose value is not a string literal are recorded with "dynamic": true.
"""
import argparse
import json
import os
import re
import sys

CALL = re.compile(r'(\b\w+\s*(?:\.|->)\s*)?getCodeDataObject\s*\(', re.S)
CLASS_OF_FILE = re.compile(r'^(?:\w[\w<>:\s\*&]*?\s)?(\w+)::\1\s*\(', re.M)


def split_args(s, start):
    """s[start] is just after '('. Return (args, end_index)."""
    depth, i, cur, args = 1, start, [], []
    while i < len(s):
        c = s[i]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
            if depth == 0:
                args.append(''.join(cur).strip())
                return args, i
        if c == ',' and depth == 1:
            args.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    return args, i


def scan_file(path):
    src = open(path, encoding='latin-1').read()
    # strip comments, keep line numbers
    src_nc = re.sub(r'//[^\n]*', lambda m: ' ' * len(m.group(0)), src)
    src_nc = re.sub(r'/\*.*?\*/', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), src_nc, flags=re.S)
    m = CLASS_OF_FILE.search(src_nc)
    cls = m.group(1) if m else os.path.splitext(os.path.basename(path))[0]
    out = []
    for cm in CALL.finditer(src_nc):
        args, _ = split_args(src_nc, cm.end())
        line = src_nc.count('\n', 0, cm.start()) + 1
        via = (cm.group(1) or '').strip().rstrip('.->').strip()
        # find the TUIxxx type argument and the name argument after it
        ti = next((i for i, a in enumerate(args) if re.fullmatch(r'TUI\w+', a)), None)
        if ti is None or ti + 2 >= len(args) + 0 and len(args) < ti + 3:
            continue
        typ = args[ti]
        rest = args[ti + 1:]
        if len(rest) < 2:
            continue
        name_arg = rest[1]
        opt = False
        if len(rest) >= 3:
            opt = rest[2].strip() == 'true'
        lit = re.fullmatch(r'"([^"]*)"', name_arg)
        rec = {'type': typ, 'optional': opt, 'file': os.path.basename(path), 'line': line,
               'via_hud': bool(via) and via not in ('this',)}
        if via:
            rec['via'] = via
        if lit:
            rec['name'] = lit.group(1)
        else:
            rec['name'] = name_arg
            rec['dynamic'] = True
        out.append(rec)
    return cls, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dirs', nargs='+')
    ap.add_argument('-o', default='contracts.json')
    a = ap.parse_args()
    result = {}
    for d in a.dirs:
        for root, _, files in os.walk(d):
            for f in files:
                if f.endswith('.cpp'):
                    cls, recs = scan_file(os.path.join(root, f))
                    if recs:
                        result.setdefault(cls, []).extend(recs)
    with open(a.o, 'w') as fh:
        json.dump(dict(sorted(result.items())), fh, indent=1)
    print(f'{sum(len(v) for v in result.values())} lookups in {len(result)} classes -> {a.o}', file=sys.stderr)


if __name__ == '__main__':
    main()
