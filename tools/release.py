#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the files of a release.

    release.py next [YYYY-MM-DD]
    release.py program SVDGEN LOCK RELEASES OUT
    release.py pack VERSION SVD PROGRAM OUT [--url URL] [--previous DIR]

next reads the tags of the repository from standard input, and prints the version after them.

program copies svdgen to OUT without debug information, with the licences of the libraries in it.
LOCK is alire/alire.lock of the generator, RELEASES the directory where Alire has the sources.

pack makes in OUT, from the built SVDs in SVD (flat, as from svd.py build) and what program made:

    svd-VERSION.tar.gz                     the SVDs, a directory for each family
    svdgen-VERSION-x86_64-linux.tar.gz     the generator
    FAMILY_pac-CRATE.tar.gz                the register packages of a family as an Alire crate
    alire-index-VERSION.tar.gz             an Alire index with these crates
    SHA256SUMS, NOTES.md

--url is where the archives of the crates will be, --previous a directory with the svd archive of the
release before. The same input gives the same archives, byte by byte.
"""
import argparse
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
import tomllib

import svd

VERSION = re.compile(r'(\d{4})\.(0[1-9]|1[0-2])\.(\d{3})')
REPOSITORY = 'https://github.com/Ada-Machine-Org/ada-machine-svd'
#  Family -> what the crate is for (at most 72 characters with the text around it), licence and its file
FAMILIES = {'avr': ('ATmega and ATtiny', 'Apache-2.0', 'LICENSE'),
            'rp': ('RP2040 and RP2350', 'BSD-3-Clause', 'rp/LICENSE'),
            'stm32': ('STM32F401, F407, F411 and F446', 'Apache-2.0', 'LICENSE')}

MANIFEST = '''\
name = "{name}"
description = "Registers of {what} in Ada and SPARK"
version = "{crate}"
licenses = "{licence}"
website = "{repository}"
authors = ["Ada-Machine-Org"]
maintainers = ["Manuel Stahl <thymythos@googlemail.com>"]
maintainers-logins = ["ThyMYthOS"]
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

project {Name} is

   --  Package specifications without elaboration code. But the compiler makes functions for their types,
   --  so link the program with -Wl,--gc-sections
   for Source_Dirs use ("src/" & {Name}_Config.Device);
   for Object_Dir use "obj/" & {Name}_Config.Device;
   for Create_Missing_Dirs use "True";

   package Compiler is
      for Default_Switches ("Ada") use ("-gnat2022");
   end Compiler;

end {Name};
'''

README = '''\
# {name}

The registers of {what} as packages in Ada and SPARK, made by svdgen from the SVDs of
[ada-machine-svd]({repository}), version {version}. The package is `{Pac}`, with a child for each
kind of peripheral, whatever the chip is. Choose the chip in the `alire.toml` of your program:

```toml
[configuration.values]
{name}.Device = "{device}"
```

The packages have no elaboration code, but the compiler makes functions for their types, and the linker takes
all of a package that is used, up to some 10 KB. Leave out what nobody calls, in the project of the program:

```ada
package Linker is
   for Default_Switches ("Ada") use ("-Wl,--gc-sections");
end Linker;
```

`COPYRIGHT` has the notices of the SVDs that the packages are made from.

Without Alire, add `src/DEVICE` to the source directories, and compile with `-gnat2022`.

A version is a date and says nothing about compatibility, so depend on exactly one: `{name} = "={crate}"`.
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


def pack(version, directory, tool, out, url, previous):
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
    url, crate = url or f'{REPOSITORY}/releases/download/{version}', semantic(version)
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

    index = {'index.toml': b'version = "1.4.0"\n'}
    for f, devices in families.items():
        what, licence, text = FAMILIES[f]
        more = {'name': f'{f}_pac', 'Name': f'{f.capitalize()}_Pac', 'Pac': f'{f.upper()}_PAC', 'family': f,
                'what': what, 'licence': licence, 'crate': crate, 'version': version, 'repository': REPOSITORY,
                'device': devices[0], 'devices': ',\n'.join(f'   "{d}"' for d in devices)}
        manifest = MANIFEST.format(**more)
        with tempfile.TemporaryDirectory() as t, concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
            for _ in pool.map(lambda d: packages(svdgen, f'{directory}/{d}.svd', more['Pac'], f'{t}/{d}'), devices):
                pass
            name = f'{more["name"]}-{crate}'
            archive(f'{out}/{name}.tar.gz', name, {
                **below(t, 'src/'), 'LICENSE': licences[text], 'alire.toml': manifest.encode(),
                'COPYRIGHT': copyrights(f'{directory}/{d}.svd' for d in devices),
                f'{more["name"]}.gpr': PROJECT.format(**more).encode(), 'README.md': README.format(**more).encode()})
        with open(f'{out}/{name}.tar.gz', 'rb') as z:
            digest = hashlib.sha512(z.read()).hexdigest()
        index[f'{f[:2]}/{more["name"]}/{name}.toml'] = (
            f'{manifest}\n[origin]\nurl = "{url}/{name}.tar.gz"\nhashes = ["sha512:{digest}"]\n').encode()
    archive(f'{out}/alire-index-{version}.tar.gz', f'alire-index-{version}', index)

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
            f'| `alire-index-{version}.tar.gz` | Alire index with these crates |',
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
    p.add_argument('--url')
    p.add_argument('--previous')
    a = parser.parse_args()
    try:
        if a.command == 'next':
            print(following(sys.stdin.read().split(), a.day))
        elif a.command == 'program':
            program(a.svdgen, a.lock, a.releases, a.out)
        else:
            pack(a.version, a.svd, a.program, a.out, a.url, a.previous)
    except (Failed, svd.Failed) as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main()
