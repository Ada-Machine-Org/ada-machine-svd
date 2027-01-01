#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the Kinetis and i.MX RT with the C headers of NXP.

    check_nxp_headers.py HAL-NXP KL26 K20 DIR

HAL-NXP is a checkout of the commit in nxp/sources.json, KL26 and K20 are the headers that it
names for these chips, DIR has DEVICE.svd. Compared, in both directions, are the address of
every peripheral, the address, size, access and name of every register, the name and the bits
of every field, and the interrupts. Not found is a field that only some registers of an array
lack, and the header does not know the access of a field. The structs of the header say where
a register is, as a compiler would place it. A register of an array has another name in the
header: DATA[3].B is DATA3_B or B3 here, and only its letters and its numbers are compared.
Peripherals derived from another one have its registers, so only their addresses are compared.
Prints the differences; the exit code is 1 if one is not in nxp/differences.txt, or if one there
no longer exists.
"""
import collections
import glob
import itertools
import math
import re
import sys

import fragments
import svd
import vendor

KNOWN = f'{svd.ROOT}/nxp/differences.txt'
SDK = 'mcux/mcux-sdk/devices'
RT = 'mcux/mcux-sdk-ng/devices/RT/RT1060'
ACCESS = {'__I': 'read-only', '__O': 'write-only', '__IO': 'read-write'}
Register = collections.namedtuple('Register', 'kind path size access')


class Header:
    def __init__(self, paths):
        text = ''
        for p in paths:
            with open(p, encoding='utf-8', errors='replace') as f:
                text += f.read()
        #  A register that not all peripherals of its kind have
        text = re.sub(r'/\*(?:(?!\*/).)*?available only on: ([\w, ]+?) \(.*?\*/',
                      lambda m: f' @{m[1].replace(", ", "+")} ', text)
        #  A field that has not the same width in all peripherals or registers
        self.widths = {n: [int(w) for w in v.split(',')] for n, v in re.findall(
            r'#define (\w+)_MASK.*?/\* Merged from .*? of widths \(([\d, ]+)\)', text)}
        text = re.sub(r'/\*.*?\*/|\\\n', ' ', text, flags=re.S)
        self.defines = dict(re.findall(r'^[ \t]*#define[ \t]+(\w+)[ \t]+(\S.*?)[ \t]*$', text, re.M))
        self.interrupts = {n: int(v) for n, v in re.findall(r'\b(\w+)_IRQn\s*=\s*(\d+)', text)
                           if not n.startswith('Reserved')}
        #  What the registers of an array are for
        self.indexes = {n: int(v) for n, v in re.findall(r'\bk(\w+)\s*=\s*(\d+)U,', text)}
        self.structs = {}
        for m in re.finditer(r'typedef struct\s*\{', text):
            self.tokens = re.findall(r'[\w@+]+|[{};\[\]]', text[m.end():text.index('_Type;', m.end()) + 6])
            members = self.members()
            self.structs[self.tokens[0][:-5]] = members
        self.instances = {}
        for n, v in self.defines.items():
            m = re.fullmatch(r'\(\((\w+)_Type \*\)(\w+)\)', v)
            if m and m[1] in self.structs:
                self.instances[n] = m[1], self.number(m[2])
        self.fields = {k: self.masks(k) for k in self.structs}

    def number(self, name):
        while name in self.defines:
            name = self.defines[name].strip('()')
        return int(name.rstrip('uUlL'), 0)

    def members(self):
        """The members of a struct or union up to }: (name, type or members, access, count, only, union)"""
        out = []
        while self.tokens[0] != '}':
            words, inside, union, count = [], None, False, []
            while self.tokens[0] != ';':
                t = self.tokens.pop(0)
                if t == '{':
                    inside, union = self.members(), 'union' in words
                    words = []
                elif t == '[':
                    count.append(self.number(self.tokens.pop(0)))
                    self.tokens.pop(0)
                else:
                    words.append(t)
            self.tokens.pop(0)
            only = self.tokens.pop(0)[1:].split('+') if self.tokens[0][0] == '@' else None
            size = next((int(w.strip('uint_')) // 8 for w in words if re.fullmatch(r'u?int\d+_t', w)), None)
            name = words[-1].replace('DEBUGr', 'DEBUG') if words else None
            out.append((name, inside or size, next((ACCESS[w] for w in words if w in ACCESS), None), count, only, union))
        self.tokens.pop(0)
        return out

    def layout(self, members, union):
        """(offset, member) of each, and size and alignment of all together"""
        out, end, align = [], 0, 1
        for m in members:
            size, a = (m[1], m[1]) if isinstance(m[1], int) else self.layout(m[1], m[5])[1:]
            at = 0 if union else -(-end // a) * a
            out.append((at, size, m))
            end, align = max(end, at + size * math.prod(m[3])), max(a, align)
        return out, -(-end // align) * align, align

    def registers(self, instance):
        """address -> the registers there"""
        kind, base = self.instances[instance]
        out = collections.defaultdict(list)

        def place(members, union, at, path):
            for offset, size, (name, what, access, count, only, inner) in self.layout(members, union)[0]:
                if name and name.startswith('RESERVED') or only and instance not in only:
                    continue
                for i, index in enumerate(itertools.product(*map(range, count))):
                    here = path + ((name, index),) if name else path
                    if isinstance(what, int):
                        out[at + offset + i * size].append(Register(kind, here, size * 8, access))
                    else:
                        place(what, inner, at + offset + i * size, here)
        place(self.structs[kind], False, base, ())
        return out

    def masks(self, kind):
        """register -> field -> (lowest bit, width or widths). The register is the longest name that fits"""
        names = set()

        def collect(members):
            for name, what, *_ in members:
                if isinstance(what, int):
                    names.add(name)
                else:
                    collect(what)
        collect(self.structs[kind])
        out = collections.defaultdict(dict)
        for d, v in self.defines.items():
            if d.startswith(f'{kind}_') and d.endswith('_MASK') and re.fullmatch(r'\(?0x\w+\)?', v):
                whole, mask = d[len(kind) + 1:-5], self.number(d)
                name = max((n for n in names if whole.startswith(f'{n}_')), key=len, default=None)
                low = (mask & -mask).bit_length() - 1
                field = whole[len(name) + 1:] if name else whole
                out[name][field.upper()] = low, *self.widths.get(d[:-5], [mask.bit_length() - low])
        return out


def numbers(name):
    return list(map(int, re.findall(r'\d+', name)))


#  Registers with another name in the header (an expression) than in the SVD (an expression, {0} is the first group)
SPELLINGS = ((r'MB_(\d+B)_MB_\1_([LH])\d+_(\w+)', r'MB\d+_{0}_{2}_{1}'), (r'MB_8B(\d+)_(\w+)', r'MB{0}_8B_{1}'),
             (r'MB(\d+)_WORD([01])', r'WORD{1}{0}'), (r'(CTAR_SLAVE|[TR]DR)0', '{0}'), (r'(SC1|R)0', '{0}A'), (r'(SC1|R)1', '{0}B'),
             (r'SET(\d)_(\d)_DATA_(\w+)', r'DATAW{0}S{1}{2}'), (r'CONTROLS(\d)_Cn(\w+)', r'C{0}{1}'),
             (r'CHANNEL(\d)_(\w+)', '{1}{0}'), (r'ROMPATCHD\d', r'ROMPATCH\dD'), (r'USB_OTGn_(\w+)', r'USB_OTG\d_{0}'),
             (r'AHBRXBUFCR0(\d)', 'AHBRXBUF{0}CR0'), (r'FLSHCR0\d', r'FLSH[AB][12]CR0'),
             (r'FLSHCR([124])\d', r'FLSHCR{0}[AB][12]'), (r'DLLCR\d', r'DLLCR[AB]'),
             (r'TRIG(\d)_TRIGn_(\w+)', r'TRIG{0}_{1}'), (r'BFCRT(\d)_BFCRT(\d\d)', r'BFCRT{1}{0}'),
             (r'(FCTRL2?|FSTS|FFILT|FTST)', '{0}0'), (r'SW_(MUX|PAD)_CTL_PAD_1\d+', r'SW_{0}_CTL_PAD_GPIO_SPI_\w+'),
             (r'TAG_WAY(\d)_TAGVD(\d)', r'TAGVDW{0}S{1}'), (r'(DATAW\dS\d)_DATAW\dS', r'{0}L'),
             (r'DMA(\d)_DMA_DSR_ACCESS8BIT_DSR', 'DSR{0}'), (r'PERIPHID\d', r'PERIPHID\d'),
             (r'(\w+_CA(?:\d|A|SR)|DIRECT\d+)', 'CAU_{0}'), (r'CHANNEL(\d)_(\w+)', 'TIMER{0}_{1}'),
             (r'TCD(\d+)_(\w+)', 'TCD{0}_TCD_{1}'), (r'TCD(\d+)_DLAST_SGA', 'TCD{0}_TCD_DLASTSGA'),
             (r'SM(\d)_(\w+)', 'SM{0}_SM{1}'), (r'WORD(\d+)_(\d)', 'RGD{0}_WORD{1}'),
             (r'INSTANCE0_(\w+)', 'USB1_{0}'), (r'INSTANCE1_(\w+)', 'USB2_{0}'))


def alike(name, path):
    """Whether the SVD may call it so: the same letters and numbers, and an array may begin with 1"""
    for theirs, mine in SPELLINGS:
        m = re.fullmatch(theirs, written(path))
        if m and re.fullmatch(mine.format(*m.groups()), name):
            return True
    #  All names of the path, or from any of them on
    if re.sub(r'[\d_]', '', name).upper() not in (re.sub(r'[\d_]', '', written(path[i:])).upper()
                                                 for i in range(len(path))):
        return False
    return any(numbers(name) in (numbers(written(p)), numbers(written([(n, [i + 1 for i in x]) for n, x in p])))
               for p in (path, path[-1:]))


def written(path):
    return '_'.join(n + '_'.join(map(str, i)) for n, i in path)


def bits(low, width):
    return f'[{low + width - 1}:{low}]' if width > 1 else f'[{low}]'


def differ(mine, theirs):
    """Compare the fields of a register. Returns what only the header has, and lines"""
    left, out, none = dict(theirs), [], []
    for n, (low, width) in mine.items():
        same = [m for m, (a, *w) in theirs.items() if a == low and width in w and (m == n.upper() or m not in mine)]
        #  PDI in the header, and PDI0 to PDI31 here
        parts = [m for m, (a, *w) in theirs.items() if width == 1 and a <= low < a + max(w)
                 and n.upper() in (f'{m}{low - a}', f'{m}{low}', f'{m}_{low - a}')]
        found = [n.upper()] if n.upper() in same else parts or same
        for m in found:
            left.pop(m, None)
        if not found:
            none.append(f'{n} {bits(low, width)}')
        elif not parts and n.upper() not in same:
            out.append(f'{n} {bits(low, width)}, in the header {" or ".join(same)}')
    return left, out + ([f'the header has no {", ".join(none)}'] if none else [])


def compare(dev, headers, directory):
    have = Header(headers)
    root = fragments.read(f'{directory}/{dev}.svd')
    pers, derived = vendor.expanded(root), {p.findtext('name') for p in root.iter('peripheral') if p.get('derivedFrom')}
    out, counts, irqs, used = [], collections.Counter(), {}, set()
    lacks, there, others = collections.defaultdict(list), set(), []
    by_address = collections.defaultdict(list)
    for n, (_, a) in have.instances.items():
        by_address[a].append(n)
    for p, x in pers.items():
        irqs.update({n: i['value'] for n, i in x['interrupts'].items()})
        if p == 'VIRTUAL':              # Only for interrupts without a peripheral
            continue
        base = x['baseAddress']
        if p in have.instances:
            name = p
            if have.instances[p][1] != base:
                out.append(f'{p}: at {base:#x}, in the header at {have.instances[p][1]:#x}')
                continue
        elif len(by_address[base]) == 1:
            name = by_address[base][0]
            out.append(f'{p}: {name} in the header')
        else:
            out.append(f'{p}: not in the header')
            continue
        used.add(name)
        if p in derived:
            continue
        theirs = have.registers(name)
        left = {(a, r) for a, l in theirs.items() for r in l}
        fields, none, repeated = have.fields[have.instances[name][0]], [], collections.defaultdict(list)
        for r, y in x['registers'].items():
            at, where = base + y['addressOffset'], f'{p}.{r}'
            counts['registers'] += 1
            found = [h for h in theirs.get(at, ()) if h.size == y['size']]
            same = [h for h in found if alike(r, h.path) or have.indexes.get(f'{h.kind}_{r}', -1) in h.path[-1][1]]
            if not found:
                none.append(r)
                continue
            if not same:
                out.append(f'{where}: {" ".join(written(h.path) for h in found)} in the header')
                continue
            h = same[0]
            left.discard((at, h))
            if h.access not in (None, y['access'].replace('Once', '')):
                out.append(f'{where}: {y["access"]}, in the header {h.access}')
            other = fields.get(h.path[-1][0], {})
            counts['fields'] += len(y['fields'])
            lacking, lines = differ({n: (f['bitOffset'], f['bitWidth']) for n, f in y['fields'].items()}, other)
            for l in lines:
                repeated[re.sub(r'\d+', '#', r), l].append(r)
            lacks[h.kind, h.path[-1][0]].append((where, lacking, any(i for _, i in h.path)))
            there.add((h.kind, *(n for n, _ in h.path)))
        for (pattern, l), names in repeated.items():
            out.append(f'{p}.{names[0]}: {l}' if len(names) == 1 else f'{p}.{pattern}: {len(names)} times {l}')
        if none:
            out.append(f'{p}: the header has no {", ".join(none)}')
        taken = {base + y['addressOffset'] for y in x['registers'].values()}
        others += [(p, written(h.path), (h.kind, *(n for n, _ in h.path)), at not in taken)
                   for at, h in sorted(left, key=str)]
    #  The header has one type for all peripherals of a kind, and one list of fields for all registers of an array.
    #  What another peripheral of the kind has is another line: one may lack it, or the SVD has lost it
    fewer = collections.defaultdict(list)
    for p, name, key, free in others:
        if key not in there:
            there.add(key)
            out.append(f'{p}.{name}: only in the header')
        elif free:
            fewer[p].append(name)
    for same in lacks.values():
        for i, (where, lacking, array) in enumerate(same):
            for n, (low, *widths) in lacking.items():
                if re.match(r'RSR?VD|RESERVED|UNUSED', n):
                    continue
                if all(n in l for _, l, _ in same):
                    if i == 0:
                        out.append(f'{where}: only the header has {n} {bits(low, max(widths))}')
                elif not array:
                    fewer[where].append(f'{n} {bits(low, max(widths))}')
    out += [f'{w}: lacks {", ".join(names)}' for w, names in fewer.items()]
    out += [f'{n}: only in the header' for n in have.instances if n not in used]
    for n, v in sorted(irqs.items()):
        if have.interrupts.get(n) != v:
            out.append(f'interrupt {n}: {v}, in the header ' + (
                ' '.join(k for k, w in have.interrupts.items() if w == v) or 'nothing'))
    out += [f'interrupt {n}: {v} only in the header' for n, v in have.interrupts.items() if v not in irqs.values()]
    return list(dict.fromkeys(out)), counts


def main():
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    hal, kl26, k20, directory = sys.argv[1:]
    headers = {'mkl26z4': [kl26], 'mk20d7': [k20], 'mk64f12': [f'{hal}/{SDK}/MK64F12/MK64F12.h'],
               'mk66f18': [f'{hal}/{SDK}/MK66F18/MK66F18.h'],
               'mimxrt1062': [f'{hal}/{RT}/MIMXRT1062/MIMXRT1062_COMMON.h', *sorted(glob.glob(f'{hal}/{RT}/periph/*.h'))]}
    found, counts = set(), collections.Counter()
    devices = sorted(svd.Family(f'{svd.ROOT}/nxp').devices)
    for dev in devices:
        out, more = compare(dev, headers[dev], directory)
        found |= {(x, dev) for x in out}
        counts.update(more)
    print(f'{counts["registers"]} registers with {counts["fields"]} fields', file=sys.stderr)
    return vendor.report(KNOWN, found, devices)


if __name__ == '__main__':
    sys.exit(main())
