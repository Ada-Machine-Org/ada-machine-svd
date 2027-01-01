# SPDX-License-Identifier: Apache-2.0
"""What the import of every vendor needs: downloads, and the files of a family."""
import collections
import concurrent.futures
import fnmatch
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.request

import fragments
import svd

ROOT = svd.ROOT


def sources(family):
    with open(f'{ROOT}/{family}/sources.json', encoding='utf-8') as f:
        return json.load(f)


def download(entry):
    """The file of an entry of sources.json, from .cache/ if it is there"""
    path = f'{ROOT}/.cache/{entry["sha256"][:16]}-{os.path.basename(entry["url"])}'
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except FileNotFoundError:
        with urllib.request.urlopen(entry['url'], timeout=120) as r:
            data = r.read()
    if hashlib.sha256(data).hexdigest() != entry['sha256']:
        if os.path.exists(path):
            os.remove(path)
        sys.exit(f'{entry["url"]}: the SHA-256 is not that of sources.json')
    if not os.path.exists(path):
        os.makedirs(f'{ROOT}/.cache', exist_ok=True)
        with open(path + '.part', 'wb') as f:
            f.write(data)
        os.replace(path + '.part', path)
    return data


def checkout(entry):
    """The directory with a commit of a repository, in .cache/"""
    path = f'{ROOT}/.cache/{os.path.basename(entry["url"])}-{entry["commit"][:16]}'
    if not os.path.exists(path):
        os.makedirs(f'{ROOT}/.cache', exist_ok=True)
        with tempfile.TemporaryDirectory(dir=f'{ROOT}/.cache') as t:
            for c in (['init', '-q'], ['fetch', '-q', '--depth', '1', entry['url'], entry['commit']],
                      ['checkout', '-q', '--detach', entry['commit']]):
                subprocess.run(['git', '-C', t, *c], check=True)
            os.rename(t, path)
            os.mkdir(t)
    return path


def expanded(root):
    """The peripherals as svdtools reads them, without arrays and derivedFrom"""
    with tempfile.TemporaryDirectory() as t:
        fragments.write(f'{t}/in.svd', root)
        svd.run(['svdtools', 'convert', f'{t}/in.svd', f'{t}/out.svd', '--expand'])
        return fragments.peripherals(fragments.read(f'{t}/out.svd'))


def present(path):
    out = {'memories.yaml'} if os.path.exists(f'{path}/memories.yaml') else set()
    for top in ('devices', 'peripherals'):
        for d, _, files in os.walk(f'{path}/{top}'):
            out |= {os.path.relpath(f'{d}/{f}', path) for f in files}
    return out


def difference(mine, theirs, where=''):
    """What two descriptions of the same thing don't have in common"""
    if isinstance(mine, dict) and isinstance(theirs, dict):
        return [x for k in sorted(mine.keys() | theirs.keys(), key=str)
                for x in difference(mine.get(k), theirs.get(k), f'{where}.{k}')]
    return [] if mine == theirs else [f'{where}: svdtools makes {str(mine)[:60]} from the fragments, not {str(theirs)[:60]}']


def differs(path, files, devices, originals):
    """What in the repository is not what the vendor gives. originals: before derivedFrom was replaced"""
    out = [f'{n}: not as from the vendor' for n in sorted(present(path) ^ files.keys())]
    for n in sorted(present(path) & files.keys()):
        with open(f'{path}/{n}', encoding='utf-8', newline='') as f:
            if f.read() != files[n]:
                out.append(f'{n}: not as from the vendor')
    if out:
        return out
    family = svd.Family(path)

    def same(dev):
        mine, theirs = family.vendor(dev), devices[dev]
        out = [f'{dev}: another {t}' for t in ('name', 'cpu')
               if fragments.plain(mine.find(t)) != fragments.plain(theirs.find(t))]
        out += [f'{dev}: another {t} in device.svd' for t in ('resetValue', 'resetMask', 'width', 'addressUnitBits')
                if theirs.findtext(t) and int(theirs.findtext(t), 0) != int(mine.findtext(t), 0)]
        pairs = [(fragments.peripherals(mine), fragments.peripherals(theirs))]
        if dev in originals:
            pairs.append((expanded(mine), expanded(originals[dev])))
        return out + [f'{dev}{d}' for a, b in pairs for d in difference(a, b)]
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return [x for l in pool.map(same, devices) for x in l]


def report(path, found, devices):
    """Compare differences from the headers of a vendor, (text, device), with the known ones in a file. There, a
    device may be a pattern. Prints what is new and what no longer exists, and returns whether there is something"""
    known = set()
    with open(path, encoding='utf-8') as f:
        for l in f:
            if l.strip() and l[0] != '#':
                what, _, chips = l.strip().rpartition(': ')
                known |= {(what, d) for c in chips.split() for d in fnmatch.filter(devices, c) or [c]}
    for before, what in ('', found - known), ('no longer: ', known - found):
        chips = collections.defaultdict(list)
        for l, dev in sorted(what):
            chips[l].append(dev)
        for l, devs in chips.items():
            print(f'{before}{l}: {" ".join(devs)}')
    print(f'{len(found)} differences, {len(found - known)} of them new', file=sys.stderr)
    return bool(found ^ known)


def store(family, devices, licence, tool, check, originals={}):
    """Write the fragments of all devices of a family, or only compare them. Returns the exit code"""
    path = f'{ROOT}/{family}'
    files = fragments.split(devices, fragments.read(f'{path}/device.svd'), licence, tool)
    if check:
        bad = differs(path, files, devices, originals)
        print('\n'.join(bad) or f'{family}: {len(devices)} devices, as from the vendor')
        return bool(bad)
    for n in present(path) - files.keys():
        os.remove(f'{path}/{n}')
    for n, data in files.items():
        os.makedirs(os.path.dirname(f'{path}/{n}'), exist_ok=True)
        with open(f'{path}/{n}', 'w', encoding='utf-8', newline='\n') as f:
            f.write(data)
    print(f'{family}: {len(devices)} devices, {sum(n.startswith("peripherals/") for n in files)} fragments')
    return 0
