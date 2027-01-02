# SPDX-License-Identifier: Apache-2.0
"""Compare the packages that svdgen made with their SVD: check_pac.py SVD DIR

Reads the SVD itself, without the code of the generator. Compares for each register
the names of the peripheral and of itself, address, size, reset value, access, and
the names, bits and access of its fields, and what a read does; and the interrupts, of the
chip and of each peripheral. Each register must have the largest alignment that is right for its
addresses, and for each other Base that the comment allows. Each has a constant with its address,
and the peripheral, too. The comments say where a write clears flags with 0, where it takes
several accesses, and for which peripherals the SVD has no values after a reset. A register whose fields
are over each other is only a number in Ada. It does not compare the names of values,
and not descriptions.

USART has general names, and the comments say those of the data sheet: UCSRA, and "UCSRnA in
the data sheet". They are compared with the SVD. USART1, which has UCSR1A for it, must rename
each register of its instance once, with the name in the SVD.
"""
import collections
import glob
import itertools
import re
import sys
import xml.etree.ElementTree as E

svd, out = sys.argv[1:3]
root = E.parse(svd).getroot()
parent = {c: p for p in root.iter() for c in p}


def num(s):
    s = s.strip().lower().lstrip('+')
    unit = {'k': 2 ** 10, 'm': 2 ** 20, 'g': 2 ** 30, 't': 2 ** 40}.get(s[-1], 1)
    s = s[:-1] if unit > 1 else s
    return unit * (int(s[1:], 2) if s[0] == '#' else int(s, 0) if s[:2] in ('0x', '0b') else int(s))


def own(e, tag):
    return (e.findtext(tag) or '').strip()


def names(e):
    """The name of an element as it is, and those of its copies"""
    n = own(e, 'name')
    return [n] + ([fill(n, i) for i in indexes(e)] if '%s' in n and own(e, 'dim') else [])


def ends(e, path, whole):
    if path[-1] not in names(e):
        return False
    p = parent[e]
    while p.tag != 'device' and not own(p, 'name'):
        p = parent[p]
    if p.tag == 'device':
        return len(path) == 1
    return not whole if len(path) == 1 else ends(p, path[:-1], whole)


def base(e):
    d = e.get('derivedFrom')
    if not d:
        return None
    path = d.split('.')
    literal = lambda x: own(x, 'name') == path[-1]
    if len(path) > 1:
        hits = [x for x in root.iter(e.tag) if x is not e and ends(x, path, True)]
        if hits:
            return min(hits, key=lambda x: not literal(x))
    p = e
    while p is not root:
        p = parent[p]
        for among in list(p), p.iter(e.tag):
            hits = [x for x in among if x is not e and x.tag == e.tag and ends(x, path, False)]
            if hits:
                return min(hits, key=lambda x: not literal(x))
    sys.exit(f'{svd}: no {d}')


def get(e, tag):
    while e is not None:
        if own(e, tag):
            return own(e, tag)
        e = base(e)
    return ''


def part(e, tag):
    while e is not None and e.find(tag) is None:
        e = base(e)
    return None if e is None else e.find(tag)


def fill(s, i):
    return s.replace('[%s]', i).replace('%s', i)


def dim(e):
    """What has dim, dimIncrement and dimIndex for e, or None"""
    while e is not None and not own(e, 'dim'):
        e = base(e) if '%s' in own(e, 'name') else None
    return e


def indexes(e):
    """What the copies of an element have in place of %s"""
    d = dim(e)
    if d is None:
        return ['']
    n, s = num(own(d, 'dim')), own(d, 'dimIndex')
    if m := re.fullmatch(r'(\d+)-(\d+)', s):
        r = [str(i) for i in range(int(m[1]), int(m[2]) + 1)]
    elif m := re.fullmatch(r'(\w)-(\w)', s):
        r = [chr(i) for i in range(ord(m[1]), ord(m[2]) + 1)]
    else:
        r = [i.strip() for i in s.split(',')] if s else [str(i) for i in range(n)]
    assert len(r) == n, f'{n} copies and {s}'
    return r


def copies(e):
    d = dim(e)
    step = 0 if d is None else num(own(d, 'dimIncrement') or '0')
    return [(fill(own(e, 'name'), i), k * step) for k, i in enumerate(indexes(e))]


def bits(e):
    if own(e, 'bitRange'):
        high, low = own(e, 'bitRange')[1:-1].split(':')
        return int(low), int(high)
    if own(e, 'lsb'):
        return num(own(e, 'lsb')), num(own(e, 'msb'))
    low, b = num(own(e, 'bitOffset')), base(e)
    if own(e, 'bitWidth') or b is None:
        return low, low + num(own(e, 'bitWidth') or '1') - 1
    return low, low + bits(b)[1] - bits(b)[0]


def ada(name):
    s = re.sub('_+', '_', re.sub(r'\W', '_', name, flags=re.A)).strip('_').lower()
    return 'n' + s if s[:1].isdigit() else s


#  What a comment says that the types can't. A description may have the same words
REMARKS = {'read-only': 'Read only.', 'write-only': 'Write only.', 'writeonce': 'Write only, and once.',
           'read-writeonce': 'Can be written once.', 'read-write': ''}
READS = {'': '', 'modifyExternal': 'Reading changes something else.'}


def remarks(e, access):
    """Of a field or a register: its access, and what a read does"""
    action = get(e, 'readAction')
    return REMARKS[access], READS.get(action, 'Reading changes it.')


Register = collections.namedtuple('Register', 'peripheral name array size fields reset aspects remark advice')
want = collections.defaultdict(list)
placed = collections.defaultdict(set)      # Peripheral -> its addresses. Two can have one name in Ada
unset = collections.defaultdict(list)      # Peripheral -> for each register: no value after a reset, a record
labels = collections.defaultdict(list)     # Peripheral -> names of its registers, and those of arrays
width = num(own(root, 'width') or '32')


def full(size):
    return 'Volatile_Full_Access' if size <= width and size in (8, 16, 32, 64) else 'Volatile'


def aligned(size, addresses):
    """The bytes of a register, up to the width of the bus, if all its addresses are multiples of it"""
    n = min(size, width) // 8
    return n if size in (8, 16, 32, 64) and all(a % n == 0 for a in addresses) else 1


def inherit(e, props):
    return [get(e, t) or p for t, p in zip(('size', 'access', 'resetValue'), props)]


def walk(unit, node, address, prefix, props):
    for e in node:
        if e.tag not in ('register', 'cluster'):
            continue
        mine = inherit(e, props)
        if '[%s]' in own(e, 'name') and e.tag == 'register':
            labels[unit].append(ada(prefix + fill(own(e, 'name'), '')))
        for name, shift in copies(e):
            at = address + num(get(e, 'addressOffset')) + shift
            if e.tag == 'cluster':
                q = e
                while q.find('register') is None and q.find('cluster') is None:
                    q = base(q)
                walk(unit, q, at, prefix + name + '_', mine)
                continue
            labels[unit].append(ada(prefix + name))
            size, access = num(mine[0]), mine[1].lower()
            reset = num(mine[2] or '0') % 2 ** size
            fields, matters = [], bool(get(e, 'readAction'))
            written, flags = 0, []             # Fields that can be; for those that 0 clears, if a read does more
            for x in part(e, 'fields') if part(e, 'fields') is not None else ():
                if x.tag == 'field':
                    low, high = bits(x)
                    how = (get(x, 'access') or access).lower()
                    fields += [(low + s, high + s, ada(n), remarks(x, how if how != access else 'read-write'))
                               for n, s in copies(x)]
                    matters |= bool(get(x, 'readAction'))
                    if how != 'read-only':
                        written += len(copies(x))
                        if get(x, 'modifiedWriteValues') == 'zeroToClear':
                            flags += [get(x, 'readAction') == 'modifyExternal'] * len(copies(x))
            fields.sort()
            if any(a[1] >= b[0] for a, b in zip(fields, fields[1:])):
                fields = []
            unset[unit].append((not mine[2], size not in (8, 16, 32, 64) or len(fields) > 1 or any(
                f[:2] != (0, size - 1) for f in fields)))
            readable = access not in ('write-only', 'writeonce')
            matters &= readable
            aspects = {full(size), 'Import', 'Async_Writers'}
            aspects |= {'Effective_Reads'} if matters else set()
            aspects |= {'Async_Readers', 'Effective_Writes'} if matters or access != 'read-only' else set()
            want[at].append(Register(
                unit, ada(prefix + name), ada(prefix + fill(own(e, 'name'), '')), size, fields, reset, aspects,
                remarks(e, access) if readable else (REMARKS[access],), advice(
                    written > 1 and access != 'read-only' and bool(fields) and flags, written > len(flags),
                    access != 'read-only' and size > width and unset[unit][-1][1])))


ADVICE = ('clears a flag that is set in between', 'only clear a flag that the program has read', 'assign a copy of the',
          'the other fields would change, too', 'To change one of these', 'GNAT writes the fields one after the other')


def advice(flags, others, wide):
    """Which of these a comment must have"""
    read = bool(flags) and any(flags)
    return tuple(bool(flags) and x for x in (not read, read, read or others, others, others and not read)) + (wide,)


inherited = inherit(root, ['32', 'read-write', ''])
for p in root.iter('peripheral'):
    r = part(p, 'registers')
    for name, shift in copies(p):
        placed[ada(name)].add(num(own(p, 'baseAddress')) + shift)
        if r is not None:
            walk(ada(name), r, num(own(p, 'baseAddress')) + shift, '', inherit(p, inherited))

got, bad = collections.defaultdict(list), []
brought = collections.defaultdict(list)    # Peripheral -> its interrupts: role, number, names in the SVD
general = collections.defaultdict(list)    # The same, of packages with general names
there, renamed = {}, []                    # Objects with general names, and what has the names of the data sheet


def hexadecimal(s):
    return int(s.split('#')[1].replace('_', ''), 16)


def said(text):
    return re.sub(r'\s+', ' ', re.sub(r'^ *-- ', '', text, flags=re.M))


def misplaced(unit, text, bases, objects):
    """What is wrong with the constants for addresses: first that of the peripheral, then those of the objects, with
    their distance if it is an array. From Base, if they are for all instances"""
    given = [(n, hexadecimal(x) if x else 0, comments[int(c)] if c else '') for n, x, c in re.findall(
        r'(\w+) : constant(?: System\.Storage_Elements\.Integer_Address)? := (?:Base(?: \+ )?)?(16#[0-9A-F_]+#)?;'
        r'(?: <(\d+)>)?', text)]
    if len(given) != len(objects) + 1 or not re.fullmatch(r'base_address(_\d+)?', given[0][0].lower()) \
            or given[0][1] not in bases:
        return [f'{unit}: {len(given)} addresses for {len(objects)} registers, the first is {given[:1]}']
    return [f'{unit}: {name}, {x:#x}, is not the address of {w}, {at:#x}'
            for (name, x, remark), (w, at, step) in zip(given[1:], objects)
            if x != at or not re.fullmatch(rf'{w}_address(_\d+)?', name.lower())
            or (f'next one is {step} byte' in remark) != (step > 0)]


def equal(text):
    """(name, the type that it is equal to): a subtype of it, or derived from it"""
    return re.findall(r'type (\w+) is (?:new )?(\w+);', text)


def records(text):
    """Name -> size, and fields with their bits and defaults"""
    result = {}
    for m in re.finditer(r'type (\w+) is record (.*?) end record with (.*?); for \1 use record (.*?) end record;', text):
        size = int(re.search(r'\bObject_Size => (\d+)', m[3])[1])
        #  GNATprove knows that of the others
        assert ('Alignment => 1,' in m[3]) == (size not in (16, 32, 64)), m[1]
        place = {n: (int(a), int(b)) for n, a, b in re.findall(r'(\w+) at 0 range (\d+) \.\. (\d+);', m[4])}
        reset, fields = 0, []
        for n, t, v, c in re.findall(r'(\w+) : (\w+) := (.*?);(?: <(\d+)>)?', m[2]):
            low, high = place.pop(n)
            value = {'False': 0, 'True': 1}[v] if v in ('False', 'True') else hexadecimal(v)
            assert value < 2 ** (high - low + 1), n
            assert widths[t] == high - low + 1, (n, t)
            reset |= value << low
            #  A field, or only what is between two
            gap = re.fullmatch(rf'Reserved_{low}(_\d+)?', n) and t == f'Bits_{high - low + 1}'
            fields.append((low, high, n, comments[int(c)] if c else '', bool(gap)))
        assert not place
        result[m[1]] = size, sorted(fields), reset
    for n, first in equal(text):
        if first in result:
            result[n] = result[first]
    return result


def types(text):
    """Name -> bits, from how many values it has"""
    result = {'Boolean': 1}
    for n, bits, size in re.findall(r'type (\w+) is mod 2 \*\* (\d+) with Size => (\d+);', text):
        result[n] = int(bits)
        assert bits == size, n
    for n, bits in re.findall(r'subtype (\w+) is Interfaces\.Unsigned_(\d+);', text):
        result[n] = int(bits)
    for n, literals, size in re.findall(r'type (\w+) is \(([^)]*)\) with Size => (\d+);', text):
        assert literals.count(',') + 1 == 2 ** int(size), n
        result[n] = int(size)
    for n, first in equal(text):
        if first in result:
            result[n] = result[first]
    for n, bits in result.items():
        assert not re.fullmatch(r'Bits_\d+', n) or n == f'Bits_{bits}', n
    return result


comments = []


def strip(m):
    """Comments that belong together become a number, so that nothing in them looks like Ada"""
    comments.append(said(m[0]))
    return f' <{len(comments) - 1}>\n'


def read(path):
    text = re.sub(r'(^ *--.*\n)+', strip, open(path).read(), flags=re.M)
    return re.sub(r'\s+', ' ', text).replace('( ', '(')


def real(name, remark, unit):
    """What a name can be in the data sheet: UCSR1A for UCSRA of USART1, if the remark says UCSRnA. An n or x can also
    be a letter of the name itself"""
    m = re.search(r'((?:\w+ or )*\w+) in the data sheet', remark)
    if not m:
        return (name.lower(),)
    marks = [('n', i) for i in re.findall(r'\d+', unit)] + [('x', unit[-1])] * unit[-1].isalpha()
    return tuple(''.join(c).lower() for w in m[1].split(' or ') for sign, i in marks
                 for c in itertools.product(*((c, i) if c == sign else c for c in w)))


texts = {g: read(g) for g in sorted(glob.glob(out + '/*.ads')) if not g.endswith('-interrupts.ads')}
common = {}
for t in texts.values():
    common |= {n: b for n, b in types(t).items() if re.fullmatch(r'Bits_\d+', n)}
RENAMES = r'(\w+) : [\w.]+ renames (?:\w+\.)*?(\w+\.\w+\.\w+);(?: <(\d+)>)?'
shared = {x.split('.')[0].lower() for t in texts.values() for _, x, _ in re.findall(RENAMES, t)}
NO_RESET = 'The SVD does not say which values these registers have after a reset'
outside = []                               # Where the addresses are for objects of another package
for t in texts.values():
    widths = common | types(re.sub(r' <\d+>', '', t))
    record = records(t)
    about = re.search(r'with SPARK_Mode[^;]*? is <(\d+)>', t)
    about = comments[int(about[1])] if about else ''
    t = re.sub(r'(?<!;) <\d+>', '', t)
    unit = re.search(r'package [\w.]*?(\w+) with SPARK_Mode', t)[1].lower()
    mine = [(unit, n.lower(), x.lower(), comments[int(c)] if c else '') for n, x, c in re.findall(RENAMES, t)]
    renamed += mine
    outside += [(unit, t, mine)] if mine else []
    element = {n: (b, a) for n, b, a in re.findall(r'type (\w+) is new (\w+) with (\w+);', t)}
    array = {n: (int(c) + 1, e, int(s)) for n, c, e, s in re.findall(
        r'type (\w+) is array \(0 \.\. (\d+)\) of (\w+) with Component_Size => (\d+);', t)}
    for n, first in equal(t):
        for known in element, array:
            if first in known:
                known[n] = known[first]
    bases, actual, objects, most = [], {}, [], 1
    for n, x, more in re.findall(r'package (\w+) is new Instance \((?:Base => )?(16#[0-9A-F_]+#)(.*?)\);', t):
        bases.append((n.lower(), hexadecimal(x)))
        actual[n.lower()] = dict(re.findall(r', (\w+) => (\w+)', more))
    legal = re.search(r'\bBase : System\.Storage_Elements\.Integer_Address;(?: <(\d+)>)?', t)
    legal = re.fullmatch(r'A multiple of (\d+)(?:, plus (\d+))?', comments[int(legal[1])].strip()
                         ) if legal and legal[1] else None
    every, plus = (int(legal[1]), int(legal[2] or 0)) if legal else (1, 0)
    bad += [f'{unit}.{n}: the base is not {legal[0]}' for n, b in bases if b % every != plus]
    for u in (list(actual) or [unit]) if re.search(r' : \w+_(?:Register|Array)(?:_\d+)? |renames', t) else []:
        known = unset.get(u) or unset[re.sub(r'(_k)?(_\d+)?$', '', u)]
        if (NO_RESET in about) != (all(a for a, _ in known) and any(b for _, b in known)):
            bad.append(f'{unit}: what it says about the values after a reset is not right for {u}')
    nothing = re.findall(r"(\w+) : constant := Integer'First;", t)
    for role, value, remark in re.findall(
            r'(?:(\w+)_)?Interrupt(?:_\d+)? : constant(?: Integer)? := (\w+);(?: <(\d+)>)?', t):
        said_as = comments[int(remark)].strip()
        if value.isdigit():
            brought[unit].append((role, int(value), said_as.split(': ')[0].split(', ')))
            continue
        for u in actual:
            if actual[u][value] not in nothing:
                (general if unit in shared else brought)[u].append(
                    (role, int(actual[u][value]), said_as.split(': ')[0].split(', ')))
    for name, kind, aspects, address, alignment, remark in re.findall(
            r"(\w+) : (\w+) with ([^;]*?), Address => System'To_Address \((.*?)\), Alignment => (\d+);(?: <(\d+)>)?",
            t):
        remark = comments[int(remark)] if remark else ''
        aspects = set(aspects.split(', '))
        count, step = 1, 0
        if kind in array:
            count, e, step = array[kind]
            kind, whole = element[e]
            aspects = aspects - {'Volatile'} | {whole}
        if kind in record:
            size, fields, reset = record[kind]
        else:
            size, fields = widths[kind], []
            reset = re.search(r'Reset value (16#[0-9A-F_]+#)\.$', remark.strip())
            reset = hexadecimal(reset[1]) if reset else 0
        assert not step or step == size
        offset, places = hexadecimal(address), bases if 'Base' in address else [(unit, 0)]
        alignment = int(alignment)
        most = max(most, alignment)
        if alignment != aligned(size, [b + offset for _, b in places]) or 'Base' in address and (
                (plus + offset) % alignment or every % alignment):
            bad.append(f'{unit}.{name}: Alignment => {alignment} is not right')
        objects.append((name.lower(), offset, size // 8 if count > 1 else 0))
        for u, b in places:
            if unit in shared:
                there[f'{unit}.{u}.{name.lower()}'] = u, real(name, remark, u), remark, b + offset, objects[-1][2]
            for k in range(count):
                got[b + offset + k * step // 8].append(
                    (Register(u, real(name, remark, u), None, size,
                              [(a, z, real(n, c, u), c, gap) for a, z, n, c, gap in fields],
                              reset, aspects, remark, tuple(a in remark for a in ADVICE)), count))
    bad += [f'{unit}: each base is a multiple of {most}, not of {every}'] * (bool(bases) and most != every)
    if objects:
        own_bases = set().union(*(a for u, a in placed.items() if re.fullmatch(rf'{u}(_k)?(_\d+)?', unit)))
        bad += misplaced(unit, t, {0} if bases else own_bases, objects)
for unit, t, mine in outside:
    bad += misplaced(unit, t, placed[unit], [(n, *there[x][3:]) for _, n, x, _ in mine])


def stem(name):
    return re.sub(r'(_k|_\d+)*$', '', name)


def like(mine, theirs, others):
    """One of mine, with _K for a reserved word. _2 only if another name is near, or a type may have it"""
    if isinstance(mine, tuple):
        return any(like(m, theirs, others) for m in mine)
    if mine in (theirs, theirs + '_k'):
        return True
    near = sum(stem(n) == stem(theirs) for n in others) > 1 or re.search(
        r'(_field|_register|_element|_array|_address|^reserved_\d+|^interrupts)(_k|_\d+)*$', theirs)
    return bool(near) and re.fullmatch(re.escape(theirs) + r'(_k)?_\d+', mine) is not None


units = [ada(n) for p in root.iter('peripheral') for n, _ in copies(p)]


def has(comment, remark):
    return all(x in comment for x in remark)


def same(w, g, count):
    if not like(g.peripheral, w.peripheral, units):
        return False
    names = labels[w.peripheral]
    if not (like(g.name, w.array, names) if count > 1 else like(g.name, w.name, names)):
        return False
    if (w.size, w.aspects, w.reset, w.advice) != (g.size, g.aspects, g.reset, g.advice) or not has(g.remark, w.remark):
        return False
    #  A field of the chip may have the name of a gap
    bits = {f[:2] for f in w.fields}
    fields = [f for f in g.fields if not f[4] or f[:2] in bits]
    if len(w.fields) < 2 and len(fields) < 2 and all(f[:2] == (0, w.size - 1) for f in w.fields + fields):
        #  One field that fills the register is no record, except for 24 bits
        return all(has(g.remark + ''.join(x[3] for x in fields), f[3]) for f in w.fields)
    names = [f[2] for f in w.fields]
    return len(w.fields) == len(fields) and all(
        a[:2] == b[:2] and like(b[2], a[2], names) and has(b[3], a[3]) for a, b in zip(w.fields, fields))


for at in sorted(want.keys() | got.keys()):
    rest = list(got.get(at, []))
    for w in want.get(at, []):
        hit = next((g for g in rest if same(w, *g)), None)
        if hit is None:
            bad.append(f'{at:#x}: {w} is not among {[g[0] for g in rest]}')
        else:
            rest.remove(hit)
    bad += [f'{at:#x}: {g[0]} is not in the SVD' for g in rest] if not bad else []

for unit, name, x, remark in renamed:
    u, possible, said_there, *_ = there.pop(x, ('', (), ''))
    if u != unit or not any(like(name, n, possible) for n in possible) or any(
            r in said_there and r not in remark for r in REMARKS.values()):
        bad.append(f'{unit}.{name} is not {x}')
bad += [f'{x} has no name of the data sheet' for x in there]


def words(name):
    return {w for w in re.split(r'[\W_]+', name.lower()) if w}


numbers = set()
of_peripherals = set().union({'irq', 'int'}, *(words(n) for p in root.iter('peripheral') for n, _ in copies(p)))


def means(role, name, only):
    """A role is the name without what says whose it is, that is the names of peripherals or the first word"""
    left = words(name) - {re.sub(r'^n(?=\d)', '', w) for w in words(role)}
    return only and not role or (
        words(re.sub(r'(?i)(^|_)n(?=\d)', r'\1', role)) <= words(name) and
        left - of_peripherals <= {re.split(r'[\W_]+', name.lower())[0]})


#  Each peripheral has its own interrupts, and no other
for p in root.iter('peripheral'):
    for (name, _), x in zip(copies(p), indexes(p)):
        mine = {(fill(own(i, 'name'), x), num(own(i, 'value'))) for i in p.findall('interrupt')}
        numbers |= mine
        if part(p, 'registers') is None:
            continue
        for among in (brought, general) if ada(name) in {u for u, *_ in renamed} else (brought,):
            unit = next((u for u in among if like(u, ada(name), units)), None)
            has, used = among.pop(unit, []), []
            for n, v in sorted(mine):
                hit = next((h for h in has if h[1] == v and n in h[2] and means(h[0], n, len(has) == 1)), None)
                if hit is None:
                    bad.append(f'{name} lacks interrupt {n} {v}, has {has}')
                else:
                    used.append(hit)               # Two names of the SVD may be one here
            bad += [f'{name} has interrupt {h}, which is not in the SVD' for h in has if h not in used]
bad += [f'{u} has interrupts, but is not in the SVD' for u in [*brought, *general]]
numbers = sorted((ada(n), v) for n, v in numbers)
made = []
for g in glob.glob(out + '/*-interrupts.ads'):
    made = [(n.lower(), int(v)) for n, v in re.findall(r'(\w+)\s+: constant :=\s+(\d+);', open(g).read())]
for n, v in numbers:
    hit = next((m for m in made if m[1] == v and like(m[0], n, [x for x, _ in numbers])), None)
    if hit is None:
        bad.append(f'interrupt {n} {v} is missing')
    else:
        made.remove(hit)
bad += [f'interrupt {m} is not in the SVD' for m in made]

print(f"{svd.split('/')[-1]}: {sum(map(len, want.values()))} registers, {len(numbers)} interrupts, {len(bad)} wrong")
print('\n'.join(bad[:4]))
sys.exit(bool(bad) or not want)
