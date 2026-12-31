# SPDX-License-Identifier: Apache-2.0
"""Convert a device file of Microchip (ATDF) for an ATmega or ATtiny into CMSIS-SVD.

What the two formats say differently, and what this does about it:

- Only the data space becomes peripherals. Fuses, lock bits and signature of the
  older chips are in address spaces of their own, which a program can't reach
  with a load or store.
- Registers of the older chips have absolute addresses. The base address of a
  peripheral is its lowest register there.
- ATtiny11, 12 and 15 have no RAM, and their files give the addresses of IN and
  OUT. A load needs 0x20 more: the registers of the CPU are first in the data
  space, as in all AVRs but the smallest ones (AVR8L), where I/O really is at 0.
- Instances of the same module are derived from the first one.
- A register that exists once for each mode of the peripheral (TCA) goes into
  the cluster of the mode: TCA0.SINGLE.CTRLA and TCA0.SPLIT.CTRLA.
- A field whose bits are not adjacent, or that is one part of a longer value,
  becomes one field for each run of bits, named after the bits of the value as in
  the data sheets: WDP2_0 and WDP3, WGM01_0 and WGM02.
- Fields that depend on the mode of the peripheral go into one register for each
  mode at the same address: USART.CTRLC and CTRLC_MSPI, SPI.INTFLAGS and
  INTFLAGS_BUFFERED. The mode after reset has the plain name.
- A register that overlaps another one says so with alternateRegister. SVD has
  alternateCluster for SINGLE and SPLIT of TCA, but svdtools can't write it: they
  overlap without a hint.
- Reserved bits and values are left out, and so is a field that is the whole
  register and has its name.
- "rw" of a register gives its access. "ocd-rw" doesn't: it says what the debugger
  may do. Without "rw" the register is read-write, and corrections are patches.
- The name of a value begins with a letter: V1_BIT for 1_BIT, MINUS_1_5_DBM for
  _1_5_DBM. If two values have the same name, the second one has its number added.
  If two names have the same value, only the first one is there. A list of values
  that doesn't fit into its field, or belongs to a field in several parts, is left
  out.
- RESET and interrupts that are reserved or not used are left out, and so are those of a peripheral that the
  chip doesn't have: USART2 and USART3 of the ATmega1281.
- An interrupt that names no peripheral belongs to the one in avr/interrupts.yaml. VIRTUAL has those of
  peripherals without registers here.
- Memories and signature have no place in SVD. They are vendorExtensions.
"""
import copy
import re
import xml.etree.ElementTree as ET

import owners
from fragments import number

#  The order that the schema wants in <device>
ORDER = ('vendor', 'vendorID', 'name', 'series', 'version', 'description', 'licenseText', 'cpu',
         'addressUnitBits', 'width', 'size', 'access')
#  The mode after reset, whose registers have the plain names
USUAL = ('NORMAL', 'DEFAULT')
ACCESS = {'R': 'read-only', 'W': 'write-only', 'RW': 'read-write'}


class AtdfError(Exception):
    pass


def text_of(caption):
    return ' '.join((caption or '').split())


def add(parent, tag, text=None, **attributes):
    e = ET.SubElement(parent, tag, attributes)
    if text is not None:
        e.text = str(text)
    return e


def runs(mask):
    """The runs of adjacent bits in mask: (lowest bit, highest bit), low ones first"""
    out, bit = [], 0
    while mask >> bit:
        if mask >> bit & 1:
            low = bit
            while mask >> bit & 1:
                bit += 1
            out.append((low, bit - 1))
        else:
            bit += 1
    return out


class Converter:
    def __init__(self, path, version, family, rules):
        self.family, self.rules = family, rules
        self.root = ET.parse(path).getroot()
        self.device = self.root.find('devices/device')
        self.version = version
        self.modules = {m.get('name'): m for m in self.root.findall('modules/module')}
        self.notes, self.interrupts = [], {}
        io = [m for m in self.device.iter('memory-segment') if m.get('type') == 'io']
        self.shift = 0
        if self.device.get('architecture') == 'AVR8' and number(io[0].get('start')) == 0:
            self.shift = 0x20
            io[0].set('start', hex(self.shift))

    #  Fields

    def field(self, parent, name, caption, low, high, access=None, values=()):
        f = add(parent, 'field')
        add(f, 'name', name)
        if caption:
            add(f, 'description', caption)
        add(f, 'bitRange', f'[{high}:{low}]')
        if access:
            add(f, 'access', access)
        if values:
            e = add(f, 'enumeratedValues')
            for n, c, v in values:
                x = add(e, 'enumeratedValue')
                add(x, 'name', n)
                if c:
                    add(x, 'description', c)
                add(x, 'value', v)

    def values(self, module, bitfield, width):
        """The names of the values, if every one of them fits into the field"""
        group = bitfield.get('values')
        if not group:
            return ()
        g = next((g for g in module.findall('value-group') if g.get('name') == group), None)
        if g is None:
            self.notes.append(f'{bitfield.get("name")}: no value-group {group}')
            return ()
        out, names, numbers = [], set(), set()
        for v in g.findall('value'):
            n, x = v.get('name'), number(v.get('value'))
            if n.startswith('RESERVED') or (v.get('caption') or '').startswith('Reserved'):
                continue
            if x >> width:
                self.notes.append(f'{bitfield.get("name")}: {group} does not fit')
                return ()
            if x in numbers:
                self.notes.append(f'{bitfield.get("name")}: {group} has {x} twice')
                continue
            if n[0] == '_':         # _0_5_DBM is -0.5 dBm
                n = f'MINUS{n}' if v.get('caption').strip().startswith('-') else n.lstrip('_')
            n = f'V{n}' if n[0].isdigit() else n
            if n in names:
                self.notes.append(f'{bitfield.get("name")}: {group} has {n} twice')
                n = f'{n}_V{x}'
            names.add(n)
            numbers.add(x)
            out.append((n, text_of(v.get('caption')), x))
        return out

    def fields(self, parent, module, register, partial, mode):
        size = 8 * number(register.get('size'))
        found = [b for b in register.findall('bitfield')
                 if b.get('modes') in (None, mode) and not re.fullmatch(r'Res\d*', b.get('name'))
                 and not (b.get('name') == register.get('name') and not b.get('values')
                          and number(b.get('mask')) == (1 << size) - 1)]
        names, out = set(), []
        for b in found:
            name, mask = b.get('name'), number(b.get('mask'))
            if mask >> size or not mask:
                raise AtdfError(f'{register.get("name")}.{name}: mask {mask:#x}')
            parts, at = runs(mask), number(b.get('lsb', '0'))
            whole = len(parts) == 1 and name not in partial
            #  The only part has all values, even if its bits have numbers
            every = len(parts) == 1 and [b.get('name') for b in found].count(name) == 1 and \
                partial.get(name, 1) == 1
            for low, high in parts:
                top = at + high - low
                n = name if whole else f'{name}{top}' if top == at else f'{name}{top}_{at}'
                at = top + 1
                if n in names:
                    raise AtdfError(f'{register.get("name")}.{n} twice')
                names.add(n)
                out.append((low, high, n, b, every))
        if not out:
            return
        used = 0
        fs = add(parent, 'fields')
        for low, high, n, b, every in sorted(out, key=lambda x: x[:2]):
            bits = (2 << high) - (1 << low)
            if used & bits:
                self.notes.append(f'{register.get("name")}.{n} overlaps another field')
            used |= bits
            self.field(fs, n, text_of(b.get('caption')), low, high, ACCESS.get(b.get('rw')),
                       self.values(module, b, high - low + 1) if every else ())

    #  Registers and peripherals

    def register(self, parent, module, register, base, partial):
        #  A register whose fields depend on the mode of the peripheral is there once
        #  for each mode: CTRLC and CTRLC_MSPI
        modes = []
        for b in register.findall('bitfield'):
            if b.get('modes') and b.get('modes') not in modes:
                modes.append(b.get('modes'))
        modes.sort(key=lambda m: m not in USUAL)
        offset, size = number(register.get('offset')) - base, number(register.get('size'))
        for mode in modes or [None]:
            name = register.get('name') if mode in (None, *modes[:1]) else f'{register.get("name")}_{mode}'
            r = add(parent, 'register')
            add(r, 'name', name)
            if text_of(register.get('caption')):
                add(r, 'description', text_of(register.get('caption')))
            other = next((x.findtext('name') for x in parent.findall('register')[:-1]
                          if number(x.findtext('addressOffset')) < offset + size and
                          offset < number(x.findtext('addressOffset')) + number(x.findtext('size')) // 8), None)
            if other:
                add(r, 'alternateRegister', other)
            add(r, 'addressOffset', hex(offset))
            add(r, 'size', 8 * size)
            add(r, 'access', ACCESS.get(register.get('rw'), 'read-write'))
            if register.get('initval'):
                add(r, 'resetValue', hex(number(register.get('initval'))))
            self.fields(r, module, register, partial, mode)

    def registers(self, parent, module, group, base):
        """Registers in the order of their addresses; those of a mode in its cluster"""
        found = sorted(group.findall('register'),
                       key=lambda r: (number(r.get('offset')), r.get('name')))
        #  Names of values that more than one register or field holds
        partial = {b.get('name'): sum(c.get('name') == b.get('name') for q in found
                                      for c in q.findall('bitfield'))
                   for r in found for b in r.findall('bitfield') if b.get('lsb')}
        rs = add(parent, 'registers')
        modes = []
        for r in found:
            mode = r.get('modes')
            if mode is None:
                self.register(rs, module, r, base, partial)
            elif mode not in modes:
                modes.append(mode)
        for mode in modes:
            mine = [r for r in found if r.get('modes') == mode]
            first = min(number(r.get('offset')) for r in mine)
            c = add(rs, 'cluster')
            add(c, 'name', mode)
            add(c, 'description', next((text_of(m.get('caption')) for m in group.findall('mode')
                                        if m.get('name') == mode), mode))
            add(c, 'addressOffset', hex(first - base))
            for r in mine:
                self.register(c, module, r, first, partial)
        return max(number(r.get('offset')) + number(r.get('size')) for r in found) - base

    def peripherals(self, parent):
        done, instances = {}, []
        for m in self.device.findall('peripherals/module'):
            module = self.modules.get(m.get('name'))
            for i in m.findall('instance'):
                groups = [g for g in i.findall('register-group')
                          if g.get('address-space') == 'data']
                for g in groups:
                    group = next(x for x in module.findall('register-group')
                                 if x.get('name') == g.get('name-in-module'))
                    if group.find('register') is None:
                        self.notes.append(f'{i.get("name")} has no registers')
                        continue
                    base = min(number(r.get('offset')) for r in group.findall('register'))
                    base = 0 if group.get('size') or number(g.get('offset')) else base
                    instances.append((number(g.get('offset')) + base + self.shift, i.get('name'),
                                      module, group, base, text_of(module.get('caption'))))
        names = {x[1] for x in instances}
        for i in self.device.findall('interrupts/interrupt'):
            n = i.get('module-instance')
            #  RESET, and numbers that nobody uses
            if number(i.get('index')) == 0 or re.fullmatch(r'(?i)reserved\d*|not_used', i.get('name')):
                continue
            mine = [n] if n in names else owners.owners(i.get('name'), names, self.rules)
            if not mine and not owners.rule(i.get('name'), self.rules)[0]:
                raise AtdfError(f'{self.device.get("name")}: whose is the interrupt {i.get("name")}?')
            if not mine:
                self.notes.append(f'{i.get("name")} is of a peripheral that the chip does not have')
            for p in mine:
                self.interrupts.setdefault(p, []).append(i)
        for address, name, module, group, base, caption in sorted(instances, key=lambda x: x[:2]):
            key = module.get('name'), group.get('name'), base
            p = add(parent, 'peripheral', **({'derivedFrom': done[key]} if key in done else {}))
            add(p, 'name', name)
            if key not in done:
                add(p, 'description', caption or name)
                add(p, 'groupName', module.get('name'))
            add(p, 'baseAddress', f'{address:#06x}')
            self.add_interrupts(p, name)
            if key not in done:
                extent = self.registers(p, module, group, base)
                block = ET.Element('addressBlock')
                add(block, 'offset', '0x0')
                add(block, 'size', hex(max(extent, number(group.get('size') or '0'))))
                add(block, 'usage', 'registers')
                p.insert([c.tag for c in p].index('baseAddress') + 1, block)
                done[key] = name
        if owners.VIRTUAL in self.interrupts:
            p = add(parent, 'peripheral')
            add(p, 'name', owners.VIRTUAL)
            add(p, 'description', 'Interrupts of peripherals that are not described here')
            add(p, 'groupName', owners.VIRTUAL)
            add(p, 'baseAddress', '0x0000')
            self.add_interrupts(p, owners.VIRTUAL)

    def add_interrupts(self, parent, name):
        for i in self.interrupts.get(name, ()):
            x, owner = add(parent, 'interrupt'), i.get('module-instance')
            add(x, 'name', f'{owner}_{i.get("name")}' if owner and owner != i.get('name') else i.get('name'))
            if text_of(i.get('caption')):
                add(x, 'description', text_of(i.get('caption')))
            add(x, 'value', number(i.get('index')))

    #  The device

    def convert(self):
        d = ET.Element('device')
        name = self.device.get('name')
        own = {'name': name, 'series': self.device.get('family'), 'version': self.version,
               'description': f'{name}, {self.device.get("architecture")}'}
        for k, v in self.family.items():
            d.set(k, v)
        for tag in ORDER:
            if tag in own:
                add(d, tag, own[tag])
            elif self.family.find(tag) is not None:
                d.append(copy.deepcopy(self.family.find(tag)))
        self.peripherals(add(d, 'peripherals'))
        self.extensions(add(d, 'vendorExtensions'))
        return d

    def extensions(self, parent):
        ms = add(parent, 'memories')
        for s in self.device.findall('address-spaces/address-space'):
            if s.get('name') == 'data' and self.shift:
                add(ms, 'memory', space='data', name='REGISTERS', type='regs', start='0x0', size=hex(self.shift))
            for m in s.findall('memory-segment'):
                add(ms, 'memory', space=s.get('name'), name=m.get('name'), type=m.get('type'),
                    start=hex(number(m.get('start'))), size=hex(number(m.get('size'))),
                    **({'external': 'true'} if m.get('external') == 'true' else {}))
        props = {p.get('name'): p.get('value') for p in self.device.iter('property')}
        add(parent, 'signature', ''.join(f'{number(props[f"SIGNATURE{i}"]):02x}' for i in range(3)))


def convert(path, version, family, rules):
    """The SVD of the ATDF file in path, and notes on what the file does not get right"""
    c = Converter(path, version, family, rules)
    return c.convert(), c.notes
