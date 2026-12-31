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
import io
import re
import sys
import zipfile

import atdf
import fragments
import owners
import svd
import vendor


def order(name):
    """ATmega8 before ATmega128: the first chip gives the parts their names"""
    family, number, rest = re.match(r'([a-z]+)(\d+)(.*)', name).groups()
    return family, int(number), rest


def main():
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--check', action='store_true')
    a.add_argument('-v', action='store_true', help='print what the packs do not get right')
    a = a.parse_args()
    sources = vendor.sources('avr')
    head, devices = fragments.read(f'{vendor.ROOT}/avr/device.svd'), {}
    rules = owners.table(f'{vendor.ROOT}/avr')
    for entry in sources['packs']:
        z = zipfile.ZipFile(io.BytesIO(vendor.download(entry)))
        for n in z.namelist():
            m = re.fullmatch(r'atdf/(AT(?:mega|tiny)\w+)\.atdf', n)
            if m:
                devices[m[1].lower()], notes = atdf.convert(z.open(n), entry['version'], head, rules)
                for x in notes if a.v else ():
                    print(f'{m[1]}: {x}')
    devices = {n: devices[n] for n in sorted(devices, key=order)}
    return vendor.store('avr', devices, 'Apache-2.0', 'import_avr.py', a.check)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (svd.Failed, fragments.SvdError, atdf.AtdfError, ValueError) as e:
        sys.exit(str(e))
