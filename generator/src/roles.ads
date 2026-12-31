--  SPDX-License-Identifier: Apache-2.0
--
--  What the interrupts of a peripheral are for. The name of an interrupt has
--  the name of its peripheral in it, and often those of others that share it:
--  TIM1_BRK_TIM9 is the role BRK of TIM1. Without them, the interrupts of all
--  peripherals with the same registers have the same names, so that a driver can
--  be for any of them

with Ada.Containers.Vectors;
with Ada.Strings.Unbounded; use Ada.Strings.Unbounded;
with SVD;

package Roles is

   package Index_Vectors is new Ada.Containers.Vectors (Positive, Positive);
   package Number_Vectors is new Ada.Containers.Vectors (Positive, Integer);

   No_Interrupt : constant := Integer'First;
   --  Not -1, which is the SysTick of a Cortex-M in some runtimes

   type Role is record
      Name    : Unbounded_String;       --  In front of _Interrupt. May be empty
      Remark  : Unbounded_String;       --  What the manufacturer calls it
      Numbers : Number_Vectors.Vector;
      --  Of each member, No_Interrupt if it has none
   end record;

   package Role_Vectors is new Ada.Containers.Vectors (Positive, Role);

   function Roles_Of
     (D : SVD.Device; Members : Index_Vectors.Vector)
      return Role_Vectors.Vector;
   --  For the peripherals of D with these indexes

end Roles;
