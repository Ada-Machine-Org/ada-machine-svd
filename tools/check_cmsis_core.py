#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the processors in cortexm/ with the C headers of Arm.

    check_cmsis_core.py DIR

DIR has DEVICE.svd. The headers are those of CMSIS_6 in cortexm/sources.json, which this downloads into .cache/.
Compared in both directions are the address of every peripheral, the address, name, size and access of every
register, and the name and bits of every field. The headers say nothing about the access of a single field, what
reading and writing changes, and reset values. A field with two names in the header needs only one of them. A
register that is one value may have a field for it. Prints the differences; the exit code is 1 if one is not in
cortexm/differences.txt, or if one there no longer exists.
"""
import collections
import itertools
import re
import sys

import check_st_headers
import fragments
import svd
import vendor

FAMILY = f'{svd.ROOT}/cortexm'
#  For trace and for a debugger: not described
OTHERS = {'ITM', 'TPIU', 'DIB', 'DIB_NS', 'ERRBNK'}
#  The header has another name for the same. In the architecture manuals the registers of SysTick are SYST_CSR and so on
NAMES = {'DCB': 'CoreDebug', 'DCB_NS': 'CoreDebug_NS', 'SysTick.CTRL': 'CSR', 'SysTick.LOAD': 'RVR',
         'SysTick.VAL': 'CVR', 'SCB.ID_DFR': 'ID_DFR0', 'SCB.ID_AFR': 'ID_AFR0'}
ACCESS = {'__IM': 'read-only', '__OM': 'write-only', '__IOM': 'read-write'}
Register = collections.namedtuple('Register', 'peripheral names access fields')


class Header(check_st_headers.Header):
    def __init__(self, data):
        text = re.sub(r'/\*.*?\*/', ' ', data.decode(), flags=re.S)
        #  Everything that a chip can have: #if defined (__MPU_PRESENT) && ..., without what is there instead
        text = re.sub(r'^\s*#else((?!^\s*#if).)*?(?=^\s*#endif)', '', text, flags=re.M | re.S)
        text = re.sub(r'\b0(?=\d)', '', text)               # 01UL is no octal number
        self.numbers, self.types = {}, {}
        self.defines = dict(re.findall(r'^[ \t]*#define[ \t]+(\w+)[ \t]+(\S.*?)[ \t]*$', text, re.M))
        #  Of a union only the struct in it: MAIR0 and MAIR1, not MAIR[2]
        text = re.sub(r'union\s*\{[^{}]*struct\s*\{([^{}]*)\}\s*;\s*\}\s*;', r'\1', text)
        for body, kind in re.findall(r'typedef struct\s*\{([^{}]*)\}\s*(\w+)_Type;', text):
            self.types[kind] = self.parts(body)
        self.masks = {n[:-4]: self.value(n) for n in self.defines if n.endswith('_Msk')}
        positions = {n[:-4]: self.value(n) for n in self.defines if n.endswith('_Pos')}
        if {n: check_st_headers.span(m)[0] for n, m in self.masks.items()} != positions:
            raise svd.Failed('a mask does not begin at its position')
        self.used = set()
        self.peripherals = {}
        for name, v in self.defines.items():
            m = re.fullmatch(r'\(\((\w+)_Type\s*\*\)\s*(\w+)\s*\)', v)
            if m:
                self.peripherals[name] = m[1], self.value(m[2])

    @staticmethod
    def parts(body):
        """(name, access, offset, size in bytes, how many) of each register"""
        out, at = [], 0
        for access, size, name, count in re.findall(
                r'(__I?O?M)?\s*uint(\d+)_t\s+(\w+)\s*(?:\[\s*(\d+)U?\s*\])?\s*;', body):
            size = int(size) // 8
            at = -(-at // size) * size
            if access:
                out.append((name, access, at, size, int(count) if count else None))
            at += size * int(count or 1)
        return out

    def fields(self, kind, name):
        """name -> (lowest bit, width). FUNCTION is for FUNCTION0 to FUNCTION3, and RBAR for RBAR_A1"""
        for n in (name, re.sub(r'(_A)?\d$', '', name)):
            found = {m[len(f'{kind}_{n}_'):]: m for m in self.masks if m.startswith(f'{kind}_{n}_')}
            if found:
                self.used |= set(found.values())
                return {f: check_st_headers.span(self.masks[m]) for f, m in found.items()}
        return {}

    def registers(self):
        """Address -> Register. Bytes are put together as words, without names of fields"""
        out = {}
        for p, (kind, base) in self.peripherals.items():
            if p in OTHERS:
                continue
            p = NAMES.get(p, p)
            for name, access, at, size, count in self.types[kind]:
                fields, one = self.fields(kind, name), NAMES.get(f'{kind}.{name}', name)
                for i in range(count or 1):
                    a, n = base + at + i * size, one if count is None else f'{one}{i}'
                    if size == 1:
                        n, fields, a = f'{one}{i // 4}', {f'byte {a % 4}': (a % 4 * 8, 8)}, a // 4 * 4
                    if name == 'SHPR':                      # The first one is SHPR1, and the Cortex-M0+ has SHPR2 first
                        n = f'SHPR{(a - self.value("SCB_BASE") & 0xFF) // 4 - 5}'
                    old = out.get(a, Register(p, set(), None, {}))
                    out[a] = Register(old.peripheral, old.names | {n}, ACCESS[access], {**old.fields, **fields})
        return out


def named(fields):
    return ' '.join(f'{n} {check_st_headers.ranges([b])}' for n, b in fields.items())


def differences(mine, theirs):
    """What is not the same in a register"""
    fields = {n: (f['bitOffset'], f['bitWidth']) for n, f in mine['fields'].items()}
    if mine['size'] != 32:
        yield f'{mine["size"]} bits'
    if mine['access'] != theirs.access:
        yield f'{mine["access"]}, in the header {theirs.access}'
    if not theirs.fields and list(fields.values()) == [(0, 32)]:
        return
    yield from (f'{n} {named({"at": fields[n]})}, in the header {named({"at": b})}'
                for n, b in theirs.fields.items() if fields.get(n, b) != b)
    here = {n: b for n, b in fields.items()
            if n not in theirs.fields and theirs.fields.get(f'byte {b[0] // 8}') != b}
    there = {n: b for n, b in theirs.fields.items() if n not in fields and b not in fields.values()}
    if here:
        yield f'the header has no {named(here)}'
    if there:
        yield f'only the header has {named(there)}'


def compare(dev, data, path):
    have, out, counts, seen = Header(data), [], collections.Counter(), set()
    theirs, pers = have.registers(), fragments.peripherals(fragments.read(path))
    places = {NAMES.get(p, p): base for p, (_, base) in have.peripherals.items() if p not in OTHERS}
    out += [f'{p}: only in the header' for p in places.keys() - pers.keys()]
    for p, x in pers.items():
        if places.get(p) != x['baseAddress']:
            out.append(f'{p}: at {x["baseAddress"]:#x}, in the header {places.get(p, 0):#x}')
        for many, z in (pers[x['derivedFrom']] if x['derivedFrom'] else x)['registers'].items():
            for r, y in svd.elements({many: z}).items():
                at, where = x['baseAddress'] + y['addressOffset'], f'{p}.{r}'
                counts['registers'] += 1
                seen.add(at)
                if at not in theirs:
                    out.append(f'{where}: not in the header')
                elif r not in theirs[at].names:
                    out.append(f'{where}: {" ".join(sorted(theirs[at].names))} in the header')
                elif not x['derivedFrom']:
                    counts['fields'] += len(y['fields'])
                    out += [f'{p}.{many}: {d}' for d in differences(y, theirs[at])]
    left = collections.defaultdict(list)
    for at, r in sorted(theirs.items()):
        if at not in seen:
            left[r.peripheral] += sorted(r.names)
    out += [f'{p}: only the header has {" ".join(r)}' for p, r in left.items()]
    other = tuple(f'{have.peripherals[p][0]}_' for p in OTHERS & have.peripherals.keys())
    out += [f'{n}: the header has no register for it' for n in sorted(have.masks.keys() - have.used)
            if n.startswith(tuple(f'{k}_' for k in have.types)) and not n.startswith(other)]
    return list(dict.fromkeys(out)), counts


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    found, counts = set(), collections.Counter()
    entries = vendor.sources('cortexm')['cmsis-6']
    if {e['device'] for e in entries} != svd.Family(FAMILY).devices.keys():
        sys.exit('cortexm/sources.json has not one header for each device')
    for e in entries:
        out, more = compare(e['device'], vendor.download(e), f'{sys.argv[1]}/{e["device"]}.svd')
        found |= set(zip(out, itertools.repeat(e['device'])))
        counts.update(more)
    print(f'{counts["registers"]} registers and {counts["fields"]} fields that both know', file=sys.stderr)
    return vendor.report(f'{FAMILY}/differences.txt', found, [e['device'] for e in entries])


if __name__ == '__main__':
    sys.exit(main())
