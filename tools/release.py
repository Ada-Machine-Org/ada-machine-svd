#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the files of a release.

    release.py next [YYYY-MM-DD]
    release.py program SVDGEN LOCK RELEASES OUT
    release.py pack VERSION SVD PROGRAM OUT [--previous DIR]

next reads the tags of the repository from standard input, and prints the version after them.

program copies svdgen to OUT without debug information, with the licences of the libraries in it.
LOCK is alire/alire.lock of the generator, RELEASES the directory where Alire has the sources.

pack makes in OUT, from the built SVDs in SVD (flat, as from svd.py build) and what program made:

    svd-VERSION.tar.gz                     the SVDs, a directory for each family
    svdgen-VERSION-x86_64-linux.tar.gz     the generator
    FAMILY_pac-CRATE.tar.gz                the register packages of a family as an Alire crate
    SHA256SUMS, NOTES.md

A crate has each register package once, also if several chips have it. Two are the same if they differ only
in the comment at the top:

    src/DEVICE/         the root package, and what only this chip has
    src/UNIT/DEVICE/    what this chip has, and others too. The comment names them all
    NAME_sources.gpr    which of these directories a chip has

pack reads the crate again, and fails if a chip does not have exactly what svdgen made for it.

--previous is a directory with the svd archive of the release before. The same input gives the same
archives, byte by byte.
"""
import argparse
import collections
import concurrent.futures
import datetime
import glob
import gzip
import hashlib
import html
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import tomllib

import svd

VERSION = re.compile(r'(\d{4})\.(0[1-9]|1[0-2])\.(\d{3})')
REPOSITORY = 'https://github.com/Ada-Machine-Org/ada-machine-svd'
#  Family -> what the crate is for (at most 72 characters with the text around it), licence and its file
FAMILIES = {'avr': ('ATmega and ATtiny', 'Apache-2.0', 'LICENSE'),
            'cortexm': ('Cortex-M0+, M4, M7 and M33', 'Apache-2.0', 'LICENSE'),
            'nrf52': ('nRF52832, nRF52833 and nRF52840', 'BSD-3-Clause', 'nrf52/LICENSE'),
            'nxp': ('the chips of Teensy LC, 3 and 4', 'BSD-3-Clause', 'nxp/LICENSE'),
            'esp': ('ESP8266, ESP32, ESP32-S3 and ESP32-C3', 'Apache-2.0', 'LICENSE'),
            'rp': ('RP2040 and RP2350', 'BSD-3-Clause', 'rp/LICENSE'),
            'samd': ('SAMD21, SAMD51 and SAME5x', 'Apache-2.0', 'LICENSE'),
            'stm32': ('STM32F401, F407, F411 and F446', 'Apache-2.0', 'LICENSE')}

MANIFEST = '''\
name = "{name}"
description = "Registers of {what} in Ada and SPARK"
version = "{crate}"
licenses = "{licence}"
website = "{repository}"
authors = ["Ada-Machine-Org"]
maintainers = ["Ada Machine Developers <developers@ada-machine.org>"]
maintainers-logins = ["Ada-Machine-Org", "ThyMYthOS"]
tags = ["embedded", "registers", "svd", "{family}"]
project-files = ["{name}.gpr"]

[configuration]
generate_ada = false
generate_c = false

[configuration.variables]
Device = {{ type = "Enum", values = [
{devices}
] }}
'''

PROJECT = '''\
with "config/{name}_config.gpr";
with "{name}_sources.gpr";

project {Name} is

   --  Package specifications without elaboration code. But the compiler makes functions for their types,
   --  so link the program with -Wl,--gc-sections
   for Source_Dirs use {Name}_Sources.Dirs;
   for Object_Dir use "obj/" & {Name}_Config.Device;
   for Create_Missing_Dirs use "True";

   package Compiler is
      for Default_Switches ("Ada") use ("-gnat2022");
   end Compiler;

end {Name};
'''

SOURCES = '''\
with "config/{name}_config.gpr";

--  The directories of each chip. A package that is the same for several chips is there only once
abstract project {Name}_Sources is

   --  For a name that is not in the list, gprbuild says that this directory is not there
   Dirs := ("src/" & {Name}_Config.Device);

   case {Name}_Config.Device is
{cases}
   end case;

end {Name}_Sources;
'''

README = '''\
# {name}

The registers of {what} as packages in Ada and SPARK, made by svdgen from the SVDs of
[ada-machine-svd]({repository}), version {version}. The package is `{Pac}`, with a child for each
kind of peripheral, whatever the chip is. Each peripheral has the numbers of its interrupts, and each register also has
its address as a constant, for a DMA: `NAME_Address`. What a driver must know, also for SPARK, is in the
[documentation]({repository}/blob/{version}/generator/README.md#what-the-packages-look-like).

Choose the chip in the `alire.toml` of your program:

```toml
[configuration.values]
{name}.Device = "{device}"
```

{general}The packages have no elaboration code, but the compiler makes functions for their types, and the linker takes
all of a package that is used, up to some 10 KB. Leave out what nobody calls, in the project of the program:

```ada
package Linker is
   for Default_Switches ("Ada") use ("-Wl,--gc-sections");
end Linker;
```

`COPYRIGHT` has the notices of the SVDs that the packages are made from.

A package that is the same for several chips is there only once, in a directory with the name of the first of them.
So a path in a message of the compiler can have the name of another chip.

Without Alire, write the chip into `config/{name}_config.gpr` in the directory of this crate:

```ada
abstract project {Name}_Config is
   Device := "{device}";
end {Name}_Config;
```

Then begin the project of your program with the path to the crate, here from a directory next to it:

```ada
with "../{name}-{crate}/{name}.gpr";
```

For other tools than gprbuild: `{name}_sources.gpr` has the source directories of each chip. Compile with
`-gnat2022`.

A version is a date and says nothing about compatibility, so depend on exactly one: `{name} = "={crate}"`.
'''

#  For a crate that has such packages
GENERAL = '''\
Most peripherals with their number or letter in the names of the registers also have a child with general names, for
their kind. In `AVR_PAC.USART`, `UCSRB` is `UCSR0B` of `USART0` and `UCSR1B` of `USART1`, so one driver is for both. A
peripheral that differs from the others in more than the number has only the names of the data sheet. The
[documentation]({repository}/blob/{version}/generator/README.md#names-with-the-number-of-the-peripheral) has the rules
and an example.

'''

#  For the AVRs, whose bus has 8 bits
WIDE = '''\
Write a record of 16 bits, as `UBRR`, from a constant or a variable, as in the example there. If you assign an aggregate
or a single component to the register itself, the compiler may write it in several steps, and the low byte first.

'''

PROGRAM = '''\
# svdgen {version}

Makes register packages in Ada and SPARK from a SVD. For Linux on x86_64 with glibc 2.38 or later and
libgmp.so.10 (`libgmp10` in Debian and Ubuntu):

```bash
./svdgen pac atmega328p.svd ATmega328P src
```

All modes and limits are in the [documentation]({repository}/blob/{version}/generator/README.md).
The licences of the libraries in it are in `licenses`.
'''


class Failed(Exception):
    pass


def following(tags, day):
    """The version after these tags: a number that begins again with every month"""
    month = f'{day.year:04}.{day.month:02}.'
    last = max((int(t[len(month):]) for t in tags if VERSION.fullmatch(t) and t.startswith(month)), default=0)
    if last == 999:
        raise Failed(f'no version after {month}999')
    return f'{month}{last + 1:03}'


def semantic(version):
    """2027.01.001 -> 2027.1.1. Alire wants a semantic version, and that has no zeros in front"""
    return '.'.join(str(int(x)) for x in version.split('.'))


def archive(path, top, files):
    """files: name -> bytes, or a path. Names with a * at the end are programs"""
    with open(path, 'wb') as raw, gzip.GzipFile('', 'wb', 9, raw, 0) as z, tarfile.open(
            fileobj=z, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name, content in sorted(files.items()):
            if isinstance(content, str):
                with open(content, 'rb') as f:
                    content = f.read()
            info = tarfile.TarInfo(f'{top}/{name.rstrip("*")}')
            info.size, info.mode = len(content), 0o755 if name[-1] == '*' else 0o644
            info.mtime = 0x5E000000             # The same for all releases. 0 makes some programs complain
            tar.addfile(info, io.BytesIO(content))


def program(svdgen, lock, releases, out):
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(f'{out}/licenses')
    subprocess.run(['strip', '-o', f'{out}/svdgen', svdgen], check=True)
    with open(lock, 'rb') as f:
        crates = {s['crate']: s['release'] for s in tomllib.load(f)['solution']['state'] if s['crate'] != 'gnat'}
    #  A package of the operating system is not in the program
    crates = {n: r for n, r in crates.items() if not r['origin']['url'].startswith('system:')}
    if 'libgnatformat' not in crates:
        raise Failed(f'{lock}: no libgnatformat')
    names = []

    def source(name):
        r = crates[name]
        path = f'{releases}/{name}_{r["version"]}_{r["origin"]["hashes"][0].split(":")[1][:8]}'
        if not os.path.isdir(path):
            raise Failed(f'{path} is not there')
        return path

    def texts(name):
        return [f for f in glob.glob(f'{source(name)}/*') if re.match('LICEN[CS]E|COPYING', os.path.basename(f))]
    for name, r in sorted(crates.items()):
        #  libadalang 27 comes without the text. langkit is the other half of it, and has the same licence
        found = texts(name)
        if name == 'libadalang' and not found and r['licenses'] == crates['langkit_support']['licenses']:
            found = texts('langkit_support')
        if not found:
            raise Failed(f'{source(name)}: no text of {r["licenses"]}')
        if name == 'xmlada':                            # Its tables are made from data of Unicode
            found.append(f'{source(name)}/unicode/importer/license.txt')
        os.makedirs(f'{out}/licenses/{name}')
        for f in found:
            shutil.copy(f, f'{out}/licenses/{name}')
        names.append(f'| {name} {r["version"]} | {r["licenses"]} | {r.get("website", "")} |')
    with open(f'{out}/licenses/README.md', 'w', encoding='utf-8') as f:
        f.write('svdgen is under the Apache-2.0 licence, and has these libraries in it, whose sources Alire gets.\n'
                'libgmp is not in it, but has to be on the computer.\n\n| Library | Licence | From |\n|---|---|---|\n' +
                '\n'.join(names) + '\n')


def packages(svdgen, svd_file, root, out):
    r = subprocess.run([svdgen, 'pac', svd_file, root, out], capture_output=True, text=True)
    if r.returncode:
        raise Failed(r.stderr.strip() or f'{svd_file}: svdgen failed')


def split(path):
    """What svdgen wrote into a file: the comment at the top, and the rest"""
    with open(path, encoding='utf-8') as f:
        top, _, text = f.read().partition('\n\n')
    return top, text


def origin(top):
    """The comment at the top of a file: the line with the licence, who has the copyright, and the name of the chip"""
    parts = re.fullmatch(r'(--  SPDX-License-Identifier: [^\n]*\n)((?:--  [^\n]*\n)+?)--  Generated by svdgen '
                         r'from the SVD of (.*?), version .*', top, re.S)
    if not parts:
        raise Failed(f'svdgen has changed the comment at the top:\n{top}')
    return parts[1], parts[2], parts[3].replace('\n--  ', ' ')


def joined(tops, root):
    """One comment for the same file of several chips, from theirs: all licences and holders of a copyright, each
    once, and all chips"""
    tags, holders, chips = zip(*map(origin, tops))
    return ''.join(dict.fromkeys(tags + holders)) + textwrap.fill(
        f'--  Generated by svdgen from the SVDs of {", ".join(chips[:-1])} and {chips[-1]}. The version of each is in '
        f'its {root}. Do not edit: corrections belong into the SVD.',
        79, subsequent_indent='--  ', break_long_words=False, break_on_hyphens=False)


def once(directory, name):
    """Each package once. directory has DEVICE/*.ads. Returns the files of a crate, and for each device its
    directories"""
    found = collections.defaultdict(dict)   # What a package is -> the devices that have it, and their comments
    root = f'{name}.ads'
    for device in sorted(os.listdir(directory)):
        for file in sorted(os.listdir(f'{directory}/{device}')):
            top, text = split(f'{directory}/{device}/{file}')
            #  The root package names the chip and the version of its SVD, so each device has one
            found[file, text, device if file == root else None][device] = top
    files, places = {}, collections.defaultdict(set)
    for (file, text, _), tops in found.items():
        first = next(iter(tops))
        if len(tops) == 1:
            place, top = f'src/{first}', tops[first]
        else:
            place, top = f'src/{file[len(name) + 1:-4]}/{first}', joined(tops.values(), root)
        files[f'{place}/{file}'] = f'{top}\n\n{text}'.encode()
        for device in tops:
            places[device].add(place)
    return files, places


def cases(places):
    return '\n'.join(
        f'      when "{device}" =>\n         Dirs :=\n' + textwrap.fill(
            '(' + ', '.join(f'"{p}"' for p in sorted(dirs)) + ');', 110, initial_indent=' ' * 11,
            subsequent_indent=' ' * 12, break_long_words=False, break_on_hyphens=False)
        for device, dirs in sorted(places.items()))


def verify(crate, directory, name):
    """The crate, as its project file says, gives each device what svdgen made in directory, and no notice is lost"""
    with tarfile.open(crate) as tar:
        files = {m.name.split('/', 1)[1]: tar.extractfile(m).read().decode() for m in tar}
    cases = dict(re.findall(r'when "(.*?)" =>\s+Dirs :=\s+\((.*?)\);', files[f'{name}_sources.gpr'], re.S))
    sources = {p for p in files if p.startswith('src/')}
    unused = set(sources)
    for device in sorted(os.listdir(directory)):
        places = re.findall('"(.*?)"', cases.get(device, ''))
        here = sorted((p for p in sources if os.path.dirname(p) in places), key=os.path.basename)
        unused -= set(here)
        if [os.path.basename(p) for p in here] != sorted(os.listdir(f'{directory}/{device}')):
            raise Failed(f'{crate}: {device} has not the packages that svdgen made')
        whole = split(f'{directory}/{device}/{name}.ads')[0]
        for path in here:
            top, text = split(f'{directory}/{device}/{os.path.basename(path)}')
            now, _, rest = files[path].partition('\n\n')
            if rest != text:
                raise Failed(f'{crate}: {path} is not what svdgen made for {device}')
            #  The version is only in the root package, so the root must have the same comment as this file
            if top != whole or now != top and (path.endswith(f'/{name}.ads') or not all(
                    part in now for part in origin(top)[:2]) or origin(top)[2] not in re.split(
                    ', | and ', now.replace('\n--  ', ' ').split(' from the SVDs of ')[1].split('. ')[0])):
                raise Failed(f'{crate}: {path} lacks something of the comment that svdgen made for {device}')
    if unused:
        raise Failed(f'{crate}: no device has {" ".join(sorted(unused))}')


def copyrights(files):
    """What the SVDs say about their copyright: packages made from them must keep it"""
    found = set()
    for p in files:
        with open(p, encoding='utf-8') as f:
            text = re.search('<licenseText>(.*?)</licenseText>', f.read(), re.S)
        if not text:
            raise Failed(f'{p}: no licenseText')
        found.add(html.unescape(text[1]).strip())
    return ('These packages are made from SVDs with these notices:\n\n' + '\n\n'.join(sorted(found)) + '\n').encode()


def below(directory, before='', programs=()):
    return {f'{before}{os.path.relpath(p, directory)}' + ('*' if p in programs else ''): p
            for p in glob.glob(f'{directory}/**', recursive=True) if os.path.isfile(p)}


def changes(new, previous):
    """What is different in the SVDs. new: DEVICE.svd -> path"""
    if not previous:
        return ['This is the first release.']
    found = glob.glob(f'{previous}/svd-*.tar.gz')
    if len(found) != 1:
        raise Failed(f'{previous}: {len(found)} archives with SVDs')
    with tarfile.open(found[0]) as tar:
        old = {'/'.join(m.name.split('/')[1:]): tar.extractfile(m).read() for m in tar if m.name.endswith('.svd')}
    here = {}
    for n, p in new.items():
        with open(p, 'rb') as f:
            here[n] = f.read()
    names = lambda x: ', '.join(f'`{n[:-4]}`' for n in sorted(x))
    out = [f'- {what}: {names(x)}' for what, x in (
        ('New', here.keys() - old.keys()), ('No longer there', old.keys() - here.keys()),
        ('Changed', {n for n in here.keys() & old.keys() if here[n] != old[n]})) if x]
    return [f'Since {os.path.basename(found[0])[4:-7]}:', '', *(out or ['- No SVD has changed'])]


def pack(version, directory, tool, out, previous):
    if not VERSION.fullmatch(version):
        raise Failed(f'{version} is not yyyy.mm.nnn')
    families = {f.name: sorted(f.devices) for f in svd.families()}
    if families.keys() != FAMILIES.keys():
        raise Failed(f'FAMILIES has {" ".join(FAMILIES)}, the repository {" ".join(families)}')
    all_of_them = sorted(d for ds in families.values() for d in ds)
    there = sorted(os.path.basename(p)[:-4] for p in glob.glob(f'{directory}/*.svd'))
    if there != all_of_them:
        raise Failed(f'{directory} has not exactly the devices of the repository: '
                     f'{" ".join(sorted(set(there) ^ set(all_of_them)))}')
    if os.path.exists(out) and os.listdir(out):
        raise Failed(f'{out} is not empty')
    os.makedirs(out, exist_ok=True)
    crate = semantic(version)
    tool = os.path.normpath(tool)
    svdgen = f'{tool}/svdgen'
    if not os.path.exists(f'{tool}/licenses/README.md'):
        raise Failed(f'{tool} is not from release.py program')
    os.chmod(svdgen, 0o755)                     # GitHub forgets it

    svds = {f'{f}/{d}.svd': f'{directory}/{d}.svd' for f, ds in families.items() for d in ds}
    licences = {l: f'{svd.ROOT}/{l}' for _, _, l in FAMILIES.values()}
    archive(f'{out}/svd-{version}.tar.gz', f'svd-{version}', {**svds, **licences})
    name = f'svdgen-{version}-x86_64-linux'
    archive(f'{out}/{name}.tar.gz', name, {**below(tool, programs=[svdgen]), 'LICENSE': f'{svd.ROOT}/LICENSE',
                                           'README.md': PROGRAM.format(
                                               version=version, repository=REPOSITORY).encode()})

    for f, devices in families.items():
        what, licence, text = FAMILIES[f]
        more = {'name': f'{f}_pac', 'Name': f'{f.capitalize()}_Pac', 'Pac': f'{f.upper()}_PAC', 'family': f,
                'what': what, 'licence': licence, 'crate': crate, 'version': version, 'repository': REPOSITORY,
                'device': devices[0], 'devices': ',\n'.join(f'   "{d}"' for d in devices)}
        with tempfile.TemporaryDirectory() as t, concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
            for _ in pool.map(lambda d: packages(svdgen, f'{directory}/{d}.svd', more['Pac'], f'{t}/{d}'), devices):
                pass
            sources, places = once(t, more['name'])
            #  Only a package with the names of the data sheet has a renaming
            general = GENERAL.format(**more) if any(b' renames ' in s for s in sources.values()) else ''
            general += WIDE if f == 'avr' else ''
            name = f'{more["name"]}-{crate}'
            archive(f'{out}/{name}.tar.gz', name, {
                **sources, 'LICENSE': licences[text], 'alire.toml': MANIFEST.format(**more).encode(),
                'COPYRIGHT': copyrights(f'{directory}/{d}.svd' for d in devices),
                f'{more["name"]}.gpr': PROJECT.format(**more).encode(),
                f'{more["name"]}_sources.gpr': SOURCES.format(cases=cases(places), **more).encode(),
                'README.md': README.format(general=general, **more).encode()})
            verify(f'{out}/{name}.tar.gz', t, more['name'])

    sums = []
    for n in sorted(os.listdir(out)):
        with open(f'{out}/{n}', 'rb') as z:
            sums.append(f'{hashlib.sha256(z.read()).hexdigest()}  {n}\n')
    with open(f'{out}/SHA256SUMS', 'w', encoding='utf-8') as f:
        f.write(''.join(sums))
    with open(f'{out}/NOTES.md', 'w', encoding='utf-8') as f:
        f.write('\n'.join([
            f'Register descriptions of {len(all_of_them)} chips, and the Ada packages made from them.', '',
            *changes(svds, previous), '', '| File | Content |', '|---|---|',
            f'| `svd-{version}.tar.gz` | the SVDs |',
            *(f'| `{f}_pac-{crate}.tar.gz` | registers of {FAMILIES[f][0]} as an Alire crate |' for f in families),
            f'| `svdgen-{version}-x86_64-linux.tar.gz` | the generator, for glibc 2.38 or later and libgmp.so.10 |',
            '',
            f'How to use them is in the [README]({REPOSITORY}/blob/{version}/README.md#releases). '
            'What was compared with what, and what was not, is there too.', '']))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('next')
    p.add_argument('day', nargs='?', type=datetime.date.fromisoformat,
                   default=datetime.datetime.now(datetime.timezone.utc).date())
    p = commands.add_parser('program')
    for n in ('svdgen', 'lock', 'releases', 'out'):
        p.add_argument(n)
    p = commands.add_parser('pack')
    for n in ('version', 'svd', 'program', 'out'):
        p.add_argument(n)
    p.add_argument('--previous')
    a = parser.parse_args()
    try:
        if a.command == 'next':
            print(following(sys.stdin.read().split(), a.day))
        elif a.command == 'program':
            program(a.svdgen, a.lock, a.releases, a.out)
        else:
            pack(a.version, a.svd, a.program, a.out, a.previous)
    except (Failed, svd.Failed) as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main()
