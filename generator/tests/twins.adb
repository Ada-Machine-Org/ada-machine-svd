--  SPDX-License-Identifier: Apache-2.0
--
--  Equal types of a package have the same names, bits and values after a reset.
--  If only a number in their names differs, they are one type, and otherwise two

with Ada.Unchecked_Conversion;
with Interfaces;  use Interfaces;
with Cases.BASES; use Cases.BASES;
with Cases.TWINS; use Cases.TWINS;

procedure Twins is
   function Bits is new
     Ada.Unchecked_Conversion (FIRST_Register, Unsigned_32);
   function Bits is new
     Ada.Unchecked_Conversion (EQUAL_Register, Unsigned_32);
   function Bits is new
     Ada.Unchecked_Conversion (OTHER_FIELD_Register, Unsigned_32);
   function Bits is new Ada.Unchecked_Conversion (R0_Register, Unsigned_32);
   function Bits is new
     Ada.Unchecked_Conversion (CHANNEL0_CTRL_Register, Unsigned_32);
   function Bits is new
     Ada.Unchecked_Conversion (CHANNEL2_CTRL_Register, Unsigned_32);
   function Bits is new
     Ada.Unchecked_Conversion (GROUP2_PINS_Register, Unsigned_32);

   --  Two functions with one name need two types
   function Name (X : MODE_Field) return String
   is (if X = ON then "mode" else "");
   function Name (X : SPEED_Field) return String
   is (if X = ON then "speed" else "");
   function Name (X : CHANNEL0_CTRL_Register) return String
   is (if X.PIN1 = HIGH then "channel" else "");
   function Name (X : COPY0_Register) return String
   is (if X.PIN1 = HIGH then "copy" else "");

   --  And one is enough for all channels and pins
   procedure Set (X : in out CHANNEL0_CTRL_Register; Pin : Natural);
   procedure Set (Pin : in out GROUP0_PINS_Element);
   procedure Check (Good : Boolean; What : String);

   procedure Set (X : in out CHANNEL0_CTRL_Register; Pin : Natural) is
      procedure Set (P : out PIN0_Field);

      procedure Set (P : out PIN0_Field) is
      begin
         P := HIGH;
      end Set;
   begin
      X.PIN0 := LOW;
      X.PIN1 := LOW;
      if Pin = 0 then
         Set (X.PIN0);
      else
         Set (X.PIN1);
      end if;
      X.SOURCE0 := X.SOURCE1;
   end Set;

   procedure Set (Pin : in out GROUP0_PINS_Element) is
   begin
      Pin.MODE := OFF;
   end Set;

   procedure Check (Good : Boolean; What : String) is
   begin
      if not Good then
         raise Program_Error with What;
      end if;
   end Check;

   First : FIRST_Register;
   Equal : EQUAL_Register;
   Other : OTHER_FIELD_Register := (SPEED => OFF, others => <>);
   Three : R0_Register := (F => B, OTHER_NOTATION => C, others => <>);
   Zero  : CHANNEL0_CTRL_Register;
   One   : CHANNEL1_CTRL_Register :=
     (SOURCE0 => SOURCE0_CLOCK, SOURCE1 => SOURCE1_CLOCK, others => <>);
   Two   : CHANNEL2_CTRL_Register;
   Copy  : COPY1_Register;
   Pins  : GROUP1_PINS_Array;
begin
   Check (Bits (First) = 1 and then Bits (Equal) = 1, "values after a reset");
   Check (Bits (Zero) = 16#12#, "the value after a reset of a channel");
   Check (Bits (Two) = 0, "another value after a reset");
   Check (Bits (Other) = 0, "an aggregate");
   Equal.MODE := OFF;
   Other.SPEED := ON;
   Check (Bits (Equal) = 0 and then Bits (Other) = 1, "assignments");
   Equal := EQUAL_Register (First);
   Check (Equal = (MODE => ON, Reserved_1 => 0), "a conversion");
   Three.THIRD_NOTATION := D;
   Check (Bits (Three) = 16#321#, "the bits of the fields");
   Check
     (Name (First.MODE) = "mode" and then Name (Other.SPEED) = "speed",
      "types of their own");
   Check
     (Name (One) = "channel" and then Name (Copy) = "copy",
      "records of their own");
   Set (Zero, Pin => 0);
   Set (One, Pin => 1);
   Check (Bits (Zero) = 16#15# and then Bits (One) = 16#16#, "two channels");
   One := Zero;
   Check (Bits (One) = 16#15#, "one type");
   Set (Pins (1));
   Check
     (Bits (GROUP2_PINS_Register (Pins (0))) = 1
      and then Bits (GROUP2_PINS_Register (Pins (1))) = 0,
      "an element of an array");
   Check
     (SPEED_Field'Size = 1 and then EQUAL_Register'Object_Size = 32, "sizes");
   Check
     (FIRST_Register'Alignment = 4
      and then EQUAL_Register'Alignment = 4
      and then EQUAL'Alignment = 4
      and then SEVERAL'Alignment = 4,
      "alignments");
   Check (THIRD_NOTATION_Field'Enum_Rep (D) = 3, "the numbers of the values");
end Twins;
