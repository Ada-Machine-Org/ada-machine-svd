#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the fragments of the AVRs from the device packs of Microchip.

    import_avr.py [--check] [-v]

Downloads the packs in avr/sources.json into .cache/, checks their SHA-256, and
writes avr/peripherals/, avr/devices/ and avr/memories.yaml. With --check, writes
nothing. It says whether the files are what the packs give, and whether svdtools
makes exactly the registers, fields, values and interrupts of the packs from them.
For a new release of a pack, change its entry in sources.json and run this again.
avr/additions/ and avr/patches/ are made by hand and stay as they are.
"""
import argparse
import concurrent.futures
import hashlib
import io
import json
import os
import re
import sys
import urllib.request
import zipfile

import atdf
import fragments
import owners
import svd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AVR = f'{ROOT}/avr'


def pack(entry):
    path = f'{ROOT}/.cache/{os.path.basename(entry["url"])}'
    if not os.path.exists(path):
        os.makedirs(f'{ROOT}/.cache', exist_ok=True)
        with urllib.request.urlopen(entry['url'], timeout=120) as r, open(path + '.part', 'wb') as f:
            f.write(r.read())
        os.replace(path + '.part', path)
    with open(path, 'rb') as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != entry['sha256']:
        sys.exit(f'{path}: the SHA-256 is not that of avr/sources.json')
    return zipfile.ZipFile(io.BytesIO(data))


def order(name):
    """ATmega8 before ATmega128: the first chip gives the parts their names"""
    family, number, rest = re.match(r'([a-z]+)(\d+)(.*)', name).groups()
    return family, int(number), rest


def present():
    out = {'memories.yaml'} if os.path.exists(f'{AVR}/memories.yaml') else set()
    for top in ('devices', 'peripherals'):
        for d, _, files in os.walk(f'{AVR}/{top}'):
            out |= {os.path.relpath(f'{d}/{f}', AVR) for f in files}
    return out


def differs(files, devices):
    out = [f'{n}: not as in the packs' for n in sorted(present() ^ files.keys())]
    for n in sorted(present() & files.keys()):
        with open(f'{AVR}/{n}', encoding='utf-8', newline='') as f:
            if f.read() != files[n]:
                out.append(f'{n}: not as in the packs')
    if out:
        return out
    family = svd.Family(AVR)

    def same(dev):
        a, b = fragments.peripherals(devices[dev]), fragments.peripherals(family.vendor(dev))
        return [f'{dev}.{n}: svdtools makes something else' for n in sorted(a.keys() | b.keys())
                if a.get(n) != b.get(n)]
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return [x for l in pool.map(same, devices) for x in l]


def main():
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--check', action='store_true')
    a.add_argument('-v', action='store_true', help='print what the packs do not get right')
    a = a.parse_args()
    with open(f'{AVR}/sources.json', encoding='utf-8') as f:
        sources = json.load(f)
    head, devices = fragments.read(f'{AVR}/device.svd'), {}
    rules = owners.table(AVR)
    for entry in sources['packs']:
        z = pack(entry)
        for n in z.namelist():
            m = re.fullmatch(r'atdf/(AT(?:mega|tiny)\w+)\.atdf', n)
            if m:
                devices[m[1].lower()], notes = atdf.convert(z.open(n), entry['version'], head, rules)
                for x in notes if a.v else ():
                    print(f'{m[1]}: {x}')
    devices = {n: devices[n] for n in sorted(devices, key=order)}
    files = fragments.split(devices)
    if a.check:
        bad = differs(files, devices)
        print('\n'.join(bad) or f'{len(devices)} devices, as in the packs')
        return bool(bad)
    for n in present() - files.keys():
        os.remove(f'{AVR}/{n}')
    for n, data in files.items():
        os.makedirs(os.path.dirname(f'{AVR}/{n}'), exist_ok=True)
        with open(f'{AVR}/{n}', 'w', encoding='utf-8', newline='\n') as f:
            f.write(data)
    print(f'{len(devices)} devices, {len(files) - len(devices) - 1} fragments')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (svd.Failed, fragments.SvdError, atdf.AtdfError, ValueError) as e:
        sys.exit(str(e))
