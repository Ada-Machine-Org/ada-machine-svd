# SPDX-License-Identifier: Apache-2.0
"""Which peripheral an interrupt belongs to.

A driver takes the number of its interrupt from its peripheral, so a wrong one here is a handler for the
interrupt of something else. An interrupt belongs to every peripheral whose name is in its name: TIM8_UP_TIM13 to
TIM8 and TIM13. For the others, FAMILY/interrupts.yaml says it:

    'TIM(?:ER)?(\\d)_OVF\\d?': {at: 'TC\\1', bit: 'TOIE\\1'}

The key is a regular expression for the whole name. "at" is one peripheral, or a list of those that share the
interrupt, of which a chip need not have all. "or" is the peripheral to take if the chip has none of them. "bit"
is another expression, for the field that enables the interrupt. The peripheral must have it: that is the evidence
for the rule, from the vendor's description of the registers. VIRTUAL has the interrupts whose peripheral is not
described.
"""
import collections
import os
import re

import yaml

VIRTUAL = 'VIRTUAL'
Rule = collections.namedtuple('Rule', 'path key at other bit')


class Loader(yaml.SafeLoader):
    """Refuses a key that is there twice: YAML takes the last one, and says nothing"""

    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(k, deep) for k, _ in node.value]
        for k in keys:
            if keys.count(k) > 1:
                raise ValueError(f'{k} is there twice')
        return super().construct_mapping(node, deep)


def table(family):
    """The rules of a family. Raises ValueError, with the file and the rule"""
    path = f'{family}/interrupts.yaml'
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding='utf-8') as f:
            rules = yaml.load(f, Loader)
    except (ValueError, yaml.YAMLError) as e:
        raise ValueError(f'{path}: {e}') from None
    if not isinstance(rules, dict):
        raise ValueError(f'{path} has no rules')
    out = []
    for key, r in rules.items():
        try:
            if not isinstance(r, dict) or r.keys() - {'at', 'or', 'bit'} or 'at' not in r:
                raise ValueError('it needs "at", and may have "or" and "bit"')
            at = [r['at']] if isinstance(r['at'], str) else r['at']
            texts = [*(at if isinstance(at, list) else [at]), *(r[k] for k in ('or', 'bit') if k in r)]
            if not at or not all(isinstance(x, str) for x in texts):
                raise ValueError('"at" is a name or a list of names, "or" a name, "bit" an expression')
            groups = re.compile(key).groups
            if any(int(n) > groups for x in texts for n in re.findall(r'\\([1-9])', x)):
                raise ValueError(f'it has only {groups} groups')
            re.compile(re.sub(r'\\[1-9]', '0', r.get('bit', '')))
        except (ValueError, TypeError, re.error) as e:
            raise ValueError(f'{path}: {key}: {e}') from None
        out.append(Rule(path, re.compile(key), at, r.get('or'), r.get('bit')))
    return out


def expand(m, template):
    """The template with the groups of the match for \\1 and \\2. Match.expand would not take the \\d in it"""
    def group(k):
        if m[int(k[1])] is None:
            raise ValueError(f'{m.re.pattern}: {k[0]} is not in {m[0]}')
        return re.escape(m[int(k[1])])
    return re.sub(r'\\([1-9])', group, template)


def rule(name, rules):
    """(rule, match) for an interrupt. It is a mistake if two rules want it"""
    found = [(r, m) for r in rules if (m := r.key.fullmatch(name))]
    if len(found) > 1:
        raise ValueError(f'interrupt {name}: {" and ".join(r.key.pattern for r, _ in found)}')
    return found[0] if found else (None, None)


def owners(name, peripherals, rules, used=None):
    """The peripherals that the interrupt must belong to. Adds what counts to used, if it is there"""
    r, m = rule(name, rules)
    if not r:
        return [p for p in peripherals if re.search(rf'(?i)(?:^|_){re.escape(p)}(?:_|$)', name)]
    there = [x for x in r.at if expand(m, x) in {*peripherals, VIRTUAL}]
    there = there or [x for x in [r.other] if x and expand(m, x) in peripherals]
    if used is not None:
        used.update((r.path, r.key.pattern, x) for x in there)
    return [expand(m, x) for x in there]


def unused(rules, used):
    """Names in the rules that no chip needs. One may be a mistake in writing, and then an owner is missing"""
    return [f'{r.path}: {r.key.pattern}: no chip needs {x}' for r in rules for x in [*r.at, r.other]
            if x and (r.path, r.key.pattern, x) not in used]


def fields(registers):
    """The names of the fields of registers, and of those in clusters"""
    return {f for x in registers.values() for f in (fields(x['registers']) if x.get('cluster') else x['fields'])}


def check(peripherals, rules, used):
    """What is wrong in a device. peripherals: as from fragments.peripherals. Adds what counts of the rules to used"""
    out, names = [], {n for p in peripherals.values() for n in p['interrupts']}
    for n in sorted(names):
        have = {p for p, x in peripherals.items() if n in x['interrupts']}
        try:
            want = set(owners(n, peripherals, rules, used))
            r, m = rule(n, rules)
            bit = expand(m, r.bit) if r and r.bit else None
        except ValueError as e:
            out.append(str(e))
            continue
        if not want:
            out.append(f'interrupt {n}, of {" ".join(sorted(have))}: no peripheral has that name, and interrupts.yaml '
                       'does not say whose it is')
        elif have != want:
            out.append(f'interrupt {n} is at {" ".join(sorted(have))}, but belongs to {" ".join(sorted(want))}')
        for p in sorted(have & want) if bit else ():
            x = peripherals[p]
            x = peripherals[x['derivedFrom']] if x['derivedFrom'] else x
            if not any(re.fullmatch(bit, f) for f in fields(x['registers'])):
                out.append(f'interrupt {n}: {p} has no field {bit} that enables it')
    return out
