#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the nRF52 with the C headers of Nordic.

    check_nrfx.py NRFX DIR

NRFX is a checkout of the commit in nrf52/sources.json, DIR has DEVICE.svd. Compared in both
directions are the address and the kind of every peripheral, the address, size, access and number
of every register, the name, bits and values of every field, and the interrupts. The headers have no
reset values, and do not say what reading or writing changes. They are made from the same source as
the SVDs, so this finds mistakes of the conversion, but hardly any of Nordic.

The registers ERRATA_* and the peripheral ROM are from nrf52/patches, and are not in these headers. Their
addresses have to be in the code that Nordic has for the errata, and every address there has to be in an
SVD or in NO_NAME. On which chips the code uses them is not compared.
"""
import collections
import re
import sys

import fragments
import svd

HEADERS = {'nrf52832': ('nrf52.h', 'nrf52_bitfields.h'),
           **{d: (f'{d}/{d}.h', f'{d}/{d}_bitfields.h') for d in ('nrf52833', 'nrf52840')}}
ACCESS = {'__IM': {'read-only'}, '__OM': {'write-only', 'writeOnce'}, '__IOM': {'read-write', 'read-writeOnce'}}
#  Errata 16, 37 and 57, which only the first revision of the nRF52832 has
NO_NAME = {0x4007C074, 0x400005A0, 0x40005610, 0x40005614, 0x40005618, 0x40005688}


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Header:
    def __init__(self, path):
        text = re.sub(r'/\*.*?\*/', ' ', read(path), flags=re.S)
        self.structs, self.sizes = {}, {}
        for body, name in re.findall(r'typedef struct \{((?:[^{}]|\{[^{}]*\})*)\} (\w+)_Type;', text):
            self.structs[name], self.sizes[name] = self.members(body)
        bases = {n: int(a, 16) for n, a in re.findall(r'#define NRF_(\w+)_BASE\s+(0x\w+)UL', text)}
        self.peripherals = {n: (kind, bases.pop(n)) for n, kind in
                            re.findall(r'#define NRF_(\w+)\s+\(\((\w+)_Type\*\)\s*NRF_\1_BASE\)', text)}
        if bases:
            raise ValueError(f'{path}: {" ".join(bases)} has only an address')
        self.interrupts = {n: int(v) for n, v in re.findall(r'(\w+)_IRQn\s*=\s*(\d+)', text)}

    def members(self, body):
        """name -> (access or type, offset, number of elements), and the size"""
        out, at, rest = {}, 0, body
        while rest.strip():
            m = re.match(r'\s*union \{(.*?)\};', rest, re.S)
            part = m[1] if m else re.match(r'[^;]*;', rest)[0]
            sizes = []
            for how, kind, name, count in re.findall(r'(?:(__\w+)\s+)?(\w+)\s+(\w+)(?:\[(\d+)\])?;', part):
                size = {'uint32_t': 4, 'int32_t': 4}.get(kind) or self.sizes[kind[:-5]]
                if not re.fullmatch(r'RESERVED\d*', name):
                    out[name] = how if kind.endswith('32_t') else kind[:-5], at, int(count) if count else None
                sizes.append(size * int(count or 1))
            if not sizes:
                raise ValueError(f'what is {part}?')
            at, rest = at + max(sizes), rest[m.end() if m else len(part):]
        return out, at


def bitfields(path):
    """register -> field -> [lowest bit, mask, its values]"""
    out, register, field = collections.defaultdict(dict), None, None
    for l in read(path).split('\n'):
        m = re.match(r'/\* Register: (\w+) \*/|#define (\w+) \((\w+?)UL(?: << \w+)?\)', l)
        if not m:
            continue
        if m[1]:
            register = m[1]
            out[register] = {}
            continue
        name, value = m[2], int(m[3], 0)
        if name.endswith('_Pos'):
            field = name[:-4]
            out[register][field[len(register) + 1:]] = [value, None, {}]
        elif name.endswith('_Msk'):
            out[register][field[len(register) + 1:]][1] = value << out[register][field[len(register) + 1:]][0]
        elif name.startswith(f'{field}_'):
            out[register][field[len(register) + 1:]][2][name[len(field) + 1:]] = value
        else:
            raise ValueError(f'{path}: {name} is not of {field}')
    return out


def compare(dev, mdk, directory):
    header, bits = (f'{mdk}/{n}' for n in HEADERS[dev])
    have, bits = Header(header), bitfields(bits)
    pers, bad, counts = fragments.peripherals(fragments.read(f'{directory}/{dev}.svd')), [], collections.Counter()
    irqs, left, own, others = {}, dict(bits), set(), set()

    def differ(where, mine, theirs):
        if mine != theirs:
            bad.append(f'{dev} {where}: {mine}, but {theirs} in the header')

    def compare_registers(where, struct, kind, registers, base):
        """kind: what the names of the fields begin with"""
        struct = dict(have.structs[struct])
        for r, y in registers.items():
            name = r.replace('[%s]', '')
            full = f'{kind}_{name}'
            if name.startswith('ERRATA_'):
                own.add(base + y['addressOffset'])
                if name in struct:
                    bad.append(f'{dev} {where}.{r} is in the header')
                continue
            if name not in struct:
                bad.append(f'{dev} {where}.{r} is not in the header')
                continue
            how, offset, count = struct.pop(name)
            differ(f'{where}.{r}', (y['addressOffset'], y['dim']), (offset, count))
            if y.get('cluster'):
                differ(f'{where}.{r} distance', y['dimIncrement'] or have.sizes[how], have.sizes[how])
                compare_registers(f'{where}.{r}', how, full, y['registers'], base + y['addressOffset'])
                continue
            counts['registers'] += 1
            others.add(base + y['addressOffset'])
            differ(f'{where}.{r} size', (y['size'], y['dimIncrement'] or 4), (32, 4))
            if y['access'] not in ACCESS.get(how, ()):
                bad.append(f'{dev} {where}.{r}: {y["access"]}, but {how} in the header')
            left.pop(full, None)
            fields = dict(bits.get(full, {}))
            counts['fields'] += len(fields)
            for f, z in y['fields'].items():
                low, mask, values = fields.pop(f, (None, None, {}))
                differ(f'{where}.{r}.{f}', (z['bitOffset'], (1 << z['bitWidth']) - 1 << z['bitOffset']), (low, mask))
                mine = {n: v for u in ('values', '_read', '_write') for n, (v, _) in z[u].items()}
                counts['values'] += len(mine)
                differ(f'{where}.{r}.{f} values', mine, {f'V{n}' if n[0].isdigit() else n: v for n, v in values.items()})
            bad.extend(f'{dev} {where}.{r}.{f} is only in the header' for f in fields)
        bad.extend(f'{dev} {where}.{n} is only in the header' for n in struct)

    for p, x in pers.items():
        irqs.update({n: i['value'] for n, i in x['interrupts'].items()})
        if p == 'ROM':
            own |= {x['baseAddress'] + r['addressOffset'] for r in x['registers'].values()}
        if p not in have.peripherals:
            if p != 'ROM':
                bad.append(f'{dev} {p} is not in the header')
            continue
        kind, base = have.peripherals.pop(p)
        counts['peripherals'] += 1
        differ(p, x['baseAddress'], base)
        if x['derivedFrom']:
            differ(f'{p} is derived from', f'NRF_{pers[x["derivedFrom"]]["groupName"]}', kind)
        else:
            differ(f'{p}: group', f'NRF_{x["groupName"]}', kind)
            compare_registers(p, kind, kind[4:], x['registers'], base)
    bad += [f'{dev} {p} is only in the header' for p in have.peripherals]
    bad += [f'{dev} {n} is only in the header of the fields' for n in left]
    mine, theirs = irqs.items(), have.interrupts.items()
    differ('interrupts', sorted(mine - theirs), sorted(theirs - mine))
    counts['interrupts'] = len(irqs)
    print(f'{dev}: ' + ', '.join(f'{n} {k}' for k, n in counts.items()))
    return bad, own, others


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    mdk, bad, own, others = f'{sys.argv[1]}/bsp/stable/mdk/nrf52', [], set(), set(NO_NAME)
    for dev in svd.Family(f'{svd.ROOT}/nrf52').devices:
        more, mine, named = compare(dev, mdk, sys.argv[2])
        bad += more
        own |= mine
        others |= named
    code = {int(a, 16) for n in ('system_nrf52.c', 'nrf52_erratas.h')
            for a in re.findall(r'uint32_t \*\) ?(0x[0-9A-F]{8})(?:ul)?\b', read(f'{mdk}/{n}'))}
    bad += [f'{a:#x} is not in the code for the errata' for a in sorted((own | NO_NAME) - code)]
    bad += [f'{a:#x} is only in the code for the errata' for a in sorted(code - own - others)]
    print('\n'.join(bad) or 'as in the headers')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
