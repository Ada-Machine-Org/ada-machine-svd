# svdgen

Makes register packages in Ada and SPARK from an SVD, the register description of a chip. The text is
formatted by gnatformat, which is a library in this program: what `svdgen` writes is what gnatformat
27 would leave unchanged.

```bash
alr build
```

```bash
bin/svdgen pac atmega328p.svd ATmega328P src
```

| Mode | Makes |
|---|---|
| `pac` | all registers of a microcontroller: a package, a child of it for each kind of peripheral, and the numbers of the interrupts, for each peripheral and for the chip |
| `private` | one package with a few registers as words, and masks for their fields. For a runtime, which must not depend on other crates: see [below](#registers-for-a-runtime) |
| `header` | the same addresses and masks as `#define`, for assembler and C |
| `remote` | types and addresses for a chip behind I2C or SPI, without objects. Records have the byte order that the SVD names in `<cpu><endian>` |

With `--check` it writes nothing, and fails if a file would change. It also names files of an earlier
run that it would not make any more.

In `remote` mode, `<endian>` counts for every register with more than one byte. If a chip sends some of
them in the other order, as the calibration of the BME280, the SVD must describe those byte by byte.

svdgen refuses an SVD with a mistake that would make a wrong package, and says where it is: a value that
does not fit into its field, a register of 12 bits, or a `derivedFrom` that can mean two registers.
Correct it in the SVD, for example with svdtools.

It does not find a `derivedFrom` with a path through a peripheral or an array that is itself derived, and
svdtools 0.5.0 doesn't either. `pac` is meant for little-endian processors. For a big-endian one, registers
of 24, 40, 48 or 56 bits do not compile.

## What the packages look like

- **Each register is an object of its own**, with what the SVD says about access and side effects:
  `Effective_Reads`, `Effective_Writes` and so on. So SPARK knows that reading a FIFO changes it. An SVD
  does not say which registers keep their value: SPARK assumes that hardware may change any of them.
- **Its type is an ordinary record.** Only the object is volatile, with `Volatile_Full_Access`, or
  `Volatile` if the register is wider than the bus. A copy in a local variable is an ordinary variable,
  so it is legal in SPARK, and changing three fields of it does not cost three accesses. Only the element
  of an array of registers has a volatile type: convert it to `NAME_Register` for a copy.
- **Equal peripherals share their types.** The package has a generic `Instance` with the registers, and
  an instance for each peripheral. A driver takes any of them:
  `generic with package U is new Chip.UART.Instance (<>);`
- **Each peripheral has the numbers of its interrupts.** `Interrupt`, if none of its kind has more than one,
  otherwise what it is for: `I2C1_EV` is `EV_Interrupt` of `I2C1`, and `TIM1_BRK_TIM9` is `BRK_Interrupt` of `TIM1`.
  The names are the same for all instances, so the driver above attaches its handler to `U.Interrupt`, and
  it can't be the one of another peripheral. An instance that lacks one of them has `No_Interrupt` there, which is outside
  the range of `Interrupt_ID` in every runtime. The numbers are those of the SVD, as plain integers: `Ada.Interrupts.Interrupt_ID` is not there in
  every runtime. The child `Interrupts` has all interrupts of the chip with the names of the manufacturer.
  A peripheral without registers has no package, so its interrupts are only there.
  An interrupt is not inherited with `derivedFrom`, and one that several peripherals share must be in each of them.
- **Registers and fields of the same kind share one type.** If two equal types of a package have names that differ only
  in numbers, the second one is a subtype: `subtype CHANNEL7_CHCTRLA_Register is CHANNEL0_CHCTRLA_Register;`. So one
  procedure is for all channels of a DMA controller, or for all pins of a port. See [below](#one-procedure-for-all-channels).
- **Other equal types are derived:** `type CR2_Register is new CR1_Register;`. Each is a type of its own, so a value of
  one is not taken for the other by mistake. To assign one to the other, convert it.
  Types are equal if they have the same components with the same types, values after a reset and comments, or the same
  values with the same names.
- **A field is an enumeration only if all its values have names.** Otherwise it is a number with
  constants: hardware may return a value without a name, and that must not be invalid.
  A value with bits that don't matter, such as `0b1xx`, gives a constant for the lowest one.
- **Fields over each other** can't be a record. Such a register is a number, and svdgen says so.
- **A register of 24 bits is always a record**, with the component `Value` if it has no fields. A number
  of 24 bits would be 32 bits in memory, and writing it would change the byte behind it.
- **Read only and write only are comments**, for a register, and for a field that differs from it. Ada
  can't forbid it, and changing one field of a write-only register reads it.
- Each file begins with the licence and the copyright that the SVD has in `licenseText`.
- No elaboration code, and no dependence except on `System` and `Interfaces`.

GNATprove warns for each object that its address is "imprecisely supported": it can't see that
no other object is at the same place. The packages do not hide that.

### One procedure for all channels

A register is volatile, and SPARK does not allow it as a parameter of a type that is not. So the parameter is a value,
and the caller reads and writes the register:

```ada
procedure Enable (Value : in out CHANNEL0_CHCTRLA_Register) is
begin
   Value.ENABLE := True;
end Enable;
```

```ada
Value : CHANNEL7_CHCTRLA_Register := CHANNEL7_CHCTRLA;
...
Enable (Value);
CHANNEL7_CHCTRLA := Value;
```

An element of an array has a volatile type, so it can be the parameter. Arrays that differ only in the number of their
name have the same type of element, and if they are equally long, they are of one type:

```ada
procedure Pull (Pin : in out GROUP0_PINCFG_Element);
...
Pull (GROUP1_PINCFG (4));
```

## Registers for a runtime

A runtime needs only a few registers, and has them in packages of its own. `svdgen private` writes such a
package, `svdgen header` a file that assembler and C can include:

```bash
bin/svdgen private --part-of=Hardware stm32f407.svd System.STM32_Clocks.Registers src 'RCC.CR{HSEON,HSERDY}' 'RCC.CFGR{SW.PLL}'
```

```bash
bin/svdgen header rp2040.svd chip_registers.h src 'SIO.CPUID{}'
```

The first one makes the variables `RCC_CR` and `RCC_CFGR`, the masks `RCC_CR_HSEON` and `RCC_CR_HSERDY`, and
`RCC_CFGR_SW_PLL`, the value `PLL` of the field `SW`, already at its place. A field that does not begin at bit
0 and has more than one bit also gets a number `..._Shift`. Each ITEM is one register:

| ITEM | Is |
|---|---|
| `RCC.CR` | the register with all its fields |
| `RCC.CR{}` | without fields |
| `RCC.CR{HSEON,SW.PLL}` | with these fields, and this value of a field |
| `RESETS.RESET{*}` | `RESETS_RESET_All`: the bits of all fields together |
| `NVIC.ISER` | an array, if it is one in the SVD |
| `DMA.CR[2]` | one element of it, also where the array has gaps |
| `UICR.PSELRESET0..PSELRESET1` | registers in a row as an array, with the fields that all of them have |
| `RESETS.RESET+0x2000` | another address of the same register, for chips that set or clear single bits there |
| `Ready=RCC.CR{On=HSEON}` | other names |
| `TIMER\|TIMER0.INTE` | the first of them that there is; also for registers and fields |
| `&PLIC.PRIORITY` | only the address, as a named number. A package with nothing else is `Pure` |
| `RCC.CR@stm32f446{ODEN}` | only on this chip; with several, `@stm32f446/stm32f411`. Also for a field |

`--also=SVD`, as often as needed, names further chips for which the file must be right. Address and size of
a register and the bits of a field have to be the same on all chips that have them, or svdgen stops. Then
say with `@` what is meant. A comment tells where a register, a field or a value is missing, and where an array is shorter: the
type is for the longest one. So one unit can serve a family. Two things with the same name are a mistake;
give one of them another.

`--part-of=STATE` makes the variables constituents of an abstract state of the parent, which names them
in its `Refined_State`. `--file=NAME` is for units with the short names that the sources of a GNAT
runtime have.

The variables are `Volatile_Full_Access`. All have the same properties for SPARK, whatever the SVD
says: hardware may change them, and writing has an effect. Reading has one only if the SVD says so.

## Tests

```bash
sh tests/run.sh CHIP.svd...
```

This makes the packages of each chip, compiles them with all warnings as errors, and compares them with
the SVD, which `tests/check_pac.py` reads without the code of the generator: name, address, size, reset
value and access of every register, bits, names and access of every field, and the interrupts of the chip and
of each peripheral. It does not compare the names of values. `tests/cases.svd` has what few chips need, with the packages that must
come out. `tests/twins.adb` uses equal types of one package, and `tests/errors.py` puts mistakes into the
SVD. After a change that is meant to change the
packages:

```bash
bin/svdgen pac tests/cases.svd Cases tests/cases
```

```bash
sh tests/words.sh build/tests --update
```

The second one is for `private` and `header`, with the files in `tests/words`.

## Licence

Apache-2.0
