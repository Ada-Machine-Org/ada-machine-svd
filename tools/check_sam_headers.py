#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the SAMDs with the C headers in the packs of Microchip.

    check_sam_headers.py SVD-DIR

Takes the packs in samd/sources.json, downloads them into .cache/ if they are not
there, and compares each chip with its own header. Compared are, in both
directions: the addresses of the peripherals, the name, address, size and access of
every register, its reset value, the name and bits of every field, the names of values,
and the interrupts. Prints the differences; the exit code is 1 if one is not in
samd/differences.txt, or if one there no longer exists.

The headers and the SVDs are made from the same files of Microchip. So this finds what
one of the two conversions has lost, but hardly a mistake in their source.
"""
import collections
import fnmatch
import functools
import io
import os
import re
import sys
import zipfile

import fragments
import svd
import vendor

SIZES = {'uint8_t': 8, 'uint16_t': 16, 'uint32_t': 32}
ACCESS = {'__IO': 'read-write', '__I': 'read-only', '__O': 'write-only'}
#  Our name of what the headers call FUSES
NAMES = {'OTP4': 'OTP4_FUSES'}
#  The header has these besides SPIM and SPIS, USART_EXT and USART_INT, which are the same
GENERAL = re.compile(r'(SPI|USART)\..*')


class Component:
    """component/NAME.h: what the registers of a kind of peripheral are"""

    def __init__(self, text):
        #  Register -> (access, size) as in the comment before its macros
        self.registers = {n: ({'R/W': 'read-write', 'R/': 'read-only', '/W': 'write-only'}[a.strip()], int(s))
                          for n, a, s in re.findall(
                              r'^/\* -------- (\w+) : \(\w+ Offset: \w+\) \(([RW/ ]+?) ?(\d+)\)', text, re.M)}
        text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
        self.defines = dict(re.findall(r'^#define[ \t]+(\w+)[ \t]+(\S.*?)[ \t]*$', text, re.M))
        self.types = {name: (kind, re.findall(r'(?:(__IO?|__O)\s+)?(\w+)\s+(\w+)\s*(?:\[\s*(\w+)\s*\])?\s*;', body))
                      for kind, body, name in re.findall(
                          r'typedef (struct|union)\s*\{([^}]*)\}\s*(\w+)_registers_t\s*;', text)}
        #  Register -> field -> mask, and field -> value -> number
        self.fields, self.values = collections.defaultdict(dict), collections.defaultdict(dict)
        for n in self.defines:
            m = re.fullmatch(r'(\w+)_(Msk|Val)', n)
            r = m and self.longest(m[1])
            if r and m[2] == 'Msk' and m[1] != r:
                self.fields[r][m[1][len(r) + 1:]] = self.number(n)
        for n in self.defines:
            r = n.endswith('_Val') and self.longest(n[:-4])
            if r:
                rest = n[len(r) + 1:-4]
                f = max((f for f in self.fields[r] if rest.startswith(f'{f}_')), key=len, default=None)
                self.values[r, f][rest[len(f or '') + 1:]] = self.number(n)

    def longest(self, name):
        return max((r for r in self.registers if name == r or name.startswith(f'{r}_')), key=len, default=None)

    def number(self, name):
        text = re.sub(r'_UINT\d+_', '', self.defines[name])
        text = re.sub(r'\b([A-Za-z_]\w*)\b', lambda m: str(self.number(m[1])), text)
        if not re.fullmatch(r'[0-9a-fA-FxX()+|<&\s-]+', text):
            raise ValueError(f'{name}: {text}')
        return eval(text, {'__builtins__': {}})                 # Only numbers and operators

    def place(self, kind, prefix, at=0, before=''):
        """name -> (offset, size, access) of every register of a type. Returns the end, too"""
        out, end = {}, at
        for access, what, name, count in self.types[kind][1]:
            place = at if self.types[kind][0] == 'union' else end
            count = int(count, 0) if count[:1].isdigit() else self.number(count) if count else None
            for i in range(count or 1):
                n = re.sub(rf'^{prefix}_', '', name) + ('' if count is None else str(i))
                if what in SIZES:
                    size = SIZES[what] // 8
                    place = -(-place // size) * size
                    if not name.startswith('Reserved'):
                        out[before + n] = place, SIZES[what], ACCESS[access]
                    place += size
                else:
                    more, place = self.place(what[:-len('_registers_t')], prefix, place, f'{before}{n}.')
                    out.update(more)
            end = max(end, place)
        return out, end


class Pack:
    def __init__(self, entry):
        self.zip = zipfile.ZipFile(io.BytesIO(vendor.download(entry)))
        self.headers = {os.path.basename(n)[:-4].lower(): n for p in entry['svd']
                        for n in fnmatch.filter(self.zip.namelist(), p)}

    @functools.cache
    def component(self, path):
        return Component(self.read(path))

    def read(self, path):
        return self.zip.read(path).decode('utf-8', 'replace')

    def chip(self, dev):
        """peripheral -> (address, type, component), interrupt -> number, and the header"""
        path = f'{os.path.dirname(os.path.dirname(self.headers[dev]))}/include'.lstrip('/')
        text = self.read(f'{path}/{dev[2:]}.h')
        types = {t: (n, c) for n in re.findall(r'#include "component/(\w+)\.h"', text)
                 for c in [self.component(f'{path}/component/{n}.h')] for t in c.types}
        regs = re.findall(r'^#define (\w+)_REGS\s+\(\((\w+)_registers_t ?\*\)(\w+)\)', text, re.M)
        irqs = {n: int(v) for n, v in re.findall(r'(\w+)_IRQn\s*=\s*(\d+)', text) if n != 'PERIPH_MAX'}
        return {n: (int(a, 0), t, *types[t]) for n, t, a in regs if t in types}, irqs, text

    @functools.cached_property
    def peripherals(self):
        """The names of those of any chip in the pack"""
        return {n for dev in self.headers for n in self.chip(dev)[0]}


def registers(parts, names=()):
    """Every register with its name, and the possible names of its macros"""
    for n, r in parts.items():
        path = (*names, n.replace('[%s]', '').replace('%s', ''))
        if r.get('cluster'):
            yield from registers(r['registers'], path)
        else:
            yield path, r


def macros(component, prefix, path):
    """The name of a register in the macros: that of the cluster may be there or not"""
    last = path[-1]
    for n in range(len(path) - 1, -1, -1):
        for names in (path[:n], path[len(path) - 1 - n:-1]):
            name = '_'.join((prefix, *names, last))
            if name in component.registers:
                return name
    return None


def compare(dev, pack, directory):
    out, counts = [], collections.Counter()
    pers = fragments.peripherals(fragments.read(f'{directory}/{dev}.svd'))
    have, irqs, text = pack.chip(dev)
    #  All chips of a pack have the same header for a component, with the bits for all peripherals
    lacks = pack.peripherals - have.keys()
    for p, x in pers.items():
        if p == 'VIRTUAL':              # Only for interrupts without a peripheral
            continue
        if NAMES.get(p, p) not in have:
            out.append(f'{p}: not in the header')
            continue
        base, kind, name, component = have.pop(NAMES.get(p, p))
        if base != x['baseAddress']:
            out.append(f'{p}: at {x["baseAddress"]:#x}, in the header at {base:#x}')
        if x['derivedFrom']:
            if x['derivedFrom'] != (first := next(n for n, y in pers.items() if y['derivedFrom'] is None and
                                                  y['groupName'] == x['groupName'])):
                out.append(f'{p}: derived from {x["derivedFrom"]}, not {first}')
            continue
        prefix = f'FUSES_{p}' if name == 'fuses' else name.upper()
        theirs = component.place(kind, prefix)[0]
        clusters = {n.split('.')[0] for n in theirs if '.' in n}
        names = {n[len(p) + 1:]: r for n, r in
                 svd.inside(p, {'addressOffset': 0, 'registers': x['registers']}).items()}
        counts['registers'] += len(names)
        for n, r in names.items():
            other = (r['alternateRegister'] or '')[len(p) + 1:]
            mine, place = (r['addressOffset'], r['size'], r['access']), theirs.pop(n, None) or theirs.get(other)
            if place is None and other:             # The other one was first, and is not there any more
                place = component.place(kind, prefix)[0].get(other)
            top = n.split('.')[0]
            if '.' in n and top not in clusters:
                out.append(f'{p}.{top}: only in the SVD')
            elif place != mine:
                out.append(f'{p}.{n}: {"%#x, %d bits, %s" % mine}, in the header ' +
                           ('%#x, %d bits, %s' % place if place else 'not there'))
        for n in theirs:
            if not GENERAL.fullmatch(n):
                top = n.split('.')[0]
                whole = '.' in n and not any(y.startswith(f'{top}.') for y in names)
                out.append(f'{p}.{top if whole else n}: only in the header')
        all_ = dict(registers(x['registers']))
        for path, r in all_.items():
            #  In the macros, CC_DITH4_MODE are the fields DITH4_* of CC
            base = re.sub(r'\[?%s\]?', '', r['alternateRegister'] or '')
            mode = path[-1].endswith('_MODE') and path[-1][len(base) + 1:-len('MODE')]
            path = (*path[:-1], base) if mode else path
            where, macro = f'{p}.{".".join(path)}', macros(component, prefix, path)
            modes = [n[-1][len(path[-1]) + 1:-len('MODE')] for n in all_
                     if n[:-1] == path[:-1] and re.fullmatch(f'{path[-1]}_.*_MODE', n[-1])]
            if macro is None:
                out.append(f'{where}: no macros in the header')
                continue
            if (r['access'], r['size']) != component.registers[macro]:
                out.append(f'{where}: {r["access"]}, {r["size"]} bits, in the comment of the header '
                           '%s, %d bits' % component.registers[macro])
            reset = f'{macro}_RESETVALUE'
            #  One header for several chips: DEVSEL, which says what chip it is, is that of the first one
            what = 0xFF if where == 'DSU.DID' else 0
            if reset in component.defines and component.number(reset) | what != (r['resetValue'] or 0) | what:
                out.append(f'{where}: reset value {r["resetValue"] or 0:#x}, '
                           f'in the header {component.number(reset):#x}')
            fields = {n: (1 << f['bitWidth']) - 1 << f['bitOffset'] for n, f in r['fields'].items()}
            masks = {n[len(mode or ''):]: m for n, m in component.fields[macro].items()
                     if (n.startswith(mode) if mode else not f'{n}_'.startswith(tuple(modes)))}
            where += f' {mode[:-1]}' if mode else ''
            for n, mask in fields.items():
                counts['fields'] += 1
                if n not in masks:
                    #  Of SDHC, the header has only what is new in the mode
                    if not mode or component.fields[macro].get(n) != mask:
                        out.append(f'{where}.{n}: only in the SVD')
                    continue
                if masks.pop(n) != mask:
                    out.append(f'{where}.{n}: {mask:#x}, in the header {component.fields[macro][(mode or '') + n]:#x}')
                v = {k: y for k, (y, _) in r['fields'][n]['values'].items()}
                w = {f'{n}_{k}' if k[:1].isdigit() else k: y
                     for k, y in component.values.get((macro, (mode or '') + n), {}).items()}
                counts['values'] += len(v)
                if v != w:
                    out.append(f'{where}.{n}: values ' + ', '.join(
                        f'{k} {v.get(k, "-")} ({w.get(k, "-")} in the header)'
                        for k in {**v, **w} if v.get(k) != w.get(k)))
            fields.update({n: mask for n, mask in masks.items() if n in lacks})
            #  START for the fields START0 and START1 together
            out += [f'{where}.{n}: only in the header' for n, mask in masks.items() if n not in lacks and
                    mask != sum(m for f, m in fields.items() if re.fullmatch(rf'{re.escape(n)}\d+', f))]
    out += [f'{n}: only in the header' for n in have]
    counts['interrupts'] = len(irqs)
    mine = {n: i['value'] for x in pers.values() for n, i in x['interrupts'].items()}
    out += [f'interrupt {n}: {mine.get(n, "not there")}, in the header {irqs.get(n, "not there")}'
            for n in {**mine, **irqs} if mine.get(n) != irqs.get(n)]
    cpu = fragments.read(f'{directory}/{dev}.svd').find('cpu')
    for tag, what in (('nvicPrioBits', '__NVIC_PRIO_BITS'), ('revision', r'__CM\w+_REV')):
        theirs = int(re.search(rf'^#define {what}\s+(\w+)', text, re.M)[1], 0)
        theirs = f'r{theirs >> 8}p{theirs & 255}' if tag == 'revision' else str(theirs)
        if cpu.findtext(tag) != theirs:
            out.append(f'{tag}: {cpu.findtext(tag)}, in the header {theirs}')
    return list(dict.fromkeys(out)), counts


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    found, devices, counts = set(), [], collections.Counter()
    for entry in vendor.sources('samd')['packs']:
        pack = Pack(entry)
        devices += pack.headers
        for dev in pack.headers:
            out, more = compare(dev, pack, sys.argv[1])
            found |= {(x, dev) for x in out}
            counts.update(more)
    print(', '.join(f'{n} {k}' for k, n in counts.items()), file=sys.stderr)
    return vendor.report(f'{svd.ROOT}/samd/differences.txt', found, devices)


if __name__ == '__main__':
    sys.exit(main())
