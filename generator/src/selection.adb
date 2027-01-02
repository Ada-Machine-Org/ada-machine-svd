--  SPDX-License-Identifier: Apache-2.0

with Ada.Characters.Handling; use Ada.Characters.Handling;
with Ada.Strings.Fixed;       use Ada.Strings.Fixed;
with Ada.Strings.Unbounded;   use Ada.Strings.Unbounded;
with Interfaces;              use Interfaces;
with Names;                   use Names;

package body Selection is

   use type SVD.Access_Kind;

   function Split
     (S : String; Separator : Character) return Name_Vectors.Vector;
   --  None of them is empty

   procedure Cut (S, Separator : String; Front, Back : out Unbounded_String);
   --  At the first separator. Back is empty if there is none, and only then

   function Number (S : String) return SVD.Word;
   --  12 or 0x1F

   function Is_Meant (D : SVD.Device; Only : String) return Boolean
   is (Only = ""
       or else
         (for some N of Split (Only, '/') =>
            To_Lower (N) = To_Lower (To_String (D.Name))));

   procedure Merge
     (Into : in out SVD.Register; R : SVD.Register; Same_Bits : Boolean);
   --  What both can do. With Same_Bits, Into also gets the fields of R

   function Of_Fields (R : SVD.Register) return SVD.Read_Effect;
   --  That of the register with those of its fields

   procedure Find
     (D       : SVD.Device;
      Path    : String;
      Found   : out Boolean;
      R       : out SVD.Register;
      Address : out SVD.Word;
      Row     : out Unbounded_String);
   --  Row has the names of the registers of NAME..NAME. R has the fields that
   --  all of them have

   function Fields_Of
     (Devices : Device_Vectors.Vector;
      Each    : SVD.Register_Vectors.Vector;
      Wanted  : String;
      Where   : String) return Part;
   --  Each has the register of each device, or one without a name

   function Joined (L : Name_Vectors.Vector) return Unbounded_String;

   procedure Check_Names (Devices : Device_Vectors.Vector; Only : String);
   --  Only names devices that there are

   function Missing
     (Devices    : Device_Vectors.Vector;
      Only       : String;
      Has, Lacks : Name_Vectors.Vector) return Unbounded_String;
   --  What to tell about the devices for which something does not hold

   function Common
     (L, R : SVD.Field_Vectors.Vector) return SVD.Field_Vectors.Vector;
   --  The fields that both have at the same place, with the values that both have

   function Paths (S : String) return Name_Vectors.Vector;
   --  A|B.C|D as A.C, A.D, B.C and B.D

   ----------
   -- Mask --
   ----------

   function Mask (F : SVD.Field) return SVD.Word
   is ((if F.High - F.Low = 63
        then SVD.Word'Last
        else 2 ** (F.High - F.Low + 1) - 1)
       * 2 ** F.Low);

   -----------
   -- Split --
   -----------

   function Split
     (S : String; Separator : Character) return Name_Vectors.Vector
   is
      Result : Name_Vectors.Vector;
      First  : Positive := S'First;
   begin
      for I in S'First .. S'Last + 1 loop
         if I > S'Last or else S (I) = Separator then
            if I = First then
               raise Selection_Error with """" & S & """: a name is missing";
            end if;
            Result.Append (S (First .. I - 1));
            First := I + 1;
         end if;
      end loop;
      return Result;
   end Split;

   ---------
   -- Cut --
   ---------

   procedure Cut (S, Separator : String; Front, Back : out Unbounded_String) is
      At_Place : constant Natural := Index (S, Separator);
   begin
      if (At_Place = S'First and then S /= "")
        or else (At_Place > 0 and then At_Place + Separator'Length > S'Last)
      then
         raise Selection_Error
           with """" & S & """: something is missing at " & Separator;
      elsif At_Place = 0 then
         Front := To_Unbounded_String (S);
         Back := Null_Unbounded_String;
      else
         Front := To_Unbounded_String (S (S'First .. At_Place - 1));
         Back :=
           To_Unbounded_String (S (At_Place + Separator'Length .. S'Last));
      end if;
   end Cut;

   ------------
   -- Number --
   ------------

   function Number (S : String) return SVD.Word is
   begin
      return
        (if S'Length > 2 and then To_Lower (S (S'First .. S'First + 1)) = "0x"
         then SVD.Word'Value ("16#" & S (S'First + 2 .. S'Last) & "#")
         else SVD.Word'Value (S));
   exception
      when Constraint_Error =>
         raise Selection_Error with """" & S & """ is not a number";
   end Number;

   ------------
   -- Joined --
   ------------

   function Joined (L : Name_Vectors.Vector) return Unbounded_String is
      Result : Unbounded_String;
   begin
      for I in L.First_Index .. L.Last_Index loop
         Append
           (Result,
            (if I = L.First_Index
             then ""
             elsif I = L.Last_Index
             then " and "
             else ", ")
            & L (I));
      end loop;
      return Result;
   end Joined;

   -----------------
   -- Check_Names --
   -----------------

   procedure Check_Names (Devices : Device_Vectors.Vector; Only : String) is
   begin
      if Only /= "" then
         for N of Split (Only, '/') loop
            if (for all D of Devices => not Is_Meant (D, N)) then
               raise Selection_Error with "there is no device " & N;
            end if;
         end loop;
      end if;
   end Check_Names;

   -------------
   -- Missing --
   -------------

   function Missing
     (Devices    : Device_Vectors.Vector;
      Only       : String;
      Has, Lacks : Name_Vectors.Vector) return Unbounded_String
   is ((if (for some D of Devices => not Is_Meant (D, Only))
        then "Only for " & Joined (Has) & "."
        elsif Lacks.Is_Empty
        then Null_Unbounded_String
        else "Not on " & Joined (Lacks) & "."));

   ------------
   -- Common --
   ------------

   function Common
     (L, R : SVD.Field_Vectors.Vector) return SVD.Field_Vectors.Vector
   is
      Result : SVD.Field_Vectors.Vector;
   begin
      for F of L loop
         for G of R loop
            if F.Name = G.Name and then F.Low = G.Low and then F.High = G.High
            then
               Result.Append (F);
               declare
                  Values : SVD.Value_Vectors.Vector renames
                    Result (Result.Last_Index).Values;
               begin
                  Values.Clear;
                  for V of F.Values loop
                     if (for some W of G.Values =>
                           W.Name = V.Name and then W.Number = V.Number)
                     then
                        Values.Append (V);
                     end if;
                  end loop;
               end;
               exit;
            end if;
         end loop;
      end loop;
      return Result;
   end Common;

   -----------
   -- Paths --
   -----------

   function Paths (S : String) return Name_Vectors.Vector is
      Dot    : constant Natural := Index (S, ".");
      Result : Name_Vectors.Vector;
   begin
      if Dot = 0 then
         raise Selection_Error with """" & S & """ is not PERIPHERAL.REGISTER";
      end if;
      for P of Split (S (S'First .. Dot - 1), '|') loop
         for R of Split (S (Dot + 1 .. S'Last), '|') loop
            Result.Append (P & "." & R);
         end loop;
      end loop;
      return Result;
   end Paths;

   ---------------
   -- Of_Fields --
   ---------------

   function Of_Fields (R : SVD.Register) return SVD.Read_Effect is
      Result : SVD.Read_Effect := R.Read_Action;
   begin
      for F of R.Fields loop
         Result := SVD.Read_Effect'Max (@, F.Read_Action);
      end loop;
      return Result;
   end Of_Fields;

   -----------
   -- Merge --
   -----------

   procedure Merge
     (Into : in out SVD.Register; R : SVD.Register; Same_Bits : Boolean) is
   begin
      if Into.Kind /= R.Kind then
         Into.Kind := SVD.Read_Write;
      end if;
      Into.Read_Action := SVD.Read_Effect'Max (@, R.Read_Action);
      if Into.Writing /= R.Writing then
         Into.Writing := Null_Unbounded_String;
      end if;
      if Into.Reset /= R.Reset then
         Into.Reset := 0;
      end if;
      if Same_Bits then
         Into.Fields.Append_Vector (R.Fields);
      end if;
   end Merge;

   ----------
   -- Find --
   ----------

   procedure Find
     (D       : SVD.Device;
      Path    : String;
      Found   : out Boolean;
      R       : out SVD.Register;
      Address : out SVD.Word;
      Row     : out Unbounded_String)
   is
      Dot         : constant Natural := Index (Path, ".");
      Peripheral  : constant String := Path (Path'First .. Dot - 1);
      First, Last : Unbounded_String;
      Name, Place : Unbounded_String;
      Element     : SVD.Word := 0;

      function Lookup
        (P : SVD.Peripheral; Name : Unbounded_String) return Natural;
      --  The register, or the first element of the array

      function Lookup
        (P : SVD.Peripheral; Name : Unbounded_String) return Natural is
      begin
         for I in P.Registers.First_Index .. P.Registers.Last_Index loop
            if P.Registers (I).Name = Name then
               return I;
            end if;
         end loop;
         for I in P.Registers.First_Index .. P.Registers.Last_Index loop
            if P.Registers (I).Array_Name = Name then
               return I;
            end if;
         end loop;
         return 0;
      end Lookup;
   begin
      Found := False;
      R := (others => <>);
      Address := 0;
      Row := Null_Unbounded_String;
      Cut (Path (Dot + 1 .. Path'Last), "..", First, Last);
      Cut (To_String (First), "[", Name, Place);
      if Length (Place) > 0 then
         if Last /= "" or else Tail (Place, 1) /= "]" then
            raise Selection_Error with Path & ": the index is wrong";
         end if;
         Element := Number (Slice (Place, 1, Length (Place) - 1));
      end if;
      for P of D.Peripherals loop
         if P.Name = Peripheral and then Lookup (P, Name) > 0 then
            R := P.Registers (Lookup (P, Name));
            if R.Name = Name then
               R.Array_Name := Null_Unbounded_String;
            end if;
            Address := P.Base + R.Offset;
            Found := True;
            if Place /= "" then
               if Element >= SVD.Word (Integer'Max (R.Count, R.Elements))
                 or else not Is_Array (R)
               then
                  raise Selection_Error
                    with
                      Path
                      & ": there are"
                      & Integer'Max (R.Count, R.Elements)'Image
                      & " of it in "
                      & To_String (D.Name);
               end if;
               if R.Elements > 1 then
                  for Other of P.Registers loop
                     if Other.Array_Name = Name
                       and then SVD.Word (Other.Element) = Element
                     then
                        R := Other;
                     end if;
                  end loop;
                  Address := P.Base + R.Offset;
               else
                  Address := @ + Element * SVD.Word (R.Size / 8);
               end if;
               R.Count := 1;
               R.Array_Name := Null_Unbounded_String;
            elsif Is_Array (R) and then R.Elements > 1 then
               raise Selection_Error
                 with
                   Path
                   & " has gaps in "
                   & To_String (D.Name)
                   & ": take single elements, with [0]";
            elsif Last /= "" then
               declare
                  Goal : constant Natural := Lookup (P, Last);
                  Step : constant SVD.Word := SVD.Word (R.Size / 8);
                  Next : SVD.Word := R.Offset;
                  Met  : Boolean;
               begin
                  if Goal = 0
                    or else P.Registers (Goal).Offset <= R.Offset
                    or else Is_Array (R)
                  then
                     raise Selection_Error
                       with Path & " is no range in " & To_String (D.Name);
                  end if;
                  R.Description := Null_Unbounded_String;
                  R.Read_Action := Of_Fields (R);
                  Row := R.Name;
                  while Next < P.Registers (Goal).Offset loop
                     Next := @ + Step;
                     Met := False;
                     for Other of P.Registers loop
                        if Other.Offset = Next
                          and then Other.Size = R.Size
                          and then Other.Count = 1
                        then
                           Merge (R, Other, Same_Bits => False);
                           R.Read_Action :=
                             SVD.Read_Effect'Max (@, Of_Fields (Other));
                           R.Fields := Common (@, Other.Fields);
                           Append (Row, " " & Other.Name);
                           Met := True;
                        end if;
                     end loop;
                     if not Met then
                        raise Selection_Error
                          with
                            Path
                            & " has a gap in "
                            & To_String (D.Name)
                            & " at offset "
                            & Hex (Next);
                     end if;
                     R.Count := @ + 1;
                  end loop;
               end;
            end if;
            return;
         end if;
      end loop;
   end Find;

   ---------------
   -- Fields_Of --
   ---------------

   function Fields_Of
     (Devices : Device_Vectors.Vector;
      Each    : SVD.Register_Vectors.Vector;
      Wanted  : String;
      Where   : String) return Part
   is
      Rest, Only, Label, Path, Name, Value : Unbounded_String;

      Result     : Part;
      Has, Lacks : Name_Vectors.Vector;
      There      : Boolean := False;
   begin
      Cut (Wanted, "@", Rest, Only);
      Check_Names (Devices, To_String (Only));
      Cut (To_String (Rest), "=", Label, Path);
      if Path = "" then
         Path := Label;
         Label := Null_Unbounded_String;
      end if;
      Cut (To_String (Path), ".", Name, Value);
      if Label = "" then
         Label :=
           To_Unbounded_String
             (if Name = "*"
              then "All"
              else Split (To_String (Name), '|').First_Element)
           & (if Value = "" then "" else "_" & To_String (Value));
      end if;
      Result.Label := Label;
      Result.Named := Value /= "" or else Name = "*";
      for I in Devices.First_Index .. Devices.Last_Index loop
         if Is_Meant (Devices (I), To_String (Only))
           and then Each (I).Name /= ""
         then
            declare
               Mine : Part := Result;
               Seen : Boolean := False;
            begin
               for N of Split (To_String (Name), '|') loop
                  for F of Each (I).Fields loop
                     if F.Name = N then
                        if not Seen then
                           Seen := True;
                           Mine.Of_Field := F;
                        elsif Mine.Of_Field.Name = F.Name
                          and then
                            (Mine.Of_Field.Low /= F.Low
                             or else Mine.Of_Field.High /= F.High)
                        then
                           raise Selection_Error
                             with
                               Where
                               & " has two fields "
                               & N
                               & " in "
                               & To_String (Devices (I).Name);
                        end if;
                     end if;
                  end loop;
               end loop;
               if Name = "*" then
                  Seen := not Each (I).Fields.Is_Empty;
                  Mine.Meaning := To_Unbounded_String ("All fields");
                  for F of Each (I).Fields loop
                     Mine.Number := @ or Mask (F);
                  end loop;
               elsif Seen and then Mine.Named then
                  Seen := False;
                  for V of Mine.Of_Field.Values loop
                     if V.Name = Value then
                        if Seen and then Mine.Number /= V.Number then
                           raise Selection_Error
                             with
                               Where
                               & "."
                               & To_String (Path)
                               & " has two numbers in "
                               & To_String (Devices (I).Name);
                        end if;
                        Seen := True;
                        Mine.Number := V.Number;
                        Mine.Meaning := V.Description;
                     end if;
                  end loop;
               end if;
               if Seen then
                  Has.Append (To_String (Devices (I).Name));
               else
                  Lacks.Append (To_String (Devices (I).Name));
               end if;
               if not Seen then
                  null;
               elsif not There then
                  There := True;
                  Result := Mine;
               elsif Result.Of_Field.Low /= Mine.Of_Field.Low
                 or else
                   (not Mine.Named
                    and then Result.Of_Field.High /= Mine.Of_Field.High)
                 or else Result.Number /= Mine.Number
               then
                  raise Selection_Error
                    with
                      Where
                      & "."
                      & To_String (Path)
                      & " is not the same in "
                      & To_String (Devices (I).Name)
                      & ": choose the devices with @";
               end if;
            end;
         end if;
      end loop;
      if not There then
         raise Selection_Error
           with "there is no field " & Where & "." & To_String (Path);
      end if;
      Result.Missing := Missing (Devices, To_String (Only), Has, Lacks);
      return Result;
   end Fields_Of;

   ------------
   -- Chosen --
   ------------

   function Chosen
     (Devices : Device_Vectors.Vector; Wanted : Name_Vectors.Vector)
      return Item_Vectors.Vector
   is
      Result : Item_Vectors.Vector;
   begin
      for W of Wanted loop
         declare
            Rest, List, Only, Offset, Label, Path : Unbounded_String;
            First_Path, First_Row                 : Unbounded_String;

            This       : Item;
            Each       : SVD.Register_Vectors.Vector;
            Has, Lacks : Name_Vectors.Vector;
            Shorter    : Name_Vectors.Vector;
            There      : Boolean := False;
            Listed     : constant Boolean := Index (W, "{") > 0;
         begin
            Cut (W, "{", Rest, List);
            if Listed and then Tail (List, 1) /= "}" then
               raise Selection_Error with W & ": the } is missing";
            end if;
            Cut (To_String (Rest), "@", Rest, Only);
            Check_Names (Devices, To_String (Only));
            Cut (To_String (Rest), "+", Rest, Offset);
            if Length (Rest) > 0 and then Element (Rest, 1) = '&' then
               This.Address_Only := True;
               Delete (Rest, 1, 1);
            end if;
            Cut (To_String (Rest), "=", Label, Path);
            if Path = "" then
               Path := Label;
               Label :=
                 To_Unbounded_String (Paths (To_String (Path)).First_Element);
            end if;
            if Offset /= "" then
               This.Alias := Number (To_String (Offset));
            end if;
            for D of Devices loop
               declare
                  Found   : Boolean := False;
                  R       : SVD.Register;
                  Address : SVD.Word;
                  Row     : Unbounded_String;
                  Chosen  : Unbounded_String;
               begin
                  if Is_Meant (D, To_String (Only)) then
                     for P of Paths (To_String (Path)) loop
                        if not Found then
                           Find (D, P, Found, R, Address, Row);
                           Chosen := To_Unbounded_String (P);
                        end if;
                     end loop;
                     if Found then
                        Has.Append (To_String (D.Name));
                     else
                        Lacks.Append (To_String (D.Name));
                     end if;
                     if not Found then
                        null;
                     elsif not There then
                        There := True;
                        First_Path := Chosen;
                        First_Row := Row;
                        This.Whole := R;
                        This.Address := Address + This.Alias;
                     elsif This.Address /= Address + This.Alias
                       or else This.Whole.Size /= R.Size
                       or else Is_Array (This.Whole) /= Is_Array (R)
                     then
                        raise Selection_Error
                          with
                            To_String (Path)
                            & " has another address or size in "
                            & To_String (D.Name)
                            & ": choose the devices with @";
                     elsif (Row = "") /= (First_Row = "")
                       or else (Row /= "" and then R.Count /= This.Whole.Count)
                       or else (Chosen = First_Path and then Row /= First_Row)
                     then
                        raise Selection_Error
                          with
                            To_String (Path)
                            & " are other registers in "
                            & To_String (D.Name)
                            & ": choose the devices with @";
                     else
                        Merge (This.Whole, R, Same_Bits => True);
                        This.Whole.Count := Integer'Max (@, R.Count);
                     end if;
                  end if;
                  Each.Append (R);
               end;
            end loop;
            if not There then
               raise Selection_Error
                 with "there is no register " & To_String (Path);
            elsif This.Whole.Size not in 8 | 16 | 32 | 64 then
               raise Selection_Error with To_String (Path) & " is not a word";
            end if;
            This.Label := Label;
            This.Missing := Missing (Devices, To_String (Only), Has, Lacks);
            for I in Devices.First_Index .. Devices.Last_Index loop
               if Each (I).Name /= ""
                 and then Each (I).Count < This.Whole.Count
               then
                  Shorter.Append
                    (Image (Each (I).Count)
                     & " on "
                     & To_String (Devices (I).Name));
               end if;
            end loop;
            if not Shorter.Is_Empty then
               This.Lengths := "Only " & Joined (Shorter) & ".";
            end if;
            if Listed then
               if List /= "}" then
                  for F of Split (Slice (List, 1, Length (List) - 1), ',') loop
                     This.Parts.Append
                       (Fields_Of (Devices, Each, F, To_String (Path)));
                  end loop;
               end if;
            elsif Index (Path, "..") = 0 then
               declare
                  Names : Name_Vectors.Vector;
                  Met   : Boolean;
               begin
                  --  Names that differ only in upper and lower case on two
                  --  devices are one for Ada
                  for R of Each loop
                     for F of R.Fields loop
                        Met := False;
                        for I in Names.First_Index .. Names.Last_Index loop
                           if (for some Part of Split (Names (I), '|') =>
                                 Part = To_String (F.Name))
                           then
                              Met := True;
                           elsif To_Lower
                                   (Split (Names (I), '|').First_Element)
                             = To_Lower (To_String (F.Name))
                             and then
                               (for all G of R.Fields =>
                                  To_String (G.Name)
                                  /= Split (Names (I), '|').First_Element)
                           then
                              Names.Replace_Element
                                (I, Names (I) & "|" & To_String (F.Name));
                              Met := True;
                           end if;
                           exit when Met;
                        end loop;
                        if not Met then
                           Names.Append (To_String (F.Name));
                        end if;
                     end loop;
                  end loop;
                  for N of Names loop
                     This.Parts.Append
                       (Fields_Of (Devices, Each, N, To_String (Path)));
                  end loop;
               end;
            end if;
            Result.Append (This);
         end;
      end loop;
      return Result;
   end Chosen;

end Selection;
