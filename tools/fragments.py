# SPDX-License-Identifier: Apache-2.0
"""Take complete SVDs apart into fragments for svdtools, each part once.

    FAMILY/device.svd                       the head that all devices share
    FAMILY/devices/DEVICE.yaml              one chip: peripherals, addresses, fragments
    FAMILY/peripherals/MODULE/NAME.yaml     registers, or interrupts, that always occur together
    FAMILY/memories.yaml                    what SVD has no place for

"svdtools patch FAMILY/devices/DEVICE.yaml OUT.svd" puts a chip together again.

The registers of a peripheral differ from chip to chip, but most of them are the
same everywhere. Two registers go into the same fragment if exactly the same
peripherals have both. So no register is there twice in a module, which is the
groupName of a peripheral. Interrupts have fragments of their own: other chips with the
same registers have other numbers.

A fragment is called after its first register. If there is one of that name with
other contents, the first chip that uses it is added: ucsrc-attiny2313.yaml.
"""
import collections
import copy
import re
import xml.etree.ElementTree as ET

SPDX = '# SPDX-License-Identifier: Apache-2.0\n'
MADE = '# Made by tools/import_avr.py. Do not edit: corrections go into patches/.\n'
XSI = '{http://www.w3.org/2001/XMLSchema-instance}'
#  Fewer interrupts than this, and those of a derived peripheral, are written in the device
SHARED_INTERRUPTS = 2


class SvdError(Exception):
    pass


#  XML

def read(path):
    root = ET.parse(path).getroot()
    for x in root.iter():
        x.tail = None
        if x.text is not None and not x.text.strip():
            x.text = None
    return root


def write(path, root):
    root = copy.deepcopy(root)
    ET.register_namespace('xs', XSI[1:-1])
    ET.indent(root, ' ')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding='unicode') + '\n')


def number(text):
    return int(text, 0)


def bits(field):
    """(highest, lowest) bit"""
    if field.find('bitRange') is not None:
        return tuple(map(int, re.findall(r'\d+', field.findtext('bitRange'))))
    low = number(field.findtext('bitOffset'))
    return low + number(field.findtext('bitWidth') or '1') - 1, low


def register(r, root):
    """What a register says, with what it inherits from the device"""
    fields = {}
    for f in r.iter('field'):
        high, low = bits(f)
        v = f.find('enumeratedValues')
        fields[f.findtext('name')] = {
            'description': f.findtext('description'), 'bitOffset': low, 'bitWidth': high - low + 1,
            'access': f.findtext('access'),
            'values': {x.findtext('name'): [number(x.findtext('value')), x.findtext('description') or '']
                       for x in v.iter('enumeratedValue')} if v is not None else {}}
    return {'description': r.findtext('description'),
            'alternateRegister': r.findtext('alternateRegister'),
            'addressOffset': number(r.findtext('addressOffset')),
            'size': number(r.findtext('size') or root.findtext('size')),
            'access': r.findtext('access') or root.findtext('access'),
            'resetValue': number(r.findtext('resetValue')) if r.findtext('resetValue') else None,
            'fields': fields}


def interrupts(p):
    return {i.findtext('name'): {'description': i.findtext('description'),
                                 'value': number(i.findtext('value'))} for i in p.findall('interrupt')}


def peripherals(root):
    """name -> everything about it. "registers" is None if it is derived, and empty if there are none"""
    out = {}
    for p in root.iter('peripheral'):
        name = p.findtext('name')
        if name in out:
            raise SvdError(f'peripheral {name} twice')
        regs, parts = p.find('registers'), {}
        for x in regs if regs is not None else ():
            if x.tag == 'cluster':
                part = {'cluster': True, 'description': x.findtext('description'),
                        'addressOffset': number(x.findtext('addressOffset')),
                        'registers': {r.findtext('name'): register(r, root) for r in x.findall('register')}}
            else:
                part = register(x, root)
            if x.findtext('name') in parts:
                raise SvdError(f'{name}.{x.findtext("name")} twice')
            parts[x.findtext('name')] = part
        block = p.find('addressBlock')
        out[name] = {'description': p.findtext('description'), 'groupName': p.findtext('groupName'),
                     'derivedFrom': p.get('derivedFrom'), 'baseAddress': number(p.findtext('baseAddress')),
                     'block': None if block is None else (number(block.findtext('offset')),
                                                          number(block.findtext('size'))),
                     'interrupts': interrupts(p), 'registers': None if p.get('derivedFrom') else parts}
    return out


#  YAML in the notation of svdtools

def scalar(v):
    if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_/.-]*( [A-Za-z0-9_(][A-Za-z0-9_()/.-]*)*', v) and \
            v.lower() not in ('true', 'false', 'null', 'yes', 'no', 'on', 'off', 'y', 'n'):
        return v
    return '"' + v.replace('\\', '\\\\').replace('"', '\\"') + '"'


def flow(d):
    """{a: 1, b: text}; numbers of addresses are written as they are given"""
    return '{' + ', '.join(f'{k}: {v}' for k, v in d.items() if v is not None) + '}'


def text(v):
    return None if v is None else scalar(v)


def head(r):
    return {'description': text(r['description']), 'alternateRegister': r['alternateRegister'],
            'addressOffset': hex(r['addressOffset']),
            'size': None if r['size'] == 8 else r['size'],
            'access': None if r['access'] == 'read-write' else r['access'],
            'resetValue': None if r['resetValue'] is None else hex(r['resetValue'])}


def add_register(name, r, pad):
    if not r['fields']:
        return [f'{pad}{name}: {flow(head(r))}']
    out = [f'{pad}{name}:'] + [f'{pad}  {k}: {v}' for k, v in head(r).items() if v is not None]
    out.append(f'{pad}  fields:')
    for n, f in r['fields'].items():
        out.append(f'{pad}    {n}: ' + flow({'description': text(f['description']), 'bitOffset': f['bitOffset'],
                                             'bitWidth': f['bitWidth'], 'access': f['access']}))
    return out


def add_values(registers, pad):
    """The lists of values. Registers with the same lists share them"""
    out, same = [], collections.OrderedDict()
    for n, r in registers.items():
        v = {k: f['values'] for k, f in r['fields'].items() if f['values']}
        if v:
            same.setdefault(str(v), (v, []))[1].append(n)
    for lists, names in same.values():
        key = names[0] if len(names) == 1 else f'"{",".join(names)}"'
        out.append(f'{pad}{key}:')
        for n, values in lists.items():
            out.append(f'{pad}  {n}:')
            out += [f'{pad}    {scalar(k)}: [{x}, {scalar(d)}]' for k, (x, d) in values.items()]
    return out


def add_parts(parts, irqs=None, pad=''):
    """The lines that add registers, clusters and interrupts to a peripheral"""
    registers = {n: r for n, r in parts.items() if not r.get('cluster')}
    clusters = {n: c for n, c in parts.items() if c.get('cluster')}
    out = [f'{pad}_add:']
    if irqs:
        out.append(f'{pad}  _interrupts:')
        out += [f'{pad}    {n}: ' + flow({'description': text(i['description']), 'value': i['value']})
                for n, i in irqs.items()]
    if clusters:
        out.append(f'{pad}  _clusters:')
        for n, c in clusters.items():
            out += [f'{pad}    {n}:', f'{pad}      description: {text(c["description"])}',
                    f'{pad}      addressOffset: {c["addressOffset"]:#x}', f'{pad}      registers:']
            for m, r in c['registers'].items():
                out += add_register(m, r, pad + ' ' * 8)
    for n, r in registers.items():
        out += add_register(n, r, pad + '  ')
    out += add_values(registers, pad)
    lists = [(n, add_values(c['registers'], pad + '    ')) for n, c in clusters.items()]
    if any(v for _, v in lists):
        out.append(f'{pad}_clusters:')
        for n, v in lists:
            if v:
                out += [f'{pad}  {n}:'] + v
    return out


def device_yaml(root, pers, includes):
    """The file of a device. includes: peripheral -> fragments"""
    out = ['_svd: ../device.svd', '_modify:']
    for tag in ('name', 'series', 'version', 'description'):
        v = root.findtext(tag)
        out.append(f'  {tag}: ' + (f'"{v}"' if tag == 'version' else scalar(v)))
    out.append('_add:')
    for n, p in pers.items():
        few = p['interrupts'] if p['derivedFrom'] or len(p['interrupts']) < SHARED_INTERRUPTS else {}
        line = {'description': text(p['description']), 'groupName': p['groupName'], 'derivedFrom': p['derivedFrom'],
                'baseAddress': f'{p["baseAddress"]:#06x}'}
        if p['block']:
            line['addressBlock'] = flow({'offset': hex(p['block'][0]), 'size': hex(p['block'][1]), 'usage': 'registers'})
        if few:
            out += [f'  {n}:'] + [f'    {k}: {v}' for k, v in line.items() if v is not None] + ['    interrupts:']
            out += [f'      {i}: ' + flow({'description': text(x['description']), 'value': x['value']})
                    for i, x in few.items()]
        else:
            out.append(f'  {n}: {flow(line)}')
    for n in pers:
        if includes.get(n):
            out += [f'{n}:', '  _include:'] + [f'    - ../{f}' for f in includes[n]]
    return SPDX + MADE + '\n'.join(out) + '\n'


#  Taking apart

def split(devices):
    """devices: name -> complete SVD. Returns the files: path -> contents"""
    use = collections.defaultdict(collections.OrderedDict)      # module -> part -> its peripherals
    content, all_ = {}, {}
    for dev, root in devices.items():
        all_[dev] = peripherals(root)
        for n, p in all_[dev].items():
            if p['derivedFrom']:
                continue
            parts = [(r['addressOffset'], k, r) for k, r in p['registers'].items()]
            if len(p['interrupts']) >= SHARED_INTERRUPTS:
                parts.append((1 << 32, '_interrupts', p['interrupts']))
            for _, k, r in parts:
                key = k, repr(r)
                content[key] = r
                use[p['groupName']].setdefault(key, []).append((dev, n))
    files, where = {}, collections.defaultdict(list)
    for module, parts in use.items():
        together = collections.OrderedDict()
        for key, users in parts.items():
            together.setdefault((key[0] == '_interrupts', *users), []).append(key)
        taken = set()
        for (_, *users), keys in together.items():
            regs = {k: content[k, c] for k, c in keys if k != '_interrupts'}
            irqs = next((content[k, c] for k, c in keys if k == '_interrupts'), None)
            name = next(iter(regs), 'interrupts').lower()
            name = f'{name}-{users[0][0]}' if name in taken else name
            if name in taken:
                name = f'{name}-{users[0][1].lower()}'
            if name in taken:
                raise SvdError(f'{module}/{name} twice')
            taken.add(name)
            path = f'peripherals/{module.lower()}/{name}.yaml'
            files[path] = SPDX + MADE + '\n'.join(add_parts(regs, irqs)) + '\n'
            for u in users:
                where[u].append(path)
    for dev, pers in all_.items():
        files[f'devices/{dev}.yaml'] = device_yaml(
            devices[dev], pers, {n: where[dev, n] for n in pers})
    files['memories.yaml'] = SPDX + MADE + ''.join(memories(d, r) for d, r in devices.items())
    return files


#  Memories and signature: vendorExtensions in SVD, a table here

def memories(dev, root):
    out, spaces = f'{dev}:\n  signature: "{root.findtext(".//signature")}"\n', collections.OrderedDict()
    for m in root.iter('memory'):
        v = [m.get('type'), m.get('start'), m.get('size')] + (['external'] if m.get('external') else [])
        spaces.setdefault(m.get('space'), []).append(f'{m.get("name")}: [{", ".join(v)}]')
    return out + ''.join(f'  {s}: {{{", ".join(v)}}}\n' for s, v in spaces.items())


def extensions(entry):
    """The element for one entry of memories.yaml"""
    e = ET.Element('vendorExtensions')
    ms = ET.SubElement(e, 'memories')
    for space, segments in entry.items():
        if space != 'signature':
            for name, (kind, start, size, *more) in segments.items():
                if more not in ([], ['external']):
                    raise SvdError(f'{name}: what is {more}?')
                ET.SubElement(ms, 'memory', {'space': space, 'name': name, 'type': kind, 'start': hex(start),
                                             'size': hex(size), **({'external': 'true'} if more else {})})
    ET.SubElement(e, 'signature').text = entry['signature']
    return e
