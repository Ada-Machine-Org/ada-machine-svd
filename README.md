# ada-machine-svd

Register descriptions in [CMSIS-SVD](https://open-cmsis-pack.github.io/svd-spec/main/index.html)
for the chips that [Ada-Machine](https://github.com/Ada-Machine-Org/ada-machine) supports, also
for those whose vendor publishes no SVD. Register packages in Ada are generated from them with
[`generator/`](generator/README.md). Generated code has no place here.

| Family | Devices | Made from |
|---|---|---|
| `avr` | 208 ATmega and ATtiny | 196 from the device files (ATDF) of Microchip, 12 by hand |
| `rp` | RP2040 and RP2350 | the SVDs in the SDK of Raspberry Pi |
| `stm32` | STM32F401, F407, F411 and F446 | the SVDs of ST with the corrections of [stm32-rs](https://github.com/stm32-rs/stm32-rs) |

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

`devices/`, `peripherals/` and `memories.yaml` are made from the files of the vendor and never edited.
After a change in `FAMILY/sources.json`:

```bash
python3 tools/import_avr.py               # avr, from the packs of Microchip
```

```bash
python3 tools/import_svd.py rp stm32      # families whose vendor has SVDs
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

For the RPs, CI does the same with the SVDs of the vendor, and compares every register, field, value,
access, reset value and interrupt with the C headers of the
[pico-sdk](https://github.com/raspberrypi/pico-sdk). They come from the same source, so this finds
mistakes of the conversion, but hardly any of the vendor. The headers know which bits clear themselves,
though, and the SVD doesn't: `rp/patches` has these, what a read changes, and which flags are cleared by
writing. Where the headers are wrong as well, the script has a list. The SVD of the RP2350 has no
registers that only a RISC-V core can reach with CSR instructions, and none of them has the aliases for
atomic access (XOR at 0x1000, SET at 0x2000, CLR at 0x3000).

For the STM32, the import takes the SVDs of ST, lets svdtools apply the patches of stm32-rs, and makes the
fragments from the result. CI compares the names and addresses of registers, their bits and the interrupts
in both directions with the C headers of
[cmsis_device_f4](https://github.com/STMicroelectronics/cmsis_device_f4), but not access, most reset values
or the meaning of values: the headers don't have these. They describe all timers together, so a bit that only
one of them has lost is not found. The differences that remain are in
`stm32/differences.txt`. What a read changes, which flags are cleared by writing, and some values are in
`stm32/patches`, mostly from the [HAL of ST](https://github.com/STMicroelectronics/stm32f4xx-hal-driver). One SVD is for several chips, and `STM32F407` is also the one for the STM32F417.

A change of a SVD can also break the packages made from it, so CI makes and compiles those of every
chip.

## Versions

Data of many vendors has no common compatibility that a semantic version could promise. A version is
a date and a number: `yyyy.mm.nnn`, for example `2027.01.001`. `nnn` counts the versions of the month.

## Releases

Nobody has to build anything to use the data. A
[release](https://github.com/Ada-Machine-Org/ada-machine-svd/releases) has

| File | Content |
|---|---|
| `svd-VERSION.tar.gz` | the SVDs of all chips |
| `FAMILY_pac-CRATE.tar.gz` | the register packages of a family, as an [Alire](https://alire.ada.dev) crate |
| `alire-index-VERSION.tar.gz` | an Alire index with these crates |
| `svdgen-VERSION-x86_64-linux.tar.gz` | the generator, with the licences of the libraries in it. Needs glibc 2.38 or later and libgmp.so.10 (`libgmp10` in Debian and Ubuntu) |
| `SHA256SUMS` | checksums |

Alire wants a semantic version, and that has no zeros in front: the crates of `2027.01.001` are `2027.1.1`.
Unpack the index:

```bash
mkdir -p ~/ada-machine-index
```

```bash
tar -xzf alire-index-2027.01.001.tar.gz -C ~/ada-machine-index --strip-components=1
```

Once, tell Alire where it is:

```bash
alr index --add file://$HOME/ada-machine-index --name ada_machine_svd
```

For a later release, unpack its index into the same directory. A program that depends on an older version still
needs the index of that one, too.

```bash
alr with stm32_pac=2027.1.1
```

Then choose the chip in `alire.toml`. The package is `STM32_PAC` for all of the family, with a child for
each kind of peripheral:

```toml
[configuration.values]
stm32_pac.Device = "stm32f446"
```

Link the program with `-Wl,--gc-sections`, or it has functions for all types of the packages that it uses.

A runtime should not depend on a crate. It takes the SVDs and `svdgen private`, and keeps the result.

To make a release, start the workflow `release` on `main`. It runs all checks, makes the files, and uses the
crates from Alire. Only with `publish` it also makes the tag and the release; without, the files are an
artifact of the run. The notes say which SVDs have changed. If a workflow changes on `main` in the meantime, GitHub refuses
the release, and a new run is needed.

## Licence

Apache-2.0, see `LICENSE`, except for the data in `rp`. Sources of the data:

| Part | From | Licence |
|---|---|---|
| `avr/peripherals`, `avr/devices` | ATmega_DFP and ATtiny_DFP of Microchip, versions and SHA-256 in `avr/sources.json` | Apache-2.0 |
| `avr/additions` | fragments of the above; addresses, bits and vectors after avr-libc (Modified BSD) | Apache-2.0 |
| `avr/patches` | what the header of each file names | Apache-2.0 |
| `rp` | pico-sdk of Raspberry Pi, commit and SHA-256 in `rp/sources.json` | BSD-3-Clause, see `rp/LICENSE` |
| `stm32` | SVDs of ST, corrected by stm32-rs (MIT or Apache-2.0), commit in `stm32/sources.json` | Apache-2.0 |
| `schema/CMSIS-SVD.xsd` | Arm, CMSIS 1.3.9 | Apache-2.0 |
