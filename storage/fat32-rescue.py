#!/usr/bin/env python3
"""Read-only FAT32 rescue tool for disk images (not devices).

Works on an image made with ddrescue, never on the stick itself.

  fat32-rescue.py info    IMG                 boot sector, FSInfo, dirty flags
  fat32-rescue.py compare IMG                 where the two FAT copies differ (as runs of clusters)
  fat32-rescue.py check   IMG [--fat 1|2|merged]
                                              walk the tree: chains vs file sizes, cross-links
  fat32-rescue.py extract IMG OUTDIR [--fat ...]
                                              copy every file whose chain is sound, with names
                                              (long names, 8.3 lower-case flags), empty folders and dates
  fat32-rescue.py fix     IMG OUT_IMG         write a repaired copy: merged FAT into both copies,
                                              clean flags, recomputed free count, dirty bit cleared

"merged" = FAT 1, with entries that are 0 (free) in FAT 1 but used in FAT 2 taken from FAT 2.
That suits the common unsafe-unplug case where one copy has newer entries and the other copy
still has entries the first lost. Always run `check --fat merged` (0 bad chains, 0 cross-links)
and check the file contents before trusting it.
"""
import argparse, array, datetime, os, struct, sys


class Fat32:
    def __init__(self, path):
        self.f = open(path, 'rb')
        b = self.f.read(512)
        if b[510:512] != b'\x55\xaa':
            sys.exit('No boot sector signature (55aa) at sector 0: not a whole-disk FAT32 image. '
                     'If the image has a partition table, extract the partition first.')
        self.bps, self.spc, self.res, self.nfats = struct.unpack_from('<HBHB', b, 11)
        self.total = struct.unpack_from('<I', b, 32)[0] or struct.unpack_from('<H', b, 19)[0]
        self.fatsz = struct.unpack_from('<I', b, 36)[0]
        self.root = struct.unpack_from('<I', b, 44)[0]
        self.fsinfo = struct.unpack_from('<H', b, 48)[0]
        self.backup = struct.unpack_from('<H', b, 50)[0]
        self.boot = b
        if self.fatsz == 0 or b[82:87] != b'FAT32':
            sys.exit('Not FAT32 (this tool only handles FAT32).')
        self.cl = self.spc * self.bps
        self.data = (self.res + self.nfats * self.fatsz) * self.bps
        self.nclus = (self.total - self.res - self.nfats * self.fatsz) // self.spc
        self.end = self.nclus + 2
        self.fats = []
        for k in range(self.nfats):
            self.f.seek((self.res + k * self.fatsz) * self.bps)
            self.fats.append(array.array('I', self.f.read(self.fatsz * self.bps)))
        self.fat = self.fats[0]

    def use(self, which):
        if which == 'merged':
            a, b = self.fats[0], self.fats[1]
            self.fat = array.array('I', [x if x & 0x0FFFFFFF else y for x, y in zip(a, b)])
            self.fat[1] = a[1]
        else:
            self.fat = self.fats[int(which) - 1]
        return self.fat

    def chain(self, c):
        out, seen = [], set()
        while 2 <= c < self.end and c not in seen:
            out.append(c); seen.add(c)
            n = self.fat[c] & 0x0FFFFFFF
            if n >= 0x0FFFFFF8:
                return out, 'ok'
            if n < 2 or n >= self.end:
                return out, 'bad next %#x' % n
            c = n
        return out, 'loop' if c in seen else 'bad start'

    def read(self, c):
        self.f.seek(self.data + (c - 2) * self.cl)
        return self.f.read(self.cl)

    def entries(self, first):
        """Yield (name, attr, start, size, mtime) for a directory. Reads every cluster of the
        chain, even when the chain ends badly, so a directory whose last link is broken still lists."""
        cs, _ = self.chain(first)
        lfn = []
        for c in cs:
            b = self.read(c)
            for o in range(0, self.cl, 32):
                e = b[o:o + 32]
                if e[0] == 0:
                    return
                if e[0] == 0xE5:
                    lfn = []; continue
                if e[11] == 0x0F:
                    part = (e[1:11] + e[14:26] + e[28:32]).decode('utf-16-le', 'replace')
                    lfn.insert(0, part.split('\x00')[0]); continue
                base = e[0:8].decode('cp850').strip(); ext = e[8:11].decode('cp850').strip()
                if e[12] & 0x08: base = base.lower()
                if e[12] & 0x10: ext = ext.lower()
                name = ''.join(lfn) or (base + ('.' + ext if ext else ''))
                lfn = []
                start = (struct.unpack_from('<H', e, 20)[0] << 16) | struct.unpack_from('<H', e, 26)[0]
                size = struct.unpack_from('<I', e, 28)[0]
                tm, dt = struct.unpack_from('<HH', e, 22)
                try:
                    mt = datetime.datetime(1980 + (dt >> 9), (dt >> 5) & 15, dt & 31,
                                           tm >> 11, (tm >> 5) & 63, (tm & 31) * 2).timestamp()
                except ValueError:
                    mt = None
                yield name, e[11], start, size, mt

    def walk(self, outdir=None):
        st = {'dirs': 0, 'files': 0, 'bytes': 0, 'ok': 0, 'bad': [], 'xlink': 0}
        owner = {}

        def go(first, path, depth):
            for name, attr, start, size, mt in self.entries(first):
                if name in ('.', '..') or attr & 0x08:
                    continue
                p = path + '/' + name
                if attr & 0x10:
                    st['dirs'] += 1
                    if outdir:
                        os.makedirs(os.path.join(outdir, p.lstrip('/')), exist_ok=True)
                    if depth < 64:
                        go(start, p, depth + 1)
                    continue
                st['files'] += 1; st['bytes'] += size
                need = (size + self.cl - 1) // self.cl
                cs, s = self.chain(start) if size else ([], 'ok')
                good = s == 'ok' and len(cs) == need
                for c in cs:
                    if c in owner:
                        st['xlink'] += 1
                    owner[c] = p
                if not good:
                    st['bad'].append((p, size, len(cs), need, s)); continue
                st['ok'] += 1
                if outdir:
                    dst = os.path.join(outdir, p.lstrip('/'))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with open(dst, 'wb') as o:
                        left = size
                        for c in cs:
                            o.write(self.read(c)[:min(self.cl, left)]); left -= self.cl
                    if mt:
                        os.utime(dst, (mt, mt))

        go(self.root, '', 0)
        return st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=['info', 'compare', 'check', 'extract', 'fix'])
    ap.add_argument('img'); ap.add_argument('out', nargs='?')
    ap.add_argument('--fat', default='merged', choices=['1', '2', 'merged'])
    a = ap.parse_args()
    v = Fat32(a.img)

    if a.cmd == 'info':
        print(f'bytes/sector {v.bps}, sectors/cluster {v.spc}, reserved {v.res}, FATs {v.nfats}, '
              f'FAT size {v.fatsz} sectors, total {v.total} sectors, clusters {v.nclus}, root cluster {v.root}')
        print(f'boot dirty flag (byte 65): {v.boot[65]}, FAT1[1]={v.fats[0][1]:#x}, FAT2[1]={v.fats[1][1]:#x}')
        v.f.seek(v.fsinfo * v.bps); fi = v.f.read(512)
        print('FSInfo free/next:', struct.unpack_from('<II', fi, 488))
    elif a.cmd == 'compare':
        A, B = v.fats[0], v.fats[1]
        d = [i for i in range(2, v.end) if A[i] != B[i]]
        print('differing entries (clusters):', len(d), '; entry 1:', hex(A[1]), hex(B[1]))
        runs, s = [], None
        for i in d:
            if s is None or i != p + 1:
                if s is not None: runs.append((s, p))
                s = i
            p = i
        if s is not None: runs.append((s, p))
        for s, e in runs:
            print(f'{s}-{e} ({e - s + 1}): FAT1 {A[s]:#x}..{A[e]:#x}  FAT2 {B[s]:#x}..{B[e]:#x}')
    elif a.cmd in ('check', 'extract'):
        v.use(a.fat)
        if a.cmd == 'extract':
            if not a.out: sys.exit('extract needs OUTDIR')
            os.makedirs(a.out, exist_ok=True)
        st = v.walk(a.out if a.cmd == 'extract' else None)
        print(f"FAT {a.fat}: {st['dirs']} folders, {st['files']} files, {st['bytes']} bytes, "
              f"{st['ok']} with sound chains, {len(st['bad'])} bad, {st['xlink']} cross-linked clusters")
        for b in st['bad']:
            print('BAD chain: %s (size %d, chain %d of %d clusters, %s)' % b)
    elif a.cmd == 'fix':
        if not a.out or os.path.exists(a.out): sys.exit('fix needs a new OUT_IMG path that does not exist yet')
        M = v.use('merged')
        M[1] = 0x0FFFFFFF
        free = sum(1 for i in range(2, v.end) if (M[i] & 0x0FFFFFFF) == 0)
        with open(a.img, 'rb') as src, open(a.out, 'wb') as dst:
            while chunk := src.read(16 << 20): dst.write(chunk)
        with open(a.out, 'r+b') as o:
            for k in range(v.nfats):
                o.seek((v.res + k * v.fatsz) * v.bps); o.write(M.tobytes())
            for sec in (v.fsinfo, v.backup + v.fsinfo):
                o.seek(sec * v.bps); fi = bytearray(o.read(512))
                if fi[:4] == b'RRaA':
                    struct.pack_into('<II', fi, 488, free, 0xFFFFFFFF); o.seek(sec * v.bps); o.write(fi)
            for sec in (0, v.backup):
                o.seek(sec * v.bps); b = bytearray(o.read(512))
                if b[510:512] == b'\x55\xaa':
                    b[65] &= 0xFE; o.seek(sec * v.bps); o.write(b)
        print(f'wrote {a.out}: merged FAT in all {v.nfats} copies, {free} free clusters, dirty flags cleared.')
        print('Next: fsck.fat -n on it, check/extract it with --fat 1, compare with what you extracted before.')


if __name__ == '__main__':
    main()
