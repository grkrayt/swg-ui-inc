#!/usr/bin/env python3
"""stf.py - read and write SWG string tables (string/<locale>/<table>.stf).

Format (port of LocalizedStringTable::load_0000/load_0001, all little-endian, Win32 'long' = 4 bytes):
    int32  magic = 0xABCD
    uint8  version (0 or 1)
    uint32 nextUniqueId
    uint32 count
    count x string entry:  uint32 id, [version 1: uint32 sourceCrc], uint32 len, len x UTF-16LE code units
    count x name entry:    uint32 id, uint32 len, len x bytes (the key, ASCII)

UI text refers to entries as '@table:key' or '[@table:key]'; 'table' may contain '/' (sub-folders), e.g.
'@space/space_mobile_type:tie_fighter' -> string/en/space/space_mobile_type.stf, key 'tie_fighter'.

    stf.py dump  FILE.stf                      list key = text
    stf.py get   FILE.stf KEY
    stf.py set   FILE.stf KEY "text" [-o OUT]  add or change one entry (writes a copy unless -o is the same file);
                                               \\n in the text is a line break
    stf.py new   OUT.stf KEY=text [KEY=text ...]
"""
from __future__ import annotations

import argparse
import os
import struct
import sys
import zlib

MAGIC = 0xABCD


class StringTable:
    def __init__(self):
        self.version = 1
        self.next_id = 1
        self.entries = {}     # key -> (id, crc, text)

    # ------------------------------------------------------------ io
    @classmethod
    def read(cls, path: str) -> 'StringTable':
        data = open(path, 'rb').read()
        st = cls()
        off = 0

        def take(fmt):
            nonlocal off
            v = struct.unpack_from(fmt, data, off)
            off += struct.calcsize(fmt)
            return v

        magic, = take('<i')
        if magic != MAGIC:
            raise ValueError(f'{path}: not a string table (magic {magic:#x})')
        st.version, = take('<B')
        if st.version not in (0, 1):
            raise ValueError(f'{path}: unknown string table version {st.version}')
        st.next_id, count = take('<II')
        by_id = {}
        for _ in range(count):
            sid, = take('<I')
            crc = 0
            if st.version == 1:
                crc, = take('<I')
            n, = take('<I')
            txt = data[off:off + 2 * n].decode('utf-16-le', errors='replace')
            off += 2 * n
            by_id[sid] = (crc, txt)
        for _ in range(count):
            sid, n = take('<II')
            key = data[off:off + n].decode('latin-1')
            off += n
            crc, txt = by_id.get(sid, (0, ''))
            st.entries[key] = (sid, crc, txt)
        return st

    def write(self, path: str):
        items = sorted(self.entries.items(), key=lambda kv: kv[1][0])
        out = bytearray(struct.pack('<iBII', MAGIC, self.version, self.next_id, len(items)))
        for key, (sid, crc, txt) in items:
            u = txt.encode('utf-16-le')
            out += struct.pack('<I', sid)
            if self.version == 1:
                out += struct.pack('<I', crc)
            out += struct.pack('<I', len(u) // 2) + u
        for key, (sid, crc, txt) in items:
            k = key.encode('latin-1')
            out += struct.pack('<II', sid, len(k)) + k
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        open(path, 'wb').write(bytes(out))

    # ------------------------------------------------------------ api
    def get(self, key, default=None):
        e = self.entries.get(key)
        return e[2] if e else default

    def set(self, key, text):
        if key in self.entries:
            sid, crc, _ = self.entries[key]
        else:
            sid = self.next_id
            self.next_id += 1
        # sourceCrc: CRC of the source-language text (used by translators to spot stale strings)
        crc = zlib.crc32(text.encode('utf-16-le')) & 0xFFFFFFFF
        self.entries[key] = (sid, crc, text)


class StringTables:
    """Lazy lookup of '@table:key' across one or more string/<locale> folders."""

    def __init__(self, roots):
        self.roots = [r for r in (roots or []) if r]
        self.cache = {}
        self.missing = set()

    def lookup(self, table: str, key: str):
        table = table.lower().replace('\\', '/')
        if table not in self.cache:
            st = None
            for r in self.roots:
                p = os.path.join(r, *table.split('/')) + '.stf'
                if os.path.exists(p):
                    try:
                        st = StringTable.read(p)
                    except (ValueError, struct.error) as e:
                        print(f'warning: {e}', file=sys.stderr)
                    break
            self.cache[table] = st
        st = self.cache[table]
        if st is None:
            self.missing.add(f'{table}.stf')
            return None
        v = st.get(key)
        if v is None:
            v = st.get(key.lower())
        if v is None:
            self.missing.add(f'{table}:{key}')
        return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('dump'); p.add_argument('file')
    p = sub.add_parser('get'); p.add_argument('file'); p.add_argument('key')
    p = sub.add_parser('set'); p.add_argument('file'); p.add_argument('key'); p.add_argument('text'); p.add_argument('-o')
    p = sub.add_parser('new'); p.add_argument('out'); p.add_argument('pairs', nargs='+')
    a = ap.parse_args()
    if a.cmd == 'dump':
        st = StringTable.read(a.file)
        print(f'# version {st.version}, {len(st.entries)} entries, next id {st.next_id}')
        for k, (sid, crc, t) in sorted(st.entries.items(), key=lambda kv: kv[1][0]):
            print(f'{k} = {t!r}')
    elif a.cmd == 'get':
        v = StringTable.read(a.file).get(a.key)
        if v is None:
            sys.exit(f'{a.key}: not found')
        print(v)
    elif a.cmd == 'set':
        st = StringTable.read(a.file)
        st.set(a.key, a.text.replace('\\n', '\n'))
        out = a.o or os.path.splitext(a.file)[0] + '.edited.stf'
        st.write(out)
        print(f'wrote {out}')
    elif a.cmd == 'new':
        st = StringTable()
        for pr in a.pairs:
            k, _, v = pr.partition('=')
            st.set(k, v)
        st.write(a.out)
        print(f'wrote {a.out} ({len(st.entries)} entries)')


if __name__ == '__main__':
    main()
