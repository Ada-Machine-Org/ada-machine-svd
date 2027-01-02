# ada-machine-svd

Register descriptions in [CMSIS-SVD](https://open-cmsis-pack.github.io/svd-spec/main/index.html)
for the chips that [Ada-Machine](https://github.com/Ada-Machine-Org/ada-machine) supports, also
for those whose vendor publishes no SVD. Register packages in Ada are generated from them with
[`generator/`](generator/README.md). Generated code has no place here.

| Family | Devices | Made from |
|---|---|---|
| `avr` | 208 ATmega and ATtiny | 196 from the device files (ATDF) of Microchip, 12 by hand |
| `cortexm` | the processors Cortex-M0+, M4, M7 and M33 | by hand, after the C headers of Arm |
| `nrf51` | the nRF51 series (nRF51422, nRF51801, nRF51802, nRF51822 and nRF51824), one SVD for all | the SVD in nrfx 2.11.0 of Nordic |
| `nrf52` | nRF52832, nRF52833 and nRF52840 | the SVDs in nrfx of Nordic |
| `nxp` | MKL26Z4, MK20D7, MK64F12, MK66F18 and MIMXRT1062: the chips of the Teensy LC, 3.1/3.2, 3.5, 3.6 and 4.0/4.1 | the SVDs of NXP |
| `esp` | ESP8266, ESP32, ESP32-S3 and ESP32-C3 | the [SVDs of Espressif](https://github.com/espressif/svd), the ESP8266 by hand |
| `rp` | RP2040 and RP2350 | the SVDs in the SDK of Raspberry Pi |
| `stm32` | STM32F401, F407, F411 and F446 | the SVDs of ST with the corrections of [stm32-rs](https://github.com/stm32-rs/stm32-rs) |
| `samd` | 46: SAMD21 (A, B and D), SAMD51, SAME51, SAME53 and SAME54 | the SVDs in the packs of Microchip |

## What is shared is there once

The complete SVDs of the 208 AVRs have 29 MB, and nearly all of it is repetition: chips have the
same peripherals, and variants of a peripheral differ in a few registers. So the repository does
not hold complete SVDs but fragments, 2.8 MB, in the YAML notation of
[svdtools](https://github.com/rust-embedded/svdtools):

| File | Content |
|---|---|
| `FAMILY/device.svd` | what is the same in every SVD of the family |
| `FAMILY/peripherals/MODULE/*.yaml` | registers with their fields and values, or interrupts, that always occur together |
| `FAMILY/devices/DEVICE.yaml` | one chip: its peripherals with their addresses and interrupts, and the fragments of each peripheral |
| `FAMILY/interrupts.yaml` | which peripheral an interrupt belongs to, where its name does not say so |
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
Only `cortexm` is all by hand, also its `peripherals/`.
After a change in `FAMILY/sources.json` or `avr/interrupts.yaml`:

```bash
python3 tools/import_avr.py               # avr, from the packs of Microchip
```

```bash
python3 tools/import_svd.py stm32         # every other family, from the SVDs of its vendor
```

- **The vendor is wrong:** add a patch. It names its devices, so one file corrects all of them.
- **The vendor has no file, or none with a free licence:** add a device to `additions/`. It includes the fragments of similar
  chips, and has the other registers in itself.

Both begin with a header, and so does a fragment made by hand, which `svd.py check` wants to see:

```yaml
# source: where this is from: the document, its revision and the section
# status: unverified                 (or verified-CHIP-YYYY-MM-DD, tried on that chip)
# owner: who can answer questions
# devices: attiny2313a attiny4313    (only patches; wildcards are fine)
```

**An interrupt belongs to the peripheral that enables it**, and to all of them if they share it: the packages have
its number there, and a driver relies on it. An ATDF has only one list for the chip, and the SVDs of the vendors
have some at the wrong place, so `svd.py check` compares every interrupt with a rule. Without one, it has to be at
the peripherals whose names are in its own, as `TIM1_BRK_TIM9`. `FAMILY/interrupts.yaml` has the others:

```yaml
"TIMER(\\d)_OVF": {at: 'TC\1', or: TC0, bit: 'TOIE\1'}
```

`at` is one name or a list: the interrupt is at all of these that the chip has. `or` is for a chip that has none
of them, and `bit` is the field that enables the interrupt, which one of its registers must have. A rule or a
name that no chip needs is a mistake. An interrupt of something that the SVD does not describe, such as the
floating-point unit, is at the peripheral `VIRTUAL`. It has no registers, except for a dummy in the SVDs of
Raspberry Pi.

Before a commit:

```bash
python3 tools/svd.py check                # schema, svdtools, overlaps, interrupts, unused fragments
```

This also needs `xmllint`. No check knows whether the values, access and reset values of a file made by
hand are right: a second person should compare them with the data sheet.

For the AVRs, CI also checks that svdtools makes from the fragments exactly what the packs say, and
compares the registers, vectors, memories and signatures with the headers of
[avr-libc](https://github.com/avrdudes/avr-libc). For the older chips it also compares the bits of each
register in both directions. For those with UPDI it only compares the masks that both know by the same
name. `avr/differences.txt` has the differences that are known, and who is right. A new difference
fails, and so does one that no longer exists.

For the ESP32, ESP32-S3 and ESP32-C3, CI compares the registers, the bits and names of their fields, access, reset
values and interrupts in both directions with the headers of [ESP-IDF](https://github.com/espressif/esp-idf). Both come
from Espressif, but not from the same state of the design. `esp/differences.txt` has what remains, and why, as far as
the two tell. For the accelerators the headers have only addresses, and for TWAI and Ethernet neither access nor
reset values. `esp/patches` has, from the same headers, what the SVDs lack: the tables of the flash cache, the bus to
the PLL, flags that are cleared by writing 1, and the peripheral of each interrupt. The radio is not described.
Nothing compares the ESP8266. Espressif has no SVD for it, and part of its headers may be used only for
the chips of Espressif, so `esp/additions/esp8266.yaml` has only names and numbers from there, and says where the
rest is from. The radio, DMA, I2S, SDIO, RTC and fuses are left out.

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

`cortexm` has what is inside the processor and the same in every chip with it: SysTick, NVIC, SCB, MPU, FPU, SAU,
DWT and the debug registers, but not ITM, TPIU and cross triggering. Optional parts and all interrupts that
are possible are there, and a chip can have less. The registers and bits are by hand, and CI compares their names,
addresses and positions and the access of each register in both directions with the headers of
[CMSIS_6](https://github.com/ARM-software/CMSIS_6). `cortexm/differences.txt` has the rest. The headers don't know
the access of a single field, what reading and writing changes, values and reset values: no check compares these.

For the nRF52, CI compares the processor, the address of every peripheral, the address, size and access of every
register, the name, bits and values of every field, and the interrupts in both directions with the C headers of
[nrfx](https://github.com/NordicSemiconductor/nrfx), and there is no difference. They come from the same source, as
those of the RPs, and they have no reset values and do not say what a read or a write changes. Nordic has one
description for all peripherals of a kind: `TIMER0` to `TIMER2` have only the first four `CC` and `RTC0` the first
three, and `P1` has fewer pins than `P0`. The start-up code of Nordic uses a few addresses without a name or a
description for the errata. `nrf52/patches` has those that our runtimes need, as registers `ERRATA_*` and the
peripheral `ROM`; CI only looks whether the addresses are in that code.

The nRF51 is a family of its own. CI compares it in the same way with the headers in nrfx 2.11.0, because newer versions
no longer have it, and there is no difference either. Nordic has one SVD for the whole series, so there is one device,
`nrf51`. The chips differ in flash and RAM, and no SVD here has the memories of a Nordic chip: the linker scripts in
nrfx have them. `RTC0` has only the first three `CC`, and `TIMER1` and `TIMER2` count only to 16 bits. The first
revisions have no `LPCOMP`. `nrf51/patches` has what is set or cleared by writing 1, which the SVD says nowhere, and the
addresses for the errata, here also as the peripheral `ERRATA_76`.

The processor of the nRF51 is a Cortex-M0. `cortexm` has only the Cortex-M0+, and nobody has checked what of it fits:
the nRF51 has no `VTOR`, for example. The `MPU` of the nRF51 is one of Nordic, not that of Arm.

The headers have no reset values. The SVD gives none for `UART0.BAUDRATE`, `NVMC.READY` and the register `POWER` at 0xFFC
of 17 peripherals and those derived from them. They would be 0, and that is wrong: `nrf51/patches/reset-values.yaml` has
the values that were read from one nRF51822 after a reset. `LPCOMP.REFSEL` is 0 on that chip, as here, but not in the
SVDs of the nRF52. The other registers had the values of the SVD, except for a few that show the state of the chip, such
as `POWER.RESETREAS`. `FICR`, `UICR` and `UART0.RXD` were not read. Nobody has tried other revisions of the chip: that
one has 9 in `ROM.VARIANT`. On the revisions 2 and 4, Nordic's start-up code says that the reset value of
`MPU.DISABLEINDEBUG` is not right (erratum 59).

For the SAMDs, CI compares the fragments with the SVDs in the packs, and every register, field, value, access,
reset value and interrupt in both directions with the C headers in them. They come from the same source, too, so
this finds what one of the two has lost, and hardly a mistake in the source. `samd/differences.txt` has what remains.
The patches add the calibration values of the SAMD21 (`OTP4`) and what is cleared by writing or reading. The headers
hardly say that, so most of it is from ASF4, the library of Atmel, or from drivers, and some is only general knowledge:
the header of each patch says what. The core peripherals of the Cortex-M, such as NVIC, SysTick and MPU, are left out:
they are the same for every vendor, those in the packs have mistakes, and the family
`cortexm` has them. The SAMD21 C, L and the WLCSP variants (ending in `U`) are not here.

For the NXPs, CI compares address, size, access and name of every register, the bits of every field and the
interrupts in both directions with the C headers of NXP, but no reset values and not the meaning of values. Those of the
MK64F12, MK66F18 and MIMXRT1062 come from [hal_nxp](https://github.com/zephyrproject-rtos/hal_nxp), and hardly differ. Those
of the MKL26Z4 and MK20D7 are the old ones in [Mbed OS](https://github.com/ARMmbed/mbed-os), whose licence does not allow
copying: CI reads them, and only what differs is in `nxp/differences.txt`. The one for the MK20D7 lacks a part of the chip,
so nothing checks that part. Which flags are cleared by writing, what a read changes, and the fields for the
tightly coupled memories of the MIMXRT1062, which NXP no longer describes, are in `nxp/patches`. The peripherals of the
processor (SysTick, NVIC, MPU and SCB) are left out: the family `cortexm` has them.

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
| `svdgen-VERSION-x86_64-linux.tar.gz` | the generator, with the licences of the libraries in it. Needs glibc 2.38 or later and libgmp.so.10 (`libgmp10` in Debian and Ubuntu) |
| `SHA256SUMS` | checksums |

Alire wants a semantic version, and that has no zeros in front: the crates of `2027.01.001` are `2027.1.1`.
Until they are in the [index of Ada-Machine](https://github.com/Ada-Machine-Org/ada-machine-index), unpack a
crate next to your program, and choose the chip in the `alire.toml` of the program:

```toml
[configuration.values]
stm32_pac.Device = "stm32f446"
```

```bash
alr with stm32_pac --use=../stm32_pac-2027.1.1
```

The package is `STM32_PAC` for all of the family, with a child for each kind of peripheral. A crate has each package
only once: what several chips share is in `src/UNIT/DEVICE`, with the name of the first of them, and the rest in
`src/DEVICE`. `stm32_pac_sources.gpr` says which of these directories a chip has. The README of each crate tells how to
use it without Alire. `tools/release.py` checks that each chip gets from the crate exactly the packages that svdgen made
for it, and that no licence or copyright is lost.

On an AVR, the registers of `USART1` are in two packages: with general names in `AVR_PAC.USART`, so that one driver is for
the USARTs of many chips, and with those of the data sheet in `AVR_PAC.USART1`.
[generator/README.md](generator/README.md#names-with-the-number-of-the-peripheral) has an example of such a driver. It is
so for most peripherals with their number or letter in the names of the registers. One that differs from the others in more
than that, as `TC3` of the ATmega2560, has only the names of the data sheet.

Link the program with `-Wl,--gc-sections`, or it has functions for all types of the packages that it uses.

A runtime should not depend on a crate. It takes the SVDs with `svdgen private` and
`svdgen header`, and keeps the result: see [generator/README.md](generator/README.md#registers-for-a-runtime).

To make a release, start the workflow `release` on `main`. It runs all checks, makes the files, and uses the
crates with Alire. Only with `publish` it also makes the tag and the release; without, the files are an
artifact of the run. The notes say which SVDs have changed. If a workflow changes on `main` in the meantime, GitHub refuses
the release, and a new run is needed.

After that, make the entries for the index of Ada-Machine. The command writes
`alire/releases/stm32_pac-2027.1.1.toml` with the checksums; the README of the index says where it goes. The build is
skipped because Alire would do it without a chip; the workflow has built the crates.

```bash
alr publish --skip-build --for-private-index https://github.com/Ada-Machine-Org/ada-machine-svd/releases/download/2027.01.001/stm32_pac-2027.1.1.tar.gz
```

## Licence

Apache-2.0, see `LICENSE`, except where the table says something else. Sources of the data:

| Part | From | Licence |
|---|---|---|
| `avr/peripherals`, `avr/devices` | ATmega_DFP and ATtiny_DFP of Microchip, versions and SHA-256 in `avr/sources.json` | Apache-2.0 |
| `avr/additions` | fragments of the above; addresses, bits and vectors after avr-libc (Modified BSD) | Apache-2.0 |
| `avr/patches` | what the header of each file names | Apache-2.0 |
| `cortexm` | CMSIS_6 of Arm, and a few fields from packs of Microchip, versions and SHA-256 in `cortexm/sources.json`. Names and positions of the bits of ACTLR in the Cortex-M33 after the SVD of the RP2350 (BSD-3-Clause) | Apache-2.0 |
| `nrf51` | nrfx of Nordic, commit and SHA-256 in `nrf51/sources.json` | BSD-3-Clause, see `nrf51/LICENSE` |
| `nrf52` | nrfx of Nordic, commit and SHA-256 in `nrf52/sources.json` | BSD-3-Clause, see `nrf52/LICENSE` |
| `nxp` | SVDs of NXP from [mcux-soc-svd](https://github.com/nxp-mcuxpresso/mcux-soc-svd) (MIMXRT1062) and the mirror [cmsis-svd-data](https://github.com/cmsis-svd/cmsis-svd-data) (the others), commits and SHA-256 in `nxp/sources.json` | BSD-3-Clause, see `nxp/LICENSE` and below |
| `esp/peripherals`, `esp/devices` | SVDs of Espressif, commit and SHA-256 in `esp/sources.json` | Apache-2.0 |
| `esp/additions` | written by hand; names, addresses and bits after ESP8266_RTOS_SDK, esp-rs and teatime-os, commits in `esp/sources.json` | Apache-2.0 |
| `esp/patches` | headers of ESP-IDF, commit in `esp/sources.json` | Apache-2.0 |
| `rp` | pico-sdk of Raspberry Pi, commit and SHA-256 in `rp/sources.json` | BSD-3-Clause, see `rp/LICENSE` |
| `stm32` | SVDs of ST, corrected by stm32-rs (MIT or Apache-2.0), commit in `stm32/sources.json` | Apache-2.0 |
| `samd` | SAMD21_DFP, SAMD51_DFP, SAME51_DFP, SAME53_DFP and SAME54_DFP of Microchip, versions and SHA-256 in `samd/sources.json`; patches after what the header of each file names | Apache-2.0 |
| `schema/CMSIS-SVD.xsd` | Arm, CMSIS 1.3.9 | Apache-2.0 |

The SVD of the MK20D7 has the text of the BSD-3-Clause licence in itself. Its directory in the mirror also has a
licence agreement of Freescale, which allows less, and the README of the mirror says: "if the file itself has a
license specified, that applies". So the licence in the file is taken here.
