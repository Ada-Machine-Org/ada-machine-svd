--  SPDX-License-Identifier: Apache-2.0

with Ada.Characters.Handling; use Ada.Characters.Handling;
with Ada.Strings.Fixed;

package body Names is

   Reserved : constant String :=
     " abort abs abstract accept access aliased all and array at begin body case constant declare"
     & " delay delta digits do else elsif end entry exception exit for function generic goto if in"
     & " interface is limited loop mod new not null of or others out overriding package parallel"
     & " pragma private procedure protected raise range record rem renames requeue return reverse"
     & " select separate some subtype synchronized tagged task terminate then type until use when"
     & " while with xor ";

   Visible : constant String :=
     " system interfaces standard boolean integer instance base true false import address ";
   --  Names that the generated packages use themselves

   ----------------
   -- Identifier --
   ----------------

   function Identifier (S : String) return String is
      R : String (1 .. S'Length + 3);
      L : Natural := 0;
   begin
      for C of S loop
         if Is_Alphanumeric (C) and then Is_ISO_646 (C) then
            if L = 0 and then C in '0' .. '9' then
               L := 1;
               R (1) := 'N';
            end if;
            L := L + 1;
            R (L) := C;
         elsif L > 0 and then R (L) /= '_' then
            L := L + 1;
            R (L) := '_';
         end if;
      end loop;
      if L > 0 and then R (L) = '_' then
         L := L - 1;
      end if;
      if L = 0 then
         return "X";
      elsif L > 5
        and then To_Lower (R (1 .. 5)) = "bits_"
        and then (for all C of R (6 .. L) => C in '0' .. '9')
      then
         --  Like a type of the root package
         return R (1 .. L) & "_K";
      elsif Ada.Strings.Fixed.Index
              (Reserved & Visible, " " & To_Lower (R (1 .. L)) & " ")
        > 0
      then
         return R (1 .. L) & "_K";
      end if;
      return R (1 .. L);
   end Identifier;

   ------------
   -- Unique --
   ------------

   function Unique
     (S : String; Used : in out Sets.Set; Also : Sets.Set := Sets.Empty_Set)
      return String
   is
      function Taken (Name : String) return Boolean
      is (Used.Contains (Name) or else Also.Contains (Name));

      Low : constant String := To_Lower (S);
      N   : Positive := 2;
   begin
      if not Taken (Low) then
         Used.Insert (Low);
         return S;
      end if;
      while Taken (Low & "_" & Image (N)) loop
         N := N + 1;
      end loop;
      Used.Insert (Low & "_" & Image (N));
      return S & "_" & Image (N);
   end Unique;

   ---------
   -- Hex --
   ---------

   function Hex (X : Interfaces.Unsigned_64) return String is
      use type Interfaces.Unsigned_64;
      Digit : constant String := "0123456789ABCDEF";
      R     : String (1 .. 24);
      F     : Positive := R'Last + 1;
      Y     : Interfaces.Unsigned_64 := X;
      N     : Natural := 0;
   begin
      loop
         if N > 0 and then N mod 4 = 0 then
            F := F - 1;
            R (F) := '_';
         end if;
         F := F - 1;
         R (F) := Digit (Natural (Y mod 16) + 1);
         Y := Y / 16;
         N := N + 1;
         exit when Y = 0;
      end loop;
      return "16#" & R (F .. R'Last) & "#";
   end Hex;

   -----------
   -- Image --
   -----------

   function Image (N : Natural) return String
   is (Ada.Strings.Fixed.Trim (N'Image, Ada.Strings.Both));

end Names;
