#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the ESPs with the C headers of ESP-IDF.

    check_esp_idf.py ESP-IDF DIR

ESP-IDF is a checkout of the commit in esp/sources.json, DIR has DEVICE.svd. Compared are, in both directions, the
address and name of every register, the bits of every field, the interrupts, and where a numbered peripheral is, and
for the fields that both have their name, access and reset value, and whether writing 1 clears or sets the bit. The
headers say the last ones in a comment before each field, and the older ones with mistakes: an access or a reset value
that can't be read is left out. Names are the same if the words of one, without numbers, are in the other, and WORDS
has those for which the headers have another one. TWAI and the Ethernet controller have only a struct, without access
and reset values, and the memories of the accelerators only an address. The ESP8266 is not in ESP-IDF.

Prints the differences; the exit code is 1 if one is not in esp/differences.txt, or if one there no longer exists.
"""
import collections
import glob
import operator
import os
import re
import sys

import fragments
import svd
import vendor

KNOWN = f'{svd.ROOT}/esp/differences.txt'
#  Headers for several peripherals, with their number as an argument, and the peripherals
KINDS = {'uart_reg.h': r'UART\d', 'i2c_reg.h': r'I2C\d', 'i2s_reg.h': r'I2S\d', 'mcpwm_reg.h': r'MCPWM\d',
         'timer_group_reg.h': r'TIMG\d', 'uhci_reg.h': r'UHCI\d', 'spi_mem_reg.h': r'SPI[01]', 'spi_reg.h': r'SPI\d',
         'frc_timer_reg.h': 'FRC_TIMER', 'rtc_i2c_reg.h': 'RTC_I2C'}
#  Addresses that no header of the chip has: they have only the offsets from it
MISSING = {'esp32s3': {'DR_REG_I2C_BASE': '0x60013000', 'SOC_DPORT_USB_BASE': '0x60080000'},
           'esp32c3': {'DR_REG_GPIO_SD_BASE': '0x60004F00'}}
#  Headers of what the chip does not have
LEFT = {('esp32c3', 'rtc_i2c_reg.h')}
#  Peripherals that have only a struct
STRUCTS = {'TWAI0': ('twai', 'twai_dev_t'), 'EMAC_DMA': ('emac_dma', 'emac_dma_dev_s'),
           'EMAC_EXT': ('emac_ext', 'emac_ext_dev_s'), 'EMAC_MAC': ('emac_mac', 'emac_mac_dev_s')}
#  Words of the SVDs for which the headers have another one
WORDS = {'CHOPPER': 'CARRIER', 'DB': 'DT', 'TZ': 'FH', 'CMPR': 'GEN', 'OP': 'GEN', 'VALUE': 'TSTMP', 'LSCH': 'CH',
         'HSCH': 'CH', 'WIGHT': 'WEIGHT', 'PRIME': 'DASH', 'LINESIZE': 'SIZE', 'IRQ': 'INT', 'INTR': 'INT',
         'INTERRUPT': 'INT', 'CLEAR': 'CLR', 'RLS': 'ENA', 'ATRR': 'ATTR'}
#  What writing 1 does, if the name of the register or the field says it
EFFECTS = ((r'_INT_CLR\d*$|_W1TC$|(?<!CPU)_(INT|IRQ)_CLEAR$|_CLEAR_(INTERRUPT|IRQ)$', 'oneToClear'),
           (r'_W1TS$', 'oneToSet'))
LOWEST = 0x3FF00000             # No register is before it
OPERATORS = {'==': (1, operator.eq), '>': (2, operator.gt), '<': (2, operator.lt), '>=': (2, operator.ge),
             '<=': (2, operator.le), '|': (3, operator.or_), '&': (4, operator.and_), '<<': (5, operator.lshift),
             '>>': (5, operator.rshift), '+': (6, operator.add), '-': (6, operator.sub), '*': (7, operator.mul)}
Field = collections.namedtuple('Field', 'low width access reset', defaults=(None, None))


def evaluate(text):
    """The value of an expression of C that has only numbers"""
    tokens = re.findall(r'0[xX][0-9a-fA-F]+|\d+|<<|>>|[<>=]=|\S', re.sub(r'(?<=[0-9a-fA-F])[uUlL]+\b', '', text))

    def take(t):
        if not tokens or tokens.pop(0) != t:
            raise ValueError(text)

    def one():
        if not tokens:
            raise ValueError(text)
        t = tokens.pop(0)
        if t == '(':
            v = whole()
            take(')')
            return v
        return ~one() if t == '~' else int(t, 0)

    def whole(least=0):
        v = one()
        while tokens and OPERATORS.get(tokens[0], (-1,))[0] > least:
            level, do = OPERATORS[tokens.pop(0)]
            v = do(v, whole(level))
        if not least and tokens and tokens[0] == '?':
            take('?')
            first = whole()
            take(':')
            second = whole()
            v = first if v else second
        return v
    v = whole()
    if tokens:
        raise ValueError(text)
    return v


def span(mask):
    low = (mask & -mask).bit_length() - 1
    return low, mask.bit_length() - low


class Header:
    """The registers, fields and interrupts of a chip. bases: name of a peripheral -> address"""

    def __init__(self, soc, chip, bases):
        self.bases, self.macros, texts = bases, {'BIT': (['n'], '1 << (n)')}, {}
        self.macros.update({k: (None, v) for k, v in MISSING.get(chip, {}).items()})
        for p in (p for d in ('register', 'include') for p in sorted(glob.glob(f'{soc}/{chip}/{d}/soc/*.h'))):
            with open(p, encoding='utf-8') as f:
                texts[os.path.basename(p)] = text = re.sub(r'\\\n', ' ', f.read())
            for name, args, body in re.findall(r'^[ \t]*#define[ \t]+(\w+)(\([\w ,]*\))?[ \t]*(.*)$', text, re.M):
                body = re.sub(r'//.*|/\*.*?(\*/|$)', '', body).strip()
                self.macros.setdefault(name, ([a.strip() for a in args[1:-1].split(',')] if args else None, body))
        if not texts:
            sys.exit(f'{soc}: no headers for {chip}')
        #  Address -> names and fields. others: addresses without _REG in their name, or where a memory begins,
        #  and bits without a shift. A register or a field of the SVD may be one of these, but need not
        self.registers, self.fields = collections.defaultdict(set), collections.defaultdict(dict)
        self.others, self.bits = collections.defaultdict(set), collections.defaultdict(dict)
        for p, text in texts.items():
            if p.endswith(('_reg.h', 'regi2c_defs.h')) and (chip, p) not in LEFT:
                self.read(p, text)
        for p, (file, kind) in STRUCTS.items():
            if p in bases:
                self.struct(bases[p], re.sub(r'/\*.*?\*/|//[^\n]*', ' ', texts[f'{file}_struct.h'], flags=re.S), kind)
        for name in 'DR_REG_MMU_TABLE', 'DR_REG_FLASH_MMU_TABLE_PRO', 'DR_REG_FLASH_MMU_TABLE_APP':
            if name in self.macros:
                self.others[self.value(name)].add('MMU_TABLE_ENTRY')
        self.places = collections.defaultdict(set)
        for name in self.macros:
            if re.fullmatch(r'(DR_REG|SOC)_\w+_BASE', name):
                try:
                    self.places[self.value(name)].add(name)
                except ValueError:
                    pass
        self.interrupts, number = {}, 0
        text = re.sub(r'/\*.*?\*/|//[^\n]*', ' ', texts['interrupts.h'], flags=re.S)
        for m in re.finditer(r'ETS_(\w+?)_SOURCE(\d?)\s*(?:=\s*(\d+))?\s*,', text[:text.index('ETS_MAX_INTR_SOURCE')]):
            number = int(m[3] or number)
            self.interrupts[number] = re.sub('_INTR$', '', m[1]) if not m[2] else f'{m[1]}_{m[2]}'
            number += 1

    def expand(self, text, depth=0):
        """Replace the macros"""
        out, at = '', 0
        for m in re.finditer(r'(?<![0-9a-zA-Z_])[A-Za-z_]\w*', text):
            if m.start() < at:
                continue
            if m[0] not in self.macros or depth > 20:
                raise ValueError(f'{m[0]} in {text}')
            out += text[at:m.start()]
            at = m.end()
            args, body = self.macros[m[0]]
            if args is not None:
                at = text.index('(', at) + 1
                level, values = 1, ['']
                while level:
                    if at == len(text):
                        raise ValueError(text)
                    level += {'(': 1, ')': -1}.get(text[at], 0)
                    if level == 1 and text[at] == ',':
                        values.append('')
                    elif level:
                        values[-1] += text[at]
                    at += 1
                for a, v in zip(args, values):
                    body = re.sub(rf'\b{a}\b', lambda _, v=v: f'({v})', body)
            out += f'({self.expand(body, depth + 1)})'
        return out + text[at:]

    def value(self, text):
        return evaluate(self.expand(text))

    def read(self, path, text):
        here, about = [], {}
        for m in re.finditer(r'/\*\*?\s*(\w+)\s*:\s*([^;*]*?)\s*;\s*bitpos\s*:\s*\[[^\]]*\]\s*;'
                             r'\s*default\s*:\s*([^;]*)|'
                             r'^[ \t]*#define[ \t]+(\w+)(\([\w ,]*\))?[ \t]+(.*)$', text, re.M):
            if m[1]:
                about[m[1]] = m[2], m[3].strip()
                continue
            name, args, body = m[4], m[5], m[6]
            if name.endswith('_S') and f'{name[:-2]}_V' in self.macros:
                n, low, mask = name[:-2], self.value(name), self.value(f'{name[:-2]}_V')
                for at in here if mask & (mask + 1) == 0 < mask else ():
                    self.fields[at][n] = Field(low, mask.bit_length(), *about.get(n, ()))
                continue
            try:
                found = [self.value(f'{name}({i})' if args else name) for i in range(8 if args else 1)]
            except ValueError:          # A type, a word, or something from a header of the operating system
                continue
            if found[0] and name[-2:] not in ('_M', '_V') and re.match(r'\(*(BIT\(|0x)', body):
                low, width = span(found[0])
                for at in here if found[0] >> low == (1 << width) - 1 else ():
                    self.bits[at][name] = Field(low, width)
            found = [at for at in found if at >= LOWEST and (not args or any(
                a <= at < a + 0x1000 for n, a in self.bases.items() if re.fullmatch(KINDS.get(path, r'\w+'), n)))]
            if not found or body.startswith(('BIT(', '(BIT(')) or not re.search(r'REG|BASE', name + body):
                continue
            here = found
            for at in found:
                if re.search(r'_REG\d?$', name):
                    self.registers[at].add(re.sub(r'_REG\d?$', '', name))
                else:
                    self.others[at].add(re.sub(r'(_BLOCK)?_BASE$', '', name))

    def struct(self, base, text, kind):
        """A struct whose members are registers of 32 bits, or unions with their bits"""
        tokens = re.findall(r'\w+|[{};:\[\]]', text)

        def body(at, union, place, out):
            """Members from tokens[at] on. place: bits before it. Returns the next token and the size in bits"""
            size = 0
            while tokens[at] != '}':
                inner = []
                start = place if union else place + size
                while tokens[at] in ('volatile', 'const'):
                    at += 1
                if tokens[at] in ('struct', 'union'):
                    u = tokens[at] == 'union'
                    at += 1 if tokens[at + 1] == '{' else 2
                    at, width = body(at + 1, u, start, inner)
                elif tokens[at] == 'uint32_t':
                    at, width = at + 1, 32
                else:                   # A type that was defined before
                    _, width = self.types(tokens, tokens[at], body, start, inner)
                    at += 1
                name = ''
                if tokens[at] not in ';:':
                    name, at = tokens[at], at + 1
                count = 1
                if tokens[at] == '[':
                    count, at = int(tokens[at + 1]), at + 3
                if tokens[at] == ':':
                    width, at = int(tokens[at + 1]), at + 2
                at += 1
                for i in range(count):
                    for n, low, w in inner:
                        out.append((f'{name}_{n}' if name else n, low + i * width, w))
                    if name and not inner:
                        out.append((name, start + i * width, width))
                size = max(size, width * count) if union else size + width * count
            return at + 1, size
        out = []
        self.types(tokens, kind, body, 0, out)
        for n, low, width in out:
            at = base + low // 32 * 4
            if not re.search(r'(^|_)reserved_?\w*$', n):
                if n == 'val' or n.endswith('_val') or width == 32:
                    self.registers[at].add(re.sub(r'_val$', '', n).upper())
                if not n.endswith('val') and width < 32:
                    self.fields[at][n.upper()] = Field(low % 32, width)

    @staticmethod
    def types(tokens, kind, body, place, out):
        """The body of a struct with this name, before or behind it"""
        for i, t in enumerate(tokens):
            if t == 'struct' and tokens[i + 1:i + 3] == [kind, '{']:
                return body(i + 3, False, place, out)
            if t == 'struct' and tokens[i + 1] == '{' and tokens[i - 1] == 'typedef' or \
                    t == 'struct' and tokens[i + 2] == '{' and tokens[i - 1] == 'typedef':
                mine = []
                at, size = body(i + 2 + (tokens[i + 1] != '{'), False, place, mine)
                if tokens[at] == kind:
                    out += mine
                    return at, size
        raise ValueError(f'no struct {kind}')


def number(name):
    return re.sub('[0-9]+', '#', name)


def words(name):
    return collections.Counter(WORDS.get(w, w) for w in re.split(r'[_\d]+', name.upper()) if w)


def same(mine, theirs):
    """Whether two names have the same words, except for a prefix of one"""
    a, b = words(mine), words(theirs)
    return not a - b or not b - a or not words(theirs.partition('_')[2]) - a or \
        ''.join(re.split(r'[_\d]+', theirs.upper())).endswith(''.join(re.split(r'[_\d]+', mine.upper())))


def access(text):
    """What can be done with a field whose comment says "R/W/SC" and the like. WTC says how the hardware clears a flag
    when something else is written, for what the SVDs say read-only or read-write: then it is None"""
    have = set(re.split(r'[/_ ]+', text.upper().replace('W/O', 'WO').replace('R/O', 'RO').replace('R/0', 'RO')))
    read, write = have & {'R', 'RO', 'RW'}, have & {'W', 'WO', 'RW', 'WT', 'WOD', 'W1C', 'W1S', 'WS'}
    return None if have & {'WTC', 'WC'} or have == {'WT'} or not read | write else 'write-only' if not read else \
        'read-write' if write else 'read-only'


def writing(registers, field, text):
    """modifiedWriteValues, from the names of the register and the field, and from the comment"""
    for pattern, effect in EFFECTS:
        if any(re.search(pattern, n) for n in (*registers, field)):
            return effect
    have = set(re.split(r'[/_ ]+', (text or '').upper()))
    return 'oneToClear' if 'W1C' in have else 'oneToSet' if 'W1S' in have else \
        'modify' if 'WT' in have or 'SC' in have and 'W' in have else None


def reset(text, width):
    """The number in a comment: 1'b0, 32'hFF, ~3'h0, 0. None if it is not one"""
    m = re.fullmatch(r"(~?)(?:\d*'([bdhBDH]))?(0[xX][0-9a-fA-F]+|[0-9a-fA-F]+)", re.sub(r'[_ ]', '', text or ''))
    try:
        v = int(m[3], {'b': 2, 'd': 10, 'h': 16}.get((m[2] or 'x').lower(), 0)) if m else None
    except ValueError:
        return None
    return v if v is None else (~v if m[1] else v) & (1 << width) - 1


def compare(dev, soc, directory):
    root = fragments.read(f'{directory}/{dev}.svd')
    pers, derived = vendor.expanded(root), {p.findtext('name') for p in root.iter('peripheral') if p.get('derivedFrom')}
    have = Header(soc, dev, {n: p['baseAddress'] for n, p in pers.items() if n != 'VIRTUAL'})
    out, seen, counts, irqs, bare = [], set(), collections.Counter(), {}, collections.defaultdict(list)

    def differ(where, what):
        out.append(f'{number(where)}: {what}')

    def bits(s):
        return f'[{sum(s) - 1}:{s[0]}]'

    #  Of some peripherals that are there twice, only the first one is in the header
    there = {n for n, x in pers.items() if any(x['baseAddress'] + y['addressOffset'] in have.registers
                                               for y in x['registers'].values())}
    for p, x in pers.items():
        #  A copy of another one is not compared further, and has no registers in the header if it is in a wrong place
        numbers = re.findall(r'\d+', p) if p[-1].isdigit() else []
        places = [re.findall(r'\d+', n) for n in have.places.get(x['baseAddress'], ())]
        if numbers and numbers not in places and (numbers[-1] != '0' or numbers[:-1] not in places):
            out.append(f'{p}: not the base of one in the header')
        irqs.update({i['value']: n for n, i in x['interrupts'].items()})
        first = {}                      # Where the elements of an array begin
        for r, y in sorted(x['registers'].items(), key=lambda i: i[1]['addressOffset']):
            at, where = x['baseAddress'] + y['addressOffset'], f'{p}.{r}'
            first.setdefault(number(r), at)
            seen.add(at)
            names = have.registers.get(at) or have.others.get(at)
            if not names:
                if first[number(r)] not in have.others and not (p in derived and p not in there):
                    differ(where, 'not in the header')
                continue
            counts['registers'] += 1
            if p not in STRUCTS and not any(same(r, n) for n in names):
                differ(where, f'{" ".join(sorted(number(n) for n in names))} in the header')
            if p in derived:
                continue
            theirs, mine = collections.defaultdict(list), {}
            for n, f in have.fields[at].items():
                theirs[f.low, f.width].append((n, f))
            for n, f in have.bits[at].items():
                if (f.low, f.width) not in theirs:
                    mine.setdefault((f.low, f.width), (n, f))
            others, mine = mine, {(f['bitOffset'], f['bitWidth']): (n, f) for n, f in y['fields'].items()}
            alone = [f'{number(n)} {bits(s)}' for s, (n, _) in sorted(mine.items())
                     if s not in theirs and s not in others]
            if alone and not theirs:
                bare[p].append(r)
            elif alone:
                differ(where, f'only the SVD has {", ".join(alone)}')
            #  The header may have a field and its parts, the SVD has only one of them
            alone = [f'{number(t[0][0])} {bits(s)}' for s, t in sorted(theirs.items()) if s not in mine and not any(
                s[0] < sum(o) and o[0] < sum(s) for o in mine if o in theirs or o in others)
                     and '_RESERVED_' not in t[0][0]]
            if alone:
                differ(where, f'only the header has {", ".join(alone)}')
            for s, (n, f) in mine.items():
                found = theirs.get(s) or [others[s]] if s in theirs or s in others else []
                counts['fields'] += bool(found)
                if p not in STRUCTS and found and not any(same(n, m) for m, _ in found):
                    differ(f'{where}.{n}', f'{number(found[0][0])} in the header')
                for _, t in found[:1]:
                    if access(t.access or ''):
                        counts['access'] += 1
                        if access(t.access) != f['access']:
                            differ(f'{where}.{n}', f'{f["access"]}, in the header {t.access}')
                    effect = writing(names, found[0][0], t.access)
                    if p not in STRUCTS and effect != f['modifiedWriteValues'] and f['access'] != 'read-only' and not (
                            effect == 'modify' and f['access'] == 'write-only'):
                        differ(f'{where}.{n}', f'writing is {f["modifiedWriteValues"]}, after the header {effect}')
                    v, v_ = reset(t.reset, s[1]), (y['resetValue'] or 0) >> s[0] & (1 << s[1]) - 1
                    counts['reset values'] += v is not None
                    if v is not None and v != v_:
                        differ(f'{where}.{n}', f'{v_:#x} after a reset, in the header {t.reset}')
    for p, names in bare.items():
        differ(p, f'the header has no fields for {" ".join(dict.fromkeys(number(n) for n in names))}')
    alone = collections.defaultdict(list)
    for at, names in sorted(have.registers.items()):
        if at not in seen:
            p = max((a, n) for n, a in [('', 0), *have.bases.items()] if a <= at)
            alone[p[1] if at < p[0] + 0x1000 else ''].append(min(names))
    for p, names in alone.items():
        differ(p or 'nowhere', f'only the header has {" ".join(dict.fromkeys(number(n) for n in names))}')
    for v in sorted(irqs.keys() | have.interrupts.keys()):
        counts['interrupts'] += 1
        if v not in irqs or v not in have.interrupts:
            out.append(f'interrupt {v}: {irqs.get(v, "nothing")}, in the header {have.interrupts.get(v, "nothing")}')
        elif irqs[v] != have.interrupts[v]:
            out.append(f'interrupt {irqs[v]}: {have.interrupts[v]} in the header')
    return list(dict.fromkeys(out)), counts


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    found, counts = set(), collections.Counter()
    for entry in vendor.sources('esp')['svd']:
        out, more = compare(entry['device'], f'{sys.argv[1]}/components/soc', sys.argv[2])
        found |= {(x, entry['device']) for x in out}
        counts.update(more)
    print(', '.join(f'{n} {k}' for k, n in counts.items()), file=sys.stderr)
    return vendor.report(KNOWN, found, [e['device'] for e in vendor.sources('esp')['svd']])


if __name__ == '__main__':
    sys.exit(main())
