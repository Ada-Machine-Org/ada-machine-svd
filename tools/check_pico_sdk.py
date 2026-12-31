#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare RP2040 and RP2350 with the C headers of the pico-sdk.

    check_pico_sdk.py SDK SVD-DIR

SDK is a checkout of the release in rp/sources.json. Compares every register,
field, reset value, access, value and interrupt in both directions. The headers
say more than the SVD about the access: "SC" is a bit that clears itself.
"""
import collections
import fnmatch
import glob
import os
import re
import sys

import fragments

HEADERS = {'I2C0': 'i2c', 'PIO0': 'pio', 'PLL_SYS': 'pll', 'SPI0': 'spi', 'TIMER0': 'timer', 'UART0': 'uart',
           'XIP_CTRL': 'xip', 'EPPB': 'm33_eppb', 'OTP_DATA_RAW': 'otp_data'}
BASES = {'SSI': 'XIP_SSI', 'USB': 'USBCTRL_REGS', 'USB_DEVICE_DPRAM': 'USBCTRL_DPRAM', 'QMI': 'XIP_QMI', 'SIO_NS': 'SIO_NONSEC',
         'PPB_NS': 'PPB_NONSEC'}
#  Memory, a second address of a peripheral, or without a description
OTHER_BASES = {'ROM', 'XIP', 'XIP_*', 'SRAM*', 'USBCTRL', 'OTP_DATA*', 'CORESIGHT_*', 'DFT', 'HSTX_FIFO'}
#  Not in the address space of the processor: the debug port, and registers of the RISC-V cores
NOT_MAPPED = {'riscv_dm', 'rp_ap', 'rvcsr'}
ACCESS = {'RW': ('read-write', None), 'RO': ('read-only', None), 'WO': ('write-only', None),
          'RF': ('read-only', None), 'WF': ('write-only', None), 'RWF': ('read-write', None),
          'WC': ('read-write', 'oneToClear'), 'SC': ('read-write', 'modify')}
#  The headers are as wrong as the SVD here. rp/patches says where it is from
WRITING = {
    'clear': 'BUSCTRL.PERFCTR?.* DMA.CH*_DBG_CTDREQ.* PPB.SYST_CVR.CURRENT UART0.UARTRSR.* XIP_CTRL.CTR_HIT.* '
             'XIP_CTRL.CTR_ACC.*',
    'oneToClear': 'CORESIGHT_TRACE.CTRL_STATUS.TRACE_CAPTURE_FIFO_OVERFLOW PPB.NVIC_IC[EP]R*.* PPB.ICSR.PEND*CLR '
                  'PPB.[CHDS]FSR.* SIO.RISCV_SOFTIRQ.CORE?_CLR TRNG.RNG_ICR.EHR_VALID TRNG.RNG_ICR.CRNGT_ERR '
                  'TRNG.RNG_ICR.VN_ERR',
    'oneToSet': 'PPB.NVIC_IS[EP]R*.* PPB.ICSR.PEND*SET PPB.ICSR.NMIPENDSET SIO.RISCV_SOFTIRQ.CORE?_SET'}

#  Reading these changes something too: SVD of the vendor for SBPI_RDATA, SPINLOCK and TIMELR, rp/patches for the others
READING = ('BOOTRAM.BOOTLOCK?.* I2C0.IC_DATA_CMD.DAT I2C0.IC_CLR_*.* OTP.SBPI_RDATA_?.* PPB.DHCSR.S_RESET_ST '
           'PPB.DHCSR.S_RETIRE_ST PPB.DWT_FUNCTION?.MATCHED PPB.SYST_CSR.COUNTFLAG SIO.DIV_QUOTIENT.* '
           'SIO.INTERP?_POP_*.* SIO.SPINLOCK[0-9]*.* SSI.DR0.DR SSI.*ICR.* TIMER.TIMELR.* TIMER0.TIMELR.* '
           'TRNG.EHR_DATA5.* USB.SOF_RD.COUNT').split()


def writing(name):
    """Access and what writing does, if the header is wrong about it"""
    for how, names in WRITING.items():
        if any(fnmatch.fnmatchcase(name, n) for n in names.split()):
            return 'read-write', how
    return None


def macros(path):
    """name -> number or text, of a header"""
    out = {}
    with open(path, encoding='utf-8') as f:
        for l in f:
            m = re.match(r'#define (\w+)\s+(?:_u\((\w+)\)|"(.*)"|(\d+)$)', l)
            if m:
                out[m[1]] = m[3] if m[3] is not None else int(m[2] or m[4], 0)
    return out


def compare(chip, sdk, svd):
    bad, counts = [], collections.Counter()
    headers = {os.path.basename(p)[:-2]: macros(p)
               for p in glob.glob(f'{sdk}/src/{chip}/hardware_regs/include/hardware/regs/*.h')}
    if not headers:
        sys.exit(f'{sdk}: no headers for {chip}')
    pers = fragments.peripherals(fragments.read(svd))
    left = {(h, n.rsplit('_', 1)[0]) for h, x in headers.items() for n in x
            if n.endswith(('_OFFSET', '_ROW')) and f'{n.rsplit("_", 1)[0]}_BITS' in x and h not in NOT_MAPPED}
    seen, irqs, bases = set(), {}, {n[:-5] for n in headers['addressmap'] if n.endswith('_BASE')}

    def differ(where, mine, theirs):
        if mine != theirs:
            bad.append(f'{chip} {where}: {mine}, but {theirs} in the header')

    for p, x in pers.items():
        irqs.update({n: i['value'] for n, i in x['interrupts'].items()})
        if p == 'VIRTUAL':              # Only for interrupts without a peripheral
            continue
        maps = headers['addressmap']
        differ(p, x['baseAddress'], maps.get(f'{BASES.get(p, p)}_BASE'))
        bases.discard(BASES.get(p, p))
        if x['derivedFrom']:
            differ(f'{p} is derived from', *(re.sub(r'(\d|_NS|_USB|_SYS)$', '', n) for n in (x['derivedFrom'], p)))
            continue
        name = HEADERS.get(p, p.lower())
        if name == 'ppb':
            name = 'm33' if 'm33' in headers else 'm0plus'
        have = headers[name]
        for r, y in x['registers'].items():
            full, where = f'{name.upper()}_{r}', f'{p}.{r}'
            if (name, full) not in left | seen:
                bad.append(f'{chip} {where} is not in the header')
                continue
            left.discard((name, full))
            seen.add((name, full))
            counts['registers'] += 1
            offset = have.get(f'{full}_OFFSET')
            if offset is None:
                offset = have[f'{full}_ROW'] * (4 if p == 'OTP_DATA_RAW' else 2)
            differ(where, y['addressOffset'], offset)
            differ(f'{where} reset', '-' if y['resetMask'] == 0 else y['resetValue'], have[f'{full}_RESET'])
            lows, mask = {n for n in have if n.startswith(f'{full}_') and n.endswith('_LSB')
                          and have[f'{n[:-4]}_ACCESS'] != '-'}, 0
            for f, z in y['fields'].items():
                counts['fields'] += 1
                if (p, f) == ('OTP_DATA_RAW', 'ECC'):        # The header has only the 16 bits without it
                    differ(f'{where}.{f}', (z['bitOffset'], z['bitWidth']), (16, 8))
                    continue
                one = full if f == r and f'{full}_{f}_LSB' not in have else f'{full}_{f}'
                if f'{one}_LSB' not in have:
                    bad.append(f'{chip} {where}.{f} is not in the header')
                    continue
                lows.discard(f'{one}_LSB')
                low, high = z['bitOffset'], z['bitOffset'] + z['bitWidth'] - 1
                mask |= (2 << high) - (1 << low)
                differ(f'{where}.{f}', (high, low), (have[f'{one}_MSB'], have[f'{one}_LSB']))
                access = have[f'{one}_ACCESS']
                differ(f'{where}.{f} {access}', (z['access'], z['modifiedWriteValues']),
                       writing(f'{where}.{f}') or ACCESS[access])
                reads = access in ('RF', 'RWF') or any(fnmatch.fnmatchcase(f'{where}.{f}', n) for n in READING)
                differ(f'{where}.{f} {access}: reading changes something', bool(z['readAction']), reads)
                values = {n[len(one) + 7:]: v for n, v in have.items() if n.startswith(f'{one}_VALUE_')}
                counts['values'] += len(values)
                differ(f'{where}.{f} values', {n.upper(): v for n, (v, _) in z['values'].items()},
                       {f'V{n}' if n[0].isdigit() else n: v for n, v in values.items()})
            differ(f'{where} bits', mask, have[f'{full}_BITS'])
            bad += [f'{chip} {where}: {n[:-4]} is only in the header' for n in sorted(lows)
                    if not any(n.startswith(f'{b}_') and len(b) > len(full) for h, b in left | seen if h == name)]
    bad += [f'{chip} {n} is only in the header {h}' for h, n in sorted(left)]
    bad += [f'{chip} {n} is only in the header addressmap' for n in sorted(bases)
            if not any(fnmatch.fnmatchcase(n, o) for o in OTHER_BASES)]
    differ('interrupts', irqs, {n: v for n, v in headers['intctrl'].items() if isinstance(v, int)})
    counts['interrupts'] = len(irqs)
    print(f'{chip}: ' + ', '.join(f'{n} {k}' for k, n in counts.items()))
    return bad


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    bad = [x for c in ('rp2040', 'rp2350') for x in compare(c, sys.argv[1], f'{sys.argv[2]}/{c}.svd')]
    print('\n'.join(bad) or 'as in the headers')
    return bool(bad)


if __name__ == '__main__':
    sys.exit(main())
