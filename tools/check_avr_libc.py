#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the SVDs of ATmega and ATtiny with the headers of avr-libc.

    check_avr_libc.py AVR_LIBC DIR [DEVICE...]

AVR_LIBC is a checkout of github.com/avrdudes/avr-libc at the commit in
avr/sources.json, DIR has DEVICE.svd. The headers for the older chips were not
made from ATDF. Compared are the address and size of every register, the position
of every bit that both know by the same name, the vectors, the signature, and of
the memories what the header gives: for the older chips begin and end of the RAM
and the sizes of flash and EEPROM. The values of fields, access and reset values
are not in the headers of the older chips, and not compared. A C compiler ("cc")
preprocesses the headers. Prints the differences with their devices; the exit code
is 1 if one is not in avr/differences.txt, or if one there no longer exists.
"""
import collections
import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile

import fragments

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWN = f'{ROOT}/avr/differences.txt'


def macro(name):
    """As avr-gcc writes it in __AVR_name__: ATtiny416AUTO, ATmega16HVBREVB"""
    return name.replace('auto', 'AUTO').replace('rev', 'REV')


def macros(libc, name, stubs, arch):
    out = subprocess.run(
        ['cc', '-undef', '-nostdinc', '-isystem', stubs, '-isystem', f'{libc}/include',
         '-D__AVR__', f'-D__AVR_{macro(name)}__', f'-D__AVR_ARCH__={arch}', '-D__GNUC__=15',
         '-D__AVR_DEVICE_NAME__=' + name.lower(), '-w', '-E', '-dM', '-x', 'c', '-'],
        input='#include <avr/io.h>\n#include <avr/interrupt.h>\n', capture_output=True, text=True)
    if out.returncode:
        if '__AVR_DEVICE_HEADER__' in out.stderr or 'No such file' in out.stderr:
            return None
        raise RuntimeError(f'{name}: {out.stderr[:300]}')
    return dict(re.findall(r'^#define (\w+) (.*)$', out.stdout, re.M))


class Headers:
    def __init__(self, libc, name, stubs, arch):
        self.d = macros(libc, name, stubs, arch)
        #  In these cores the I/O registers are first in the data space
        self.io = 0 if arch >= 100 else 0x20
        if self.d is None:
            raise LookupError(name)
        self.registers, self.vectors = {}, {}
        for n in self.d:
            r = self.register(n)
            if r:
                self.registers[n] = r
            v = re.fullmatch(r'_VECTOR\((\d+)\)', self.d[n])
            if v and n.endswith('_vect'):
                self.vectors[n[:-5]] = int(v[1])

    def register(self, n):
        s = self.d[n]
        for _ in range(8):
            m = re.fullmatch(r'\(?\s*_SFR_(MEM|IO)(8|16|32)\s*\(\s*(0[xX][0-9A-Fa-f]+|\d+)\s*\)\s*\)?', s)
            if m:
                return (int(m[3], 0) + (self.io if m[1] == 'IO' else 0), int(m[2]) // 8)
            if s not in self.d:
                return None
            s = self.d[s]
        return None

    def number(self, *names):
        for n in names:
            s = self.d.get(n)
            for _ in range(12):
                if s is None:
                    break
                t = re.sub(r'\b([A-Za-z_]\w*)\b', lambda m: self.d.get(m[1], m[1]), s)
                t = re.sub(r'\b(0[xX][0-9A-Fa-f]+|\d+)[uUlL]+\b', r'\1', t)
                if t == s:
                    break
                s = t
            if s is not None and re.fullmatch(r'[0-9a-fA-FxX()+\-*/<>| ]+', s):
                return int(eval(s.replace('/', '//'), {'__builtins__': {}}))
        return None


def singles(f, high, low):
    """avr-libc has a macro for each single bit of a field: (name, bit)

    A part of a value has the numbers of its bits in the name: WGM11_0
    """
    each = [(f'{f}{i}', low + i) for i in range(high - low + 1)] if high > low else [(f, low)]
    m = re.fullmatch(r'(.*?\D)(\d+)_(\d+)', f)
    for cut in range(len(m[2])) if m else ():
        if int(m[2][cut:]) - int(m[3]) == high - low:
            each = [(f'{m[1]}{m[2][:cut]}{int(m[3]) + i}', low + i) for i in range(high - low + 1)]
    return each


def sections(libc, dev, known, owner):
    """Which bits the headers of the older chips list under which register

    Either below "#define REG _SFR_IO8(..)", or below a comment that names nothing
    but registers. Other comments say it in words ("UART Status Register"): then it
    is the register that has most of the bits by name in the SVD, says owner: name ->
    registers. Returns register -> {bit: names}.
    """
    out, path = collections.defaultdict(lambda: collections.defaultdict(list)), f'{libc}/include/avr'
    with open(f'{path}/io.h', encoding='latin-1') as f:
        m = re.search(rf'__AVR_{macro(dev)}__\)(?:(?!#\s*(?:elif|else)).)*?include <avr/(\w+\.h)>', f.read(), re.S)

    def guess(block):
        votes = collections.Counter(r for n, _ in block for r in owner.get(n, ()))
        if votes and votes.most_common(1)[0][1] * 2 > len(block):
            for n, b in block:
                out[votes.most_common(1)[0][0]][b].append(n)
        block.clear()

    def scan(name):
        now, block = (), []
        with open(f'{path}/{name}', encoding='latin-1') as f:
            text = re.sub(r'\\\n', ' ', f.read())
        for l in text.split('\n'):
            i = re.match(r'\s*#\s*include\s+[<"](?:avr/)?(io\w+\.h)[>"]', l)
            if i:
                scan(i[1])
            c = re.match(r'\s*/\*(.*?)(?:\*/|$)', l)
            d = re.match(r'\s*#\s*define\s+(\w+)\s+(.*?)\s*(?:/\*.*)?$', l)
            if c:
                names = [n for n in re.split(r'[\s,/&]+|and', re.sub(r'\(.*?\)|-.*', '', c[1])) if n]
                if names and all(n in known for n in names):
                    now = names
                elif not re.match(r'\s*(bits?|reserved)\b', c[1], re.I):
                    now = ()
                    guess(block)
            elif d and d[1] in known and '_SFR' in d[2]:
                now = (d[1],)
            elif d and re.fullmatch(r'\d+', d[2]) and int(d[2]) < 16:
                for n in now:
                    out[n][int(d[2])].append(d[1])
                if not now:
                    block.append((d[1], int(d[2])))
            elif d:
                now = ()
                guess(block)
        guess(block)
    if m:
        scan(m[1])
    return out


def by_register(libc, dev, h, registers):
    """Bits that only one side has in a register"""
    out, at = [], collections.defaultdict(list)
    plain = {n for n, (_, _, fields) in registers.items() if not fields}
    for (p, r), (address, size, fields) in registers.items():
        #  The headers list the bits of each byte: EEAR8 is bit 0 of EEARH
        for i in range(size if size <= 2 else 1):
            at[address + i].append((p, r, size, [(f, min(high - 8 * i, 7), max(low - 8 * i, 0))
                                                 for f, high, low in fields if high >= 8 * i and low < 8 * i + 8]))
    owner = collections.defaultdict(set)
    for (_, r), (_, size, fields) in registers.items():
        for f, high, low in fields if size == 1 and r in h.registers else ():
            for n, _ in singles(f, high, low):
                owner[n].add(r)
    for n, listed in sections(libc, dev, h.registers, owner).items():
        address, size = h.registers[n]
        here = at.get(address, ())
        if size > 1 or not here:
            continue
        mine = {b for _, _, _, fields in here for _, high, low in fields for b in range(low, high + 1)}
        theirs = set(listed)
        #  The whole register is one value: a word, or OCDR6 to OCDR0
        if all((p, r) in plain for p, r, _, _ in here) and (
                any(s == 2 for _, _, s, _ in here) or len(theirs) == 8 or
                len(theirs) > 1 and len({re.sub(r'\d+$', '', listed[b][0]) for b in listed}) == 1):
            continue
        #  Registers that share an address share the macros below one of them
        left = ', '.join(f'{b} {"/".join(sorted(set(listed[b])))}' for b in sorted(theirs - mine))
        if left:
            out.append(f'{here[0][0]}.{n}: no field for {left}')
        for p, r, _, fields in here if len({x[1] for x in here}) == 1 else ():
            for f, high, low in fields:
                if theirs.isdisjoint(range(low, high + 1)):
                    out.append(f'{p}.{r}.{f}: avr-libc has no bit there')
    return out


def svd_registers(root):
    """name -> (address, size, fields), under each name the header may use"""
    out, ps = collections.OrderedDict(), fragments.peripherals(root)

    def walk(p, parts, at, prefix):
        #  The register before its other modes
        for n, r in sorted(parts.items(), key=lambda x: len(x[0])):
            if r.get('cluster'):
                walk(p, r['registers'], at + r['addressOffset'], f'{prefix}{n}_')
            elif r['alternateRegister'] and n.startswith(r['alternateRegister'] + '_'):
                #  The fields of another mode: avr-libc has them all in one register
                out[p, prefix + r['alternateRegister']][2].extend(
                    (f, x['bitOffset'] + x['bitWidth'] - 1, x['bitOffset']) for f, x in r['fields'].items())
            else:
                out[p, prefix + n] = (at + r['addressOffset'], r['size'] // 8, [
                    (f, x['bitOffset'] + x['bitWidth'] - 1, x['bitOffset']) for f, x in r['fields'].items()])
    for n, p in ps.items():
        walk(n, ps[p['derivedFrom'] or n]['registers'], p['baseAddress'], '')
    return out


def compare(libc, directory, dev, stubs):
    root = fragments.read(f'{directory}/{dev}.svd')
    name = root.findtext('name')
    #  The I/O registers of the smallest core begin at 0, and avr-libc says so
    kind = root.findtext('description').split()[-1]
    ram = any(m.get('type') == 'ram' for m in root.iter('memory'))
    arch = {'AVR8L': 100, 'AVR8X': 103}.get(kind, 5 if ram else 1)
    new = kind == 'AVR8X'
    try:
        h, out = Headers(libc, name, stubs, arch), []
    except LookupError:
        return name, ['no header in avr-libc'], 0, 0
    seen, bits, unknown = set(), 0, 0
    module = {p.findtext('name'): p.findtext('groupName') for p in root.iter('peripheral')}
    base = {p.findtext('name'): p.get('derivedFrom') for p in root.iter('peripheral')}
    module = {n: module[base[n]] if base[n] else m for n, m in module.items()}
    #  avr-libc has one macro for the fields of the same name in different registers
    where = collections.defaultdict(set)
    for (p, r), (_, _, fields) in svd_registers(root).items() if new else ():
        for f, high, low in fields:
            q = f'{module[p]}_{r.rsplit("_", 1)[0]}' if '_' in r else module[p]
            where[f'{q}_{f}'].add((high, low))
    twice = {n for n, v in where.items() if len(v) > 1}
    for (p, r), (address, size, fields) in svd_registers(root).items():
        names = [f'{p}_{r}'] if new else [r]
        if new and r.startswith(p):
            names.append(r)
        c = next((n for n in names if n in h.registers), None)
        if c is None:
            out.append(f'{p}.{r}: not in avr-libc')
            continue
        seen.add(h.registers[c])
        if h.registers[c] != (address, size):
            a, s = h.registers[c]
            out.append(f'{p}.{r}: {address:#x} with {size} bytes, avr-libc {a:#x} with {s}')
        for f, high, low in fields:
            if new:
                #  One name for all instances: USART_RXCIE_bm, or TCA_SINGLE_ENABLE_bm
                q = module.get(p, p)
                q = f'{q}_{r.rsplit("_", 1)[0]}' if '_' in r else q
                mask = h.number(f'{q}_{f}_gm', f'{q}_{f}_bm')
                if mask is not None and f'{q}_{f}' not in twice:
                    bits += 1
                    if mask != (2 << high) - (1 << low):
                        out.append(f'{p}.{r}.{f}: mask {(2 << high) - (1 << low):#x}, avr-libc {mask:#x}')
                continue
            if high - low + 1 == 8 * size:
                continue
            for n, b in singles(f, high, low):
                have = h.number(n, f'{r}_{n}')
                if have is None and high == low:
                    have = h.number(f + '0')
                bits += 1
                if have is None:
                    unknown += 1
                    #  Made by hand after avr-libc, so the names should be there
                    if size == 1 and 'avr-libc' in root.findtext('version'):
                        out.append(f'{p}.{r}.{f}: avr-libc has no {n}')
                elif have not in (b, b % 8):
                    out.append(f'{p}.{r}.{f}: {n} is bit {b}, avr-libc {have}')
    for n, r in h.registers.items():
        if r not in seen and not any(s[0] <= r[0] and r[0] + r[1] <= s[0] + s[1] for s in seen):
            out.append(f'{n}: only in avr-libc, {r[0]:#x} with {r[1]} bytes')
    if not new:
        out += sorted(set(by_register(libc, name, h, svd_registers(root))))
    mine = {i.findtext('name'): int(i.findtext('value')) for i in root.iter('interrupt')}
    for n, v in mine.items():
        if n not in h.vectors:
            out.append(f'interrupt {n} = {v}: not in avr-libc')
        elif h.vectors[n] != v:
            out.append(f'interrupt {n} = {v}, avr-libc {h.vectors[n]}')
    for n, v in h.vectors.items():
        if v not in mine.values():
            out.append(f'interrupt {n} = {v}: only in avr-libc')
    seg = collections.defaultdict(list)
    for m in root.iter('memory'):
        seg['xram' if m.get('external') else m.get('type')].append(
            (int(m.get('start'), 0), int(m.get('size'), 0), m.get('name')))
    ram = seg['ram']
    start, end = h.number('RAMSTART'), h.number('RAMEND')
    if ram and start is not None and (min(s[0] for s in ram), sum(s[1] for s in ram)) != (start, end + 1 - start):
        out.append(f'RAM {ram}, avr-libc {start:#x} to {end:#x}')
    if bool(ram) != (h.number('RAMSTART') is not None):
        out.append(f'RAM {ram}, avr-libc {h.number("RAMSTART")}')
    for start, size, _ in seg['xram']:
        if (start, start + size) != (end + 1, (h.number('XRAMEND') or end) + 1):
            out.append(f'external RAM {start:#x} to {start + size - 1:#x}, avr-libc to {h.number("XRAMEND")}')
    e = h.number('E2END')
    e = 0 if e in (None, 0) else e + 1
    if sum(s[1] for s in seg['eeprom']) != (h.number('EEPROM_SIZE') or e):
        out.append(f'EEPROM {seg["eeprom"]}, avr-libc {e}')
    flash = h.number('PROGMEM_SIZE') or h.number('FLASHEND') + 1
    if max(s[1] for s in seg['flash']) != flash:
        out.append(f'flash {seg["flash"]}, avr-libc {flash:#x}')
    for m in root.iter('memory'):
        n = m.get('name')
        start, size = h.number(f'{n}_START'), h.number(f'{n}_SIZE')
        mine = int(m.get('start'), 0), int(m.get('size'), 0)
        if new and start is not None and size is not None and (start, size) != mine:
            out.append(f'{n} {mine[0]:#x} with {mine[1]:#x} bytes, avr-libc {start:#x} with {size:#x}')
    sig = ''.join('%02x' % (h.number(f'SIGNATURE_{i}') or 0) for i in range(3))
    if root.findtext('.//signature') != sig:
        out.append(f'signature {root.findtext(".//signature")}, avr-libc {sig}')
    return name, out, len(svd_registers(root)), bits - unknown


def main(argv):
    libc, directory = argv[:2]
    devs = argv[2:] or sorted(f[:-4] for f in os.listdir(directory) if f.endswith('.svd'))
    known = set()
    if os.path.exists(KNOWN):
        with open(KNOWN, encoding='utf-8') as f:
            for l in f:
                if l.strip() and l[0] != '#':
                    what, _, chips = l.strip().rpartition(': ')
                    known |= {(what, c) for c in chips.split()}
    found, registers, bits, names = set(), 0, 0, set()
    with tempfile.TemporaryDirectory() as stubs, concurrent.futures.ThreadPoolExecutor(4) as pool:
        for f in ('avr/version.h', 'avr/builtins.h', 'bits/devinfo.h', 'inttypes.h', 'stddef.h', 'stdint.h'):
            os.makedirs(os.path.dirname(f'{stubs}/{f}') or stubs, exist_ok=True)
            open(f'{stubs}/{f}', 'w').close()
        for name, out, r, b in pool.map(lambda d: compare(libc, directory, d, stubs), devs):
            names.add(name)
            found |= {(l, name) for l in out}
            registers, bits = registers + r, bits + b
    new = found - known
    gone = {k for k in known - found if not argv[2:] or k[1] in names}
    show(new, '')
    show(gone, 'no longer: ')
    print(f'{len(devs)} devices, {registers} registers and {bits} bits that both know: '
          f'{len(found)} differences, {len(new)} of them new', file=sys.stderr)
    return bool(new or gone)


def show(what, before):
    chips = collections.defaultdict(list)
    for l, name in sorted(what):
        chips[l].append(name)
    for l, names in chips.items():
        print(f'{before}{l}: {" ".join(names)}')


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    try:
        sys.exit(main(sys.argv[1:]))
    except FileNotFoundError as e:
        sys.exit(f'{e.filename} is not there')
