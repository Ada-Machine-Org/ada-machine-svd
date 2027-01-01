#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the fragments of a family from the SVD files of its vendor.

    import_svd.py [--check] FAMILY...

Downloads the files in FAMILY/sources.json into .cache/, checks their SHA-256, and
writes FAMILY/peripherals/ and FAMILY/devices/. For the STM32, that is the
repository of stm32-rs, which has the SVDs of ST and corrections of them. With --check, writes nothing. It
says whether the files are what the vendor gives, and whether svdtools makes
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
- A peripheral has a groupName. If there is none, it is the name without the
  number at its end, and that of a derived peripheral is that of the other one.
"""
import argparse
import copy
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


UNUSED = 'headerStructName', 'alternatePeripheral', 'dataType', 'headerSystemFilename', 'headerDefinitionsPrefix'


def inherit(x, tags, below):
    """Move elements down to what they are for, where that has none of its own"""
    for tag in tags:
        e = x.find(tag)
        if e is not None and x.find(below) is not None:
            for y in x.iter(below.split('/')[-1]):
                if y.find(tag) is None:
                    y.append(copy.deepcopy(e))
            x.remove(e)


def convert(root):
    for x in root.iter():
        if x.text:
            x.text = ' '.join(x.text.split())
    for x in root.find('cpu'):
        if x.tag.endswith('Present') or x.tag == 'vendorSystickConfig':
            x.text = {'0': 'false', '1': 'true'}.get(x.text, x.text)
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
    groups = {}
    for p in root.iter('peripheral'):
        name = p.findtext('name')
        groups[name] = p.findtext('groupName') or groups.get(p.get('derivedFrom')) or \
            re.sub(r'^([A-Z]+\d?[A-Z]+)\d$', r'\1', name)
        if p.find('groupName') is None:
            fragments.ET.SubElement(p, 'groupName').text = groups[name]
    return root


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


def main():
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--check', action='store_true')
    a.add_argument('family', nargs='+')
    a = a.parse_args()
    bad = 0
    for family in a.family:
        sources = vendor.sources(family)
        if not sources.keys() & {'svd', 'stm32-rs'}:
            print(f'{family}: by hand, nothing to import')
            continue
        found = {e['device']: fragments.read(io.BytesIO(vendor.download(e))) for e in sources.get('svd', ())}
        if 'stm32-rs' in sources:
            found.update(stm32_rs(sources['stm32-rs']))
        found = {d: convert(r) for d, r in found.items()}
        devices = {d: resolve(copy.deepcopy(r)) for d, r in found.items()}
        bad |= vendor.store(family, devices, sources['licence'], 'import_svd.py', a.check, found)
    return bad


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (svd.Failed, fragments.SvdError) as e:
        sys.exit(str(e))
