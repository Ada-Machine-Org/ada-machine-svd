--  SPDX-License-Identifier: Apache-2.0
--
--  Register packages from a device. Each register is an object of its own, so
--  that SPARK knows for each one what reading and writing means. Its type is an
--  ordinary record: a copy of a register is not volatile.

with Ada.Containers.Indefinite_Ordered_Maps;
with Selection;
with SVD;

package Generator is

   package File_Maps is new
     Ada.Containers.Indefinite_Ordered_Maps (String, String);
   --  Name of the file -> contents

   package Name_Vectors renames Selection.Name_Vectors;

   Generator_Error : exception;

   function File_Name (Unit : String) return String;

   function Peripheral_Access
     (D : SVD.Device; Root : String) return File_Maps.Map;
   --  A package Root, and a child of it for each kind of peripheral. If several
   --  peripherals have the same registers, the child has the types, a generic
   --  package Instance with the registers, and an instance for each peripheral. A
   --  driver takes any of them with "with package U is new Root.UART.Instance (<>)"

   function Private_Registers
     (Devices : Selection.Device_Vectors.Vector;
      Unit    : String;
      State   : String;
      Wanted  : Name_Vectors.Vector) return File_Maps.Map;
   --  One package with some registers as words, and masks for their fields: for a
   --  runtime, which must not depend on other crates. See Selection for Wanted.
   --  State, if not empty, is the abstract state that the registers are part of

   function Header
     (Devices : Selection.Device_Vectors.Vector;
      Name    : String;
      Wanted  : Name_Vectors.Vector) return File_Maps.Map;
   --  The same numbers for the C preprocessor, which assembler files use

   function Remote_Registers
     (D : SVD.Device; Root : String) return File_Maps.Map;
   --  The same types for a chip behind a bus such as I2C: no objects, but the
   --  number of each register. The records have the byte order of the chip

end Generator;
