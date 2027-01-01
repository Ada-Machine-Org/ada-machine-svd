#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the STM32 with the C headers of ST.

    check_st_headers.py CMSIS-DEVICE-F4 DIR

CMSIS-DEVICE-F4 is a checkout of the commit in stm32/sources.json, DIR has
DEVICE.svd. Compared are the address of every peripheral, the address, size and
name of every register, the bits that belong to a field, where a field begins and
ends, and the interrupts. Names of fields are not: ST has other ones in the two
places. SPELLINGS has the registers with two names. The headers have one type for all
peripherals of a kind, for example for every timer, so what only the header has is a
difference if none of them has it, or if only some of those in ALIKE have it. So a bit
that one timer has lost is not found. Access is not in the headers, and only a few
reset values are. The headers say 32 bits for almost every
register, so a smaller one is no difference. Peripherals derived from another one have
its registers, so only their addresses are compared. Prints the differences; the exit
code is 1 if one is not in stm32/differences.txt, or if one there no longer exists.
"""
import bisect
import collections
import functools
import os
import re
import sys

import fragments
import svd
import vendor

KNOWN = f'{svd.ROOT}/stm32/differences.txt'
HEADERS = {'stm32f401': 'stm32f401xe', 'stm32f407': 'stm32f417xx', 'stm32f411': 'stm32f411xe',
           'stm32f446': 'stm32f446xx'}
#  Type, name of the offset, and of how many there are, 0x20 bytes each
USB = (('Device', 'DEVICE', None), ('INEndpoint', 'IN_ENDPOINT', 'MAX_IN_ENDPOINTS'),
       ('OUTEndpoint', 'OUT_ENDPOINT', 'MAX_IN_ENDPOINTS'), ('Host', 'HOST', None), ('Port', 'HOST_PORT', None),
       ('HostChannel', 'HOST_CHANNEL', 'HOST_MAX_CHANNEL_NBR'))
#  Type and register in the header, the name in the SVD, and that of the masks. {0} is the first group, {i} the
#  number of the register, cluster or instance, {j} the one after it
SPELLINGS = (
    (r'CAN_TxMailBox_ sTxMailBox#\.(T\w+)R', r'TX{i}_{0}R', 'CAN_{0}{i}R'),
    (r'CAN_FIFOMailBox_ sFIFOMailBox#\.(R\w+)R', r'RX{i}_{0}R', 'CAN_{0}{i}R'),
    (r'CAN_FilterRegister_ sFilterRegister#\.FR(\d)', r'FB{i}_FR{0}', 'CAN_F{i}R{0}'),
    (r'CEC_ (\w+)', r'CEC_{0}', 'CEC_{0}'),
    (r'CRYP_ IV(\d)([LR])R', r'INIT{0}_IV{1}R', 'CRYP_IV{0}{1}R'),
    (r'CRYP_ K(\d)([LR])R', r'KEY{0}_K{1}R', 'CRYP_K{0}{1}R'),
    (r'DBGMCU_ (APB\d)FZ', r'{0}_FZ', 'DBGMCU_{0}_FZ'),
    (r'DCMI_ (CWSIZE|CWSTRT|MIS|RIS)R', r'{0}', 'DCMI_{0}'),
    (r'DMA_Stream_ (NDT)R', r'ST{i}_{0}R', 'DMA_Sx{0}'),
    (r'DMA_Stream_ (\w+)', r'ST{i}_{0}', 'DMA_Sx{0}'),
    (r'(FS?MC)_Bank1E?_ (BCR|BTR|BWTR)#', r'{1}{j}', '{0}_{1}{j}'),
    (r'FMC_Bank3_ (\w+)', r'{0}3', 'FMC_{0}'),
    (r'FMC_Bank5_6_ (SDCR|SDTR)#', r'{0}{j}', 'FMC_{0}{j}'),
    (r'GPIO_ AFR#', r'AFR{lh}', 'GPIO_AFR{lh}'),
    (r'HASH_DIGEST_ HR#', r'HASH_HR{i}', 'HASH_HR'),
    (r'QUADSPI_ DR', r'DR(8|16)?', 'QUADSPI_DR'),
    (r'SAI_Block_ IMR', r'CH{ab}_IM', 'SAI_xIMR'),
    (r'SAI_Block_ (\w+)', r'CH{ab}_{0}', 'SAI_x{0}'),
    (r'SPDIFRX_ DR', r'DR', 'SPDIFRX_DR0'),
    (r'SPI_ DR', r'DR8?', 'SPI_DR'),
    (r'SYSCFG_ EXTICR#', r'EXTICR{j}', 'SYSCFG_EXTICR{j}'),
    (r'TIM_ (CCMR\d)', r'{0}_(In|Out)put', 'TIM_{0}'),
    (r'USB_OTG_ PCGCCTL', r'PCGC(CTL|R)', 'USB_OTG_PCGCCTL'),
    (r'USB_OTG_Device DEACHMSK', r'DEACHINTMSK', 'USB_OTG_DEACHINTMSK'),
    (r'USB_OTG_Device D(IN|OUT)EP1MSK', r'D{io}EPEACHMSK1', 'USB_OTG_D{io}EPEACHMSK1'),
    (r'USB_OTG_Global DIEPTXF0_HNPTXFSIZ', r'DIEPTXF0|HNPTXFSIZ(_Host)?', 'USB_OTG_DIEPTXF'),
    (r'USB_OTG_Global DIEPTXF#', r'DIEPTXF{j}', 'USB_OTG_DIEPTXF'),
    (r'USB_OTG_Global GRXSTS([RP])', r'GRXSTS{0}_(Device|Host)', 'USB_OTG_GRXSTSP'),
    (r'USB_OTG_Global HNPTXSTS', r'[GH]NPTXSTS', 'USB_OTG_GNPTXSTS'),
    (r'USB_OTG_HostChannel HC(\w+)', r'HC{i}_{0}', 'USB_OTG_HC{0}'),
    (r'USB_OTG_INEndpoint D(TXFSTS)', r'DIEP{i}_{0}', 'USB_OTG_D{0}'),
    (r'USB_OTG_INEndpoint DIEP(\w+)', r'DIEP{i}_{0}', 'USB_OTG_DIEP{0}'),
    (r'USB_OTG_OUTEndpoint DOEPDMA', r'DOEP{i}_DMA', 'USB_OTG_DIEPDMA'),
    (r'USB_OTG_OUTEndpoint DOEP(\w+)', r'DOEP{i}_{0}', 'USB_OTG_DOEP{0}'))
#  All peripherals of these kinds have the same registers and fields
ALIKE = ('ADC', 'CAN', 'DMA', 'FMPI2C', 'FSMC', 'FMC', 'GPIO', 'I2C', 'SAI', 'SPI', 'USART')
#  Registers that the SVD has more than once, for different uses
VIEWS = ((r'TIM_ CCMR(\d)', ('CCMR{0}_Input', 'CCMR{0}_Output')),
         (r'USB_OTG_Global GRXSTS([RP])', ('GRXSTS{0}_Device', 'GRXSTS{0}_Host')),
         (r'USB_OTG_Global DIEPTXF0_HNPTXFSIZ', ('DIEPTXF0', 'HNPTXFSIZ')),
         (r'SPI_ DR', ('DR', 'DR8')), (r'QUADSPI_ DR', ('DR', 'DR8', 'DR16')))
#  Peripherals with another name in the SVD, and that of the one in the header where they have to be
OWNERS = ((r'OTG_([FH]S)_\w+', 'USB_OTG_{0}'), (r'Ethernet_\w+', 'ETH'), (r'ADC_Common', 'ADC1_COMMON'),
          (r'HDMI_CEC', 'CEC'), (r'(FS?MC)', '{0}_Bank1'))
SIZES = {'uint32_t': 4, 'uint16_t': 2, 'uint8_t': 1}


class Header:
    def __init__(self, path):
        with open(path, encoding='utf-8', errors='replace') as f:
            text = re.sub(r'/\*.*?\*/', ' ', f.read(), flags=re.S)
        text = re.sub(r'//.*|\\\n', '', text)
        self.defines = dict(re.findall(r'^#define[ \t]+(\w+)[ \t]+(\S.*?)[ \t]*$', text, re.M))
        self.structs, self.numbers = {}, {}
        for body, name in re.findall(r'typedef struct\s*\{(.*?)\}\s*(\w+)\s*;', text, re.S):
            self.structs[name] = self.members(body)
        body = re.search(r'typedef enum\s*\{([^}]*WWDG_IRQn.*?)\}\s*IRQn_Type', text, re.S)[1]
        self.interrupts = {n: int(v) for n, v in re.findall(r'(\w+)_IRQn\s*=\s*(\d+)', body)}
        #  Address -> (type, register, size in bits, number), and the names of the instances
        self.registers, self.instances = {}, {}
        self.structs['USB_OTG_PortTypeDef'] = [('HPRT', 'uint32_t', 0, 4, None)]
        for n, v in self.defines.items():
            m = re.fullmatch(r'\(\((\w+TypeDef) \*\) ?(\w+)\)', v)
            if m and m[1] in self.structs:
                self.instances[n] = self.value(m[2])
                number = re.search(r'_Stream(\d+)$|_Block_([AB])$', n)
                self.place(self.value(m[2]), m[1], '', number and int(number[1] or 'AB'.index(number[2])))
        #  The header has the parts of the USB controllers as offsets, not as instances
        for n, a in list(self.instances.items()):
            if re.fullmatch('USB_OTG_[FH]S', n):
                for kind, part, count in USB:
                    for i in range(self.value(f'{n}_{count}') if count else 1):
                        self.place(a + self.value(f'USB_OTG_{part}_BASE') + i * 0x20, f'USB_OTG_{kind}TypeDef',
                                   '', i if count else None)
                self.registers[a + self.value('USB_OTG_PCGCCTL_BASE')] = 'USB_OTG_', 'PCGCCTL', 32, None
        self.masks = collections.defaultdict(dict)
        for n in self.defines:
            if n.endswith('_Msk') and not n.startswith('FLASH_ACR_BYTE'):
                self.masks[n[:-4]] = self.value(n)

    def members(self, body):
        out, at = [], 0
        for kind, name, count in re.findall(r'(\w+)\s+(\w+)\s*((?:\[\s*\w+\s*\])?)\s*;', body):
            size = SIZES.get(kind) or self.size(kind)
            count = int(count.strip('[] '), 0) if count else None
            at = -(-at // min(size, 4)) * min(size, 4)
            out.append((name, kind, at, size, count))
            at += size * (count or 1)
        return out

    def size(self, kind):
        name, _, at, size, count = self.structs[kind][-1]
        return at + size * (count or 1)

    def place(self, base, kind, before, number):
        for name, what, at, size, count in self.structs[kind]:
            if not name.upper().startswith('RESERVED'):
                for i in range(count or 1):
                    n, k = f'{before}{name}' + ('#' if count else ''), i if count else number
                    if name in ('BTCR', 'BWTR'):          # Two registers for each bank, one after the other
                        n, k = (('BCR#', 'BTR#') if name == 'BTCR' else ('BWTR#', ''))[i % 2], i // 2
                    if what in SIZES:
                        if n:
                            self.registers.setdefault(base + at + i * size, (kind[:-7], n, size * 8, k))
                    else:
                        self.place(base + at + i * size, what, n + '.', k)

    def value(self, name):
        if name not in self.numbers:
            text = re.sub(r'\b([A-Za-z_]\w*)\b', lambda m: str(self.value(m[1])) if m[1] in self.defines else m[0],
                          re.sub(r'\(uint32_t\)|(?<=[0-9A-Fa-f])[Uu]?[Ll]*\b(?<=[ULul])', '', self.defines[name]))
            if not re.fullmatch(r'[0-9a-fA-FxX()+|<\s-]+', text):
                raise ValueError(f'{name}: {text}')
            self.numbers[name] = eval(text, {'__builtins__': {}})       # Only numbers and operators
        return self.numbers[name]

    def spelled(self, kind, name, number):
        """How the SVD may write a register (a pattern), and how its masks begin"""
        for what, svd_name, masks in SPELLINGS:
            m = re.fullmatch(what, f'{kind} {name}')
            if m:
                i = number or 0
                more = {'i': i, 'j': i + 1, 'lh': 'LH'[i % 2], 'ab': 'AB'[i % 2],
                        'io': 'I' if m.groups() and m[1] == 'IN' else 'O'}
                return svd_name.format(*m.groups(), **more), [masks.format(*m.groups(), **more)]
        plain, kind = name.replace('#', ''), 'USB_OTG' if kind.startswith('USB_OTG') else kind.rstrip('_')
        names = [f'{k}_{plain}' for k in dict.fromkeys((kind, kind.split('_')[0]))]
        i = '' if '#' not in name else number
        return re.escape(f'{plain}{i}'), [f'{n}{i}' for n in names] + names

    def fields(self, kind, name, number, view):
        """The masks of a register, None if the header does not have it. The view is the name in the SVD"""
        other = '_OC' if view.endswith('_Input') else '_IC' if view.endswith('_Output') else None
        for t in self.spelled(kind, name, number)[1]:
            found = {m for n, m in self.masks.items() if (n.startswith(t + '_') or n == t) and
                     not (other and n[len(t):].startswith(other))}
            if found:
                return found
        return None


def span(mask):
    low = (mask & -mask).bit_length() - 1
    return low, mask.bit_length() - low


def bits(mask):
    return ' '.join(f'{b}' for b in range(64) if mask >> b & 1)


def ranges(spans):
    if len(spans) > 4 and len({w for _, w in spans}) == 1:
        return f'{len(spans)} times {spans[0][1]} bit from {spans[0][0]} to {sum(spans[-1]) - 1}'
    return ' '.join(f'[{a + b - 1}:{a}]' for a, b in spans)


def compare(dev, cmsis, directory):
    have = Header(f'{cmsis}/Include/{HEADERS[dev]}.h')
    root = fragments.read(f'{directory}/{dev}.svd')
    pers, derived = vendor.expanded(root), {p.findtext('name') for p in root.iter('peripheral') if p.get('derivedFrom')}
    out, counts, seen, by_address = [], collections.Counter(), collections.defaultdict(list), {}
    for n, a in have.instances.items():
        by_address.setdefault(a, n)
    starts = sorted(by_address)
    irqs, missing_bits, kinds = {}, collections.defaultdict(dict), set()

    def register(at):
        """What is the same for all peripherals that have to have it"""
        kind, name, _, number = have.registers[at]
        alike = kind.startswith(('USB_OTG', *ALIKE))
        return kind, name, number, alike and starts[bisect.bisect(starts, at) - 1]

    for p, x in pers.items():
        irqs.update({n: i['value'] for n, i in x['interrupts'].items()})
        if p == 'VIRTUAL':              # Only for interrupts without a peripheral
            continue
        base = x['baseAddress']
        if p in have.instances:
            if have.instances[p] != base:
                out.append(f'{p}: at {base:#x}, in the header at {have.instances[p]:#x}')
        else:
            found = [o.format(*m.groups()) for n, o in OWNERS for m in [re.fullmatch(n, p)] if m]
            at = starts[bisect.bisect(starts, base) - 1]
            if not found:
                out.append(f'{p}: not in the header')
            elif have.instances.get(found[0], have.instances.get(found[0].replace('1', '123'))) != at:
                out.append(f'{p}: at {base:#x}, in the header that is {by_address[at]}')
        for r, y in x['registers'].items():
            at, where = base + y['addressOffset'], f'{p}.{r}'
            if at not in have.registers:
                out.append(f'{where}: not in the header')
                continue
            kind, name, size, number = have.registers[at]
            seen[at].append(where)
            kinds.add(register(at))
            counts['registers'] += 1
            if not re.fullmatch(have.spelled(kind, name, number)[0], r):
                out.append(f'{where}: {name.replace("#", f"[{number}]")} in the header')
            if p in derived:
                continue
            m = re.fullmatch(r'DR(8|16)', r)
            if m and int(m[1]) != y['size']:
                out.append(f'{where}: {y["size"]} bits')
            if size < y['size']:
                out.append(f'{where}: {y["size"]} bits, in the header {size}')
            theirs = have.fields(kind, name, number, r)
            if not y['fields']:
                if theirs:
                    out.append(f'{where}: fields only in the header')
                continue
            if theirs is None:
                out.append(f'{re.sub("[0-9]+", "#", where)}: fields only in the SVD')
                continue
            counts['with fields'] += 1
            mine = {(f['bitOffset'], f['bitWidth']) for f in y['fields'].values()}
            m, t = 0, 0
            for low, width in mine:
                m |= (1 << width) - 1 << low
            for x_ in theirs:
                t |= x_
            if m & ~t:
                out.append(f'{where}: the header has no bits {bits(m & ~t)}')
            #  The registers of an array inside a peripheral are different ones, and so are the two USB controllers
            #  and their endpoint 0
            missing_bits[kind, name, '#' in name and number, r[r.find('_'):] if name.startswith('CCMR') else '',
                         kind.startswith('USB') and (starts[bisect.bisect(starts, at) - 1],
                                                     'Endpoint' in kind and number == 0)][where] = t & ~m
            spans = {span(z) for z in theirs}
            other = collections.defaultdict(list)
            for low, width in sorted(mine - spans):
                mask = (1 << width) - 1 << low
                near = tuple(sorted(s for s in spans if ((1 << s[1]) - 1 << s[0]) & mask))
                if not mask & ~t:
                    other[near].append((low, width))
            for near, fields in other.items():
                out.append(f'{re.sub("(?<=[A-Z_])[0-9]+", "#", where)}: fields {ranges(fields)}, in the header {ranges(near)}')
    for at, names in seen.items():
        kind, name, _, number = have.registers[at]
        for pattern, views in VIEWS:
            m = re.fullmatch(pattern, f'{kind} {name}')
            for v in views if m else ():
                if not any(re.search(rf'\.{v.format(*m.groups())}(_Host)?$', n) for n in names):
                    out.append(f'{names[0]}: there is no {v.format(*m.groups())}')
    for n in have.defines:
        #  RCC_PLLCFGR_RST_VALUE
        m = re.fullmatch(r'([A-Z]+)_(\w+)_RST_VALUE', n)
        if m:
            mine = pers.get(m[1], {'registers': {}})['registers'].get(m[2])
            if mine is None or mine['resetValue'] != have.value(n):
                out.append(f'{m[1]}.{m[2]}: the header has the reset value {have.value(n):#x}')
    for (kind, *_), wheres in missing_bits.items():
        if kind.split('_')[0] not in ALIKE or len(set(wheres.values())) == 1:
            wheres = {next(iter(wheres)): functools.reduce(int.__and__, wheres.values())}
        out += [f'{w}: only the header has bits {bits(b)}' for w, b in wheres.items() if b]
    missing = collections.defaultdict(list)
    for at, (_, name, _, number) in sorted(have.registers.items()):
        if at not in seen and register(at) not in kinds:
            owner = starts[bisect.bisect(starts, at) - 1]
            missing[by_address[owner]].append(name.replace('#', f'[{number}]'))
    out += [f'{n}: only the header has {" ".join(dict.fromkeys(r))}' for n, r in missing.items()]
    for a, end in zip(starts, starts[1:] + [1 << 32]):
        if not any(a <= at < end for at in seen):
            out.append(f'{by_address[a]}: only in the header')
    for n, v in sorted(irqs.items()):
        if have.interrupts.get(n) != v:
            out.append(f'interrupt {n}: {v}, in the header ' + (
                str(have.interrupts[n]) if n in have.interrupts else
                f'{v} is ' + (' '.join(k for k, w in have.interrupts.items() if w == v) or 'nothing')))
    for n, v in have.interrupts.items():
        if v not in irqs.values():
            out.append(f'interrupt {n}: {v} only in the header')
    return list(dict.fromkeys(out)), counts


def report(found, path, counted):
    """Print the differences that are not in the file, and those in it that are gone. found: (difference, device)"""
    known = set()
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            for l in f:
                if l.strip() and l[0] != '#':
                    what, _, chips = l.strip().rpartition(': ')
                    known |= {(what, c) for c in chips.split()}
    for before, what in ('', found - known), ('no longer: ', known - found):
        chips = collections.defaultdict(list)
        for l, dev in sorted(what):
            chips[l].append(dev)
        for l, devs in chips.items():
            print(f'{before}{l}: {" ".join(devs)}')
    print(f'{counted} that both know: {len(found)} differences, {len(found - known)} of them new', file=sys.stderr)
    return bool(found ^ known)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    found, counts = set(), collections.Counter()
    for dev in sorted(svd.Family(f'{svd.ROOT}/stm32').devices):
        out, more = compare(dev, *sys.argv[1:])
        found |= {(x, dev) for x in out}
        counts.update(more)
    return report(found, KNOWN, f'{counts["registers"]} registers, {counts["with fields"]} with fields')


if __name__ == '__main__':
    sys.exit(main())
