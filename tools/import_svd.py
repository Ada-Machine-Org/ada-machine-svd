#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the fragments of a family from the SVD files of its vendor.

    import_svd.py [--check] FAMILY...

Downloads the files in FAMILY/sources.json into .cache/, checks their SHA-256, and
writes FAMILY/peripherals/ and FAMILY/devices/. For the STM32, that is the
repository of stm32-rs, which has the SVDs of ST and corrections of them, for the
SAMDs the packs of Microchip, which are zips, and for the PolarFire SoC that of
ada_mpfs, which has the same kind of YAML as stm32-rs. With --check, writes nothing.
It says whether the files are what the vendor gives, and whether svdtools makes
exactly the registers, fields, values and interrupts of the vendor from them.
FAMILY/patches/ is made by hand and stays as it is. A family without SVDs of a
vendor is made by hand, and this does nothing to it.

What is not as the vendor has it, because svdtools can't write it, or for the
fragments:

- What is derived from another register, field or list of values is written out.
  Registers of the same kind share it in the fragments anyway.
- Text has no line breaks.
- A register whose access is not given is read-write.
- The size and access that a peripheral or a cluster has for its registers are at the registers, and what
  reading or writing a register does is at its fields.
- lsb and msb of a field are bitOffset and bitWidth.
- What is only for the header files, or for a debugger, is left out (UNUSED).
- The name of a value begins with a letter: V8K for 8K.
- A value with bits that don't matter, as #1xx, is the lowest number that it stands for. It is left out if another
  value of the field has that one: #0x and #x0.
- Registers that "arrays" of sources.json names are written as an array: peripheral -> expressions for the
  name, in which the group is the index. They must be equal.
- What is there twice in <cpu> is there once.
- A derived peripheral has no address block if it is that of the other one.
- A peripheral has a groupName. If there is none, it is the name without the
  number at its end, and that of a derived peripheral is that of the other one.
- A peripheral has an address block. If there is none, it ends with the last register.
- The peripherals in "without" of sources.json, for a family or a device, are left out. The core peripherals of a
  Cortex-M are the same for every vendor, and a family of their own describes them.
- From the packs of Microchip: modifiedWriteValues of a register is at its fields, and if it
  has none, at one for the whole register. A reset value that the register has anyway is left out.
  So is useEnumeratedValues, which only some packs have, and there for every field whose
  values have names, and what svdtools has no place for: version, prependToName, headerStructName
  and alternateCluster. Clusters that begin at the same address are always views of it.
  The name of a field has no _ at its end, and a value is PSZ_8 if its name was 8, for PSZ: so
  the newer ones of the packs have it.

And in the files of Espressif, which are not valid as they are:

- The name of a chip has no hyphen, and the processor is "other".
- An address counts bytes, not words of 32 bits.
- A register has the access that all its fields have in common.
- An address block that ends before the last register ends after it.
"""
import argparse
import copy
import fnmatch
import io
import os
import re
import shutil
import sys
import tempfile
import zipfile

import fragments
import svd
import vendor


UNUSED = ('alternatePeripheral', 'dataType', 'headerDefinitionsPrefix', 'headerStructName', 'headerSystemFilename',
          'prependToName')


def inherit(x, tags, below):
    """Move elements down to what they are for, where that has none of its own"""
    for tag in tags:
        e = x.find(tag)
        if e is not None and x.find(below) is not None:
            for y in x.iter(below.split('/')[-1]):
                if y.find(tag) is None:
                    y.append(copy.deepcopy(e))
            x.remove(e)


def binary(values):
    """Write #101 and #1xx of a list of values as numbers"""
    loose = []
    for x in values:
        text = x.findtext('value') or ''
        if text[:1] == '#':
            x.find('value').text = str(int(text[1:].replace('x', '0'), 2))
            loose += [x] if 'x' in text else []
    numbers = [int(x.findtext('value') or '-1', 0) for x in values]
    for x in loose:
        if numbers.count(int(x.findtext('value'))) > 1:
            values.remove(x)


def espressif(root):
    def end(x):
        """The first address after a register or a cluster, with all elements of an array"""
        size = max((end(c) for c in x.findall('register')), default=0) if x.tag == 'cluster' else \
            fragments.number(x.findtext('size') or root.findtext('size')) // 8
        last = (fragments.number(x.findtext('dim') or '1') - 1) * fragments.number(x.findtext('dimIncrement') or '0')
        return fragments.number(x.findtext('addressOffset')) + last + size
    root.find('name').text = root.findtext('name').replace('-', '')
    root.find('cpu/name').text = 'other'
    root.find('addressUnitBits').text = '8'
    for r in root.iter('register'):
        access = {f.findtext('access') for f in r.iter('field')}
        if r.find('access') is None and len(access) == 1:
            fragments.ET.SubElement(r, 'access').text = access.pop()
    for p in root.iter('peripheral'):
        last = max(map(end, p.findall('registers/*')), default=0)
        if last and last > fragments.number(p.findtext('addressBlock/size')):        # The offset is always 0
            p.find('addressBlock/size').text = hex(last)


def convert(root):
    if root.findtext('vendorID') == 'ESPRESSIF':
        espressif(root)
    for x in root.iter():
        if x.text:
            x.text = ' '.join(x.text.split())
    cpu = root.find('cpu')
    for x in list(cpu):
        if [fragments.plain(y) for y in cpu].count(fragments.plain(x)) > 1:
            cpu.remove(x)
    for x in cpu:
        if x.tag.endswith('Present') or x.tag == 'vendorSystickConfig':
            x.text = {'0': 'false', '1': 'true'}.get(x.text, x.text)
    for x in root.iter('enumeratedValues'):
        binary(x)
    for x in root.iter('dimIndex'):
        #  As svdtools writes it
        n = x.text.split(',')
        if all(i.isdigit() for i in n) and n == [str(int(n[0]) + i) for i in range(len(n))]:
            x.text = f'{n[0]}-{n[-1]}'
    for x in root.iter('enumeratedValue'):
        if x.findtext('name')[0].isdigit():
            x.find('name').text = 'V' + x.findtext('name')
    for x in root.iter():
        for c in [c for c in x if c.tag in UNUSED]:
            x.remove(c)
    for x in root.iter('access'):
        x.text = re.sub('once$', 'Once', x.text)
    for f in root.iter('field'):
        if f.find('lsb') is not None:
            low, high = (int(f.findtext(t), 0) for t in ('lsb', 'msb'))
            f.find('lsb').text, f.find('msb').text = str(low), str(high - low + 1)
            f.find('lsb').tag, f.find('msb').tag = 'bitOffset', 'bitWidth'
    #  From the inside to the outside: the nearest one counts
    for x in root.iter('cluster'):
        inherit(x, ('size', 'access'), 'register')
    for x in root.iter('peripheral'):
        inherit(x, ('size', 'access'), 'registers//register')
    for x in root.iter('register'):
        inherit(x, fragments.ACTIONS, 'fields/field')
    if root.find('access') is None:
        root.insert(list(root).index(root.find('peripherals')), fragments.ET.Element('access'))
        root.find('access').text = 'read-write'
    groups, pers = {}, {p.findtext('name'): p for p in root.iter('peripheral')}
    for p in pers.values():
        block, other = p.find('addressBlock'), pers.get(p.get('derivedFrom'))
        if None not in (block, other) and fragments.plain(block) == fragments.plain(other.find('addressBlock')):
            p.remove(block)
    for p in pers.values():
        name = p.findtext('name')
        groups[name] = p.findtext('groupName') or groups.get(p.get('derivedFrom')) or \
            re.sub(r'^([A-Z]+\d?[A-Z]+)\d$', r'\1', name)
        if p.find('groupName') is None:
            fragments.ET.SubElement(p, 'groupName').text = groups[name]
    for p, x in fragments.peripherals(root).items():
        if x['registers'] and not x['block']:
            add_block(next(e for e in root.iter('peripheral') if e.findtext('name') == p), x['registers'])
    return root


def add_block(peripheral, registers):
    def end(things):
        return max(x['addressOffset'] + (x['dimIncrement'] or 0) * ((x['dim'] or 1) - 1) +
                   (end(x['registers']) if x.get('cluster') else x['size'] // 8) for x in things.values())
    block = fragments.ET.SubElement(peripheral, 'addressBlock')
    for tag, text in ('offset', '0x0'), ('size', hex(end(registers))), ('usage', 'registers'):
        fragments.ET.SubElement(block, tag).text = text


PARTS = 'peripheral', 'cluster', 'register', 'field', 'enumeratedValues'


def resolve(root):
    """Replace derivedFrom, but not that of peripherals"""
    parent = {c: p for p in root.iter() for c in p}

    def up(x):
        """The path to x from outside: peripheral, clusters, register, field"""
        out = []
        while x is not None:
            if x.tag in PARTS:
                out.insert(0, x)
            x = parent.get(x)
        return out

    def name(x):
        return x.findtext('name') or ''

    def base(x):
        want, mine = x.get('derivedFrom').split('.'), up(x)
        #  The nearest one: first in the same register, then in the same peripheral, then anywhere
        found = [(sum(a is b for a, b in zip(mine, up(y))), y) for y in root.iter(x.tag)
                 if y is not x and [name(z) for z in up(y)][-len(want):] == want]
        near = [y for depth, y in found if depth == max(d for d, _ in found)]
        if len(near) != 1:
            raise fragments.SvdError(f'{".".join(map(name, mine))}: {len(near)} times {x.get("derivedFrom")}')
        return near[0]

    def fill(x, busy=()):
        if x in busy:
            raise fragments.SvdError(f'{name(x)} is derived from itself')
        for c in list(x):
            fill(c, (*busy, x))
        if x.get('derivedFrom') and x.tag != 'peripheral':
            y = base(x)
            fill(y, (*busy, x))
            if (y.find('dim') is None) < (x.find('dim') is None):
                raise fragments.SvdError(f'{name(x)}: derived from an array')
            have = {c.tag for c in x}
            for c in y:
                if c.tag not in have | {'name', 'displayName'} and not c.tag.startswith('dim'):
                    c = copy.deepcopy(c)
                    x.append(c)
                    parent[c] = x
                    parent.update((e, p) for p in c.iter() for e in p)
            del x.attrib['derivedFrom']
    fill(root)
    return root


def array(root, peripheral, pattern):
    """Make arrays of the registers whose name is the same but for the index, which is group 1 of the pattern"""
    registers = next(p for p in root.iter('peripheral') if p.findtext('name') == peripheral).find('registers')
    groups = {}
    for r in registers.findall('register'):
        m = re.fullmatch(pattern, r.findtext('name'))
        if m:
            name = f'{m[0][:m.start(1)]}%s{m[0][m.end(1):]}'
            groups.setdefault(name, []).append((int(m[1]), fragments.number(r.findtext('addressOffset')), r))
            r.find('name').text = name
            r.find('description').text = re.sub(rf'\b{m[1]}\b', '%s', r.findtext('description'), count=1)
            r.remove(r.find('addressOffset'))
    for name, found in groups.items():
        found.sort(key=lambda x: x[0])
        (first, offset, r), count, step = found[0], len(found), found[1][1] - found[0][1] if found[1:] else 0
        if [x[:2] for x in found] != [(first + i, offset + i * step) for i in range(count)] or count < 2 or \
                any(fragments.plain(x[2]) != fragments.plain(r) for x in found):
            raise fragments.SvdError(f'{peripheral}.{name}: not an array')
        for k, v in (('addressOffset', offset), ('dim', count), ('dimIncrement', step),
                     ('dimIndex', f'{first}-{first + count - 1}')):
            fragments.ET.SubElement(r, k).text = str(v)
        for _, _, x in found[1:]:
            registers.remove(x)


def stm32_rs(entry):
    """device -> SVD of ST with the corrections"""
    path = vendor.checkout(entry)
    with tempfile.TemporaryDirectory() as t:
        shutil.copytree(f'{path}/devices', f'{t}/devices')
        os.mkdir(f'{t}/svd')
        for z in entry['zips']:
            with zipfile.ZipFile(f'{path}/svd/vendor/{z}') as f:
                for n in f.namelist():
                    if n.endswith('.svd'):
                        with open(f'{t}/svd/{os.path.basename(n).lower()}', 'wb') as out:
                            out.write(f.read(n))
        return {d: svd.svdtools_patch(f'{t}/devices/{d}.yaml') for d in entry['devices']}


def microchip(root):
    """Leave out what the fragments have no place for"""
    for x in list(root.iter()):
        for c in list(x):
            if c.tag in ('prependToName', 'headerStructName', 'alternateCluster') or \
                    c.tag == 'version' and x.tag == 'peripheral' or \
                    c.tag == 'description' and not c.text and x.tag != 'cluster' or \
                    c.tag == 'writeConstraint' and c.find('useEnumeratedValues') is not None or \
                    c.tag == 'resetValue' and x.tag == 'register' and \
                    int(c.text, 0) == int(root.findtext('resetValue'), 0):
                x.remove(c)
    for f in root.iter('field'):
        name = f.find('name')
        name.text = name.text.rstrip('_')
        for v in f.iterfind('enumeratedValues/enumeratedValue/name'):
            if v.text[0].isdigit():
                v.text = f'{name.text}_{v.text}'
    for c in root.iter('cluster'):
        if not c.findtext('description'):           # The schema wants one
            c.find('description').text = c.findtext('name').replace('[%s]', '')
    for r in root.iter('register'):
        how = r.find('modifiedWriteValues')
        if how is None:
            continue
        r.remove(how)
        fields = r.findall('fields/field')
        if not fields:
            f = fragments.ET.SubElement(fragments.ET.SubElement(r, 'fields'), 'field')
            for tag, text in (('name', r.findtext('name')), ('bitOffset', '0'),
                              ('bitWidth', r.findtext('size') or root.findtext('size'))):
                fragments.ET.SubElement(f, tag).text = text
            fields = [f]
        for f in fields:
            if f.find('modifiedWriteValues') is None:
                f.append(copy.deepcopy(how))
    return root


def pack(entry):
    """device -> SVD in a pack of Microchip"""
    with zipfile.ZipFile(io.BytesIO(vendor.download(entry))) as z:
        names = [n for p in entry['svd'] for n in fnmatch.filter(z.namelist(), p)]
        return {os.path.basename(n)[:-4].lower(): microchip(fragments.read(z.open(n))) for n in names}


def leave_out(names, devices):
    for n in names:
        found = [(r, p) for r in devices.values() for p in r.iter('peripheral') if p.findtext('name') == n]
        if not found:
            raise fragments.SvdError(f'no device has {n} to leave out')
        for r, p in found:
            r.find('peripherals').remove(p)


def merged(entry):
    """device -> what svdtools makes from the file for it in a repository"""
    path = vendor.checkout(entry)
    return {d: svd.svdtools_patch(f'{path}/{f}') for d, f in entry['devices'].items()}


def main():
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--check', action='store_true')
    a.add_argument('family', nargs='+')
    a = a.parse_args()
    bad = 0
    for family in a.family:
        sources = vendor.sources(family)
        if not sources.keys() & {'svd', 'packs', 'stm32-rs', 'ada-mpfs'}:
            print(f'{family}: by hand, nothing to import')
            continue
        entries = {e['device']: e for e in sources.get('svd', ())}
        found = {d: fragments.read(io.BytesIO(vendor.download(e))) for d, e in entries.items()}
        if 'stm32-rs' in sources:
            found.update(stm32_rs(sources['stm32-rs']))
        if 'ada-mpfs' in sources:
            found.update(merged(sources['ada-mpfs']))
        for e in sources.get('packs', ()):
            found.update(pack(e))
        leave_out(sources.get('without', ()), found)
        for d, e in entries.items():
            leave_out(e.get('without', ()), {d: found[d]})
        found = {d: convert(r) for d, r in found.items()}
        devices = {d: resolve(copy.deepcopy(r)) for d, r in found.items()}
        for d, e in entries.items():
            for p, patterns in e.get('arrays', {}).items():
                for pattern in patterns:
                    array(devices[d], p, pattern)
        bad |= vendor.store(family, devices, sources['licence'], 'import_svd.py', a.check, found)
    return bad


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (svd.Failed, fragments.SvdError) as e:
        sys.exit(str(e))
