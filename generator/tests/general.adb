--  SPDX-License-Identifier: Apache-2.0
--
--  SER has general names for SER0, SER1 and SER2, so one driver is for all of them.
--  SER1 has the names of the data sheet for the same registers

with System;                  use System;
with System.Storage_Elements; use System.Storage_Elements;
with Cases.GP;
with Cases.GPB;
with Cases.SER;
with Cases.SER0;
with Cases.SER1;

procedure General is

   generic
      with package U is new Cases.SER.Instance (<>);
   package Driver is
      function Where return Address
      is (U.SDR'Address);
      function Place return Integer_Address
      is (U.SDR_Address);
      --  The same as a number, which is possible in SPARK, too
      function Interrupt return Integer
      is (U.RX_Interrupt);
      function Has_Sent return Boolean
      is (U.TX_Interrupt /= Cases.SER.No_Interrupt);
      --  Only one of them has this interrupt
      procedure Start;
   end Driver;

   package body Driver is
      use all type Cases.SER.STOP_Field;

      procedure Start is
      begin
         U.SCRA := (U2X => True, STOP => ONE, others => <>);
      end Start;
   end Driver;

   package D0 is new Driver (Cases.SER.SER0);
   package D1 is new Driver (Cases.SER.SER1);

   use Cases.SER1;

   function Stop_Bits (X : STOP1_Field) return Positive
   is (case X is
         when ONE => 1,
         when TWO => 2);

   procedure Check (Good : Boolean; What : String);

   procedure Check (Good : Boolean; What : String) is
   begin
      if not Good then
         raise Program_Error with What;
      end if;
   end Check;

   Distance : constant := SDR1_Address - Cases.SER1.Base_Address;
   --  Static

   Same : constant Cases.SER.SCRA_Register := SCR1A_Register'(others => <>);
begin
   Check (Stop_Bits (Same.STOP) = 2, "the value after a reset");
   Check (D1.Where = SDR1'Address, "the address of a name");
   Check (D0.Where /= D1.Where, "two addresses");
   Check
     (D1.Place = To_Integer (D1.Where)
      and then D1.Place = SDR1_Address
      and then D0.Place = Cases.SER0.Base_Address + Distance,
      "an address as a number");
   Check
     (To_Integer (SBUF1 (1)'Address) = SBUF1_Address + 1,
      "the address of an element");
   Check
     (D0.Interrupt = 20 and then D1.Interrupt = Cases.SER1.RX_Interrupt,
      "interrupts");
   Check (D1.Has_Sent and then not D0.Has_Sent, "no interrupt");
   Check (Stop_Bits (TWO) = 2, "a literal with both names");
   declare
      use Cases.SER0;
      --  Now ONE is ambiguous: it is in two packages, for the same type
   begin
      Check (D0.Where = SDR0'Address, "a name of the other package");
      Check (Stop_Bits (Cases.SER0.ONE) = 1, "a literal with its package");
   end;
   Check (Cases.GPB.GPB'Address = Cases.GP.GPB.GP'Address, "a letter");
end General;
