--  SPDX-License-Identifier: Apache-2.0
--
--  A device as CMSIS-SVD describes it, with everything resolved that SVD
--  leaves to the reader: derivedFrom, inherited properties, dim.

with Ada.Containers.Vectors;
with Ada.Strings.Unbounded;
with Interfaces;

package SVD is

   subtype Text is Ada.Strings.Unbounded.Unbounded_String;
   subtype Word is Interfaces.Unsigned_64;

   SVD_Error : exception;
   --  Something that is wrong in the file, with the place in the message

   type Access_Kind is
     (Read_Write, Read_Only, Write_Only, Write_Once, Read_Write_Once);

   type Value is record
      Name, Description : Text;
      Number            : Word := 0;
   end record;

   function "<" (L, R : Value) return Boolean
   is (Interfaces."<" (L.Number, R.Number));

   package Value_Vectors is new Ada.Containers.Vectors (Positive, Value);
   package Value_Sorting is new Value_Vectors.Generic_Sorting;

   type Read_Effect is (None, Elsewhere, Here);
   --  What a read changes: nothing, something else (modifyExternal), or the
   --  register. Of two, the larger one says more

   type Field is record
      Name, Description : Text;
      Low, High         : Natural := 0;
      Kind              : Access_Kind := Read_Write;
      Read_Action       : Read_Effect := None;
      Writing           : Text;              --  modifiedWriteValues
      Values            : Value_Vectors.Vector;
   end record;

   function "<" (L, R : Field) return Boolean
   is (L.Low < R.Low or else (L.Low = R.Low and then L.High < R.High));

   package Field_Vectors is new Ada.Containers.Vectors (Positive, Field);
   package Field_Sorting is new Field_Vectors.Generic_Sorting;

   type Register is record
      Name, Description : Text;
      Offset            : Word := 0;         --  In the peripheral
      Size              : Positive := 32;    --  Bits
      Kind              : Access_Kind := Read_Write;
      Read_Action       : Read_Effect := None;
      Writing           : Text;
      Reset             : Word := 0;
      Has_Reset         : Boolean := False;  --  The file says what Reset is
      Count             : Positive :=
        1;     --  More than 1: an array without gaps
      Array_Name        : Text;
      --  NAME, if this is one element of an array NAME[%s] that has gaps, or
      --  only this element
      Element           : Natural := 0;      --  Its place there
      Elements          : Positive := 1;
      Fields            : Field_Vectors.Vector;
   end record;

   package Register_Vectors is new Ada.Containers.Vectors (Positive, Register);

   type Interrupt is record
      Name, Description : Text;
      Number            : Natural := 0;
   end record;

   package Interrupt_Vectors is new
     Ada.Containers.Vectors (Positive, Interrupt);

   type Peripheral is record
      Name, Description, Group : Text;
      Base                     : Word := 0;
      Registers                : Register_Vectors.Vector;
      --  Those of a cluster are here, with the name of the cluster in front
      Interrupts               : Interrupt_Vectors.Vector;
      --  Only its own, not those of the peripheral that it is derived from
   end record;

   package Peripheral_Vectors is new
     Ada.Containers.Vectors (Positive, Peripheral);

   type Device is record
      Name, Version, Description, Licence : Text;
      Width                               : Positive :=
        32;   --  Of the bus, bits
      Big_Endian                          : Boolean := False;
      Peripherals                         : Peripheral_Vectors.Vector;
      Interrupts                          : Interrupt_Vectors.Vector;
      --  Those of all peripherals, also of the ones without registers
   end record;

   function Read (Path : String) return Device;
   --  Raises SVD_Error

end SVD;
