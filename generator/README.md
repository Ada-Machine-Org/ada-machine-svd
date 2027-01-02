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

In `remote` mode, `<endian>` counts for every register with more than one byte. If a chip sends some of them in the
other order, as the calibration of the BME280, the SVD must describe those byte by byte.

The records of `remote` have an alignment of 1, because the bytes of a message can be anywhere in a buffer. So
`Ada.Unchecked_Conversion` between a record and an array of bytes, or one `Storage_Element`, needs no other type in
between, also for GNATprove.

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
- **Write a record that is wider than the bus from a constant or a variable**, as `UBRR` in the
  [example below](#names-with-the-number-of-the-peripheral). On an AVR, these are the records of 16 bits. They can't have
  `Volatile_Full_Access`. If you assign an aggregate to the register itself, the compiler may read it and write it in
  several steps, and GNAT with GCC even writes the low byte first. The same is so for a single component. The comment at
  each of these registers says it, too.
- **Each object says its alignment**, and GNATprove needs it to prove the address. It is the size of the register in
  bytes, up to the width of the bus, so always 1 on an AVR. It is also 1 if an address is not a multiple of it. An
  `Instance` of your own can have any `Base` that is right for its registers. The comment there says which:
  `A multiple of 4`. GNATprove checks each instance, and says `address in address clause might not be an integral
  multiple of alignment of object` if a `Base` is wrong.
  For a `Base` that the compiler does not know, as a parameter, GNAT makes this check when the program runs, and calls
  the last chance handler if it is wrong. So the machine code is larger than with the packages before 2027.01.003. With
  `pragma Suppress`, `-gnatp` and `pragma Restrictions (No_Exceptions)` the check is still there. To remove it, write
  `pragma Restrictions (No_Elaboration_Code);` at the top of the file that makes the instance.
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
- **Each register has its address as a constant, too:** `UARTDR_Address` for `UARTDR`, and `Base_Address` for the
  peripheral. See [below](#addresses-for-a-dma).
- **Registers and fields of the same kind share one type.** If two equal types of a package have names that differ only
  in numbers, the second one is a subtype: `subtype CHANNEL7_CHCTRLA_Register is CHANNEL0_CHCTRLA_Register;`. So one
  procedure is for all channels of a DMA controller, or for all pins of a port. See [below](#one-procedure-for-all-channels).
- **Other equal types are derived:** `type CR2_Register is new CR1_Register;`. Each is a type of its own, so a value of
  one is not taken for the other by mistake. To assign one to the other, convert it.
  Types are equal if they have the same components with the same types, values after a reset and comments, or the same
  values with the same names.
- **Registers with the number of their peripheral in the name have general names, too.** See
  [below](#names-with-the-number-of-the-peripheral).
- **A field is an enumeration only if all its values have names.** Otherwise it is a number with
  constants: hardware may return a value without a name, and that must not be invalid.
  A value with bits that don't matter, such as `0b1xx`, gives a constant for the lowest one.
- **Fields over each other** can't be a record. Such a register is a number, and svdgen says so.
- **A register of 24 bits is always a record**, with the component `Value` if it has no fields. A number
  of 24 bits would be 32 bits in memory, and writing it would change the byte behind it.
- **The defaults of a record are the values after a reset**, and two comments say where this needs care:
  - A register with flags that 0 clears, as `SR` of a USART or a timer of an STM32. See
    [below](#flags-that-0-clears).
  - A package whose SVD has no values after a reset, as those of all AVRs without UPDI. There, the defaults are 0, and
    `others => <>` also clears bits that are 1 after a reset. Write all components that matter, or change a copy of
    the register.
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

### Addresses for a DMA

SPARK allows `U.UARTDR'Address` only to place another object. A driver that gives the address to a DMA takes the constant:

```ada
Channel.Send (Data, To => Bits_32 (U.UARTDR_Address));
```

- In an `Instance`, these constants are of the type `System.Storage_Elements.Integer_Address`. GNATprove knows their
  values. For the linker they are data, 2 or 4 bytes each. Link with `-Wl,--gc-sections`, or all of them are in the
  program.
- In a package without `Instance`, and in one with the names of the data sheet, they are named numbers. So they are
  static, and need no conversion: `To => STM32_PAC.DCMI.DR_Address`.
- For an array of registers, it is the address of the first element, and the comment says how far it is to the next one:
  `U.BUF_Address + 4 * Integer_Address (I)` if the first index is 0 and the comment says 4 bytes.
- `Base_Address` is for what the SVD does not have, for example the same registers at another place where a 1 sets or
  clears a bit: `package Setting is new UART.Instance (U.Base_Address + 16#2000#, U.Interrupt);` on an RP2040.

### Flags that 0 clears

`SR` of a USART in an STM32F4 has `RXNE`, `LBD` and `CTS`, which are 0 after a reset, and `TC`, which is 1. Writing 0
clears each of them, and writing 1 does nothing.

```ada
USART2.SR    := (TC => False, others => <>);  --  Wrong: also clears RXNE, LBD and CTS
USART2.SR.TC := False;                        --  Wrong: can clear a flag that is set in between
```

The first line writes the defaults, and these are 0. The second one reads the register, changes one bit and writes all
of them. A flag that is set after the read was still 0 in the copy, so the write clears it, and the program never sees
it. Write the whole record, with 1 in the other flags:

```ada
USART2.SR := (TC => False, RXNE | LBD | CTS => True, others => <>);
```

`TCF`, `TOF` and `IEF` in `SCTRL0` of a timer of the i.MX RT1062 are such flags, too, but this register also has fields
that must keep their values. `others => <>` would switch off the output and the interrupts. Change a copy, with 1 in
each flag that must stay. This is also the way to change one of the other fields:

```ada
Value : SCTRL0_Register := TMR1.SCTRL0;
...
Value.TCF := False;
Value.TOF := True;
Value.IEF := True;
TMR1.SCTRL0 := Value;
```

On some chips, 0 only clears a flag that the program has read as 1 before. So it is with the timers `FTM` of the Teensy
3.1 to 3.6, where the SVD says that reading `TOF` changes something. Without the read, the flag stays, and the interrupt
comes again. The way with the copy is right for them, too.

The comment at each register says which of these it is, as far as the SVD knows.

### Names with the number of the peripheral

On an AVR, `USART0` has the register `UCSR0B` with the bit `TXEN0`, and `USART1` has `UCSR1B` with `TXEN1`. `PORTB` has
`PORTB` and `DDRB`. svdgen makes two kinds of packages for them:

- `AVR_PAC.USART` has general names: the type `UCSRB_Register` with the component `TXEN`, and a generic `Instance` with
  `UCSRB`. `USART.USART0` and `USART.USART1` are instances of it.
- `AVR_PAC.USART1` has the names of the data sheet for the same things: `UCSR1B` renames `USART.USART1.UCSRB`. The types
  are subtypes, and the values, constants and numbers of interrupts are there as well.

So one driver is for several USARTs, and for other chips with such a USART:

```ada
with AVR_PAC.USART;

generic
   with package U is new AVR_PAC.USART.Instance (<>);
package Serial is
   procedure Start (Divider : AVR_PAC.Bits_12);
end Serial;

package body Serial is
   procedure Start (Divider : AVR_PAC.Bits_12) is
      Rate : constant AVR_PAC.USART.UBRR_Register := (UBRR => Divider, others => <>);
   begin
      U.UBRR  := Rate;
      U.UCSRB := (TXEN => True, RXEN => True, others => <>);
   end Start;
end Serial;
```

```ada
package Console is new Serial (AVR_PAC.USART.USART0);
```

A program that wants the names of the data sheet uses `AVR_PAC.USART0`:

```ada
UCSR0B := (TXEN => True, others => <>);
```

What to know:

- Ada can't rename the components of a record. So it is `UCSR0B.TXEN`, not `UCSR0B.TXEN0`. The comment at the component
  says the name in the data sheet, with `n` for a number and `x` for a letter: `TXENn in the data sheet`.
- The operators of a type are in the general package. `use AVR_PAC.USART0;` does not make `=` visible for a field,
  but `use type AVR_PAC.USART0.UPM0_Field;` does.
- The names of the values, as `V1_BIT`, are in `AVR_PAC.USART`, `AVR_PAC.USART0` and `AVR_PAC.USART1`, for one type. With a
  `use` of two of them they are ambiguous: use only one, or write `USART0.V1_BIT`.
- `USART0` is a child of `AVR_PAC` and an instance in `AVR_PAC.USART`. With `use AVR_PAC, AVR_PAC.USART;` the name alone
  means neither: write `AVR_PAC.USART0` or `USART.USART0`.
- The driver above is for a USART with a number and the baud rate in one register, `UBRR0` to `UBRR3`. It is not for
  `USART1` of the ATtiny441 and ATtiny841: this has no `Instance`, because only `USART0` has the register `REMAP`.
- Other AVRs need another driver. The ATmega64, ATmega128 and ATmega162 have `UBRRH` and `UBRRL`. Of these, only the
  ATmega162 has `UBRRH` as a record, because it has one more bit there, `URSEL`. Newer chips, as the ATmega4809 and the
  ATtiny817, have `BAUD`. The ATmega165, ATmega169, ATtiny102, ATtiny104 and ATtiny828 have one `USART` without a number,
  so there is no `Instance` of it.
- `TCCRC` of `TC16` is a number on the ATmega64HVE and a record on the others: we found no data sheet of this chip that
  says what its bits are.

How svdgen decides:

- The number of a peripheral is the last one in its name. A letter counts if the name is the `groupName` and this letter,
  as `PORTB`.
- A register has the number if it is a whole number in its name, and no other register counts with it. So `CAN0` keeps
  `MB0` and `MB1`. The bits of such a register may have further digits: `UCSZ12` is bit 2 of `UCSZ1`, and `WGM13_2` are
  bits 3 and 2 of `WGM1`. If less than half of its bits have the number, they all keep their names.
- The peripheral gets general names if more of its registers have the number than not. A register that other peripherals
  have at the same address, as `GTCCR` of the timers, does not count against it, and keeps the digits in its bits.
- It does not matter whether there is a second one. `USART0` of the ATmega328P has the same names as that of the
  ATmega2560.
- The general package is called like the `groupName`. If that is taken, it is the name without the number: `USART_SPI` for
  `USART0_SPI` with the group `SPI`. If that is taken, too, it gets `_2`: the ATmega161 has another peripheral `USART`, so
  the general package for its `USART0` and `USART1` is `USART_2`.
- Peripherals are in it together only if they are equal without the number: also in the distance of their registers, the
  values after a reset, and what is read-only. If there are several kinds, it is for the one with the most peripherals, and
  then for the one with the lowest number. The others have only the package with the names of the data sheet. This is so
  for the 16-bit timers of most AVRs, because their flags and their counters are not at the same distance.

Peripherals that are equal with their names, as the ports of an STM32, have one package with a generic `Instance` and no
second one.

### What GNATprove says about a driver

**A loop that waits for a bit.** A register is volatile, so SPARK does not allow it in the condition of a loop. Copy it
first:

```ada
loop
   declare
      Flags : constant UARTFR_Register := U.UARTFR;
   begin
      exit when not Flags.TXFF;
   end;
end loop;
```

GNATprove then warns that this `statement has no effect`. It knows that hardware changes the register, but not that
waiting matters. In a real driver, count the turns and return a status, so that the loop ends also if the hardware
does not answer. Then the loop has an effect, and the warning is gone.

**Data races.** If the main program is part of the proof, GNATprove looks for data races, and a driver with an interrupt
gets messages for each register that the handler and a task use:

```
high: possible data race when accessing variable "rp_pac.uart.uart0.uartdr"
```

It also says so if only the operations of one protected object use the register, where there is no race. The reason:
for SPARK, a register is not synchronized. A variable would be with `Part_Of` the protected object, but a variable of
another package can't have this. Or it would be with `Atomic`. The registers are `Volatile_Full_Access`, and we do not
change that: GNAT-LLVM would add instructions to each access, `cli` on an AVR and `dmb` on a Cortex-M, and GNATprove
would be silent about real races, too. `U.UCSRB.UDRIE := True` is a read and a write also with `Atomic`, and an
interrupt can come in between.

What to do:

- Use the registers only in operations of one protected object, and attach its handler in the same object. The steps
  that come before the first interrupt belong into an operation of it, too.
- Write one handler for all interrupts of a peripheral, with one `pragma Attach_Handler` for each. With two handlers,
  each register that both use gets one more message:

  ```ada
  procedure Handle;
  pragma Attach_Handler (Handle, Interrupt_ID (U.RX_Interrupt));
  pragma Attach_Handler (Handle, Interrupt_ID (U.UDRE_Interrupt));
  ```

- If you accept the messages that are left, with a list or a filter, know what that means: **the list also hides real
  races.** A proof with such a list says nothing about races on these registers. Look with another check, or by
  reading, that no code outside of the protected object uses them.

`this interrupt might be reserved` is another message for a handler. It comes from the runtime, not from these packages.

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

This makes the packages of each chip, compiles them with all warnings as errors, and compares them with the SVD,
which `tests/check_pac.py` reads without the code of the generator: name, address, size, alignment, reset value
and access of every register, bits, names and access of every field, and the interrupts of the chip and of each
peripheral. It also looks at the constants for the addresses, and at the comments that say what a write does to
other bits. It does not compare the names of values. `tests/cases.svd` has what few chips need, with the
packages that must come out. `tests/twins.adb` uses equal types of one package, `tests/general.adb` the general
names and those of the data sheet, and `tests/errors.py` puts mistakes into the SVD. After a change that is
meant to change the packages:

```bash
bin/svdgen pac tests/cases.svd Cases tests/cases
```

```bash
sh tests/words.sh build/tests --update
```

The second one is for `private` and `header`, with the files in `tests/words`.

## Licence

Apache-2.0
