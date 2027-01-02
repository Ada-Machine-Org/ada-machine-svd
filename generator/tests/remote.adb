--  SPDX-License-Identifier: Apache-2.0
--
--  The bytes as the BME280 sends them, highest first

with Ada.Unchecked_Conversion;
with Interfaces; use Interfaces;
with BME280;     use BME280;
with BME280.MAP; use BME280.MAP;

procedure Remote is
   type Bytes_1 is array (1 .. 1) of Unsigned_8 with Size => 8;
   type Bytes_2 is array (1 .. 2) of Unsigned_8 with Size => 16;
   type Bytes_3 is array (1 .. 3) of Unsigned_8 with Size => 24;
   function To_Mode is new
     Ada.Unchecked_Conversion (Bytes_1, CTRL_MEAS_Register);
   function To_Pressure is new
     Ada.Unchecked_Conversion (Bytes_3, PRESS_Register);
   function To_Temperature is new
     Ada.Unchecked_Conversion (Bytes_3, TEMP_Register);
   function To_Humidity is new
     Ada.Unchecked_Conversion (Bytes_2, HUM_Register);
begin
   if To_Pressure ([16#12#, 16#34#, 16#56#]).VALUE /= 16#1_2345# then
      raise Program_Error with "pressure";
   elsif To_Temperature ([16#65#, 16#43#, 16#21#]).VALUE /= 16#6_5432# then
      raise Program_Error with "temperature";
   elsif To_Mode ([2#101_010_01#]) /= (MODE => 1, OSRS_P => 2, OSRS_T => 5)
   then
      raise Program_Error with "mode";
   elsif To_Humidity ([16#12#, 16#34#]).Value /= 16#1234# then
      raise Program_Error with "humidity";
   elsif CTRL_MEAS_Register'Alignment /= 1
     or else PRESS_Register'Alignment /= 1
     or else HUM_Register'Alignment /= 1
   then
      raise Program_Error with "a byte of a buffer can be at any address";
   end if;
end Remote;
