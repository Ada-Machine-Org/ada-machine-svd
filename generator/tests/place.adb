--  SPDX-License-Identifier: Apache-2.0
--
--  An Instance with a Base that the compiler does not know: GNAT then checks the alignment at run
--  time. Under this restriction, which the runtimes for microcontrollers have, it would also warn for
--  each register, and with -gnatwe a program would not compile

pragma Restrictions (No_Exception_Propagation);

with Ada.Command_Line;        use Ada.Command_Line;
with System.Storage_Elements; use System.Storage_Elements;
with Interfaces;              use Interfaces;
with Cases.CAN;

procedure Place is

   Memory : array (0 .. 255) of Unsigned_32 := [others => 0]
   with Volatile;

   procedure Write (Base : Integer_Address);

   procedure Write (Base : Integer_Address) is
      package Here is new Cases.CAN.Instance (Base);
   begin
      Here.CCR := 16#1234#;
   end Write;

begin
   Write (To_Integer (Memory'Address));
   if (for all Word of Memory => Word /= 16#1234#) then
      Set_Exit_Status (Failure);
   end if;
end Place;
