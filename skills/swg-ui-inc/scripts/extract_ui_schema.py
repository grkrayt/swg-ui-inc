#!/usr/bin/env python3
"""
extract_ui_schema.py - build the widget type hierarchy and property schema
from the SWG UI library source (src/external/3rd/library/ui in client-tools).

Usage: extract_ui_schema.py UI_LIBRARY_DIR -o ui_schema.json

Output:
  {"types": {"Ellipse": {"class": "UIEllipse", "id": "TUIEllipse", "base": "UIImage"}, ...},
   "properties": {"UIEllipse": {"ArcBegin": "T_float", ...}, ...}}
Property names are those declared with UILowerString(...) in each class's
PropertyName namespace; types come from _DESCRIPTOR(...) where available.
"""
import argparse
import json
import os
import re

ISA = re.compile(r'(\w+)::IsA\s*\(\s*(?:const\s+)?UITypeID\s+\w+\s*\)\s*const\s*\{(.*?)\}', re.S)
ISA_ID = re.compile(r'(?:Type|type|QueriedType)\s*==\s*(TUI\w+)')
TYPENAME = re.compile(r'(\w+)::TypeName\s*=\s*"([^"]+)"')
PROPNAME = re.compile(r'(\w+)::PropertyName::(\w+)\s*=\s*UILowerString\s*\(\s*"([^"]+)"\s*\)')
DESC = re.compile(r'_DESCRIPTOR(?:_FLAGS)?\s*\(\s*(\w+)\s*,\s*"[^"]*"\s*,\s*(T_\w+)')
TYPENAME_DEF = re.compile(r'#define\s+_TYPENAME\s+(\w+)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('uidir')
    ap.add_argument('-o', default='ui_schema.json')
    a = ap.parse_args()
    isa, tnames, props, ptypes = {}, {}, {}, {}
    for root, _, files in os.walk(a.uidir):
        for f in files:
            if not f.endswith(('.cpp', '.h')):
                continue
            s = open(os.path.join(root, f), encoding='latin-1').read()
            for m in ISA.finditer(s):
                cls, body = m.group(1), m.group(2)
                ids = ISA_ID.findall(body)
                base = re.search(r'(\w+)::IsA\s*\(', body)
                isa[cls] = {'id': ids[0] if ids else None, 'base': base.group(1) if base else None}
            for m in TYPENAME.finditer(s):
                tnames[m.group(2)] = m.group(1)
            for m in PROPNAME.finditer(s):
                props.setdefault(m.group(1), {})[m.group(2)] = m.group(3)
            tm = TYPENAME_DEF.search(s)
            if tm:
                for d in DESC.finditer(s):
                    ptypes.setdefault(tm.group(1), {})[d.group(1)] = d.group(2)
    types = {}
    for tname, cls in tnames.items():
        info = isa.get(cls, {})
        types[tname] = {'class': cls, 'id': info.get('id'), 'base': info.get('base')}
    classes = {cls: {'id': v['id'], 'base': v['base']} for cls, v in isa.items()}
    properties = {}
    for cls, m in props.items():
        properties[cls] = {real: ptypes.get(cls, {}).get(key, '') for key, real in m.items()}
    json.dump({'types': dict(sorted(types.items())), 'classes': dict(sorted(classes.items())),
               'properties': dict(sorted(properties.items()))}, open(a.o, 'w'), indent=1)
    print(f'{len(types)} element types, {sum(len(v) for v in properties.values())} properties -> {a.o}')


if __name__ == '__main__':
    main()
