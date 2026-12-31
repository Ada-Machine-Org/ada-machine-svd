# ada-machine-svd

Register descriptions in [CMSIS-SVD](https://open-cmsis-pack.github.io/svd-spec/main/index.html)
for the chips that [Ada-Machine](https://github.com/Ada-Machine-Org/ada-machine) supports, also
for those whose vendor publishes no SVD. Register packages in Ada are generated from them with
[`generator/`](generator/README.md). Generated code has no place here.

| Family | Devices | Made from |
|---|---|---|
| `avr` | 208 ATmega and ATtiny | 196 from the device files (ATDF) of Microchip, 12 by hand |

## What is shared is there once

The complete SVDs of the 208 AVRs have 29 MB, and nearly all of it is repetition: chips have the
same peripherals, and variants of a peripheral differ in a few registers. So the repository does
not hold complete SVDs but fragments, 2.8 MB, in the YAML notation of
[svdtools](https://github.com/rust-embedded/svdtools):

| File | Content |
|---|---|
| `FAMILY/device.svd` | what is the same in every SVD of the family |
| `FAMILY/peripherals/MODULE/*.yaml` | registers with their fields and values, or interrupts, that always occur together |
| `FAMILY/devices/DEVICE.yaml` | one chip: its peripherals with their addresses, its interrupts, and the fragments of each peripheral |
| `FAMILY/additions/DEVICE.yaml` | the same for a chip whose vendor has no device file with a free licence, made by hand |
| `FAMILY/memories*.yaml` | memories and signatures, for which SVD has no place |
| `FAMILY/patches/*.yaml` | corrections |

```yaml
# avr/devices/attiny817.yaml
_add:
  SPI0: {description: Serial Peripheral Interface, groupName: SPI, baseAddress: 0x0820, ...}
SPI0:
  _include:
    - ../peripherals/spi/ctrlb.yaml
    - ../peripherals/spi/intflags.yaml
    - ../peripherals/spi/ctrla-atmega3208.yaml
```

Two registers of a module are in the same fragment if exactly the same peripherals have both. A fragment has the
name of its first register, and if several begin with it, also that of the first chip that uses it:
`ucsrc-attiny2313.yaml`.

## Using it

```bash
python3 tools/svd.py build atmega328p     # build/svd/atmega328p.svd; without a name: all of them
```

This needs Python 3.10 or later, PyYAML, and svdtools (release and SHA-256 in `tools/tools.env`). The
result is an ordinary SVD, valid against the schema of Arm, with memories and signature in
`<vendorExtensions>`. `svdtools patch avr/devices/atmega328p.yaml out.svd` works too, but gives the chip
without them and without the patches.

## Changing it

`devices/`, `peripherals/` and `memories.yaml` of the AVRs are made from the packs of Microchip and never edited:

```bash
python3 tools/import_avr.py               # again, after a change in avr/sources.json
```

- **The vendor is wrong:** add a patch. It names its devices, so one file corrects all of them.
- **The vendor has no file, or none with a free licence:** add a device to `additions/`. It includes the fragments of similar
  chips, and has the other registers in itself.

Both begin with a header, which `svd.py check` wants to see:

```yaml
# source: where this is from: the document, its revision and the section
# status: unverified                 (or verified-CHIP-YYYY-MM-DD, tried on that chip)
# owner: who can answer questions
# devices: attiny2313a attiny4313    (only patches; wildcards are fine)
```

Before a commit:

```bash
python3 tools/svd.py check                # schema, svdtools, overlapping registers and fields, unused fragments
```

This also needs `xmllint`. No check knows whether the values, access and reset values of a file made by
hand are right: a second person should compare them with the data sheet.

For the AVRs, CI also checks that svdtools makes from the fragments exactly what the packs say, and
compares the registers, vectors, memories and signatures with the headers of
[avr-libc](https://github.com/avrdudes/avr-libc). For the older chips it also compares the bits of each
register in both directions. For those with UPDI it only compares the masks that both know by the same
name. `avr/differences.txt` has the differences that are known, and who is right. A new difference
fails, and so does one that no longer exists.

A change of a SVD can also break the packages made from it, so CI makes and compiles those of every
chip.

## Versions

Data of many vendors has no common compatibility that a semantic version could promise. A version is
a date and a number: `yyyy.mm.nnn`, for example `2027.01.001`. `nnn` counts the versions of the month.

## Licence

Apache-2.0, see `LICENSE`. Sources of the data:

| Part | From | Licence |
|---|---|---|
| `avr/peripherals`, `avr/devices` | ATmega_DFP and ATtiny_DFP of Microchip, versions and SHA-256 in `avr/sources.json` | Apache-2.0 |
| `avr/additions` | fragments of the above; addresses, bits and vectors after avr-libc (Modified BSD) | Apache-2.0 |
| `avr/patches` | what the header of each file names | Apache-2.0 |
| `schema/CMSIS-SVD.xsd` | Arm, CMSIS 1.3.9 | Apache-2.0 |
