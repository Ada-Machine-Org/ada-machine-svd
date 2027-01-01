# SPDX-License-Identifier: Apache-2.0
"""Take complete SVDs apart into fragments for svdtools, each part once.

    FAMILY/device.svd                       the head that all devices share
    FAMILY/devices/DEVICE.yaml              one chip: peripherals, addresses, fragments
    FAMILY/peripherals/MODULE/NAME.yaml     registers, or interrupts, that always occur together
    FAMILY/memories.yaml                    what SVD has no place for, if there is anything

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

HEADER = '# SPDX-License-Identifier: {}\n# Made by tools/{}. Do not edit: corrections go into patches/.\n'
XSI = '{http://www.w3.org/2001/XMLSchema-instance}'
ACTIONS = 'modifiedWriteValues', 'readAction'
DIMS = 'dim', 'dimIncrement', 'dimIndex'
#  Every element that is kept, or is not needed: displayName is for a debugger, and the name of
#  enumeratedValues only for derivedFrom. What is not here must not get lost without a word
ELEMENTS = {
    'device': 'vendor vendorID name series version description licenseText cpu addressUnitBits width size access '
              'resetValue resetMask peripherals vendorExtensions',
    'peripheral': 'name description groupName baseAddress addressBlock interrupt registers',
    'addressBlock': 'offset size usage',
    'interrupt': 'name description value',
    'registers': 'register cluster',
    'cluster': 'name description addressOffset register cluster dim dimIncrement dimIndex',
    'register': 'name displayName description alternateGroup alternateRegister addressOffset size access resetValue '
                'resetMask fields modifiedWriteValues readAction writeConstraint dim dimIncrement dimIndex',
    'fields': 'field',
    'field': 'name description bitOffset bitWidth bitRange access modifiedWriteValues readAction writeConstraint '
             'enumeratedValues dim dimIncrement dimIndex',
    'writeConstraint': 'range',
    'range': 'minimum maximum',
    'enumeratedValues': 'name usage enumeratedValue',
    'enumeratedValue': 'name description value isDefault'}
ELEMENTS = {k: set(v.split()) for k, v in ELEMENTS.items()}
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


def plain(e):
    """An element as something to compare"""
    return None if e is None else (e.tag, e.text, sorted(map(plain, e)))


def number(text):
    return int(text, 0)


def bits(field):
    """(highest, lowest) bit"""
    if field.find('bitRange') is not None:
        return tuple(map(int, re.findall(r'\d+', field.findtext('bitRange'))))
    low = number(field.findtext('bitOffset'))
    return low + number(field.findtext('bitWidth') or '1') - 1, low


def dims(x):
    """What makes an array of a register, a cluster or a field"""
    return {k: x.findtext(k) and (number(x.findtext(k)) if k != 'dimIndex' else x.findtext(k)) for k in DIMS}


def constraint(x):
    """[lowest, highest] value that may be written"""
    r = x.find('writeConstraint/range')
    return None if r is None else [number(r.findtext('minimum')), number(r.findtext('maximum'))]


def values(f, usage):
    """name -> [value, description]. The value for all others is -1, as in svdtools"""
    return {x.findtext('name'): [-1 if x.findtext('isDefault') == 'true' else number(x.findtext('value')),
                                 x.findtext('description') or '']
            for v in f.findall('enumeratedValues') if (v.findtext('usage') or 'read-write') == usage
            for x in v.iter('enumeratedValue')}


def register(r, root):
    """What a register says, with what it inherits from the device"""
    def actions(x):
        return {k: x.findtext(k) for k in ACTIONS}
    fields = {}
    for f in r.iter('field'):
        high, low = bits(f)
        fields[f.findtext('name')] = {
            'description': f.findtext('description'), 'bitOffset': low, 'bitWidth': high - low + 1,
            'access': f.findtext('access'), **actions(f), **dims(f), 'writeConstraint': constraint(f),
            'values': values(f, 'read-write'), '_read': values(f, 'read'), '_write': values(f, 'write')}
    return {'description': r.findtext('description'),
            'alternateGroup': r.findtext('alternateGroup'), 'alternateRegister': r.findtext('alternateRegister'),
            'addressOffset': number(r.findtext('addressOffset')),
            'size': number(r.findtext('size') or root.findtext('size')),
            'access': r.findtext('access') or root.findtext('access'),
            **{k: number(r.findtext(k)) if r.findtext(k) else None for k in ('resetValue', 'resetMask')}, **actions(r),
            **dims(r), 'writeConstraint': constraint(r), 'fields': fields}


def interrupts(p):
    return {i.findtext('name'): {'description': i.findtext('description'),
                                 'value': number(i.findtext('value'))} for i in p.findall('interrupt')}


def complete(root):
    """Fail if there is something that the fragments don't have"""
    def fail(x, what):
        raise SvdError(f'{x.tag} {x.findtext("name")}: {what}')
    for x in root.iter():
        lost = [c.tag for c in x if c.tag not in ELEMENTS[x.tag]] if x.tag in ELEMENTS else []
        if lost:
            fail(x, f'the fragments have no {", ".join(lost)}')
        if x.get('derivedFrom') and (x.tag != 'peripheral' or x.find('registers') is not None):
            fail(x, 'only a peripheral can be derived from another one, and without registers of its own')
        if len(x.findall('addressBlock')) > 1 or (x.findtext('addressBlock/usage') or 'registers') != 'registers':
            fail(x, 'only one address block, for registers')
        usages = [v.findtext('usage') or 'read-write' for v in x.findall('enumeratedValues')]
        if usages not in ([], ['read-write'], ['read'], ['write'], ['read', 'write'], ['write', 'read']):
            fail(x, 'only one list of values for reading and one for writing')
        #  The same thing twice is fine
        for tag in ('interrupt', 'field', 'enumeratedValue'):
            seen = {}
            for c in x.findall(tag):
                if seen.setdefault(c.findtext('name'), plain(c)) != plain(c):
                    fail(x, f'{tag} {c.findtext("name")} is there twice')


def parts_of(x, where, root):
    """The registers and clusters in a peripheral or a cluster, which has the same again in "registers\""""
    out = {}
    for c in x if x is not None else ():
        if c.tag == 'cluster':
            part = {'cluster': True, 'description': c.findtext('description'),
                    'addressOffset': number(c.findtext('addressOffset')), **dims(c),
                    'registers': parts_of(c, f'{where}.{c.findtext("name")}', root)}
        elif c.tag == 'register':
            part = register(c, root)
        else:
            continue
        if c.findtext('name') in out:
            raise SvdError(f'{where}.{c.findtext("name")} twice')
        out[c.findtext('name')] = part
    return out


def peripherals(root):
    """name -> everything about it. "registers" is None if it is derived, and empty if there are none"""
    out = {}
    for p in root.iter('peripheral'):
        name = p.findtext('name')
        if name in out:
            raise SvdError(f'peripheral {name} twice')
        block = p.find('addressBlock')
        out[name] = {'description': p.findtext('description'), 'groupName': p.findtext('groupName'),
                     'derivedFrom': p.get('derivedFrom'), 'baseAddress': number(p.findtext('baseAddress')),
                     'block': None if block is None else (number(block.findtext('offset')),
                                                          number(block.findtext('size'))),
                     'interrupts': interrupts(p),
                     'registers': None if p.get('derivedFrom') else parts_of(p.find('registers'), name, root)}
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


def array(x):
    return {'dim': x['dim'], 'dimIncrement': None if x['dimIncrement'] is None else hex(x['dimIncrement']),
            'dimIndex': x['dimIndex'] and f'"{x["dimIndex"]}"'}


def head(r, size):
    return {**array(r), 'description': text(r['description']), 'alternateGroup': text(r['alternateGroup']),
            'alternateRegister': r['alternateRegister'], 'addressOffset': hex(r['addressOffset']),
            'size': None if r['size'] == size else r['size'],
            'access': None if r['access'] == 'read-write' else r['access'],
            **{k: None if r[k] is None else hex(r[k]) for k in ('resetValue', 'resetMask')},
            **{k: r[k] for k in (*ACTIONS, 'writeConstraint')}}


def add_register(name, r, pad, size):
    if not r['fields']:
        return [f'{pad}{name}: {flow(head(r, size))}']
    out = [f'{pad}{name}:'] + [f'{pad}  {k}: {v}' for k, v in head(r, size).items() if v is not None]
    out.append(f'{pad}  fields:')
    for n, f in r['fields'].items():
        out.append(f'{pad}    {n}: ' + flow({**array(f), 'description': text(f['description']), 'bitOffset': f['bitOffset'],
                                             'bitWidth': f['bitWidth'], 'access': f['access'],
                                             **{k: f[k] for k in (*ACTIONS, 'writeConstraint')}}))
    return out


def spec(names):
    """Key that stands for these names, where svdtools looks for them: the brackets of an array are no pattern"""
    key = ','.join(n.replace('[%s]', '[[]%s]') for n in names)
    return f'"{key}"' if ',' in key or '[' in key else key


def add_values(registers, pad):
    """The lists of values. Registers with the same lists share them"""
    out, same = [], collections.OrderedDict()
    for n, r in registers.items():
        v = {k: {u: f[u] for u in ('values', '_read', '_write') if f[u]} for k, f in r['fields'].items()
             if f['values'] or f['_read'] or f['_write']}
        if v:
            same.setdefault(str(v), (v, []))[1].append(n)
    for lists, names in same.values():
        key = spec(names)
        #  Without the question mark, YAML takes no key with more than 1024 characters
        out += [f'{pad}{key}:'] if len(key) < 1000 else [f'{pad}? {key}', f'{pad}:']
        for n, values in lists.items():
            out.append(f'{pad}  {spec([n])}:')
            for usage, one in values.items():
                more = '' if usage == 'values' else '  '
                out += [f'{pad}    {usage}:'] if more else []
                out += [f'{pad}    {more}{scalar(k)}: [{x}, {scalar(d)}]' for k, (x, d) in one.items()]
    return out


def sorts(parts):
    """The registers and the clusters of parts"""
    return [{n: x for n, x in parts.items() if bool(x.get('cluster')) == kind} for kind in (False, True)]


def add_parts(parts, irqs, size, pad=''):
    """The lines that add registers, clusters and interrupts to a peripheral. size: what most registers have"""
    registers, clusters = sorts(parts)
    out = [f'{pad}_add:']
    if irqs:
        out.append(f'{pad}  _interrupts:')
        out += [f'{pad}    {n}: ' + flow({'description': text(i['description']), 'value': i['value']})
                for n, i in irqs.items()]
    if clusters:
        out.append(f'{pad}  _clusters:')
        for n, c in clusters.items():
            out += [f'{pad}    {n}:', f'{pad}      description: {text(c["description"])}',
                    f'{pad}      addressOffset: {c["addressOffset"]:#x}',
                    *(f'{pad}      {k}: {v}' for k, v in array(c).items() if v), f'{pad}      registers:']
            for m, r in sorts(c['registers'])[0].items():
                out += add_register(m, r, pad + ' ' * 8, size)
    for n, r in registers.items():
        out += add_register(n, r, pad + '  ', size)
    out += add_values(registers, pad)
    #  svdtools adds the clusters in a cluster only when it is there
    below = {n: sorts(c['registers']) for n, c in clusters.items()}
    lists = [(n, add_values(r, pad + '    ') + (add_parts(c, {}, size, pad + '    ') if c else []))
             for n, (r, c) in below.items()]
    if any(v for _, v in lists):
        out.append(f'{pad}_clusters:')
        for n, v in lists:
            if v:
                out += [f'{pad}  {spec([n])}:'] + v
    return out


def device_yaml(root, common, pers, includes):
    """The file of a device. common: device.svd, includes: peripheral -> fragments"""
    out = ['_svd: ../device.svd', '_modify:']
    for tag in ('name', 'series', 'version', 'description'):
        v = root.findtext(tag)
        if v:
            out.append(f'  {tag}: ' + (f'"{v}"' if tag == 'version' else scalar(v)))
    cpu, same = ({x.tag: x.text for x in r.find('cpu')} for r in (root, common))
    if cpu != same:
        out.append('  cpu: ' + flow({k: v if v in ('true', 'false') or v.isdigit() else scalar(v) for k, v in cpu.items()}))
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
    return '\n'.join(out) + '\n'


#  Taking apart

def split(devices, common, licence, tool):
    """devices: name -> complete SVD, common: device.svd. Returns the files: path -> contents"""
    use = collections.defaultdict(collections.OrderedDict)      # module -> part -> its peripherals
    content, all_ = {}, {}
    top, size = HEADER.format(licence, tool), number(common.findtext('size'))
    for dev, root in devices.items():
        complete(root)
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
            name = next(iter(regs), 'interrupts').replace('[%s]', '').lower()
            name = f'{name}-{users[0][0]}' if name in taken else name
            if name in taken:
                name = f'{name}-{users[0][1].lower()}'
            if name in taken:
                raise SvdError(f'{module}/{name} twice')
            taken.add(name)
            path = f'peripherals/{module.lower()}/{name}.yaml'
            files[path] = top + '\n'.join(add_parts(regs, irqs, size)) + '\n'
            for u in users:
                where[u].append(path)
    for dev, pers in all_.items():
        files[f'devices/{dev}.yaml'] = top + device_yaml(
            devices[dev], common, pers, {n: where[dev, n] for n in pers})
    if any(r.find('.//memory') is not None for r in devices.values()):
        files['memories.yaml'] = top + ''.join(memories(d, r) for d, r in devices.items())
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
