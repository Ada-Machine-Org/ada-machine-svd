--  SPDX-License-Identifier: Apache-2.0
--
--  Which peripherals share a package

with Ada.Containers.Vectors;
with Ada.Strings.Unbounded; use Ada.Strings.Unbounded;
with Roles;
with SVD;

package Groups is

   type Group is record
      Name    : Unbounded_String;              --  Of the package
      Members : Roles.Index_Vectors.Vector;    --  Indexes in D.Peripherals
      Shape   : SVD.Peripheral;
      --  The registers of all members, with the names for the package
   end record;

   package Group_Vectors is new Ada.Containers.Vectors (Positive, Group);

   function Equal_Ones (D : SVD.Device) return Group_Vectors.Vector;
   --  All peripherals. Those with the same registers are one group

   function General_Ones
     (D : SVD.Device; Equal : Group_Vectors.Vector)
      return Group_Vectors.Vector;
   --  Further packages, for peripherals that have their number or letter in the
   --  names of their registers: UCSRB in USART, for UCSR0B of USART0 and UCSR1B of
   --  USART1. Equal is from Equal_Ones, and a member is one that is alone there

end Groups;
