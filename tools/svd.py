#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the SVD files of the devices, and check them.

    svd.py build [-o DIR] [DEVICE...]   write DIR/DEVICE.svd (default: build/svd)
    svd.py check                        schema, svdtools, headers, and whether it is plausible
    svd.py list                         the devices and their files

svdtools puts FAMILY/devices/DEVICE.yaml (or additions/) together with its
fragments, then this adds the memories and has svdtools apply the patches that
name the device. Needs svdtools (see tools/tools.env) and PyYAML, "check" also
xmllint.
"""
import argparse
import collections
import concurrent.futures
import datetime
import fnmatch
import glob
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import yaml

import fragments
import owners

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = ('source', 'status', 'owner')
STATUS = r'unverified|verified-[\w-]+-\d{4}-\d\d-\d\d'


class Failed(Exception):
    pass


#  What svdtools knows. It says nothing about a key that it doesn't know
#  svdtools takes modifiedWriteValues and readAction of a register, and headerStructName, but does nothing with
#  them. The tools here don't look at size, access and resetValue of a cluster
KEYS_OF = {
    'peripheral': 'name description groupName baseAddress addressBlock addressBlocks derivedFrom interrupts '
                  'registers displayName version',
    'register': 'name description alternateGroup alternateRegister addressOffset size access resetValue '
                'resetMask fields derivedFrom displayName writeConstraint dim dimIncrement dimIndex',
    'field': 'name description bitOffset bitWidth access derivedFrom modifiedWriteValues readAction writeConstraint '
             'dim dimIncrement dimIndex',
    'cluster': 'name description addressOffset registers derivedFrom dim dimIncrement dimIndex',
    'interrupt': 'name description value',
    'device': 'vendor vendorID name series version description licenseText cpu addressUnitBits width size '
              'access resetValue resetMask'}
KEYS_OF = {k: set(v.split()) for k, v in KEYS_OF.items()}
COMMANDS = {'_svd', '_include', '_add', '_modify', '_delete', '_clusters', '_interrupts', '_registers',
            '_peripherals', '_replace_enum', '_copy', '_derive', '_rebase', '_strip', '_strip_end', '_prefix',
            '_suffix', '_read', '_write', '_array', '_cluster', '_merge', '_split', '_clear_fields', '_write_constraint'}


def header(path, chips):
    """The comment that every file made by hand begins with: key -> text"""
    out, key = {}, None
    with open(path, encoding='utf-8') as f:
        for l in f:
            if not l.startswith('#'):
                break
            m = re.match(r'#\s*(source|status|owner|devices):\s*(.*)', l)
            if m:
                key = m[1]
                out[key] = m[2].strip()
            elif key:
                out[key] = f'{out[key]} {l[1:].strip()}'.strip()
    try:
        good = all(out.get(k) for k in KEYS) and re.fullmatch(STATUS, out['status'])
        if good and out['status'] != 'unverified':
            day = datetime.date.fromisoformat(out['status'][-10:])
            good = day <= datetime.date.today() + datetime.timedelta(1) and \
                out['status'][9:-11].lower() in chips(out)
    except ValueError:
        good = False
    if not good:
        raise Failed(f'{path}: the header needs source, status (unverified or '
                     f'verified-CHIP-YYYY-MM-DD, of a chip that the file is for) and owner')
    return out


def generated(path):
    """Whether an import made this file"""
    with open(path, encoding='utf-8') as f:
        return any(l.startswith('# Made by tools/') for l in f.readlines()[:2])


def run(command):
    try:
        r = subprocess.run(command, capture_output=True, text=True)
    except FileNotFoundError:
        raise Failed(f'{command[0]} is not installed') from None
    if r.returncode or re.search(r'\b(ERROR|WARN)\b', r.stderr):
        raise Failed(f'{" ".join(command)}\n{r.stdout}{r.stderr}'.rstrip())
    return r


def svdtools_patch(path):
    with tempfile.TemporaryDirectory() as t:
        run(['svdtools', 'patch', path, f'{t}/out.svd'])
        return fragments.read(f'{t}/out.svd')


def load(path):
    with open(path, encoding='utf-8') as f:
        return yaml.load(f, getattr(yaml, 'CSafeLoader', yaml.SafeLoader))


def ignored(x, where=''):
    """Values whose name begins with _: svdtools leaves them out and says nothing"""
    for k, v in x.items() if isinstance(x, dict) else ():
        if str(k)[0] == '_' and isinstance(v, list) and v and isinstance(v[0], int):
            yield f'{where}{k}'
        yield from ignored(v, f'{where}{k}.')


def unknown(x, kind='device', where=''):
    """Keys that svdtools doesn't know, in a file for a device or a part of one"""
    def new(y, kind, where):
        #  An element of _add or _modify
        for k, v in y.items():
            if k not in KEYS_OF[kind]:
                yield f'{where}{k}'
            elif k in ('registers', 'fields', 'interrupts'):
                for n, z in v.items():
                    yield from new(z, k[:-1], f'{where}{n}.')
    below = {'device': 'peripheral', 'peripheral': 'register', 'cluster': 'register', 'register': 'field'}
    for k, v in x.items() if isinstance(x, dict) else ():
        if k in ('_add', '_modify'):
            for n, y in v.items():
                if n in ('_clusters', '_interrupts', '_registers', '_peripherals'):
                    for m, z in y.items():
                        yield from new(z, n[1:-1], f'{where}{m}.')
                elif isinstance(y, dict) and n != 'cpu':
                    yield from new(y, below[kind], f'{where}{n}.')
                elif kind != 'device' or n not in KEYS_OF['device']:
                    yield f'{where}{n}'
        elif k == '_clusters':
            for n, y in v.items():
                yield from unknown(y, 'cluster', f'{where}{n}.')
        elif str(k)[0] == '_' and k not in COMMANDS:
            yield f'{where}{k}'
        elif str(k)[0] != '_' and kind in below:
            yield from unknown(v, below[kind], f'{where}{k}.')


def matches(have, pattern):
    """Names that a pattern of svdtools stands for: "PORT*,PINA" """
    return [n for p in str(pattern).split(',') for n in fnmatch.filter(have, p.strip())]


def texts(x):
    """An element without the spaces between those in it"""
    return None if x is None else [(c.tag, c.text) for c in x]


class Family:
    def __init__(self, path):
        self.path, self.name = path, os.path.basename(path)
        self.devices, self.memories, self.patches = {}, {}, {}
        for kind in ('devices', 'additions'):
            for f in sorted(glob.glob(f'{path}/{kind}/*.yaml')):
                dev = os.path.basename(f)[:-5]
                if dev in self.devices:
                    raise Failed(f'{dev} is in devices/ and additions/')
                self.devices[dev] = f
        for f in ('memories.yaml', 'memories-additions.yaml'):
            more = load(f'{path}/{f}') if os.path.exists(f'{path}/{f}') else {}
            if more.keys() & self.memories.keys():
                raise Failed(f'{path}/{f}: {" ".join(more.keys() & self.memories.keys())} is in memories.yaml')
            self.memories.update(more)
        if self.memories and self.memories.keys() != self.devices.keys():
            raise Failed(f'{self.name}: memories without device, or device without memories: '
                         f'{" ".join(sorted(self.memories.keys() ^ self.devices.keys()))}')
        for p in sorted(glob.glob(f'{path}/patches/*.yaml')):
            for pattern in header(p, self.named).get('devices', '').split() or ['']:
                hit = fnmatch.filter(self.devices, pattern)
                if not hit:
                    raise Failed(f'{p}: no device {pattern!r}')
                for d in hit:
                    self.patches.setdefault(d, []).append(p)

    def named(self, header):
        """The chips that a patch names"""
        return {d for x in header.get('devices', '').split() for d in fnmatch.filter(self.devices, x)}

    def vendor(self, dev):
        """The SVD without the patches"""
        root = svdtools_patch(self.devices[dev])
        if dev in self.memories:
            root.append(fragments.extensions(self.memories[dev]))
        return root

    def device(self, dev):
        root = self.vendor(dev)
        if dev not in self.patches:
            return root
        #  svdtools leaves out <vendorExtensions>
        more = root.find('vendorExtensions')
        for p in self.patches[dev]:
            before, cpu = fragments.peripherals(root), root.find('cpu')
            self.deleted(p, before)
            self.modified(p, before)
            with tempfile.TemporaryDirectory() as t:
                fragments.write(f'{t}/in.svd', root)
                with open(f'{t}/patch.yaml', 'w', encoding='utf-8') as f:
                    f.write(f'_svd: in.svd\n_include: [{p}]\n')
                root = svdtools_patch(f'{t}/patch.yaml')
            if fragments.peripherals(root) == before and texts(root.find('cpu')) == texts(cpu):
                raise Failed(f'{p}: changes nothing in {dev}')
        if more is not None:
            root.append(more)
        return root

    def deleted(self, path, before):
        """svdtools says nothing if something to delete is not there"""
        def gone(spec, have, where):
            #  have: kind of thing -> names. Without a kind, any of them
            if not isinstance(spec, dict):
                spec = {None: spec}
            for kind, names in spec.items():
                mine = have.get(kind, ()) if kind else [n for v in have.values() for n in v]
                for n in [names] if isinstance(names, str) else names or ():
                    for one in str(n).split(','):
                        if not matches(mine, one):
                            raise Failed(f'{path}: no {where}{one} to delete')

        def parts(x, registers, where, interrupts=()):
            """x: what to do, registers: name -> register or cluster, of all that x is for"""
            single = [(n, r) for n, r in registers if not r.get('cluster')]
            clusters = [(n, r) for n, r in registers if r.get('cluster')]
            gone(x.get('_delete'), {'_registers': [n for n, _ in single], '_clusters': [n for n, _ in clusters],
                                    '_interrupts': interrupts}, where)
            for k, y in x.items():
                if k[0] != '_' and isinstance(y, dict):
                    gone(y.get('_delete'), {'_fields': [f for n, r in single if matches([n], k)
                                                        for f in r['fields']]}, f'{where}{k}.')
            for k, y in x.get('_clusters', {}).items():
                parts(y, [i for n, c in clusters if matches([n], k) for i in c['registers'].items()], f'{where}{k}.')

        x = load(path) or {}
        gone(x.get('_delete'), {'_peripherals': before}, '')
        for k, y in x.items():
            if k[0] != '_' and isinstance(y, dict):
                mine = [before[p] for p in matches(before, k)]
                parts(y, [i for p in mine for i in (before[p['derivedFrom']] if p['derivedFrom'] else p)[
                    'registers'].items()], f'{k}.', [i for p in mine for i in p['interrupts']])

    def modified(self, path, before):
        """svdtools says nothing either if a peripheral or an interrupt to modify is not there"""
        def interrupts(names, pers, where):
            for n in names or ():
                if not any(n in p['interrupts'] for p in pers):
                    raise Failed(f'{path}: no interrupt {where}{n} to modify')

        x = load(path) or {}
        what = dict(x.get('_modify') or {})
        what.update(what.pop('_peripherals', None) or {})
        have = [*before, *(x.get('_copy') or {})]
        for k, y in what.items():
            if k not in KEYS_OF['device']:
                for one in k.split(','):
                    if not matches(have, one):
                        raise Failed(f'{path}: no {one} to modify')
                interrupts((y or {}).get('interrupts'), [before[p] for p in matches(before, k)], f'{k}.')
        for k, y in x.items():
            if k[0] != '_' and isinstance(y, dict):
                interrupts((y.get('_modify') or {}).get('_interrupts'), [before[p] for p in matches(before, k)], f'{k}.')

    def users(self):
        """Fragment -> the devices that include it"""
        out = {f: set() for f in sorted(glob.glob(f'{self.path}/peripherals/*/*'))}
        for d, f in self.devices.items():
            for p in load(f).values():
                for i in p.get('_include', ()) if isinstance(p, dict) else ():
                    out.setdefault(os.path.normpath(f'{os.path.dirname(f)}/{i}'), set()).add(d)
        return out


def families():
    return [Family(os.path.dirname(f)) for f in sorted(glob.glob(f'{ROOT}/*/device.svd'))]


def build(names, directory):
    os.makedirs(directory, exist_ok=True)
    todo = [(f, d) for f in families() for d in f.devices if not names or d in names]
    left = set(names) - {d for _, d in todo}
    if left:
        raise Failed(f'no device {" ".join(sorted(left))}')

    def one(x):
        fragments.write(f'{directory}/{x[1]}.svd', x[0].device(x[1]))
        return f'{directory}/{x[1]}.svd'
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return list(pool.map(one, todo))


def elements(things, offset='addressOffset'):
    """Registers, clusters or fields as a dict, with every element of an array"""
    out = {}
    for n, x in things.items():
        if not x.get('dim'):
            out[n] = x
            continue
        step, index = x['dimIncrement'], x['dimIndex'] or f'0-{x["dim"] - 1}'
        if re.fullmatch(r'\d+-\d+', index):
            first, last = map(int, index.split('-'))
            index = ','.join(map(str, range(first, last + 1)))
        names = [n.replace('[%s]', i).replace('%s', i) for i in index.split(',')]
        if len(names) != x['dim'] or len(set(names)) != len(names):
            raise Failed(f'{n}: dim is {x["dim"]}, dimIndex {index}')
        for i, name in enumerate(names):
            if name in out or name in things:
                raise Failed(f'{n}: there is a {name} too')
            out[name] = {**x, 'dim': None, offset: x[offset] + i * step}
            if x.get('alternateRegister'):
                number = index.split(',')[i]
                out[name]['alternateRegister'] = x['alternateRegister'].replace('[%s]', number).replace('%s', number)
    return out


def inside(name, cluster):
    """The registers of a cluster, also those of clusters in it, with their place in the peripheral"""
    out, mine = {}, elements(cluster['registers'])
    for n, r in mine.items():
        r = {**r, 'addressOffset': cluster['addressOffset'] + r['addressOffset']}
        if r.get('cluster'):
            out.update(inside(f'{name}.{n}', r))
        else:
            other = r['alternateRegister']
            out[f'{name}.{n}'] = {**r, 'alternateRegister': f'{name}.{other}' if other in mine else other}
    return out


def plausible(path, rules, used):
    """What the schema can't say: fields inside their register and not over another"""
    out, root = [], fragments.read(path)

    def tree(x, where):
        where += [x.findtext('name')] if x.find('name') is not None else []
        if x.get('derivedFrom') and x.tag != 'peripheral':
            out.append(f'{".".join(where)}: {x.tag} derived from {x.get("derivedFrom")}, only a peripheral can be')
        names = collections.Counter((c.tag, c.findtext('name')) for c in x if c.find('name') is not None)
        out.extend(f'{".".join(where)}: {tag} {n} is there twice' for (tag, n), i in names.items() if i > 1)
        for c in x:
            tree(c, where[:])
    for x in root.iter('peripheral'):
        tree(x, [])
    pers = fragments.peripherals(root)
    out += owners.check(pers, rules, used)
    #  Two names for one interrupt are fine (TCA0_OVF, TCA0_LUNF), but not one name for two
    numbers, first = {}, {}
    for p, x in pers.items():
        for n, i in x['interrupts'].items():
            if numbers.setdefault(n, i['value']) != i['value']:
                out.append(f'interrupt {n} is {numbers[n]} and {i["value"]}')
            other, name = first.setdefault(i['value'], (p, n))
            if other != p and name != n:            # Peripherals may share one
                out.append(f'interrupt {i["value"]} is {name} of {other} and {n} of {p}')
        if x['derivedFrom']:
            if x['derivedFrom'] not in pers:
                out.append(f'{p} is derived from nothing')
            continue
        #  Two clusters that begin at the same address are two views of it (TCA0.SINGLE, TCA0.SPLIT). All others,
        #  and the elements of an array, must not lie over each other
        plain, views = {}, []
        things = elements(x['registers'])
        starts = [c['addressOffset'] for c in things.values() if c.get('cluster') and c['dimIncrement'] is None]
        for n, c in things.items():
            if not c.get('cluster'):
                plain[n] = c
                continue
            if c['dimIncrement'] is None and starts.count(c['addressOffset']) > 1:
                views.append((c['addressOffset'], inside(n, c)))
            else:
                plain.update(inside(n, c))
        together = [{**plain, **v} for _, v in views] + [{**v, **w} for i, (a, v) in enumerate(views)
                                                         for b, w in views[:i] if a != b]
        for registers in together or [plain]:
            taken = {}
            for n, r in registers.items():
                where, size = f'{p}.{n}', r['size'] // 8
                if r['addressOffset'] + size > sum(x['block'] or (0, 0)):
                    out.append(f'{where} is outside of the address block')
                if (r['resetValue'] or 0) >> r['size']:
                    out.append(f'{where}: the reset value is too large')
                if r['alternateRegister'] and r['alternateRegister'] not in registers:
                    out.append(f'{where}: there is no {r["alternateRegister"]}')
                for m in sorted({m for a in range(r['addressOffset'], r['addressOffset'] + size)
                                 for m in taken.get(a, ())}):
                    other = registers[m]['alternateRegister']
                    if r['alternateRegister'] not in (m, other or m) and other != n and \
                            not (r['alternateGroup'] or registers[m]['alternateGroup']):
                        out.append(f'{where} is over {m} without alternateRegister or alternateGroup')
                for a in range(r['addressOffset'], r['addressOffset'] + size):
                    taken.setdefault(a, []).append(n)
                used = 0
                for f, y in elements(r['fields'], 'bitOffset').items():
                    if r['access'] in ('read-only', 'write-only') and y['access'] not in (None, r['access']):
                        out.append(f'{where}.{f} is {y["access"]}, but the register {r["access"]}')
                    mask = (1 << y['bitWidth']) - 1 << y['bitOffset']
                    if mask >> r['size']:
                        out.append(f'{where}.{f} is outside of the register')
                    if used & mask:
                        out.append(f'{where}.{f} is over another field')
                    used |= mask
                    for v, (value, _) in (i for u in ('values', '_read', '_write') for i in y[u].items()):
                        if value > 0 and value >> y['bitWidth']:
                            out.append(f'{where}.{f}: value {v} is too large')
    #  regs, io and RAM follow each other, and there is flash at 0
    spaces = {}
    for m in root.iter('memory'):
        spaces.setdefault(m.get('type'), []).append((int(m.get('start'), 0), int(m.get('size'), 0), m.get('external')))
    data = sorted(m for t in ('regs', 'io', 'ram') for m in spaces.get(t, ()))
    for (a, size, _), (b, _, _) in zip(data, data[1:]):
        if a + size != b and not (a + size < b and size and 'AVR8X' in root.findtext('description')):
            out.append(f'data space: {a:#x} with {size:#x} bytes, and then {b:#x}')
    if spaces and min((m[0] for m in spaces.get('flash', ())), default=1):
        out.append('no flash at 0')
    return [f'{os.path.basename(path)}: {x}' for x in dict.fromkeys(out)]


def check(directory):
    bad = []
    for f in families():
        for d, p in f.devices.items():
            if '/additions/' in p:
                header(p, lambda _, d=d: {d})
        for p, used in f.users().items():
            if not used:
                bad.append(f'{os.path.relpath(p, ROOT)}: no device has it')
            elif not generated(p):
                header(p, lambda _, used=used: used)
        for d, _, files in os.walk(f.path):
            for n in files:
                if n == 'interrupts.yaml' and d == f.path:
                    continue
                if n.endswith('.yaml'):
                    y, kind = load(f'{d}/{n}'), 'peripheral' if '/peripherals/' in f'{d}/' else 'device'
                    bad += [f'{d}/{n}: svdtools ignores {x}' for x in ignored(y)]
                    bad += [f'{d}/{n}: svdtools does not know {x}' for x in
                            (unknown(y, kind) if not n.startswith('memories') else ())]
                elif not n.endswith(('.svd', '.json', '.txt')) and n != 'LICENSE':
                    bad.append(f'{d}/{n}: what is this?')
    paths = build([], directory)
    try:
        r = subprocess.run(['xmllint', '--noout', '--schema', f'{ROOT}/schema/CMSIS-SVD.xsd', *paths],
                           capture_output=True, text=True)
    except FileNotFoundError:
        raise Failed('xmllint is not installed') from None
    if r.returncode:
        bad += [l for l in r.stderr.split('\n') if l and not l.endswith(' validates')]

    tables, used = [], set()
    for f in families():
        try:
            tables.append((f, owners.table(f.path)))
        except ValueError as e:
            raise Failed(str(e)) from None
    rules = {d: mine for f, mine in tables for d in f.devices}

    def one(path):
        try:
            run(['svdtools', 'convert', path, path[:-4] + '.json', '--expand'])
            return plausible(path, rules[os.path.basename(path)[:-4]], used)
        except Failed as e:
            return [f'{os.path.basename(path)}: {e}']
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        for out in pool.map(one, paths):
            bad += out
    for _, mine in tables:
        bad += owners.unused(mine, used)
    if bad:
        raise Failed('\n'.join(bad))
    print(f'{len(paths)} devices are good')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('build', 'check', 'list'))
    parser.add_argument('device', nargs='*')
    parser.add_argument('-o', default=f'{ROOT}/build/svd', metavar='DIR')
    a = parser.parse_args()
    if a.device and a.command != 'build':
        parser.error(f'{a.command} is for all devices')
    try:
        if a.command == 'build':
            print(f'{len(build(a.device, a.o))} files in {a.o}')
        elif a.command == 'check':
            with tempfile.TemporaryDirectory() as t:
                check(t)
        else:
            for f in families():
                for d, p in f.devices.items():
                    print(f'{d:16} {os.path.relpath(p, ROOT)}')
    except (Failed, fragments.SvdError, yaml.YAMLError) as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main()
