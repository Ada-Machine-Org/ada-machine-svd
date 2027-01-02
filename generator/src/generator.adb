--  SPDX-License-Identifier: Apache-2.0

with Ada.Characters.Handling; use Ada.Characters.Handling;
with Ada.Containers.Ordered_Sets;
with Ada.Strings.Fixed;
with Ada.Strings.Unbounded;   use Ada.Strings.Unbounded;
with Ada.Text_IO;
with Groups;
with Names;                   use Names;
with Output;                  use Output;
with Roles;

package body Generator is

   use type SVD.Word;
   use type SVD.Value;
   use type SVD.Access_Kind;
   use type SVD.Read_Effect;
   use type Ada.Containers.Count_Type;

   package Text_Maps is new
     Ada.Containers.Indefinite_Ordered_Maps (String, String);
   package Number_Sets is new Ada.Containers.Ordered_Sets (Positive);

   type Value_Names is record
      Literals : Boolean := True;        --  Or constants
      List     : Name_Vectors.Vector;
   end record;
   package Value_Maps is new
     Ada.Containers.Indefinite_Ordered_Maps (String, Value_Names);

   type Scope is record
      Used         : Sets.Set;           --  Names of the package
      Codes        :
        Sets.Set;           --  Names of values in enumerations: they may be
      --  the same in two types, but not as another name
      Types        :
        Text_Maps.Map;      --  What a type of a field has -> its name
      Definitions  : Text_Maps.Map;
      --  What a record or an enumeration is -> the first type that is this
      Numbered     : Text_Maps.Map;
      --  Its name without numbers, and what it is -> the first type like this
      Subtypes     : Text_Maps.Map;      --  A subtype -> its type
      Named        : Name_Vectors.Vector;
      --  The types of registers and of fields with values, for each one that has
      --  such a type, so that two scopes can be compared
      Values       : Value_Maps.Map;     --  A type of a field -> its values
      Widths       : Number_Sets.Set;    --  Which Bits_N of the root it needs
      Decls        : Source;             --  The types
      Record_There : Boolean := False;   --  A record is among them
   end record;
   --  A package that is being written

   type Order is (On_Chip, Little_Endian, Big_Endian);
   --  Where the registers are, and in which order a remote chip sends the bytes

   function Origin (Devices : Selection.Device_Vectors.Vector) return String;
   --  The comment at the top of each file

   function Licences
     (Devices : Selection.Device_Vectors.Vector) return Name_Vectors.Vector;
   --  What their element licenseText says, for the top of each file: first the
   --  SPDX tags, then who has the copyright. Each line once

   function Head (D : SVD.Device) return Source;

   function Bits (Width : Positive; S : in out Scope) return String;
   --  The name of the unsigned type with this width

   function Is_Enumeration (F : SVD.Field) return Boolean
   is (F.High - F.Low < 8
       and then Natural (F.Values.Length) = 2 ** (F.High - F.Low + 1)
       and then
         (for all I in F.Values.First_Index .. F.Values.Last_Index =>
            F.Values (I).Number = SVD.Word (I - F.Values.First_Index)));
   --  Every value has a name. Otherwise hardware may give one without, and an
   --  enumeration would be invalid

   function Without_Numbers (Name : String) return String;
   --  MODER#_Field for MODER15_Field

   function Type_Of (Name : String; S : Scope) return String
   is (if S.Subtypes.Contains (Name) then S.Subtypes (Name) else Name);

   procedure Share
     (Name, Key : String; S : in out Scope; Shared : out Boolean);
   --  If there is a type with the same Key whose name differs only in numbers, Name
   --  is a subtype of it: then one procedure is for all channels or pins

   procedure Declare_Type
     (Name, Definition, Representation, Key : String; S : in out Scope);
   --  A record or an enumeration: what comes after "type Name is" and after
   --  "for Name use". Key is equal for equal ones, also in their comments. If there
   --  is one that Share does not take, Name is derived from it: a type of its own,
   --  but without the same text again

   function Declare_Field_Type
     (F : SVD.Field; Register : String; S : in out Scope) return String;
   --  The type of a field. Declares it if it is not there

   function Declare_Register_Type
     (R : SVD.Register; Name : String; S : in out Scope; O : Order)
      return String;
   --  A record, or an unsigned type if the register has no fields and Ada has
   --  that type in this size and order

   function Plain (Size : Positive; O : Order) return Boolean
   is (Size = 8 or else (O = On_Chip and then Size in 16 | 32 | 64));
   --  A number of 24 bits would be 32 bits in memory, and one of 16 bits has the
   --  byte order of the processor. A record can have the right size and order

   function Is_Whole (R : SVD.Register) return Boolean
   is (R.Fields.Length = 1
       and then R.Fields (1).High - R.Fields (1).Low + 1 = R.Size
       and then R.Fields (1).Values.Is_Empty);
   --  It has only one field, which has no names for values

   function Overlap (R : SVD.Register) return Boolean
   is (for some I in R.Fields.First_Index + 1 .. R.Fields.Last_Index =>
         (for some J in R.Fields.First_Index .. I - 1 =>
            R.Fields (J).High >= R.Fields (I).Low));

   function Has_Record (R : SVD.Register) return Boolean
   is (not Plain (R.Size, On_Chip)
       or else
         not (R.Fields.Is_Empty or else Is_Whole (R) or else Overlap (R)));
   --  In pac mode

   function Readable (R : SVD.Register) return Boolean
   is (R.Kind not in SVD.Write_Only | SVD.Write_Once);

   function Writable (R : SVD.Register) return Boolean
   is (R.Kind /= SVD.Read_Only);

   function Reading_Matters (R : SVD.Register) return Boolean
   is (Readable (R)
       and then
         (R.Read_Action /= SVD.None
          or else (for some F of R.Fields => F.Read_Action /= SVD.None)));

   function Aspects
     (R : SVD.Register; Width : Positive; Always : Boolean := False)
      return String;
   --  How the object behaves, for the compiler and for SPARK. Always: as if it
   --  could be written, whatever the SVD says

   procedure Declare_Object
     (To                       : in out Source;
      R                        : SVD.Register;
      Name, Type_Name, Address : String;
      Alignment                : Positive;
      Width                    : Positive;
      Is_Array                 : Boolean);
   --  Is_Array: only the access to one element can be at once

   function Remark (R : SVD.Register) return String;
   function Remark
     (F : SVD.Field; Of_Register : SVD.Access_Kind) return String;
   --  The description, and what the types can't say

   function Cleared_By_Zero (R : SVD.Register) return Boolean
   is (Has_Record (R)
       and then Writable (R)
       and then
         (for some F of R.Fields =>
            F.Kind /= SVD.Read_Only
            and then F.Writing = "zeroToClear"
            and then
              (for some Other of R.Fields =>
                 Other.Kind /= SVD.Read_Only and then Other.Low /= F.Low)));
   --  It has a flag that a program clears with 0, and another field to write

   function Advice (R : SVD.Register) return String;
   function Advice (R : SVD.Register; Width : Positive) return String;
   --  What a program must know before it writes this object. Empty if there is
   --  nothing

   function No_Reset (P : SVD.Peripheral) return String
   is (if (for some R of P.Registers => R.Has_Reset)
         or else not (for some R of P.Registers => Has_Record (R))
       then ""
       else
         "The SVD does not say which values these registers have after a reset. So "
         & "the defaults are 0, and others => <> also clears bits that are 1 after a "
         & "reset");

   function Remark (K : SVD.Access_Kind) return String
   is (case K is
         when SVD.Read_Write      => "",
         when SVD.Read_Only       => "Read only.",
         when SVD.Write_Only      => "Write only.",
         when SVD.Write_Once      => "Write only, and once.",
         when SVD.Read_Write_Once => "Can be written once.");

   function Aligned (Address : SVD.Word; R : SVD.Register) return Boolean
   is (Address mod SVD.Word (R.Size / 8) = 0);

   function Alignment_Of
     (R : SVD.Register; D : SVD.Device; G : Groups.Group) return Positive;
   --  Its size in bytes, up to the width of the bus, if the addresses in all these
   --  peripherals are multiples of it. Otherwise 1: a pair of bytes at an odd
   --  address, or a register of 24 bits

   type Package_Names is record
      S       : Scope;
      Labels  : Name_Vectors.Vector;     --  The registers
      Kinds   : Name_Vectors.Vector;     --  Their types
      Members : Name_Vectors.Vector;     --  The instances, if it is generic
      Uses    : Roles.Role_Vectors.Vector;
      Marks   : Name_Vectors.Vector;     --  The interrupts
      Formals : Name_Vectors.Vector;     --  Their numbers, if it is generic
      Nothing : Unbounded_String;        --  That of No_Interrupt
      Places  : Name_Vectors.Vector;     --  The addresses of the registers
      Base    : Unbounded_String;        --  The address of the peripheral
   end record;
   --  What the package for some peripherals declares

   procedure Declare_Registers
     (D       : SVD.Device;
      G       : Groups.Group;
      Generic_One : Boolean;
      N       : in out Package_Names;
      Objects : in out Source);
   --  Generic_One: the registers are in Instance, and have addresses from Base

   function Constants (N : Package_Names) return Source;
   --  The numbers of the interrupts, if it is for one peripheral

   function Addresses
     (G : Groups.Group; Generic_One : Boolean; N : Package_Names)
      return Source;
   --  A constant for the address of each register: SPARK does not allow 'Address in
   --  a program that gives it to a DMA

   procedure Add_Registers
     (Files       : in out File_Maps.Map;
      D           : SVD.Device;
      Root        : String;
      G           : Groups.Group;
      Generic_One : Boolean;
      N           : out Package_Names);
   --  The package with the registers of these peripherals

   procedure Add_Names
     (Files   : in out File_Maps.Map;
      D       : SVD.Device;
      Root    : String;
      G       : Groups.Group;
      General : Groups.Group;
      N       : Package_Names);
   --  The package of a peripheral whose registers are in another one, with general
   --  names. It has the names of the data sheet for the same things. N is what the
   --  other one declares

   procedure Add_Root
     (Files  : in out File_Maps.Map;
      D      : SVD.Device;
      Root   : String;
      Widths : Number_Sets.Set);

   ------------
   -- Origin --
   ------------

   function Origin (Devices : Selection.Device_Vectors.Vector) return String is
      Same   : constant Boolean :=
        (for all D of Devices => D.Version = Devices.First_Element.Version);
      --  Then once is enough
      Result : Unbounded_String :=
        To_Unbounded_String
          ("Generated by svdgen from the SVD"
           & (if Devices.Length = 1 then "" else "s")
           & " of ");
   begin
      for I in Devices.First_Index .. Devices.Last_Index loop
         Append
           (Result,
            (if I = Devices.First_Index
             then ""
             elsif I = Devices.Last_Index
             then " and "
             else ", ")
            & Devices (I).Name);
         if not Same or else Devices.Length = 1 then
            Append (Result, ", version " & Devices (I).Version);
         end if;
      end loop;
      if Same and then Devices.Length > 1 then
         Append
           (Result,
            (if Devices.Length = 2 then ", both" else ", all")
            & " of version "
            & Devices.First_Element.Version);
      end if;
      return
        To_String (Result) & ". Do not edit: corrections belong into the SVD.";
   end Origin;

   --------------
   -- Licences --
   --------------

   function Licences
     (Devices : Selection.Device_Vectors.Vector) return Name_Vectors.Vector
   is
      Mark          : constant String := "SPDX-License-Identifier: ";
      Tags, Holders : Name_Vectors.Vector;

      procedure Add (To : in out Name_Vectors.Vector; S : String);

      procedure Add (To : in out Name_Vectors.Vector; S : String) is
      begin
         if S /= "" and then not To.Contains (S) then
            To.Append (S);
         end if;
      end Add;
   begin
      for D of Devices loop
         declare
            use Ada.Strings.Fixed;
            Text  : constant String := To_String (D.Licence);
            First : constant Natural := Index (Text, Mark);
            Stop  : constant Natural :=
              (if First = 0 then 0 else Index (Text, ". ", First));
            Last  : constant Natural :=
              (if Stop = 0 then Text'Last else Stop - 1);
         begin
            if First = 0 then
               Add (Holders, Text);
            else
               Add (Tags, Text (First .. Last));
               Add
                 (Holders,
                  Trim
                    (Trim (Text (Text'First .. First - 1), Ada.Strings.Both)
                     & Text
                         (Integer'Min (Last + 2, Text'Last + 1) .. Text'Last),
                     Ada.Strings.Both));
            end if;
         end;
      end loop;
      Tags.Append_Vector (Holders);
      return Tags;
   end Licences;

   ----------
   -- Head --
   ----------

   function Head (D : SVD.Device) return Source is
      S : Source;
   begin
      for L of Licences ([D]) loop
         Comment (S, L, 0);
      end loop;
      Comment (S, Origin ([D]), 0);
      Put (S, "");
      return S;
   end Head;

   ----------
   -- Bits --
   ----------

   function Bits (Width : Positive; S : in out Scope) return String is
   begin
      S.Widths.Include (Width);
      return "Bits_" & Image (Width);
   end Bits;

   ------------
   -- Remark --
   ------------

   function Writing (S : String) return String
   is (if S = "" or else S = "modify"
       then ""
       elsif S = "oneToClear"
       then "Write 1 to clear."
       elsif S = "oneToSet"
       then "Write 1 to set."
       elsif S = "oneToToggle"
       then "Write 1 to toggle."
       elsif S = "zeroToClear"
       then "Write 0 to clear."
       elsif S = "zeroToSet"
       then "Write 0 to set."
       elsif S = "zeroToToggle"
       then "Write 0 to toggle."
       elsif S = "clear"
       then "A write clears it."
       elsif S = "set"
       then "A write sets it."
       else "");

   function Remark (E : SVD.Read_Effect) return String
   is (case E is
         when SVD.None      => "",
         when SVD.Elsewhere => "Reading changes something else.",
         when SVD.Here      => "Reading changes it.");

   function Remark (F : SVD.Field; Of_Register : SVD.Access_Kind) return String
   is (Join
         (Join
            (Join
               (To_String (F.Description),
                (if F.Kind = Of_Register then "" else Remark (F.Kind))),
             Writing (To_String (F.Writing))),
          Remark (F.Read_Action)));

   function Remark (R : SVD.Register) return String is
      Text : constant String :=
        Join
          (Join
             (Join (To_String (R.Description), Remark (R.Kind)),
              Writing (To_String (R.Writing))),
           (if Readable (R) then Remark (R.Read_Action) else ""));
   begin
      if Has_Record (R) then
         return Text;
      end if;
      --  There is no component that can have the remark of the field and the value
      --  after a reset
      return
        Join
          (Join
             (Text,
              (if not Is_Whole (R)
                 or else Remark (R.Fields (1), R.Kind) = ""
                 or else R.Fields (1).Description = R.Description
               then
                 (if Is_Whole (R)
                  then
                    Remark
                      ((R.Fields (1)
                        with delta Description => Null_Unbounded_String),
                       R.Kind)
                  else "")
               elsif R.Fields (1).Name = R.Name
               then Remark (R.Fields (1), R.Kind)
               else
                 To_String (R.Fields (1).Name)
                 & ": "
                 & Remark (R.Fields (1), R.Kind))),
           (if R.Reset = 0 then "" else "Reset value " & Hex (R.Reset) & "."));
   end Remark;

   ------------
   -- Advice --
   ------------

   function Advice (R : SVD.Register) return String is
      Flag_Is_Read : constant Boolean :=
        (for some F of R.Fields =>
           F.Kind /= SVD.Read_Only
           and then F.Writing = "zeroToClear"
           and then F.Read_Action = SVD.Elsewhere);
      --  Such a flag may need a read before 0 clears it, as in the timers FTM of NXP
      Has_Others   : constant Boolean :=
        (for some F of R.Fields =>
           F.Kind /= SVD.Read_Only and then F.Writing /= "zeroToClear");
      --  Fields that must keep their values, as the clock of a timer
   begin
      return
        (if not Cleared_By_Zero (R)
         then ""
         else
           "The defaults are the values after a reset. So others => <> writes 0 to "
           & "flags"
           & (if Flag_Is_Read
              then
                ". But 0 may only clear a flag that the program has read as 1 before, so "
                & "read the register first"
              else
                " and clears them, seen or not. A write of one component reads the "
                & "register and writes all of it, so it also clears a flag that is set in "
                & "between")
           & ". To clear one flag, assign "
           & (if Flag_Is_Read or else Has_Others
              then
                "a copy of the register with 0 or False in this flag, and 1 or True in "
              else "the whole record, with 1 or True in ")
           & "each other flag that 0 clears"
           & (if not Has_Others
              then ""
              elsif Flag_Is_Read
              then ". With others => <>, the other fields would change, too"
              else
                ". With others => <>, the other fields would change, too. To change one of "
                & "these, assign a copy with 1 or True in all flags that 0 clears"));
   end Advice;

   function Advice (R : SVD.Register; Width : Positive) return String
   is (Join
         ((if Has_Record (R) and then Writable (R) and then R.Size > Width
           then
             "Assign a constant or a variable, not an aggregate or a component: the "
             & "register is wider than the bus, and GNAT writes the fields one after "
             & "the other"
           else ""),
          Advice (R)));

   ---------------------
   -- Without_Numbers --
   ---------------------

   function Without_Numbers (Name : String) return String is
      Result : Unbounded_String;
   begin
      for I in Name'Range loop
         if Name (I) not in '0' .. '9' then
            Append (Result, Name (I));
         elsif I = Name'First or else Name (I - 1) not in '0' .. '9' then
            Append (Result, '#');
         end if;
      end loop;
      return To_String (Result);
   end Without_Numbers;

   -----------
   -- Share --
   -----------

   procedure Share
     (Name, Key : String; S : in out Scope; Shared : out Boolean)
   is
      Whole : constant String := Without_Numbers (Name) & " " & Key;
   begin
      Shared := S.Numbered.Contains (Whole);
      if Shared then
         S.Subtypes.Insert (Name, S.Numbered (Whole));
         Put
           (S.Decls,
            "   subtype " & Name & " is " & S.Numbered (Whole) & ";");
      else
         S.Numbered.Insert (Whole, Name);
      end if;
   end Share;

   ------------------
   -- Declare_Type --
   ------------------

   procedure Declare_Type
     (Name, Definition, Representation, Key : String; S : in out Scope)
   is
      Shared : Boolean;
   begin
      Share (Name, Key, S, Shared);
      if not Shared then
         if S.Definitions.Contains (Key) then
            Put
              (S.Decls,
               "   type " & Name & " is new " & S.Definitions (Key) & ";");
         else
            S.Definitions.Insert (Key, Name);
            Put (S.Decls, "   type " & Name & " is " & Definition & ";");
            Put (S.Decls, "   for " & Name & " use " & Representation & ";");
         end if;
      end if;
      Put (S.Decls, "");
   end Declare_Type;

   ------------------------
   -- Declare_Field_Type --
   ------------------------

   function Declare_Field_Type
     (F : SVD.Field; Register : String; S : in out Scope) return String
   is
      Width  : constant Positive := F.High - F.Low + 1;
      Key    : Unbounded_String := To_Unbounded_String (Width'Image);
      Simple : constant String := Identifier (To_String (F.Name)) & "_Field";
   begin
      if F.Values.Is_Empty then
         return (if Width = 1 then "Boolean" else Bits (Width, S));
      end if;
      for V of F.Values loop
         Append (Key, "|" & To_String (V.Name) & V.Number'Image);
      end loop;
      Append (Key, "|" & To_Lower (Simple));
      if S.Types.Contains (To_String (Key)) then
         S.Named.Append (S.Types (To_String (Key)));
         return S.Types (To_String (Key));
      end if;
      declare
         Name  : constant String :=
           Unique
             ((if S.Used.Contains (To_Lower (Simple))
               then Register & "_" & Simple
               else Simple),
              S.Used,
              S.Codes);
         Stem  : constant String := Name (Name'First .. Name'Last - 6);
         Codes : Unbounded_String;
         Mine  : Sets.Set;
         List  : Source;
         All_Of : Value_Names := (Literals => Is_Enumeration (F), others => <>);
      begin
         S.Types.Insert (To_String (Key), Name);
         S.Named.Append (Name);
         if Is_Enumeration (F) then
            for V of F.Values loop
               declare
                  Literal : constant String :=
                    Unique (Identifier (To_String (V.Name)), Mine, S.Used);
               begin
                  All_Of.List.Append (Literal);
                  Put
                    (List,
                     (if Length (Codes) = 0 then "(" else "      ")
                     & Literal
                     & (if V = F.Values.Last_Element then "" else ","));
                  Comment (List, To_String (V.Description), 6);
                  Append
                    (Codes,
                     (if Length (Codes) = 0 then "" else ", ")
                     & Literal
                     & " =>"
                     & V.Number'Image);
               end;
            end loop;
            S.Codes.Union (Mine);
            Declare_Type
              (Name,
               Raw (List) & "     ) with Size => " & Image (Width),
               "(" & To_String (Codes) & ")",
               Raw (List) & To_String (Codes),
               S);
         else
            declare
               Key    : Unbounded_String := To_Unbounded_String (Width'Image);
               Shared : Boolean;
            begin
               for V of F.Values loop
                  Append
                    (Key,
                     "|" & V.Name & V.Number'Image & " " & V.Description);
               end loop;
               Share (Name, To_String (Key), S, Shared);
               if not Shared then
                  Put
                    (S.Decls,
                     "   type "
                     & Name
                     & " is mod 2 ** "
                     & Image (Width)
                     & " with Size => "
                     & Image (Width)
                     & ";");
               end if;
            end;
            for V of F.Values loop
               All_Of.List.Append
                 (Unique
                    (Stem & "_" & Identifier (To_String (V.Name)),
                     S.Used,
                     S.Codes));
               Put
                 (S.Decls,
                  "   "
                  & All_Of.List.Last_Element
                  & " : constant "
                  & Name
                  & " :="
                  & V.Number'Image
                  & ";");
               Comment (S.Decls, To_String (V.Description), 3);
            end loop;
            Put (S.Decls, "");
         end if;
         S.Values.Insert (Name, All_Of);
         return Name;
      end;
   end Declare_Field_Type;

   ---------------------------
   -- Declare_Register_Type --
   ---------------------------

   function Declare_Register_Type
     (R : SVD.Register; Name : String; S : in out Scope; O : Order)
      return String
   is
      Components : Sets.Set;
      Kinds      : Name_Vectors.Vector;          --  The types of the fields
      Rec, Rep   : Source;
      Key        : Source;                       --  Rec, without subtypes
      Next       : Natural := 0;

      procedure Component
        (Name, Type_Name, Text : String;
         Low, High             : Natural;
         Enumeration           : Boolean := False);

      function Reset (Low, High : Natural) return SVD.Word
      is (if High - Low = 63
          then R.Reset
          else (R.Reset / 2 ** Low) mod 2 ** (High - Low + 1));

      procedure Component
        (Name, Type_Name, Text : String;
         Low, High             : Natural;
         Enumeration           : Boolean := False)
      is
         Start : constant SVD.Word := Reset (Low, High);

         procedure Declare_In (To : in out Source; Type_Name : String);

         procedure Declare_In (To : in out Source; Type_Name : String) is
         begin
            Put
              (To,
               "      "
               & Name
               & " : "
               & Type_Name
               & " := "
               & (if Type_Name = "Boolean"
                  then (if Start = 0 then "False" else "True")
                  elsif Enumeration
                  then Type_Name & "'Enum_Val (" & Hex (Start) & ")"
                  else Hex (Start))
               & ";");
            Comment (To, Text, 6);
         end Declare_In;

         --  With the highest bit first, bit 0 is the highest one
         First : constant Natural :=
           (if O = Big_Endian then R.Size - 1 - High else Low);
      begin
         Declare_In (Rec, Type_Name);
         Declare_In (Key, Type_Of (Type_Name, S));
         Put
           (Rep,
            "      "
            & Name
            & " at 0 range "
            & Image (First)
            & " .. "
            & Image (First + High - Low)
            & ";");
      end Component;

      procedure Gap (Low, High : Natural);

      procedure Gap (Low, High : Natural) is
      begin
         Component
           (Unique ("Reserved_" & Image (Low), Components),
            (if Low = High
             then "Bits_1"
             else "Bits_" & Image (High - Low + 1)),
            "",
            Low,
            High);
         S.Widths.Include (High - Low + 1);
      end Gap;

   begin
      if Overlap (R) then
         Ada.Text_IO.Put_Line
           (Ada.Text_IO.Standard_Error,
            Name
            & ": the fields are over each other, so the register is only a number");
      end if;
      if R.Fields.Is_Empty or else Overlap (R) or else Is_Whole (R) then
         if Plain (R.Size, O) then
            return Bits (R.Size, S);
         end if;
         Component
           (Unique
              ((if Is_Whole (R)
                then Identifier (To_String (R.Fields (1).Name))
                else "Value"),
               Components),
            Bits (R.Size, S),
            (if Is_Whole (R) then Remark (R.Fields (1), R.Kind) else ""),
            0,
            R.Size - 1);
         Next := R.Size;
      else
         --  A component must not have the name of a type that the record needs
         for F of R.Fields loop
            Kinds.Append (Declare_Field_Type (F, Name, S));
            Components.Include (To_Lower (Kinds.Last_Element));
         end loop;
         for I in R.Fields.First_Index .. R.Fields.Last_Index loop
            declare
               F     : SVD.Field renames R.Fields (I);
               Kind  : constant String := Kinds (I);
               Field : constant String :=
                 Unique (Identifier (To_String (F.Name)), Components);
            begin
               if F.Low > Next then
                  Gap (Next, F.Low - 1);
               end if;
               Component
                 (Field,
                  Kind,
                  Remark (F, R.Kind),
                  F.Low,
                  F.High,
                  Is_Enumeration (F));
               Next := F.High + 1;
            end;
         end loop;
      end if;
      if Next < R.Size then
         Gap (Next, R.Size - 1);
      end if;
      S.Record_There := True;
      Declare_Type
        (Name,
         "record"
         & ASCII.LF
         & Raw (Rec)
         & "   end record with "
         --  For the other sizes GNATprove knows it. What a remote chip sends can be at
         --  any place in a buffer
         & (if O = On_Chip and then R.Size in 16 | 32 | 64
            then ""
            else "Alignment => 1, ")
         & "Object_Size => "
         & Image (R.Size)
         & ", Size => "
         & Image (R.Size)
         & (case O is
              when On_Chip       => ", Bit_Order => System.Low_Order_First",
              when Little_Endian =>
                ", Bit_Order => System.Low_Order_First,"
                & " Scalar_Storage_Order => System.Low_Order_First",
              when Big_Endian    =>
                ", Bit_Order => System.High_Order_First,"
                & " Scalar_Storage_Order => System.High_Order_First"),
         "record" & ASCII.LF & Raw (Rep) & "   end record",
         Raw (Key) & Raw (Rep),
         S);
      S.Named.Append (Name);
      return Name;
   end Declare_Register_Type;

   -------------
   -- Aspects --
   -------------

   function Aspects
     (R : SVD.Register; Width : Positive; Always : Boolean := False)
      return String
   is
      Result : Unbounded_String;

      procedure Add (S : String);

      procedure Add (S : String) is
      begin
         Append (Result, (if Length (Result) = 0 then "" else ", ") & S);
      end Add;
   begin
      --  Full access: writing one field reads and writes the register once. The bus
      --  can't do that with a register that is wider
      Add
        (if R.Size <= Width and then R.Size in 8 | 16 | 32 | 64
         then "Volatile_Full_Access"
         else "Volatile");
      Add ("Import");
      if Always or else Writable (R) or else Reading_Matters (R) then
         Add ("Async_Readers");
      end if;
      --  Also if it can't be read: otherwise SPARK would believe that reading it
      --  gives what was written
      Add ("Async_Writers");
      if Always or else Writable (R) or else Reading_Matters (R) then
         Add ("Effective_Writes");
      end if;
      if Reading_Matters (R) then
         Add ("Effective_Reads");
      end if;
      return To_String (Result);
   end Aspects;

   ------------------
   -- Alignment_Of --
   ------------------

   function Alignment_Of
     (R : SVD.Register; D : SVD.Device; G : Groups.Group) return Positive
   is
      Bytes : constant Positive := Integer'Min (R.Size, D.Width) / 8;
   begin
      return
        (if R.Size in 8 | 16 | 32 | 64
           and then
             (for all M of G.Members =>
                (D.Peripherals (M).Base + R.Offset) mod SVD.Word (Bytes) = 0)
         then Bytes
         else 1);
   end Alignment_Of;

   --------------------
   -- Declare_Object --
   --------------------

   procedure Declare_Object
     (To                       : in out Source;
      R                        : SVD.Register;
      Name, Type_Name, Address : String;
      Alignment                : Positive;
      Width                    : Positive;
      Is_Array                 : Boolean) is
   begin
      Put (To, "      " & Name & " : " & Type_Name);
      Put
        (To,
         "        with "
         & Aspects (R, (if Is_Array then 1 else Width))
         & ", Address => System'To_Address ("
         & Address
         --  GNATprove needs it to prove the address. If Base is not known when it
         --  compiles, GNAT makes a check at run time, and no pragma removes it
         & "), Alignment => "
         & Image (Alignment)
         & ";");
      Comment (To, Join (Remark (R), Advice (R, Width)), 6);
      Put (To, "");
   end Declare_Object;

   ---------------
   -- File_Name --
   ---------------

   function File_Name (Unit : String) return String is
      R : String := To_Lower (Unit);
   begin
      for C of R loop
         if C = '.' then
            C := '-';
         end if;
      end loop;
      return R & ".ads";
   end File_Name;

   --------------
   -- Add_Root --
   --------------

   procedure Add_Root
     (Files  : in out File_Maps.Map;
      D      : SVD.Device;
      Root   : String;
      Widths : Number_Sets.Set)
   is
      S : Source := Head (D);
   begin
      if (for some W of Widths => W in 8 | 16 | 32 | 64) then
         Put (S, "with Interfaces;");
         Put (S, "");
      end if;
      Put
        (S,
         "package "
         & Root
         & " with SPARK_Mode, Pure, No_Elaboration_Code_All is");
      Comment (S, To_String (D.Description), 3);
      Put (S, "");
      for W of Widths loop
         Put
           (S,
            (if W in 8 | 16 | 32 | 64
             then
               "   subtype Bits_"
               & Image (W)
               & " is Interfaces.Unsigned_"
               & Image (W)
               & ";"
             else
               "   type Bits_"
               & Image (W)
               & " is mod 2 ** "
               & Image (W)
               & " with Size => "
               & Image (W)
               & ";"));
      end loop;
      Put (S, "end " & Root & ";");
      Files.Insert (File_Name (Root), Contents (S));
   end Add_Root;

   ------------------
   -- Type_Name_Of --
   ------------------

   function Type_Name_Of (Name : String; S : in out Scope) return String
   is (Unique (Name & "_Register", S.Used, S.Codes));

   ---------------
   -- Constants --
   ---------------

   function Constants (N : Package_Names) return Source is
      Result : Source;
   begin
      for I in N.Marks.First_Index .. N.Marks.Last_Index loop
         Put
           (Result,
            "   "
            & N.Marks (I)
            & " : constant :="
            & Integer'Image (N.Uses (I).Numbers (1))
            & ";");
         Comment (Result, To_String (N.Uses (I).Remark), 3);
      end loop;
      if not N.Marks.Is_Empty then
         Put (Result, "");
      end if;
      return Result;
   end Constants;

   -----------------------
   -- Declare_Registers --
   -----------------------

   procedure Declare_Registers
     (D           : SVD.Device;
      G           : Groups.Group;
      Generic_One : Boolean;
      N           : in out Package_Names;
      Objects     : in out Source)
   is
      P     : SVD.Peripheral renames G.Shape;
      S     : Scope renames N.S;
      Taken : Sets.Set;
   begin
      --  The registers have the first right to their names
      for R of P.Registers loop
         N.Labels.Append (Unique (Identifier (To_String (R.Name)), S.Used));
      end loop;
      for M of G.Members loop
         N.Members.Append
           (Unique (Identifier (To_String (D.Peripherals (M).Name)), Taken));
      end loop;
      S.Used.Union (Taken);
      for I in P.Registers.First_Index .. P.Registers.Last_Index loop
         declare
            R         : SVD.Register renames P.Registers (I);
            Label     : constant String := N.Labels (I);
            Kind      : constant String :=
              Declare_Register_Type (R, Type_Name_Of (Label, S), S, On_Chip);
            Address   : constant String :=
              (if Generic_One
               then "Base + " & Hex (R.Offset)
               else Hex (P.Base + R.Offset));
            Alignment : constant Positive := Alignment_Of (R, D, G);
         begin
            if R.Count > 1 then
               --  The element is volatile, so that each access is to a whole one
               declare
                  Element : constant String :=
                    Unique (Label & "_Element", S.Used, S.Codes);
                  Many    : constant String :=
                    Unique (Label & "_Array", S.Used, S.Codes);
                  Full    : constant String :=
                    (if R.Size <= D.Width and then R.Size in 8 | 16 | 32 | 64
                     then "Volatile_Full_Access"
                     else "Volatile");

                  function Of_Kind (Name : String) return String
                  is ("new " & Name & " with " & Full);

                  function Of_Element (Name : String) return String
                  is ("array (0 .. "
                      & Image (R.Count - 1)
                      & ") of "
                      & Name
                      & " with Component_Size => "
                      & Image (R.Size));

                  procedure Add (Name, Definition, Key : String);

                  procedure Add (Name, Definition, Key : String) is
                     Shared : Boolean;
                  begin
                     Share (Name, Key, S, Shared);
                     if not Shared then
                        Put
                          (S.Decls,
                           "   type " & Name & " is " & Definition & ";");
                     end if;
                     S.Named.Append (Name);
                  end Add;
               begin
                  Add (Element, Of_Kind (Kind), Of_Kind (Type_Of (Kind, S)));
                  Add
                    (Many,
                     Of_Element (Element),
                     Of_Element (Type_Of (Element, S)));
                  Put (S.Decls, "");
                  N.Kinds.Append (Many);
                  Declare_Object
                    (Objects,
                     R,
                     Label,
                     Many,
                     Address,
                     Alignment,
                     D.Width,
                     True);
               end;
            else
               N.Kinds.Append (Kind);
               Declare_Object
                 (Objects, R, Label, Kind, Address, Alignment, D.Width, False);
            end if;
         end;
      end loop;
      N.Uses := Roles.Roles_Of (D, G.Members);
      for U of N.Uses loop
         N.Marks.Append
           (Unique
              (Identifier
                 (To_String (U.Name)
                  & (if U.Name = "" then "" else "_")
                  & "Interrupt"),
               S.Used,
               S.Codes));
      end loop;
      for M of N.Marks loop
         N.Formals.Append (Unique (M & "_Number", S.Used, S.Codes));
      end loop;
      N.Nothing :=
        To_Unbounded_String (Unique ("No_Interrupt", S.Used, S.Codes));
      --  The last ones, so that no other name depends on them
      N.Base := To_Unbounded_String (Unique ("Base_Address", S.Used, S.Codes));
      for L of N.Labels loop
         N.Places.Append (Unique (L & "_Address", S.Used, S.Codes));
      end loop;
   end Declare_Registers;

   ---------------
   -- Addresses --
   ---------------

   function Addresses
     (G : Groups.Group; Generic_One : Boolean; N : Package_Names) return Source
   is
      P      : SVD.Peripheral renames G.Shape;
      Result : Source;

      procedure Add (Name : String; Offset : SVD.Word);

      procedure Add (Name : String; Offset : SVD.Word) is
      begin
         Put
           (Result,
            (if Generic_One
             then
               "      "
               & Name
               & " : constant System.Storage_Elements.Integer_Address := Base"
               & (if Offset = 0 then "" else " + " & Hex (Offset))
             else "   " & Name & " : constant := " & Hex (P.Base + Offset))
            & ";");
      end Add;
   begin
      Add (To_String (N.Base), 0);
      Comment
        (Result,
         "For a DMA, and for the same registers at another place",
         (if Generic_One then 6 else 3));
      for I in P.Registers.First_Index .. P.Registers.Last_Index loop
         Add (N.Places (I), P.Registers (I).Offset);
         if P.Registers (I).Count > 1 then
            Comment
              (Result,
               "Of the first element. The next one is "
               & Image (P.Registers (I).Size / 8)
               & (if P.Registers (I).Size = 8 then " byte" else " bytes")
               & " behind it",
               (if Generic_One then 6 else 3));
         end if;
      end loop;
      Put (Result, "");
      return Result;
   end Addresses;

   -------------------
   -- Add_Registers --
   -------------------

   procedure Add_Registers
     (Files       : in out File_Maps.Map;
      D           : SVD.Device;
      Root        : String;
      G           : Groups.Group;
      Generic_One : Boolean;
      N           : out Package_Names)
   is
      Unit    : constant String := Root & "." & To_String (G.Name);
      Objects : Source;
      Result  : Source := Head (D);

      function Legal_Base return String;
      --  For which other Base the alignment of each register is right, too. Nothing
      --  if it does not matter

      function Legal_Base return String is
         Most : Positive := 1;
      begin
         for R of G.Shape.Registers loop
            Most := Integer'Max (@, Alignment_Of (R, D, G));
         end loop;
         declare
            --  The same for all members, or Alignment_Of would be less
            Rest : constant Natural :=
              Natural (D.Peripherals (G.Members (1)).Base mod SVD.Word (Most));
         begin
            return
              (if Most = 1
               then ""
               else
                 "A multiple of "
                 & Image (Most)
                 & (if Rest = 0 then "" else ", plus " & Image (Rest)));
         end;
      end Legal_Base;

      function Numbers (Member : Positive) return String;
      --  The other actuals of an instance

      function Numbers (Member : Positive) return String is
         Result : Unbounded_String;
      begin
         for I in N.Marks.First_Index .. N.Marks.Last_Index loop
            Append
              (Result,
               ", "
               & N.Formals (I)
               & " => "
               & (if N.Uses (I).Numbers (Member) = Roles.No_Interrupt
                  then To_String (N.Nothing)
                  else Image (N.Uses (I).Numbers (Member))));
         end loop;
         return To_String (Result);
      end Numbers;
   begin
      Declare_Registers (D, G, Generic_One, N, Objects);
      Put (Result, "with System;");
      if Generic_One then
         Put (Result, "with System.Storage_Elements;");
      end if;
      Put (Result, "");
      Put
        (Result,
         "package "
         & Unit
         & " with SPARK_Mode, Preelaborate, No_Elaboration_Code_All is");
      Comment
        (Result,
         Join (To_String (G.Shape.Description), No_Reset (G.Shape)),
         3);
      Put (Result, "");
      Put (Result, Raw (N.S.Decls));
      if Generic_One then
         if (for some U of N.Uses => U.Numbers.Contains (Roles.No_Interrupt))
         then
            Put
              (Result,
               "   " & To_String (N.Nothing) & " : constant := Integer'First;");
            Comment
              (Result,
               "Of a peripheral that lacks this interrupt. No runtime has this number",
               3);
            Put (Result, "");
         end if;
         Put (Result, "   generic");
         Put
           (Result, "      Base : System.Storage_Elements.Integer_Address;");
         Comment (Result, Legal_Base, 6);
         for F of N.Formals loop
            Put (Result, "      " & F & " : Integer;");
         end loop;
         Put (Result, "   package Instance is");
         Put
           (Result,
            "      use type System.Storage_Elements.Integer_Address;");
         if Legal_Base /= "" then
            --  In a program without exception handlers it comes for each register. It
            --  has no effect on the program that makes the instance, as ".X" would
            Put
              (Result,
               "      pragma Warnings (GNAT, Off, ""*address value may be incompatible*"");");
            Comment
              (Result,
               "If Base is not known, GNAT checks the alignment at run time",
               6);
         end if;
         Put (Result, "");
         for I in N.Marks.First_Index .. N.Marks.Last_Index loop
            Put
              (Result,
               "      "
               & N.Marks (I)
               & " : constant Integer := "
               & N.Formals (I)
               & ";");
            Comment (Result, To_String (N.Uses (I).Remark), 6);
         end loop;
         if not N.Marks.Is_Empty then
            Put (Result, "");
         end if;
         Put (Result, Raw (Objects));
         Put
           (Result, Raw (Addresses (G, Generic_One, N)) & "   end Instance;");
         Put (Result, "");
         for I in N.Members.First_Index .. N.Members.Last_Index loop
            Put
              (Result,
               "   package "
               & N.Members (I)
               & " is new Instance ("
               & (if N.Marks.Is_Empty then "" else "Base => ")
               & Hex (D.Peripherals (G.Members (I)).Base)
               & Numbers (I)
               & ");");
         end loop;
      else
         Put (Result, Raw (Constants (N)));
         Put (Result, Raw (Objects));
         Put (Result, Raw (Addresses (G, Generic_One, N)));
      end if;
      Put (Result, "end " & Unit & ";");
      Files.Insert (File_Name (Unit), Contents (Result));
   end Add_Registers;

   ---------------
   -- Add_Names --
   ---------------

   procedure Add_Names
     (Files   : in out File_Maps.Map;
      D       : SVD.Device;
      Root    : String;
      G       : Groups.Group;
      General : Groups.Group;
      N       : Package_Names)
   is
      Unit   : constant String := Root & "." & To_String (G.Name);
      P      : SVD.Peripheral renames G.Shape;
      Mine   : Package_Names;
      Unused : Source;
      Result : Source := Head (D);
      Seen   : Sets.Set;
   begin
      Declare_Registers (D, G, False, Mine, Unused);
      declare
         Other  : constant String :=
           (if Mine.S.Used.Contains (To_Lower (To_String (General.Name)))
            then Root & "."
            else "")
           & To_String (General.Name);
         Source : constant String :=
           Other
           & "."
           & N.Members (General.Members.Find_Index (G.Members (1)));
      begin
         Put (Result, "with " & Root & "." & To_String (General.Name) & ";");
         Put (Result, "");
         Put
           (Result,
            "package "
            & Unit
            & " with SPARK_Mode, Preelaborate, No_Elaboration_Code_All is");
         Comment
           (Result,
            Join
              (Join
                 (To_String (P.Description),
                  "The names of the data sheet for the registers of "
                  & Source
                  & ". Only the components of the records have other names"),
               No_Reset (P)),
            3);
         Put (Result, "");
         for I in Mine.S.Named.First_Index .. Mine.S.Named.Last_Index loop
            declare
               Name  : constant String := Mine.S.Named (I);
               There : constant String := N.S.Named (I);
            begin
               if not Seen.Contains (Name) then
                  Seen.Insert (Name);
                  Put
                    (Result,
                     "   subtype " & Name & " is " & Other & "." & There & ";");
                  if Mine.S.Values.Contains (Name) then
                     for J in Mine.S.Values (Name).List.First_Index
                              .. Mine.S.Values (Name).List.Last_Index
                     loop
                        declare
                           Value : constant String :=
                             Mine.S.Values (Name).List (J);
                           Whole : constant String :=
                             Other & "." & N.S.Values (There).List (J);
                           Key   : constant String :=
                             Value & " " & Type_Of (There, N.S);
                        begin
                           if not Mine.S.Values (Name).Literals then
                              Put
                                (Result,
                                 "   "
                                 & Value
                                 & " : constant "
                                 & Name
                                 & " := "
                                 & Whole
                                 & ";");
                           elsif not Seen.Contains (Key) then
                              --  Once for two subtypes of one type
                              Seen.Insert (Key);
                              Put
                                (Result,
                                 "   function "
                                 & Value
                                 & " return "
                                 & Name
                                 & " renames "
                                 & Whole
                                 & ";");
                           end if;
                        end;
                     end loop;
                     Put (Result, "");
                  end if;
               end if;
            end;
         end loop;
         Put (Result, "");
         Put (Result, Raw (Constants (Mine)));
         for I in Mine.Labels.First_Index .. Mine.Labels.Last_Index loop
            Put
              (Result,
               "   "
               & Mine.Labels (I)
               & " : "
               & (if N.S.Named.Contains (N.Kinds (I))
                  then Other & "."
                  else "")
               & N.Kinds (I)
               & " renames "
               & Source
               & "."
               & N.Labels (I)
               & ";");
            Comment
              (Result,
               Join
                 (Remark (P.Registers (I)), Advice (P.Registers (I), D.Width)),
               3);
         end loop;
         Put (Result, "");
         Put (Result, Raw (Addresses (G, False, Mine)));
      end;
      Put (Result, "end " & Unit & ";");
      Files.Insert (File_Name (Unit), Contents (Result));
   end Add_Names;

   -----------------------
   -- Peripheral_Access --
   -----------------------

   function Peripheral_Access
     (D : SVD.Device; Root : String) return File_Maps.Map
   is
      Files   : File_Maps.Map;
      Widths  : Number_Sets.Set;
      Equal   : constant Groups.Group_Vectors.Vector := Groups.Equal_Ones (D);
      General : constant Groups.Group_Vectors.Vector :=
        Groups.General_Ones (D, Equal);
      Done    : Sets.Set;     --  Packages that are only names
   begin
      for H of General loop
         declare
            N : Package_Names;
         begin
            Add_Registers (Files, D, Root, H, True, N);
            Widths.Union (N.S.Widths);
            for G of Equal loop
               if H.Members.Contains (G.Members (1)) then
                  Add_Names (Files, D, Root, G, H, N);
                  Done.Insert (To_String (G.Name));
               end if;
            end loop;
         end;
      end loop;
      for G of Equal loop
         if not Done.Contains (To_String (G.Name)) then
            declare
               N : Package_Names;
            begin
               Add_Registers (Files, D, Root, G, G.Members.Length > 1, N);
               Widths.Union (N.S.Widths);
            end;
         end if;
      end loop;
      if not D.Interrupts.Is_Empty then
         declare
            S    : Source := Head (D);
            Used : Sets.Set;
         begin
            Put
              (S,
               "package "
               & Root
               & ".Interrupts with SPARK_Mode, Pure, No_Elaboration_Code_All is");
            Put (S, "");
            for I of D.Interrupts loop
               Put
                 (S,
                  "   "
                  & Unique (Identifier (To_String (I.Name)), Used)
                  & " : constant :="
                  & I.Number'Image
                  & ";");
               Comment (S, To_String (I.Description), 3);
            end loop;
            Put (S, "");
            Put (S, "end " & Root & ".Interrupts;");
            Files.Insert (File_Name (Root & ".Interrupts"), Contents (S));
         end;
      end if;
      Add_Root (Files, D, Root, Widths);
      return Files;
   end Peripheral_Access;

   ------------------------
   -- Registers as words --
   ------------------------

   function C_Style (W : SVD.Word) return String;
   --  0x4002

   function C_Style (W : SVD.Word) return String is
      S : constant String := Hex (W);
      R : Unbounded_String := To_Unbounded_String ("0x");
   begin
      for C of S (S'First + 3 .. S'Last - 1) loop
         if C /= '_' then
            Append (R, C);
         end if;
      end loop;
      return To_String (R);
   end C_Style;

   function Remark (I : Selection.Item) return String
   is (Join
         (Join
            (To_String (I.Whole.Description),
             (if I.Alias = 0
              then ""
              else "The alias " & C_Style (I.Alias) & " bytes behind it")),
          Join
            (Join
               (Remark (I.Whole.Kind), Writing (To_String (I.Whole.Writing))),
             Join
               ((if Reading_Matters (I.Whole)
                 then "Reading changes it."
                 else ""),
                Join (To_String (I.Missing), To_String (I.Lengths))))));

   function Remark
     (P : Selection.Part; Of_Register : SVD.Access_Kind) return String
   is (Join
         ((if P.Named
           then To_String (P.Meaning)
           else Remark (P.Of_Field, Of_Register)),
          To_String (P.Missing)));

   function Has_Shift (P : Selection.Part) return Boolean
   is (not P.Named
       and then P.Of_Field.Low > 0
       and then P.Of_Field.High > P.Of_Field.Low);

   function Distinct (Name : String; Used : in out Sets.Set) return String;
   --  Name, which must be new: with a number behind it, it would depend on the
   --  order of the items what is what

   function Distinct (Name : String; Used : in out Sets.Set) return String is
   begin
      if Used.Contains (To_Lower (Name)) then
         raise Generator_Error
           with
             "two things are called "
             & Name
             & ": give one another name, as in Other=PERIPHERAL.REGISTER";
      end if;
      Used.Insert (To_Lower (Name));
      return Name;
   end Distinct;

   function Width_Of
     (Devices : Selection.Device_Vectors.Vector) return Positive;
   --  Of the narrowest bus

   function Width_Of
     (Devices : Selection.Device_Vectors.Vector) return Positive is
   begin
      return Result : Positive := Devices.First_Element.Width do
         for D of Devices loop
            Result := Integer'Min (@, D.Width);
         end loop;
      end return;
   end Width_Of;

   -----------------------
   -- Private_Registers --
   -----------------------

   function Private_Registers
     (Devices : Selection.Device_Vectors.Vector;
      Unit    : String;
      State   : String;
      Wanted  : Name_Vectors.Vector) return File_Maps.Map
   is
      Files   : File_Maps.Map;
      Objects : Source;
      Result  : Source;
      Used    : Sets.Set;
      Numbers : Boolean := True;    --  There are no objects
      Dots    : constant Natural := Ada.Strings.Fixed.Count (Unit, ".");
      Strict  : constant Boolean :=
        Dots = 0
        or else
          (Dots = 1
           and then Ada.Strings.Fixed.Index (To_Lower (Unit), "system.") = 1);
      --  No_Elaboration_Code_All needs a parent that has it, too, like System
   begin
      for I of Selection.Chosen (Devices, Wanted) loop
         declare
            Name    : constant String :=
              Distinct (Identifier (To_String (I.Label)), Used);
            Word    : constant String :=
              "Interfaces.Unsigned_" & Image (I.Whole.Size);
            Several : constant Boolean := Selection.Is_Array (I.Whole);
            Kind    : constant String :=
              (if Several then Distinct (Name & "_Array", Used) else Word);
            --  The constants of an address are for static expressions
            Typed   : constant String :=
              " : constant "
              & (if I.Address_Only then "" else Word & " ")
              & ":= ";
         begin
            if I.Address_Only then
               Put
                 (Objects,
                  "   " & Name & " : constant := " & Hex (I.Address) & ";");
            else
               Numbers := False;
               if Several then
                  Put
                    (Objects,
                     "   type "
                     & Kind
                     & " is array (0 .. "
                     & Image (I.Whole.Count - 1)
                     & ") of "
                     & Word
                     & " with Volatile_Components;");
                  Put (Objects, "");
               end if;
               Put (Objects, "   " & Name & " : " & Kind);
               Put
                 (Objects,
                  "     with "
                  & Aspects
                      (I.Whole,
                       (if Several then 1 else Width_Of (Devices)),
                       Always => True)
                  & (if State = "" then "" else ", Part_Of => " & State)
                  & ", Address => System'To_Address ("
                  & Hex (I.Address)
                  & ")"
                  & (if Aligned (I.Address, I.Whole)
                     then ""
                     else ", Alignment => 1")
                  & ";");
            end if;
            Comment (Objects, Remark (I), 3);
            Put (Objects, "");
            for P of I.Parts loop
               declare
                  Label : constant String :=
                    Distinct
                      (Identifier (Name & "_" & To_String (P.Label)), Used);
               begin
                  Put
                    (Objects,
                     "   "
                     & Label
                     & Typed
                     & Hex
                         (if P.Named
                          then P.Number * 2 ** P.Of_Field.Low
                          else Selection.Mask (P.Of_Field))
                     & ";");
                  Comment (Objects, Remark (P, I.Whole.Kind), 3);
                  if Has_Shift (P) then
                     Put
                       (Objects,
                        "   "
                        & Distinct (Label & "_Shift", Used)
                        & " : constant := "
                        & Image (P.Of_Field.Low)
                        & ";");
                  end if;
               end;
            end loop;
            if not I.Parts.Is_Empty then
               Put (Objects, "");
            end if;
         end;
      end loop;
      for L of Licences (Devices) loop
         Comment (Result, L, 0);
      end loop;
      Comment (Result, Origin (Devices), 0);
      Put (Result, "");
      if not Numbers then
         if not Strict then
            Put (Result, "pragma Restrictions (No_Elaboration_Code);");
            Put (Result, "");
         end if;
         Put (Result, "with Interfaces;");
         Put (Result, "with System;");
         Put (Result, "");
      end if;
      Put
        (Result,
         (if Dots > 0 then "private " else "")
         & "package "
         & Unit
         & " with SPARK_Mode, "
         & (if Numbers then "Pure" else "Preelaborate")
         & (if Strict then ", No_Elaboration_Code_All" else "")
         & " is");
      Put (Result, "");
      Put (Result, Raw (Objects));
      Put (Result, "end " & Unit & ";");
      Files.Insert (File_Name (Unit), Contents (Result));
      return Files;
   end Private_Registers;

   ------------
   -- Header --
   ------------

   function Header
     (Devices : Selection.Device_Vectors.Vector;
      Name    : String;
      Wanted  : Name_Vectors.Vector) return File_Maps.Map
   is
      Files  : File_Maps.Map;
      Result : Unbounded_String := Null_Unbounded_String;
      Used   : Sets.Set;

      procedure Define (Name, Value, Text : String);

      procedure Define (Name, Value, Text : String) is
         Safe : String := Text;
      begin
         --  Not the end of the comment
         for I in Safe'First .. Safe'Last - 1 loop
            if Safe (I .. I + 1) = "*/" then
               Safe (I) := ' ';
            end if;
         end loop;
         Append
           (Result,
            "#define "
            & Name
            & " "
            & Value
            & (if Safe = "" then "" else "  /* " & Safe & " */")
            & ASCII.LF);
      end Define;
   begin
      for L of Licences (Devices) loop
         Append (Result, "/* " & L & " */" & ASCII.LF);
      end loop;
      Append (Result, "/* " & Origin (Devices) & " */" & ASCII.LF);
      for I of Selection.Chosen (Devices, Wanted) loop
         declare
            Name : constant String :=
              Distinct (Identifier (To_String (I.Label)), Used);
         begin
            Append (Result, ASCII.LF);
            Define (Name, C_Style (I.Address), Remark (I));
            for P of I.Parts loop
               declare
                  Label : constant String :=
                    Distinct
                      (Identifier (Name & "_" & To_String (P.Label)), Used);
               begin
                  Define
                    (Label,
                     C_Style
                       (if P.Named
                        then P.Number * 2 ** P.Of_Field.Low
                        else Selection.Mask (P.Of_Field)),
                     Remark (P, I.Whole.Kind));
                  if Has_Shift (P) then
                     Define
                       (Distinct (Label & "_Shift", Used),
                        Image (P.Of_Field.Low),
                        "");
                  end if;
               end;
            end loop;
         end;
      end loop;
      Files.Insert (Name, To_String (Result));
      return Files;
   end Header;

   ----------------------
   -- Remote_Registers --
   ----------------------

   function Remote_Registers
     (D : SVD.Device; Root : String) return File_Maps.Map
   is
      Files  : File_Maps.Map;
      Widths : Number_Sets.Set;
   begin
      for G of Groups.Equal_Ones (D) loop
         declare
            Unit    : constant String := Root & "." & To_String (G.Name);
            P       : SVD.Peripheral renames G.Shape;
            S       : Scope;
            Numbers : Source;
            Result  : Source := Head (D);
            Labels  : Name_Vectors.Vector;
            Places  : Name_Vectors.Vector;     --  The names of the addresses
         begin
            if G.Members.Length > 1 then
               raise Generator_Error
                 with
                   To_String (P.Name)
                   & " is there several times, which a remote chip can't have";
            end if;
            for R of P.Registers loop
               Labels.Append
                 (Unique (Identifier (To_String (R.Name)), S.Used));
            end loop;
            for L of Labels loop
               Places.Append (Unique (L & "_Address", S.Used));
            end loop;
            for I in P.Registers.First_Index .. P.Registers.Last_Index loop
               declare
                  R    : SVD.Register renames P.Registers (I);
                  Kind : constant String :=
                    Declare_Register_Type
                      (R,
                       Type_Name_Of (Labels (I), S),
                       S,
                       (if D.Big_Endian then Big_Endian else Little_Endian));
               begin
                  Put
                    (Numbers,
                     "   "
                     & Places (I)
                     & " : constant := "
                     & Hex (P.Base + R.Offset)
                     & ";");
                  Comment
                    (Numbers,
                     Join
                       (Remark (R),
                        Kind
                        & (if R.Count > 1
                           then "," & R.Count'Image & " times"
                           else "")),
                     3);
               end;
            end loop;
            if S.Record_There then
               Put (Result, "with System;");
            end if;
            Put (Result, "");
            Put
              (Result,
               "package "
               & Unit
               & " with SPARK_Mode, Pure, No_Elaboration_Code_All is");
            Comment (Result, To_String (P.Description), 3);
            Put (Result, "");
            Put (Result, Raw (S.Decls));
            Put (Result, Raw (Numbers));
            Put (Result, "end " & Unit & ";");
            Files.Insert (File_Name (Unit), Contents (Result));
            Widths.Union (S.Widths);
         end;
      end loop;
      Add_Root (Files, D, Root, Widths);
      return Files;
   end Remote_Registers;

end Generator;
