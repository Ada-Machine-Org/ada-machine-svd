#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare a family with C headers that describe the registers as structures.

    check_c_headers.py FAMILY HEADERS DIR

HEADERS is a checkout of the repository with the headers, DIR has DEVICE.svd.
FAMILY/headers.json says what to include, and which structure describes which
peripheral. gcc knows where the members are, so nothing of the headers is
parsed here or run: the layout comes from the debug information, and the value
of a macro from the assembly.

Compared are the address of every peripheral, and the address, size and name of
every register, in both directions. So are the bits and names of fields where
the headers have them, as bit-fields or as masks, and the interrupts. A register
that is const in the header must be read-only. Names are the same if they have
the same numbers and one contains the other, without case and underscores.

Prints the differences. The exit code is 1 if one is not in
FAMILY/differences.txt, or if one there no longer exists.

headers.json has:
  include     directories for -I
  empty       headers that somebody else makes, and that are not needed
  before      lines in front of the headers, to compile them for this computer
  headers     what to include
  places      device -> peripheral -> pointer to the structure, as an expression in C, or a list of them
  without     device -> peripherals that the headers don't have, as patterns
  masks       peripheral -> [header, name of the macro for a field, with {register} and {field}]
  bits        PERIPHERAL.REGISTER.FIELD, as a pattern -> macro or expression with its mask
  interrupts  device -> [enumeration, pattern of a name in it, with one group]
  names       PERIPHERAL.REGISTER, PERIPHERAL.REGISTER.FIELD or interrupt in the SVD -> the name in the header,
              as patterns, if the two differ in more than that
"""
import collections
import fnmatch
import json
import os
import re
import sys
import tempfile

import fragments
import owners
import svd
import vendor

PADDING = r'(?i).*(reserve|unused|padding|dummy|rs.?vd|filler).*|n_?a[0-9]*'
Register = collections.namedtuple('Register', 'name size const fields')


class Types:
    """The types of an object file, as readelf prints them"""

    def __init__(self, text):
        self.all, path = {}, []
        for l in text.split('\n'):
            m = re.match(r' <(\d+)><([0-9a-f]+)>: Abbrev Number: \d+ \(DW_TAG_(\w+)\)', l)
            if m:
                one = {'tag': m[3], 'parts': []}
                self.all[int(m[2], 16)] = one
                path[int(m[1]):] = [one]
                if len(path) > 1:
                    path[-2]['parts'].append(one)
                continue
            m = re.match(r' +<[0-9a-f]+> +DW_AT_(\w+) *: (?:\(\w+\) )?(?:\(.*?\): )?(.*?)\s*$', l)
            if m and path:
                path[-1][m[1]] = m[2]
        self.named = {x['name']: x for x in self.all.values()
                      if x['tag'] in ('variable', 'typedef') and 'name' in x}

    def of(self, x):
        return self.all[int(re.match(r'<(\w+)>', x['type'])[1], 16)]

    def registers(self, x, name='', at=0, const=False):
        """(address, Register) for all in a type"""
        if x['tag'] in ('typedef', 'volatile_type', 'const_type'):
            return self.registers(self.of(x), name, at, const or x['tag'] == 'const_type')
        if x['tag'] == 'array_type':
            count, one = 1, self.of(x)
            for p in x['parts']:
                count *= int(p['upper_bound'], 0) + 1
            step = self.size(one)
            return [r for i in range(count) for r in self.registers(one, f'{name}[{i}]', at + i * step, const)]
        if x['tag'] not in ('structure_type', 'union_type'):
            return [(at, Register(name, self.size(x) * 8, const, {}))]
        bits = {p['name']: (int(p['data_bit_offset'], 0), int(p['bit_size'], 0)) for p in x['parts'] if 'bit_size' in p}
        if bits:
            return [(at, Register(name, self.size(x) * 8, const, bits))]
        out = []
        for p in x['parts']:
            if p['tag'] == 'member' and not re.fullmatch(PADDING, p.get('name', '')):
                one = f'{name}.{p["name"]}' if 'name' in p else name
                out += self.registers(self.of(p), one, at + int(p.get('data_member_location', '0'), 0), const)
        if x['tag'] == 'structure_type':
            return out
        #  The same register as bit-fields and as a number. It has the name of the union
        bits = [r for a, r in out if a == at and r.fields]
        if len(bits) != 1 or any(a != at or r.size != bits[0].size for a, r in out) or len(out) > 2:
            return out
        return [(at, bits[0]._replace(name=name))]

    def size(self, x):
        if 'byte_size' in x:
            return int(x['byte_size'], 0)
        size = self.size(self.of(x))
        for p in x['parts'] if x['tag'] == 'array_type' else ():
            size *= int(p['upper_bound'], 0) + 1
        return size


class Headers:
    def __init__(self, path, config, places, macros):
        """places: pointers in C. macros: others to have the value of. Afterwards, values has them, at has
        pointer -> address and registers, and interrupts has enumeration -> name -> number"""
        text = '\n'.join(config['before'] + [f'#include "{h}"' for h in config['headers']]) + '\n'
        with tempfile.TemporaryDirectory() as t:
            flags = [f'-I{d}' for d in (t, *(f'{path}/{d}' for d in config['include']))] + ['-std=gnu11', '-w', '-O0']
            for h in config['empty']:
                os.makedirs(os.path.dirname(f'{t}/{h}'), exist_ok=True)
                with open(f'{t}/{h}', 'w', encoding='utf-8'):
                    pass

            def gcc(more, *options):
                with open(f'{t}/x.c', 'w', encoding='utf-8') as f:
                    f.write(text + more)
                return svd.run(['gcc', *flags, *options, f'{t}/x.c']).stdout

            def values(wanted):
                """Expressions in C -> numbers"""
                wanted = list(dict.fromkeys(wanted))
                found = gcc(''.join(f'const unsigned long long value_{i} = (unsigned long long)({x});\n'
                                    for i, x in enumerate(wanted)), '-S', '-o', '-')
                numbers = {int(i): 0 if z else int(v) % (1 << 64) for i, v, z in re.findall(
                    r'^value_(\d+):\s+(?:\.quad\s+(-?\d+)|(\.zero)\s+8)', found, re.M)}
                return {x: numbers[i] for i, x in enumerate(wanted)}
            self.masks = {}
            for p, (h, pattern) in config['masks'].items():
                with open(f'{path}/{h}', encoding='utf-8', errors='replace') as f:
                    names = re.findall(r'^\s*#\s*define\s+(\w+)', f.read(), re.M)
                any_name = pattern.format(register=r'\w+', field=r'\w+')
                self.masks[p] = pattern, [n for n in names if re.fullmatch(any_name, n)]
            self.values = values([*places, *macros, *(n for _, names in self.masks.values() for n in names)])
            gcc(''.join(f'__typeof__(*({p})) *place_{i};\n' for i, p in enumerate(places)) +
                ''.join(f'{e} enum_{i};\n' for i, (e, _) in enumerate(config['interrupts'].values())),
                '-gdwarf-5', '-c', '-o', f'{t}/x.o')
            types = Types(svd.run(['readelf', '--wide', '--debug-dump=info', f'{t}/x.o']).stdout)
        self.at = {p: (self.values[p], types.registers(types.of(types.of(types.named[f'place_{i}']))))
                   for i, p in enumerate(places)}
        self.interrupts = {}
        for e, pattern in config['interrupts'].values():
            names = [(re.fullmatch(pattern, p['name']), p) for p in types.of(types.named[e])['parts']]
            self.interrupts[e] = {m[1]: int(p['const_value'], 0) for m, p in names if m}

    def fields(self, peripheral, registers):
        """register -> field -> bits, from macros. X_CR_Y_MASK is of X_CR_Y if there is one, and not of X_CR"""
        out = collections.defaultdict(dict)
        pattern, names = self.masks.get(peripheral, (None, ()))
        for m in names:
            for r in sorted(registers, key=len, reverse=True):
                found = re.fullmatch(pattern.format(register=re.escape(r), field=r'(\w+)'), m)
                if found:
                    out[r][found[1]] = span(self.values[m] % (1 << 32))
                    break
        return out


class Table:
    """Patterns for names in the SVD -> what it is in C, with the groups of the pattern for \\1 and \\2"""

    def __init__(self, entries):
        self.entries, self.used = {re.compile(k): v for k, v in entries.items()}, set()

    def __call__(self, name):
        for k, v in self.entries.items():
            m = k.fullmatch(name)
            if m:
                self.used.add(k)
                yield owners.expand(m, v)


def same(where, name, names):
    """Whether the SVD and the header mean the same. where: PERIPHERAL.REGISTER[.FIELD], or an interrupt"""
    def parts(x):
        return re.sub('[^a-z]', '', x.lower()), re.findall('[0-9]+', x)
    letters, numbers = parts(where.split('.')[-1])
    for one in name, name.split('.')[-1]:
        theirs, more = parts(one)
        if (letters in theirs or theirs in letters) and theirs and numbers == more:
            return True
    return any(re.fullmatch(x, name.lstrip('.')) for x in names(where))


def alike(name):
    """Numbered peripherals, registers and fields have the same differences"""
    return re.sub('[0-9]+', '#', name)


def pointers(place):
    return [place] if isinstance(place, str) else place


def span(mask):
    low = (mask & -mask).bit_length() - 1
    return low, mask.bit_length() - low


def ranges(spans):
    return ' '.join(f'{alike(f)}[{low + n - 1}:{low}]' for f, (low, n) in sorted(spans.items(), key=lambda i: i[1]))


def registers(where, x, by_address, masks, headers, bits, names):
    """(name, difference) for the registers of a peripheral, where the difference says what the header has"""
    for n, y in x['registers'].items():
        one, theirs = f'{where}.{n}', by_address.get(x['baseAddress'] + y['addressOffset'])
        if not theirs:
            yield one, 'not in the header'
            continue
        r = next((r for r in theirs if same(one, r.name, names)), None)
        if r is None:
            r = theirs[0]
            yield one, alike(' '.join(z.name.lstrip('.') for z in theirs)) + ' in the header'
        if r.size != y['size']:
            yield one, f'{y["size"]} bits, in the header {r.size}'
        if r.const and y['access'] != 'read-only':
            yield one, f'{y["access"]}, in the header read-only'
        #  Fields: the same bits, and then the same name
        mine, have = ({f: b for f, b in z if not re.fullmatch(PADDING, f)} for z in (
            [(f, (z['bitOffset'], z['bitWidth'])) for f, z in y['fields'].items()],
            [*r.fields.items(), *masks[n].items()]))
        for f, b in mine.items():
            for macro in bits(f'{one}.{f}'):
                if span(headers.values[macro] % (1 << 64)) != b:
                    yield f'{one}.{f}', f'not as {alike(macro)} in the header'
        whole = [(0, y['size'])]
        if not have or [*have.values()] == whole and (not mine or [*mine.values()] == whole):
            continue
        for f, b in mine.items():
            others = [g for g, c in have.items() if c == b]
            if others and not any(same(f'{one}.{f}', g, names) for g in others):
                yield f'{one}.{f}', alike(' '.join(others)) + ' in the header'
        for a, b, what in (mine, have, 'the header has no'), (have, mine, 'only the header has'):
            left = {f: c for f, c in a.items() if c not in b.values()}
            if left:
                yield one, f'{what} {ranges(left)}'


def compare(dev, config, pers, derived, headers, bits, names):
    places, out, counts = config['places'][dev], [], collections.Counter()
    absent = {p for w in config['without'].get(dev, ()) for p in fnmatch.filter(pers, w)}
    for p in sorted(pers.keys() - {'VIRTUAL'} ^ {*places, *absent}):
        out.append(f'{p}: ' + ('not in the header' if p in pers else 'only in the header'))
    found, total = collections.defaultdict(list), collections.Counter()
    for p, x in pers.items():
        if p not in places:
            continue
        base = headers.at[pointers(places[p])[0]][0]
        if base != x['baseAddress']:
            out.append(f'{p}: at {x["baseAddress"]:#x}, in the header at {base:#x}')
        if p in derived:
            continue
        by_address = collections.defaultdict(list)
        for start, regs in (headers.at[e] for e in pointers(places[p])):
            for a, r in regs:
                by_address[start + a].append(r)
        masks = headers.fields(p, x['registers'])
        for where, what in registers(p, x, by_address, masks, headers, bits, names):
            found[alike(where), what].append(where)
        counts['registers'] += len(x['registers'])
        total.update(alike(f'{p}.{n}') for n in x['registers'])
        total.update(alike(f'{p}.{n}.{f}') for n, y in x['registers'].items() for f in y['fields'])
        mine = {x['baseAddress'] + y['addressOffset'] for y in x['registers'].values()}
        left = [alike(r.name.lstrip('.')) for a, rs in sorted(by_address.items()) for r in rs if a not in mine]
        if left:
            out.append(f'{p}: only the header has {" ".join(dict.fromkeys(left))}')
    for (where, what), ones in found.items():
        #  The number matters if it is not so for all of them
        out += [f'{w}: {what}' for w in ([where] if len(ones) == total[where] else ones)]
    if dev in config['interrupts']:
        #  Two peripherals can have the same one, and both must be right
        irqs = {(n, i['value']) for x in pers.values() for n, i in x['interrupts'].items()}
        theirs = headers.interrupts[config['interrupts'][dev][0]]
        counts['interrupts'] = len(irqs)
        for n, v in sorted(irqs):
            others = [m for m, w in theirs.items() if w == v]
            if not any(same(n, m, names) for m in others):
                out.append(f'interrupt {n}: {v}, in the header that is {" ".join(others) or "nothing"}')
        out += [f'interrupt {m}: {v} only in the header' for m, v in theirs.items()
                if v not in {w for _, w in irqs}]
    print(f'{dev}: ' + ', '.join(f'{n} {k}' for k, n in counts.items()), file=sys.stderr)
    return out


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    family, checkout, directory = sys.argv[1:]
    with open(f'{svd.ROOT}/{family}/headers.json', encoding='utf-8') as f:
        config = json.load(f)
    roots = {dev: fragments.read(f'{directory}/{dev}.svd') for dev in config['places']}
    pers = {dev: vendor.expanded(root) for dev, root in roots.items()}
    bits, names = Table(config['bits']), Table(config['names'])
    macros = [m for d in pers.values() for p, x in d.items() for r, y in x['registers'].items() for f in y['fields']
              for m in bits(f'{p}.{r}.{f}')]
    headers = Headers(checkout, config, list(dict.fromkeys(
        e for d in config['places'].values() for p in d.values() for e in pointers(p))), macros)
    found = {(x, dev) for dev, root in roots.items() for x in compare(
        dev, config, pers[dev], {p.findtext('name') for p in root.iter('peripheral') if p.get('derivedFrom')},
        headers, bits, names)}
    found |= {(f'headers.json: nothing is {k.pattern}', dev) for t in (bits, names) for k in t.entries.keys() - t.used
              for dev in roots}
    print(f'{len(macros)} fields with a macro of their own', file=sys.stderr)
    return vendor.report(f'{svd.ROOT}/{family}/differences.txt', found, sorted(roots))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except svd.Failed as e:
        sys.exit(str(e))
