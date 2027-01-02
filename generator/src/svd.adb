--  SPDX-License-Identifier: Apache-2.0

with Ada.Characters.Handling; use Ada.Characters.Handling;
with Ada.Exceptions;          use Ada.Exceptions;
with Ada.IO_Exceptions;
with Ada.Strings.Fixed;
with Ada.Text_IO;
with DOM.Core;                use DOM.Core;
with DOM.Core.Documents;
with DOM.Core.Elements;
with DOM.Core.Nodes;          use DOM.Core.Nodes;
with DOM.Readers;
with Input_Sources.File;
with Sax.Readers;
with Unicode.CES;

package body SVD is

   use Ada.Strings.Unbounded;
   use type Word;

   function "+" (S : String) return Text renames To_Unbounded_String;

   function Tidy (S : String) return String;
   --  In ASCII, on one line, with single spaces

   function Number (S : String) return Word;
   --  Raises Constraint_Error if S is not a number, or too large

   function Child (E : Node; Tag : String) return Node;
   --  null if there is none

   function Own (E : Node; Tag : String) return String;
   --  The text of a child, or ""

   function Name_Of (E : Node) return String
   is (Own (E, "name"));

   function Where (E : Node) return String;
   --  For messages: PERIPHERAL.REGISTER.FIELD

   procedure Fail (E : Node; What : String)
   with No_Return;

   function Base_Of (E : Node) return Node;
   --  What E is derived from, or null

   function Get (E : Node; Tag : String) return String;
   --  The same as Own, but looks also into what E is derived from

   function Number
     (E : Node; Tag : String; First : Word := 0; Last : Word := Word'Last)
      return Word;
   --  The number in Get (E, Tag). Fails if there is none, or if it is not in
   --  First .. Last

   function Place (E : Node; Tag : String; Last : Word) return Word
   is (if Own (E, Tag) = ""
       then Number (E, Tag & " of its own")
       else Number (E, Tag, 0, Last));
   --  An address: not that of what E is derived from

   function Part (E : Node; Tag : String) return Node;
   --  The same as Child, but looks also into what E is derived from

   function Is_Element (N : Node; Tag : String) return Boolean
   is (Node_Type (N) = Element_Node and then Node_Name (N) = Tag);

   type Properties is record
      Size      : Positive := 32;
      Kind      : Access_Kind := Read_Write;
      Reset     : Word := 0;
      Has_Reset : Boolean := False;
   end record;

   function Kind_Of (E : Node; S : String) return Access_Kind;

   function Effect_Of (E : Node) return Read_Effect
   is (if Get (E, "readAction") = ""
       then None
       elsif Get (E, "readAction") = "modifyExternal"
       then Elsewhere
       else Here);

   function Inherit (P : Properties; E : Node) return Properties;

   type Copies is record
      Count     : Positive := 1;
      Increment : Word := 0;
      Is_Array  : Boolean := False;          --  NAME[%s] and not NAME%s
   end record;

   function Copies_Of (E : Node) return Copies;

   function Is_Several (E : Node) return Boolean
   is (Ada.Strings.Fixed.Index (Name_Of (E), "%s") > 0);
   --  Then it has a dim, which may be that of its base

   function Index_Of
     (E : Node; List : String; Count : Positive; Copy : Natural) return String;
   --  What a copy has in place of %s. List is a dimIndex

   function Dim_Of (E : Node) return Node;
   --  E if it has a dim, or what it has its dim, dimIncrement and dimIndex from,
   --  or null

   function Index_Of (E : Node; Copy : Natural) return String
   is (Index_Of
         (E,
          (if Dim_Of (E) = null then "" else Own (Dim_Of (E), "dimIndex")),
          Copies_Of (E).Count,
          Copy));

   function Fill (Pattern, Index : String) return String;
   --  Pattern with Index in place of [%s] and %s

   function Name_Of_Copy (E : Node; Copy : Natural) return String
   is (if Is_Several (E)
       then Fill (Name_Of (E), Index_Of (E, Copy))
       else Name_Of (E));

   function Text_Of_Copy (E : Node; Copy : Natural) return String
   is (if Is_Several (E)
       then Fill (Get (E, "description"), Index_Of (E, Copy))
       elsif Own (E, "description") = ""
       then Fill (Get (E, "description"), "n")
       else Own (E, "description"));

   function Text_Of_All (E : Node) return String
   is (Fill (Get (E, "description"), "n"));

   procedure Check_Bases (E : Node);
   --  Fails if something in E is derived from itself, or from what it is in

   procedure Find_Bits (E : Node; Low, High : out Natural);
   --  Where a field is

   function Is_There
     (X : Interrupt; List : Interrupt_Vectors.Vector) return Boolean
   is (for some Y of List => Y.Name = X.Name and then Y.Number = X.Number);

   function Values_Of
     (E : Node; Low, High : Natural) return Value_Vectors.Vector;

   procedure Add_Fields (E : Node; To : in out Register);

   procedure Add_Registers
     (E      : Node;
      Prefix : String;
      Offset : Word;
      P      : Properties;
      To     : in out Peripheral;
      Depth  : Positive := 1);
   --  E is <registers> or a <cluster>. Depth is how many clusters it is in

   ----------
   -- Tidy --
   ----------

   function Tidy (S : String) return String is
      Result : Unbounded_String;
      I      : Positive := S'First;

      procedure Put (T : String);

      procedure Put (T : String) is
      begin
         if T /= " "
           or else
             (Length (Result) > 0
              and then
                Ada.Strings.Unbounded.Element (Result, Length (Result)) /= ' ')
         then
            Append (Result, T);
         end if;
      end Put;

      function Starts (T : String) return Boolean
      is (I + T'Length - 1 <= S'Last and then S (I .. I + T'Length - 1) = T);

      C2 : constant Character := Character'Val (16#C2#);
      CE : constant Character := Character'Val (16#CE#);
      E2 : constant Character := Character'Val (16#E2#);
      Q  : constant Character := Character'Val (16#80#);
   begin
      while I <= S'Last loop
         if S (I) in ' ' | ASCII.LF | ASCII.CR | ASCII.HT then
            Put (" ");
            I := I + 1;
         elsif S (I) in '!' .. '~' then
            Put (S (I .. I));
            I := I + 1;
         else
            --  UTF-8: what is common in data sheets in ASCII, the rest as "?"
            if Starts (C2 & Character'Val (16#A0#)) then
               Put (" ");
            elsif Starts (C2 & Character'Val (16#B5#))
              or else Starts (CE & Character'Val (16#BC#))
            then
               Put ("u");
            elsif Starts (C2 & Character'Val (16#B0#)) then
               Put (" deg");
            elsif Starts (E2 & Q & Character'Val (16#93#))
              or else Starts (E2 & Q & Character'Val (16#94#))
              or else Starts (E2 & Q & Character'Val (16#90#))
              or else Starts (E2 & Q & Character'Val (16#91#))
            then
               Put ("-");
            elsif Starts (E2 & Q & Character'Val (16#98#))
              or else Starts (E2 & Q & Character'Val (16#99#))
            then
               Put ("'");
            elsif Starts (E2 & Q & Character'Val (16#9C#))
              or else Starts (E2 & Q & Character'Val (16#9D#))
            then
               Put ("""");
            elsif Starts (E2 & Q & Character'Val (16#A6#)) then
               Put ("...");
            elsif S (I) > ASCII.DEL then
               Put ("?");
            end if;
            I := I + 1;
            while I <= S'Last
              and then Character'Pos (S (I)) in 16#80# .. 16#BF#
            loop
               I := I + 1;
            end loop;
         end if;
      end loop;
      return Ada.Strings.Fixed.Trim (To_String (Result), Ada.Strings.Both);
   end Tidy;

   ------------
   -- Number --
   ------------

   function Number (S : String) return Word is
      T     : constant String := Ada.Strings.Fixed.Trim (S, Ada.Strings.Both);
      First : Positive := T'First;
      Last  : Natural := T'Last;
      Unit  : Word := 1;

      function Based (Base, Digit : String) return Word
      is (Word'Value (Base & "#" & Digit & "#"));

      function Starts (Prefix : String) return Boolean
      is (Last - First >= Prefix'Length
          and then To_Lower (T (First .. First + Prefix'Length - 1)) = Prefix);

      Value : Word;
   begin
      if T = "" then
         raise Constraint_Error;
      elsif T (First) = '+' then
         First := First + 1;
      end if;
      --  4K. No digit of a hexadecimal number is one of these letters
      if Last > First then
         case T (Last) is
            when 'k' | 'K' =>
               Unit := 2 ** 10;

            when 'm' | 'M' =>
               Unit := 2 ** 20;

            when 'g' | 'G' =>
               Unit := 2 ** 30;

            when 't' | 'T' =>
               Unit := 2 ** 40;

            when others    =>
               null;
         end case;
         if Unit > 1 then
            Last := Last - 1;
         end if;
      end if;
      if First > Last
        or else
          (for some C of T (First .. Last) =>
             C not in '0' .. '9' | 'a' .. 'f' | 'A' .. 'F' | 'x' | 'X' | '#')
      then
         raise Constraint_Error;
      elsif Starts ("0x") then
         Value := Based ("16", T (First + 2 .. Last));
      elsif Starts ("0b") then
         Value := Based ("2", T (First + 2 .. Last));
      elsif Starts ("#") then
         Value := Based ("2", T (First + 1 .. Last));
      else
         Value := Based ("10", T (First .. Last));
      end if;
      if Value > Word'Last / Unit then
         raise Constraint_Error;
      end if;
      return Value * Unit;
   end Number;

   function Number
     (E : Node; Tag : String; First : Word := 0; Last : Word := Word'Last)
      return Word
   is
      S : constant String := Get (E, Tag);
      N : Word;
   begin
      if S = "" then
         Fail (E, "has no " & Tag);
      end if;
      begin
         N := Number (S);
      exception
         when Constraint_Error =>
            Fail (E, Tag & " """ & S & """ is not a number");
      end;
      if N not in First .. Last then
         Fail (E, Tag & " " & S & " is out of range");
      end if;
      return N;
   end Number;

   -----------
   -- Child --
   -----------

   function Child (E : Node; Tag : String) return Node is
      N : Node := First_Child (E);
   begin
      while N /= null loop
         if Is_Element (N, Tag) then
            return N;
         end if;
         N := Next_Sibling (N);
      end loop;
      return null;
   end Child;

   ---------
   -- Own --
   ---------

   function Own (E : Node; Tag : String) return String is
      C : constant Node := Child (E, Tag);
      N : Node := (if C = null then null else First_Child (C));
      R : Unbounded_String;
   begin
      while N /= null loop
         if Node_Type (N) in Text_Node | Cdata_Section_Node then
            Append (R, Node_Value (N));
         end if;
         N := Next_Sibling (N);
      end loop;
      return Tidy (To_String (R));
   end Own;

   -----------
   -- Where --
   -----------

   function Where (E : Node) return String is
      P : constant Node := Parent_Node (E);
      N : constant String :=
        (if Node_Type (E) = Element_Node then Name_Of (E) else "");
   begin
      if P = null or else Node_Name (E) = "device" then
         return N;
      elsif N = "" then
         return Where (P);
      elsif Node_Name (E) = "peripheral" then
         return N;
      end if;
      return Where (P) & "." & N;
   end Where;

   ----------
   -- Fail --
   ----------

   procedure Fail (E : Node; What : String) is
   begin
      raise SVD_Error with Where (E) & ": " & What;
   end Fail;

   -------------
   -- Base_Of --
   -------------

   function Base_Of (E : Node) return Node is
      From : constant String := Elements.Get_Attribute (E, "derivedFrom");
      Tag  : constant String := Node_Name (E);

      function Has_Name
        (N : Node; Name : String; Copies : Boolean) return Boolean;
      --  Copies: N may be an array, and Name one of its elements. Only for an
      --  array with a dim of its own: others would need Base_Of

      function Has_Path
        (N : Node; Path : String; Copies, Whole : Boolean) return Boolean;
      --  Path is the last part of the names from the peripheral to N, or all of
      --  them

      procedure Search
        (Top : Node; Copies, Whole, Deep : Boolean; Hit : in out Node);
      --  What E can be derived from in Top. Not Deep: only a child. Fails if
      --  there is a second one

      function Has_Name
        (N : Node; Name : String; Copies : Boolean) return Boolean is
      begin
         if not Copies then
            return Name_Of (N) = Name;
         elsif not Is_Several (N) or else Own (N, "dim") = "" then
            return False;
         end if;
         declare
            Count : constant Positive :=
              Positive (Number (N, "dim", 1, 2 ** 16));
            List  : constant String := Own (N, "dimIndex");
         begin
            return
              (for some I in 0 .. Count - 1 =>
                 Fill (Name_Of (N), Index_Of (N, List, Count, I)) = Name);
         end;
      end Has_Name;

      function Has_Path
        (N : Node; Path : String; Copies, Whole : Boolean) return Boolean
      is
         Dot  : constant Natural :=
           Ada.Strings.Fixed.Index (Path, ".", Ada.Strings.Backward);
         Name : constant String :=
           Path ((if Dot = 0 then Path'First else Dot + 1) .. Path'Last);
         P    : Node := Parent_Node (N);
      begin
         if not Has_Name (N, Name, False)
           and then not (Copies and then Has_Name (N, Name, True))
         then
            return False;
         end if;
         while P /= null
           and then
             (Node_Type (P) /= Element_Node
              or else (Name_Of (P) = "" and then Node_Name (P) /= "device"))
         loop
            P := Parent_Node (P);
         end loop;
         if P = null or else Node_Name (P) = "device" then
            return Dot = 0;
         elsif Dot = 0 then
            return not Whole;
         end if;
         return Has_Path (P, Path (Path'First .. Dot - 1), Copies, Whole);
      end Has_Path;

      procedure Search
        (Top : Node; Copies, Whole, Deep : Boolean; Hit : in out Node)
      is
         N : Node := First_Child (Top);
      begin
         while N /= null loop
            if Node_Type (N) = Element_Node then
               if N /= E
                 and then Node_Name (N) = Tag
                 and then Has_Path (N, From, Copies, Whole)
               then
                  if Hit /= null then
                     Fail
                       (E,
                        "derived from "
                        & From
                        & ", which can be "
                        & Where (Hit)
                        & " or "
                        & Where (N));
                  end if;
                  Hit := N;
               end if;
               if Deep then
                  Search (N, Copies, Whole, Deep, Hit);
               end if;
            end if;
            N := Next_Sibling (N);
         end loop;
      end Search;

      Scope : Node := Parent_Node (E);
      Hit   : Node := null;
   begin
      if From = "" then
         return null;
      end if;
      if Ada.Strings.Fixed.Index (From, ".") > 0 then
         for Copies in Boolean loop
            if Hit = null then
               Search
                 (Documents.Get_Element (Owner_Document (E)),
                  Copies,
                  Whole => True,
                  Deep  => True,
                  Hit   => Hit);
            end if;
         end loop;
      end if;
      --  From the siblings outwards. In each place first what is directly there,
      --  and first the names as they are in the file, then those of copies
      while Hit = null and then Scope /= null loop
         if Node_Type (Scope) = Element_Node then
            for Deep in Boolean loop
               for Copies in Boolean loop
                  if Hit = null then
                     Search (Scope, Copies, False, Deep, Hit);
                  end if;
               end loop;
            end loop;
         end if;
         Scope := Parent_Node (Scope);
      end loop;
      if Hit = null then
         Fail (E, "derived from " & From & ", which is not there");
      end if;
      return Hit;
   end Base_Of;

   -----------------
   -- Check_Bases --
   -----------------

   procedure Check_Bases (E : Node) is
      N : Node := First_Child (E);
      B : Node;
      P : Node;
   begin
      if Elements.Get_Attribute (E, "derivedFrom") /= "" then
         B := Base_Of (E);
         for Step in 1 .. 1_000 loop
            exit when B = null or else B = E;
            B := Base_Of (B);
         end loop;
         --  A longer chain ends in a circle that E is not a part of
         if B /= null then
            Fail (E, "is derived from itself");
         end if;
         B := Base_Of (E);
         P := Parent_Node (E);
         while P /= null loop
            if P = B then
               Fail (E, "is derived from what it is in");
            end if;
            P := Parent_Node (P);
         end loop;
      end if;
      while N /= null loop
         if Node_Type (N) = Element_Node then
            Check_Bases (N);
         end if;
         N := Next_Sibling (N);
      end loop;
   end Check_Bases;

   ---------
   -- Get --
   ---------

   function Get (E : Node; Tag : String) return String is
      Mine : constant String := Own (E, Tag);
      B    : constant Node := (if Mine = "" then Base_Of (E) else null);
   begin
      return (if B = null then Mine else Get (B, Tag));
   end Get;

   ----------
   -- Part --
   ----------

   function Part (E : Node; Tag : String) return Node is
      Mine : constant Node := Child (E, Tag);
      B    : constant Node := (if Mine = null then Base_Of (E) else null);
   begin
      return (if B = null then Mine else Part (B, Tag));
   end Part;

   -------------
   -- Kind_Of --
   -------------

   function Kind_Of (E : Node; S : String) return Access_Kind is
      --  In any case: Nordic has read-writeonce
      Low : constant String := To_Lower (S);
   begin
      return
        (if Low = "read-write"
         then Read_Write
         elsif Low = "read-only"
         then Read_Only
         elsif Low = "write-only"
         then Write_Only
         elsif Low = "writeonce"
         then Write_Once
         elsif Low = "read-writeonce"
         then Read_Write_Once
         else
           raise SVD_Error
             with Where (E) & ": access """ & S & """ is unknown");
   end Kind_Of;

   -------------
   -- Inherit --
   -------------

   function Inherit (P : Properties; E : Node) return Properties is
      Kind   : constant String := Get (E, "access");
      Result : Properties := P;
   begin
      if Get (E, "size") /= "" then
         Result.Size := Positive (Number (E, "size", 1, 2 ** 16));
      end if;
      if Kind /= "" then
         Result.Kind := Kind_Of (E, Kind);
      end if;
      if Get (E, "resetValue") /= "" then
         Result.Reset := Number (E, "resetValue");
         Result.Has_Reset := True;
      end if;
      return Result;
   end Inherit;

   ------------
   -- Dim_Of --
   ------------

   function Dim_Of (E : Node) return Node
   is (if Own (E, "dim") /= ""
       then E
       elsif Is_Several (E) and then Base_Of (E) /= null
       then Dim_Of (Base_Of (E))
       else null);

   ---------------
   -- Copies_Of --
   ---------------

   function Copies_Of (E : Node) return Copies is
      D      : constant Node := Dim_Of (E);
      Result : Copies;
   begin
      if D = null then
         return Result;
      end if;
      Result.Count := Positive (Number (D, "dim", 1, 2 ** 16));
      Result.Is_Array := Ada.Strings.Fixed.Index (Name_Of (E), "[%s]") > 0;
      if Own (D, "dimIncrement") /= "" then
         Result.Increment := Number (D, "dimIncrement", 0, 2 ** 32);
      elsif Result.Count > 1 then
         Fail (D, "has no dimIncrement");
      end if;
      return Result;
   end Copies_Of;

   ----------
   -- Fill --
   ----------

   function Fill (Pattern, Index : String) return String is
      Wide : constant Natural := Ada.Strings.Fixed.Index (Pattern, "[%s]");
      Bare : constant Natural := Ada.Strings.Fixed.Index (Pattern, "%s");
      From : constant Natural :=
        (if Wide > 0 and then Wide < Bare then Wide else Bare);
   begin
      if From = 0 then
         return Pattern;
      end if;
      return
        Pattern (Pattern'First .. From - 1)
        & Index
        & Fill
            (Pattern (From + (if From = Wide then 4 else 2) .. Pattern'Last),
             Index);
   end Fill;

   --------------
   -- Index_Of --
   --------------

   function Index_Of
     (E : Node; List : String; Count : Positive; Copy : Natural) return String
   is
      use Ada.Strings.Fixed;

      Dash : constant Natural := Index (List, "-");
      From : Positive := List'First;

      procedure Check (Names : Integer);

      procedure Check (Names : Integer) is
      begin
         if Names /= Count then
            Fail
              (E,
               "dimIndex " & List & " is not for" & Count'Image & " copies");
         end if;
      end Check;
   begin
      if List = "" then
         return Trim (Copy'Image, Ada.Strings.Both);
      elsif Dash > 0
        and then List (List'First) in '0' .. '9'
        and then (for all C of List => C in '0' .. '9' | '-')
      then
         --  "3-6"
         declare
            Low  : constant Natural :=
              Natural'Value (List (List'First .. Dash - 1));
            High : constant Natural :=
              Natural'Value (List (Dash + 1 .. List'Last));
         begin
            Check (High - Low + 1);
            return Trim (Natural'Image (Low + Copy), Ada.Strings.Both);
         end;
      elsif Dash = List'First + 1 and then List'Length = 3 then
         --  "A-D"
         Check
           (Character'Pos (List (List'Last))
            - Character'Pos (List (List'First))
            + 1);
         return [Character'Val (Character'Pos (List (List'First)) + Copy)];
      end if;
      Check (Ada.Strings.Fixed.Count (List, ",") + 1);
      for I in 1 .. Copy loop
         From := Index (List, ",", From) + 1;
      end loop;
      declare
         Comma : constant Natural :=
           (if From > List'Last then 0 else Index (List, ",", From));
      begin
         return
           Trim
             (List (From .. (if Comma = 0 then List'Last else Comma - 1)),
              Ada.Strings.Both);
      end;
   exception
      when Constraint_Error =>
         Fail (E, "dimIndex " & List & " is wrong");
   end Index_Of;

   ---------------
   -- Values_Of --
   ---------------

   function Values_Of
     (E : Node; Low, High : Natural) return Value_Vectors.Vector
   is
      Lists  : Natural := 0;
      List   : Node := null;
      N      : Node := First_Child (E);
      Result : Value_Vectors.Vector;
      Exact  : Value_Vectors.Vector;     --  Without bits that don't matter
      Width  : constant Positive := High - Low + 1;
   begin
      while N /= null loop
         if Is_Element (N, "enumeratedValues") then
            Lists := Lists + 1;
            List := N;
         end if;
         N := Next_Sibling (N);
      end loop;
      --  Two lists: one for reading, one for writing. They have no common type
      if Lists = 0 and then Base_Of (E) /= null then
         return Values_Of (Base_Of (E), Low, High);
      elsif Lists /= 1 then
         return Result;
      end if;
      while Child (List, "enumeratedValue") = null
        and then Base_Of (List) /= null
      loop
         List := Base_Of (List);
      end loop;
      N := First_Child (List);
      while N /= null loop
         if Is_Element (N, "enumeratedValue") and then Own (N, "value") /= ""
         then
            declare
               V    : constant String := Own (N, "value");
               Any  : constant Boolean :=
                 (Ada.Strings.Fixed.Head (V, 1) = "#"
                  or else Ada.Strings.Fixed.Head (To_Lower (V), 2) = "0b")
                 and then (for some C of V => C in 'x' | 'X');
               Text : constant String := Own (N, "description");
               X    : Word;
            begin
               begin
                  X :=
                    Number
                      ([for C of V =>
                          (if Any and then C in 'x' | 'X' then '0' else C)]);
               exception
                  when Constraint_Error =>
                     Fail (N, "value """ & V & """ is not a number");
               end;
               if Width < 64 and then X >= 2 ** Width then
                  Fail (E, "value " & Name_Of (N) & " is too large");
               end if;
               if Any then
                  --  Several values with one name. It gets the lowest, and may be
                  --  equal to another
                  Result.Append
                    (Value'
                       (+Name_Of (N),
                        +(Text
                          & (if Text = "" then "" else ". ")
                          & "The x in "
                          & V
                          & " may be 0 or 1"),
                        X));
               elsif not (for some R of Exact => R.Number = X) then
                  Exact.Append (Value'(+Name_Of (N), +Text, X));
               end if;
            end;
         end if;
         N := Next_Sibling (N);
      end loop;
      Result.Append (Exact);
      Value_Sorting.Sort (Result);
      return Result;
   end Values_Of;

   ---------------
   -- Find_Bits --
   ---------------

   procedure Find_Bits (E : Node; Low, High : out Natural) is
      Bits  : constant String := Own (E, "bitRange");
      Colon : constant Natural := Ada.Strings.Fixed.Index (Bits, ":");
      Width : Word := 1;
   begin
      --  There are three notations. The base may have another one than E, and
      --  gives only the width
      if Bits /= "" then
         declare
            First, Last : Word;
         begin
            if Bits (Bits'First) /= '[' or else Bits (Bits'Last) /= ']' then
               raise Constraint_Error;
            end if;
            Last := Number (Bits (Bits'First + 1 .. Colon - 1));
            First := Number (Bits (Colon + 1 .. Bits'Last - 1));
            if First > 63 or else Last > 63 then
               raise Constraint_Error;
            end if;
            Low := Natural (First);
            High := Natural (Last);
         exception
            when Constraint_Error =>
               Fail (E, "bitRange " & Bits & " is wrong");
         end;
      elsif Own (E, "lsb") /= "" then
         Low := Natural (Number (E, "lsb", 0, 63));
         High := Natural (Number (E, "msb", 0, 63));
      elsif Own (E, "bitOffset") = "" then
         Fail (E, "has no bitOffset");
      else
         Low := Natural (Number (E, "bitOffset", 0, 63));
         if Own (E, "bitWidth") /= "" then
            Width := Number (E, "bitWidth", 1, 64);
         elsif Base_Of (E) /= null then
            declare
               First, Last : Natural;
            begin
               Find_Bits (Base_Of (E), First, Last);
               Width := Word (Last - First + 1);
            end;
         end if;
         High := Low + Natural (Width) - 1;
      end if;
      if Low > High then
         Fail (E, "ends before it starts");
      end if;
   end Find_Bits;

   ----------------
   -- Add_Fields --
   ----------------

   procedure Add_Fields (E : Node; To : in out Register) is
      List : constant Node := Part (E, "fields");
      N    : Node := (if List = null then null else First_Child (List));
   begin
      while N /= null loop
         if Is_Element (N, "field") then
            declare
               C    : constant Copies := Copies_Of (N);
               Low  : Natural;
               High : Natural;
               Kind : constant String := Get (N, "access");
            begin
               Find_Bits (N, Low, High);
               for I in 0 .. C.Count - 1 loop
                  if C.Increment > 64
                    or else
                      Word (High) + Word (I) * C.Increment >= Word (To.Size)
                  then
                     Fail (N, "is outside of the register");
                  end if;
                  declare
                     Shift : constant Natural := I * Natural (C.Increment);
                  begin
                     To.Fields.Append
                       (Field'
                          (Name        => +Name_Of_Copy (N, I),
                           Description => +Text_Of_Copy (N, I),
                           Low         => Low + Shift,
                           High        => High + Shift,
                           Kind        =>
                             (if Kind = ""
                              then To.Kind
                              else Kind_Of (N, Kind)),
                           Read_Action => Effect_Of (N),
                           Writing     => +Get (N, "modifiedWriteValues"),
                           Values      => Values_Of (N, Low, High)));
                  end;
               end loop;
            end;
         end if;
         N := Next_Sibling (N);
      end loop;
      Field_Sorting.Sort (To.Fields);
   end Add_Fields;

   -------------------
   -- Add_Registers --
   -------------------

   procedure Add_Registers
     (E      : Node;
      Prefix : String;
      Offset : Word;
      P      : Properties;
      To     : in out Peripheral;
      Depth  : Positive := 1)
   is
      N : Node := First_Child (E);
   begin
      --  Two clusters may each have one that is derived from the other
      if Depth > 20 then
         Fail (E, "is in too many clusters");
      end if;
      while N /= null loop
         if Is_Element (N, "cluster") then
            declare
               C    : constant Copies := Copies_Of (N);
               Mine : constant Properties := Inherit (P, N);
               From : Node := N;
            begin
               --  Its registers may be those of another cluster
               while Child (From, "register") = null
                 and then Child (From, "cluster") = null
                 and then Base_Of (From) /= null
               loop
                  From := Base_Of (From);
               end loop;
               for I in 0 .. C.Count - 1 loop
                  Add_Registers
                    (From,
                     Prefix & Name_Of_Copy (N, I) & "_",
                     Offset + Place (N, "addressOffset", 2 ** 32)
                     + Word (I) * C.Increment,
                     Mine,
                     To,
                     Depth + 1);
               end loop;
            end;
         elsif Is_Element (N, "register") then
            declare
               C    : constant Copies := Copies_Of (N);
               Mine : constant Properties := Inherit (P, N);
               R    : Register :=
                 (Name        => +"",
                  Description => +"",
                  Offset      => Offset + Place (N, "addressOffset", 2 ** 32),
                  Size        => Mine.Size,
                  Kind        => Mine.Kind,
                  Read_Action => Effect_Of (N),
                  Writing     => +Get (N, "modifiedWriteValues"),
                  Reset       => Mine.Reset,
                  Has_Reset   => Mine.Has_Reset,
                  others      => <>);
            begin
               if Mine.Size > 64 or else Mine.Size mod 8 /= 0 then
                  Fail
                    (N,
                     "has"
                     & Mine.Size'Image
                     & " bits. It must be whole bytes, and not more than 8");
               elsif Mine.Size < 64 then
                  if Get (N, "resetValue") /= ""
                    and then Mine.Reset >= 2 ** Mine.Size
                  then
                     Ada.Text_IO.Put_Line
                       (Ada.Text_IO.Standard_Error,
                        Where (N)
                        & ": the reset value is too large, and gets cut");
                  end if;
                  R.Reset := Mine.Reset mod 2 ** Mine.Size;
               end if;
               Add_Fields (N, R);
               if C.Is_Array
                 and then C.Count > 1
                 and then C.Increment * 8 = Word (Mine.Size)
               then
                  R.Name := +(Prefix & Fill (Name_Of (N), ""));
                  R.Description := +Text_Of_All (N);
                  R.Count := C.Count;
                  To.Registers.Append (R);
               else
                  if C.Is_Array then
                     R.Array_Name := +(Prefix & Fill (Name_Of (N), ""));
                     R.Elements := C.Count;
                  end if;
                  for I in 0 .. C.Count - 1 loop
                     R.Name := +(Prefix & Name_Of_Copy (N, I));
                     R.Element := I;
                     R.Description := +Text_Of_Copy (N, I);
                     To.Registers.Append (R);
                     R.Offset := R.Offset + C.Increment;
                  end loop;
               end if;
            end;
         end if;
         N := Next_Sibling (N);
      end loop;
   end Add_Registers;

   ----------
   -- Read --
   ----------

   function Read (Path : String) return Device is
      Source : Input_Sources.File.File_Input;
      Reader : DOM.Readers.Tree_Reader;
      Top    : Node;
      N      : Node;
      P      : Properties;
      Result : Device;
   begin
      Input_Sources.File.Open (Path, Source);
      Reader.Set_Feature (Sax.Readers.Validation_Feature, False);
      Reader.Set_Feature (Sax.Readers.Schema_Validation_Feature, False);
      Reader.Parse (Source);
      Input_Sources.File.Close (Source);
      Top := Documents.Get_Element (DOM.Readers.Get_Tree (Reader));
      if Node_Name (Top) /= "device" then
         raise SVD_Error with "is not an SVD";
      end if;
      Check_Bases (Top);
      P := Inherit (P, Top);
      Result.Name := +Name_Of (Top);
      Result.Version := +Own (Top, "version");
      Result.Description := +Own (Top, "description");
      Result.Licence := +Own (Top, "licenseText");
      if Own (Top, "width") /= "" then
         Result.Width := Positive (Number (Top, "width", 1, 1024));
      end if;
      Result.Big_Endian :=
        Child (Top, "cpu") /= null
        and then Own (Child (Top, "cpu"), "endian") = "big";
      N := Child (Top, "peripherals");
      N := (if N = null then null else First_Child (N));
      while N /= null loop
         if Is_Element (N, "peripheral") then
            declare
               C    : constant Copies := Copies_Of (N);
               List : constant Node := Part (N, "registers");
               I    : Node;
               Q    : Peripheral;
            begin
               if List /= null then
                  Add_Registers (List, "", 0, Inherit (P, N), Q);
               end if;
               Q.Description :=
                 +(if C.Count > 1
                   then Text_Of_All (N)
                   else Text_Of_Copy (N, 0));
               Q.Group := +Get (N, "groupName");
               for K in 0 .. C.Count - 1 loop
                  Q.Name := +Name_Of_Copy (N, K);
                  Q.Base :=
                    Place (N, "baseAddress", 2 ** 63) + Word (K) * C.Increment;
                  Q.Interrupts.Clear;
                  I := First_Child (N);
                  while I /= null loop
                     if Is_Element (I, "interrupt") then
                        declare
                           Index : constant String :=
                             (if Is_Several (N) then Index_Of (N, K) else "");
                           X     : constant Interrupt :=
                             (+Fill (Name_Of (I), Index),
                              +Fill (Own (I, "description"), Index),
                              Natural (Number (I, "value", 0, 2 ** 16)));
                        begin
                           --  Several peripherals may name the one that they share
                           if (for some Y of Q.Interrupts =>
                                 To_Lower (To_String (Y.Name))
                                 = To_Lower (To_String (X.Name))
                                 and then Y.Number /= X.Number)
                           then
                              Fail (I, "has two numbers in this peripheral");
                           end if;
                           if not Is_There (X, Q.Interrupts) then
                              Q.Interrupts.Append (X);
                           end if;
                           if not Is_There (X, Result.Interrupts) then
                              Result.Interrupts.Append (X);
                           end if;
                        end;
                     end if;
                     I := Next_Sibling (I);
                  end loop;
                  if not Q.Registers.Is_Empty then
                     Result.Peripherals.Append (Q);
                  end if;
               end loop;
            end;
         end if;
         N := Next_Sibling (N);
      end loop;
      Reader.Free;
      if Result.Peripherals.Is_Empty then
         raise SVD_Error with "has no registers";
      end if;
      return Result;
   exception
      when X : Sax.Readers.XML_Fatal_Error =>
         raise SVD_Error with Exception_Message (X);
      when
        X :
          Unicode.CES.Invalid_Encoding
          | Ada.IO_Exceptions.Name_Error
          | Ada.IO_Exceptions.Use_Error
      =>
         raise SVD_Error with Exception_Message (X);
   end Read;

end SVD;
