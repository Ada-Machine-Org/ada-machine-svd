--  SPDX-License-Identifier: Apache-2.0
--
--  The registers that a runtime wants, written as ITEM (see the README):
--
--    [&][LABEL=]PATH[+NUMBER][@DEVICE[/DEVICE...]][{[FIELD[,FIELD...]]}]
--    PATH     = PERIPHERAL[|PERIPHERAL...].REGISTER[|REGISTER...]
--    REGISTER = NAME or NAME[INDEX] or NAME..NAME
--    FIELD    = [LABEL=]NAME[|NAME...][.VALUE][@DEVICE[/DEVICE...]], where the
--               NAME * is for the bits of all fields together
--
--  With several devices, each register must be the same in all that have it.

with Ada.Containers.Indefinite_Vectors;
with Ada.Containers.Vectors;
with Ada.Strings.Unbounded;
with SVD;

package Selection is

   package Name_Vectors is new
     Ada.Containers.Indefinite_Vectors (Positive, String);
   package Device_Vectors is new
     Ada.Containers.Vectors (Positive, SVD.Device, SVD."=");

   type Part is record
      Label    : SVD.Text;               --  Without that of the register
      Of_Field : SVD.Field;
      Named    : Boolean := False;       --  One value of the field, or *
      Number   : SVD.Word := 0;          --  That value, not shifted
      Meaning  : SVD.Text;               --  Of the value
      Missing  : SVD.Text;               --  A remark on devices without it
   end record;
   package Part_Vectors is new Ada.Containers.Vectors (Positive, Part);

   type Item is record
      Label        : SVD.Text;
      Address_Only : Boolean := False;
      Address      : SVD.Word := 0;
      Whole        : SVD.Register;       --  With all fields that a device has
      Parts        : Part_Vectors.Vector;
      Alias        : SVD.Word := 0;      --  Distance from the register
      Missing      : SVD.Text;           --  Remarks on devices without it,
      Lengths      : SVD.Text;           --  or with a shorter array
   end record;
   package Item_Vectors is new Ada.Containers.Vectors (Positive, Item);

   Selection_Error : exception;

   function Mask (F : SVD.Field) return SVD.Word;

   function Is_Array (R : SVD.Register) return Boolean
   is (R.Count > 1 or else Ada.Strings.Unbounded.Length (R.Array_Name) > 0);
   --  For a register that Chosen has found

   function Chosen
     (Devices : Device_Vectors.Vector; Wanted : Name_Vectors.Vector)
      return Item_Vectors.Vector;

end Selection;
