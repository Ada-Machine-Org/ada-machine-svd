#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the fragments of a family from the SVD files of its vendor.

    import_svd.py [--check] FAMILY...

Downloads the files in FAMILY/sources.json into .cache/, checks their SHA-256, and
writes FAMILY/peripherals/ and FAMILY/devices/. With --check, writes nothing. It
says whether the files are what the vendor gives, and whether svdtools makes
exactly the registers, fields, values and interrupts of the vendor from them.
FAMILY/patches/ is made by hand and stays as it is.

What is not as the vendor has it, because svdtools can't write it, or for the
fragments:

- Text has no line breaks.
- The name of a value begins with a letter: V8K for 8K.
- A peripheral has a groupName. If there is none, it is the name without the
  number at its end, and that of a derived peripheral is that of the other one.
"""
import argparse
import io
import re
import sys

import fragments
import svd
import vendor


def convert(data):
    root = fragments.read(io.BytesIO(data))
    for x in root.iter():
        if x.text:
            x.text = ' '.join(x.text.split())
    for x in root.find('cpu'):
        if x.tag.endswith('Present') or x.tag == 'vendorSystickConfig':
            x.text = {'0': 'false', '1': 'true'}.get(x.text, x.text)
    for x in root.iter('enumeratedValue'):
        if x.findtext('name')[0].isdigit():
            x.find('name').text = 'V' + x.findtext('name')
    groups = {}
    for p in root.iter('peripheral'):
        name = p.findtext('name')
        groups[name] = p.findtext('groupName') or groups.get(p.get('derivedFrom')) or \
            re.sub(r'^([A-Z]+\d?[A-Z]+)\d$', r'\1', name)
        if p.find('groupName') is None:
            fragments.ET.SubElement(p, 'groupName').text = groups[name]
    return root


def main():
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--check', action='store_true')
    a.add_argument('family', nargs='+')
    a = a.parse_args()
    bad = 0
    for family in a.family:
        sources = vendor.sources(family)
        devices = {e['device']: convert(vendor.download(e)) for e in sources['svd']}
        bad |= vendor.store(family, devices, sources['licence'], 'import_svd.py', a.check)
    return bad


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (svd.Failed, fragments.SvdError) as e:
        sys.exit(str(e))
