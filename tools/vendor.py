# SPDX-License-Identifier: Apache-2.0
"""What the import of every vendor needs: downloads, and the files of a family."""
import concurrent.futures
import hashlib
import json
import os
import sys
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


def present(path):
    out = {'memories.yaml'} if os.path.exists(f'{path}/memories.yaml') else set()
    for top in ('devices', 'peripherals'):
        for d, _, files in os.walk(f'{path}/{top}'):
            out |= {os.path.relpath(f'{d}/{f}', path) for f in files}
    return out


def differs(path, files, devices):
    """What in the repository is not what the vendor gives"""
    out = [f'{n}: not as from the vendor' for n in sorted(present(path) ^ files.keys())]
    for n in sorted(present(path) & files.keys()):
        with open(f'{path}/{n}', encoding='utf-8', newline='') as f:
            if f.read() != files[n]:
                out.append(f'{n}: not as from the vendor')
    if out:
        return out
    family = svd.Family(path)

    def same(dev):
        a, b = fragments.peripherals(devices[dev]), fragments.peripherals(family.vendor(dev))
        return [f'{dev}.{n}: svdtools makes something else' for n in sorted(a.keys() | b.keys())
                if a.get(n) != b.get(n)] + [f'{dev}: another {t}' for t in ('name', 'cpu') if
                                            fragments.plain(devices[dev].find(t)) != fragments.plain(family.vendor(dev).find(t))] + \
            [f'{dev}: another {t} in device.svd' for t in ('resetValue', 'resetMask', 'width', 'addressUnitBits')
             if devices[dev].findtext(t) and int(devices[dev].findtext(t), 0) != int(family.vendor(dev).findtext(t), 0)]
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return [x for l in pool.map(same, devices) for x in l]


def store(family, devices, licence, tool, check):
    """Write the fragments of all devices of a family, or only compare them. Returns the exit code"""
    path = f'{ROOT}/{family}'
    files = fragments.split(devices, fragments.read(f'{path}/device.svd'), licence, tool)
    if check:
        bad = differs(path, files, devices)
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
