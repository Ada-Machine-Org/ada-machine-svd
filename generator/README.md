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
| `private` | one package with a few registers as words, and masks for their fields. For a runtime, which must not depend on other crates |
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
- **A field is an enumeration only if all its values have names.** Otherwise it is a number with
  constants: hardware may return a value without a name, and that must not be invalid.
  A value with bits that don't matter, such as `0b1xx`, gives a constant for the lowest one.
- **Fields over each other** can't be a record. Such a register is a number, and svdgen says so.
- **A register of 24 bits is always a record**, with the component `Value` if it has no fields. A number
  of 24 bits would be 32 bits in memory, and writing it would change the byte behind it.
- **Read only and write only are comments**, for a register, and for a field that differs from it. Ada
  can't forbid it, and changing one field of a write-only register reads it.
- No elaboration code, and no dependence except on `System` and `Interfaces`.

GNATprove warns for each object that its address is "imprecisely supported": it can't see that
no other object is at the same place. The packages do not hide that.

## Tests

```bash
sh tests/run.sh CHIP.svd...
```

This makes the packages of each chip, compiles them with all warnings as errors, and compares them with
the SVD, which `tests/check_pac.py` reads without the code of the generator: name, address, size, reset
value and access of every register, bits, names and access of every field, and the interrupts of the chip and
of each peripheral. It does not compare the names of values. `tests/cases.svd` has what few chips need, with the packages that must
come out, and `tests/errors.py` puts mistakes into it. After a change that is meant to change the
packages:

```bash
bin/svdgen pac tests/cases.svd Cases tests/cases
```

## Licence

Apache-2.0
