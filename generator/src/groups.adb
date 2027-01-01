--  SPDX-License-Identifier: Apache-2.0

with Ada.Characters.Handling; use Ada.Characters.Handling;
with Ada.Containers.Indefinite_Ordered_Maps;
with Ada.Strings;
with Names;                   use Names;
with Output;                  use Output;

package body Groups is

   use type Ada.Containers.Count_Type;
   use type SVD.Word;

   subtype Digit is Character range '0' .. '9';

   package Word_Lists is new
     Ada.Containers.Vectors (Positive, Unbounded_String);

   function Layout (P : SVD.Peripheral) return String;
   --  Equal for peripherals with the same registers

   function Mark (P : SVD.Peripheral) return String;
   --  The number in the name of a peripheral, the last one if there are several,
   --  or the letter that it has more than its group. Empty if there is none

   function Stem (P : SVD.Peripheral) return String;
   --  Its name without that

   function Sign (Mark : String) return Character
   is (if Mark (Mark'First) in Digit then 'n' else 'x');
   --  What a data sheet writes for it: UCSRnB, PORTx

   Hole : constant Character := ASCII.NUL;
   --  In place of the number or letter

   function Filled (S : String; By : String) return String;
   --  S with By for each Hole

   function Opened
     (Name, Mark : String; Next_To : Word_Lists.Vector; Deep : Boolean)
      return String;
   --  Name with a Hole where it has the number or letter of the peripheral. A number
   --  that Next_To, the names in the same place, count with is not that of the
   --  peripheral, as in MB0 and MB1. Deep: the name has other digits at it, as UCSZ12
   --  (bit 2 of UCSZ1), WGM13_2 (bits 3 and 2 of WGM1) and TXB81 (TXB8 of USART1).
   --  This is only right in a register that has the number itself: PSR10 in GTCCR is
   --  for the timers 1 and 0

   function Common (Texts, Marks : Word_Lists.Vector) return Unbounded_String;
   --  One comment for all: with n where each text has its own number. The first
   --  text if there is another difference

   ------------
   -- Layout --
   ------------

   function Layout (P : SVD.Peripheral) return String is
      Key : Unbounded_String;
   begin
      for R of P.Registers loop
         Append
           (Key,
            To_String (R.Name)
            & R.Offset'Image
            & R.Size'Image
            & R.Kind'Image
            & R.Read_Action'Image
            & To_String (R.Writing)
            & R.Reset'Image
            & R.Count'Image
            & "{");
         for F of R.Fields loop
            Append
              (Key,
               To_String (F.Name)
               & F.Low'Image
               & F.High'Image
               & F.Kind'Image
               & F.Read_Action'Image
               & To_String (F.Writing)
               & "(");
            for V of F.Values loop
               Append (Key, To_String (V.Name) & V.Number'Image & ",");
            end loop;
         end loop;
      end loop;
      return To_String (Key);
   end Layout;

   ----------------
   -- Equal_Ones --
   ----------------

   function Equal_Ones (D : SVD.Device) return Group_Vectors.Vector is
      package Index_Maps is new
        Ada.Containers.Indefinite_Ordered_Maps (String, Positive);
      Where  : Index_Maps.Map;
      Result : Group_Vectors.Vector;
      Used   : Sets.Set;
   begin
      Used.Insert ("interrupts");
      for I in D.Peripherals.First_Index .. D.Peripherals.Last_Index loop
         declare
            Key : constant String := Layout (D.Peripherals (I));
         begin
            if not Where.Contains (Key) then
               Result.Append
                 (Group'(Shape => D.Peripherals (I), others => <>));
               Where.Insert (Key, Result.Last_Index);
            end if;
            Result (Where (Key)).Members.Append (I);
         end;
      end loop;
      --  A single peripheral has the first right to its name
      for G of Result loop
         if G.Members.Length = 1 then
            G.Name :=
              To_Unbounded_String
                (Unique
                   (Identifier
                      (To_String (D.Peripherals (G.Members (1)).Name)),
                    Used));
         end if;
      end loop;
      for G of Result loop
         if G.Members.Length > 1 then
            --  What the names have in common: UART for UART0 and UART1
            declare
               First : constant String :=
                 To_String (D.Peripherals (G.Members (1)).Name);
               Same  : Natural := First'Length;
            begin
               for M of G.Members loop
                  declare
                     N : constant String := To_String (D.Peripherals (M).Name);
                     K : Natural := 0;
                  begin
                     while K < Same
                       and then K < N'Length
                       and then N (K + 1) = First (K + 1)
                     loop
                        K := K + 1;
                     end loop;
                     Same := K;
                  end;
               end loop;
               while Same > 0 and then First (Same) in '0' .. '9' | '_' loop
                  Same := Same - 1;
               end loop;
               G.Name :=
                 To_Unbounded_String
                   (Unique
                      (Identifier
                         (if Same < 2 then First else First (1 .. Same)),
                       Used));
            end;
         end if;
      end loop;
      return Result;
   end Equal_Ones;

   ----------
   -- Mark --
   ----------

   function Mark (P : SVD.Peripheral) return String is
      Name        : constant String := To_String (P.Name);
      First, Last : Natural := Name'Last;
   begin
      if P.Group /= ""
        and then Name = To_String (P.Group) & Name (Name'Last)
        and then Is_Letter (Name (Name'Last))
      then
         return Name (Name'Last .. Name'Last);
      end if;
      while Last > 0 and then Name (Last) not in Digit loop
         Last := Last - 1;
      end loop;
      First := Last;
      while First > 1 and then Name (First - 1) in Digit loop
         First := First - 1;
      end loop;
      return (if Last = 0 then "" else Name (First .. Last));
   end Mark;

   ----------
   -- Stem --
   ----------

   function Stem (P : SVD.Peripheral) return String is
      use Ada.Strings;
      Number : constant String := Mark (P);
      At_It  : constant Natural :=
        (if Number = "" then 0 else Index (P.Name, Number, Backward));
   begin
      return
        To_String
          (if At_It = 0
           then P.Name
           else Delete (P.Name, At_It, At_It + Number'Length - 1));
   end Stem;

   ------------
   -- Filled --
   ------------

   function Filled (S : String; By : String) return String is
      Result : Unbounded_String;
   begin
      for C of S loop
         Append (Result, (if C = Hole then By else "" & C));
      end loop;
      return To_String (Result);
   end Filled;

   ------------
   -- Opened --
   ------------

   function Opened
     (Name, Mark : String; Next_To : Word_Lists.Vector; Deep : Boolean)
      return String
   is
      Size : constant Positive := Mark'Length;

      function Counts (First, Last, Here : Positive) return Boolean;
      --  Whether another name has another number or letter at Here. The whole number
      --  is at First .. Last

      function Counts (First, Last, Here : Positive) return Boolean is
         Whole  : constant Boolean := Last - First + 1 = Size;
         Before : constant String := Name (Name'First .. Here - 1);
         After  : constant String := Name (Here + Size .. Name'Last);
      begin
         for N of Next_To loop
            declare
               S    : constant String := To_String (N);
               Stop : Natural := Here + Size - 1;
            begin
               while Whole
                 and then Stop < S'Last
                 and then S (Stop) in Digit
                 and then S (Stop + 1) in Digit
               loop
                  Stop := Stop + 1;
               end loop;
               if S /= Name
                 and then Stop <= S'Last
                 and then S (1 .. Here - 1) = Before
                 and then S (Stop + 1 .. S'Last) = After
                 and then Is_Letter (S (Here)) = Is_Letter (Name (Here))
                 and then Is_Alphanumeric (S (Here))
               then
                  return True;
               end if;
            end;
         end loop;
         return False;
      end Counts;

      function Is_Second (First : Positive) return Boolean
      is (First > 2
          and then Name (First - 1) = '_'
          and then Name (First - 2) in Digit);
      --  The 2 of WGM13_2

      function Place (First, Last : Positive) return Natural
      is (if Last - First + 1 < Size or else First = 1
          then 0
          elsif Last - First + 1 = Size
          then
            (if Name (First .. Last) = Mark and then not Is_Second (First)
             then First
             else 0)
          elsif not Deep
          then 0
          elsif Name (First .. First + Size - 1) = Mark
          then First
          elsif Name (Last - Size + 1 .. Last) = Mark
            and then not Is_Second (First)
          then Last - Size + 1
          else 0);
      --  Where in this number that of the peripheral is, or 0

      Result      : Unbounded_String := To_Unbounded_String (Name);
      First, Here : Natural;
      Last        : Natural := Name'Last;
      Next        : Natural := 0;           --  The number that was found last
   begin
      if Is_Letter (Mark (Mark'First)) then
         while Deep and then Last > 1 and then Name (Last) in Digit | '_' loop
            Last := Last - 1;
         end loop;
         if Last > 1
           and then Name (Last) = Mark (Mark'First)
           and then Is_Letter (Name (Last - 1))
           and then not Counts (Last, Last, Last)
         then
            Replace_Element (Result, Last, Hole);
         end if;
         return To_String (Result);
      end if;
      --  From the end: U2X2 is U2X of USART2. Further ones only for a range, as CS12_10
      while Last > 0 loop
         First := Last;
         if Name (Last) in Digit then
            while First > 1 and then Name (First - 1) in Digit loop
               First := First - 1;
            end loop;
            Here := Place (First, Last);
            if Here > 0
              and then
                (Next = 0
                 or else (Is_Second (Next) and then Last + 2 = Next))
              and then not Counts (First, Last, Here)
            then
               Replace_Slice (Result, Here, Here + Size - 1, "" & Hole);
               Next := First;
            end if;
         end if;
         Last := First - 1;
      end loop;
      return To_String (Result);
   end Opened;

   ------------
   -- Common --
   ------------

   function Common (Texts, Marks : Word_Lists.Vector) return Unbounded_String
   is
      At_I   : Roles.Index_Vectors.Vector :=
        Roles.Index_Vectors.To_Vector (1, Texts.Length);
      --  The place in each text
      First  : Unbounded_String renames Texts (1);
      Result : Unbounded_String;

      function Is_Same return Boolean
      is (for all I in At_I.First_Index .. At_I.Last_Index =>
            At_I (I) <= Length (Texts (I))
            and then Element (Texts (I), At_I (I)) = Element (First, At_I (1)));

      function Is_Mark return Boolean
      is (for all I in At_I.First_Index .. At_I.Last_Index =>
            At_I (I) + Length (Marks (I)) - 1 <= Length (Texts (I))
            and then
              Slice
                (Texts (I), At_I (I), At_I (I) + Length (Marks (I)) - 1)
              = To_String (Marks (I)));
   begin
      if Texts.Length = 1 then
         return First;
      end if;
      while At_I (1) <= Length (First) loop
         if Is_Same then
            Append (Result, Element (First, At_I (1)));
            for X of At_I loop
               X := X + 1;
            end loop;
         elsif Is_Mark then
            Append (Result, Sign (To_String (Marks (1))));
            for I in At_I.First_Index .. At_I.Last_Index loop
               At_I (I) := At_I (I) + Length (Marks (I));
            end loop;
         else
            return First;
         end if;
      end loop;
      return
        (if (for all I in At_I.First_Index .. At_I.Last_Index =>
               At_I (I) > Length (Texts (I)))
         then Result
         else First);
   end Common;

   ------------------
   -- General_Ones --
   ------------------

   function General_Ones
     (D : SVD.Device; Equal : Group_Vectors.Vector)
      return Group_Vectors.Vector
   is
      Open   : SVD.Peripheral_Vectors.Vector := D.Peripherals;
      --  With a Hole in the names
      Kinds  : Group_Vectors.Vector;
      Result : Group_Vectors.Vector;
      Used   : Sets.Set;

      function Is_Elsewhere (P, R : Positive) return Boolean
      is (for some Q in D.Peripherals.First_Index .. D.Peripherals.Last_Index =>
            (for some S in D.Peripherals (Q).Registers.First_Index
                           .. D.Peripherals (Q).Registers.Last_Index =>
               (P /= Q or else R /= S)
               and then
                 D.Peripherals (P).Base + D.Peripherals (P).Registers (R).Offset
                 = D.Peripherals (Q).Base
                   + D.Peripherals (Q).Registers (S).Offset));
      --  Whether another register is at the same address, as GTCCR of two timers

      procedure Find_Names (P : Positive; Found : out Boolean);
      --  Makes Open (P). Found if most registers have the number or letter. One
      --  without it does not count if it is elsewhere, too. The fields of a register
      --  are taken if at least half of them have it

      procedure Add (P : Positive);
      --  Puts a peripheral into Kinds

      function Is_Rival (G, H : Group) return Boolean
      is (D.Peripherals (G.Members (1)).Group
          = D.Peripherals (H.Members (1)).Group
          and then
            Stem (D.Peripherals (G.Members (1)))
            = Stem (D.Peripherals (H.Members (1))));

      function Is_Better (G, Than : Group) return Boolean;
      --  The one that is for more peripherals, and then that with the lowest number

      procedure Complete (G : in out Group);
      --  The names and comments for all members

      ----------------
      -- Find_Names --
      ----------------

      procedure Find_Names (P : Positive; Found : out Boolean) is
         Number        : constant String := Mark (D.Peripherals (P));
         Labels        : Word_Lists.Vector;
         With_It       : Natural := 0;
         Without       : Natural := 0;

         function Is_Open (Name : Unbounded_String) return Boolean
         is (Index (Name, "" & Hole) > 0);

         procedure Find
           (Name : in out Unbounded_String;
            Next_To : Word_Lists.Vector;
            Deep : Boolean);

         procedure Find
           (Name : in out Unbounded_String;
            Next_To : Word_Lists.Vector;
            Deep : Boolean)
         is
            New_Name : constant String :=
              Opened (To_String (Name), Number, Next_To, Deep);
         begin
            --  SPCR0 keeps its number if there is SPCR as well
            if not Next_To.Contains
                     (To_Unbounded_String (Filled (New_Name, "")))
            then
               Name := To_Unbounded_String (New_Name);
            end if;
         end Find;
      begin
         Found := Number /= "";
         if not Found then
            return;
         end if;
         for R of Open (P).Registers loop
            Labels.Append (R.Name);
         end loop;
         for I in Open (P).Registers.First_Index .. Open (P).Registers.Last_Index
         loop
            declare
               R    : SVD.Register renames Open (P).Registers (I);
               Deep : constant Boolean :=
                 Is_Open
                   (To_Unbounded_String
                      (Opened
                         (To_String (R.Name), Number, Labels, Deep => False)));
               Bits : Word_Lists.Vector;
               Old  : constant SVD.Register := R;
               Left : Natural := 0;
            begin
               if Deep then
                  With_It := With_It + 1;
               elsif not Is_Elsewhere (P, I) then
                  Without := Without + 1;
               end if;
               for F of R.Fields loop
                  Bits.Append (F.Name);
               end loop;
               Find (R.Name, Labels, Deep => False);
               for F of R.Fields loop
                  Find (F.Name, Bits, Deep);
                  Left := Left + (if Is_Open (F.Name) then 0 else 1);
               end loop;
               --  U2X in UCSR2A has no number if the other fields have none
               if 2 * Left > Natural (R.Fields.Length) then
                  R.Fields := Old.Fields;
               end if;
            end;
         end loop;
         Found := With_It > Without;
      end Find_Names;

      ---------
      -- Add --
      ---------

      procedure Add (P : Positive) is
         New_One : constant Group :=
           (Members => [P], Shape => Open (P), others => <>);

         function Key (G : Group) return String
         is (Filled (Layout (G.Shape), ""));
      begin
         for G of Kinds loop
            if Is_Rival (G, New_One) and then Key (G) = Key (New_One) then
               G.Members.Append (P);
               return;
            end if;
         end loop;
         Kinds.Append (New_One);
      end Add;

      ---------------
      -- Is_Better --
      ---------------

      function Is_Better (G, Than : Group) return Boolean is
         A : constant String := Mark (D.Peripherals (G.Members (1)));
         B : constant String := Mark (D.Peripherals (Than.Members (1)));
      begin
         return
           (if G.Members.Length /= Than.Members.Length
            then G.Members.Length > Than.Members.Length
            elsif A'Length /= B'Length
            then A'Length < B'Length
            else A < B);
      end Is_Better;

      --------------
      -- Complete --
      --------------

      procedure Complete (G : in out Group) is
         Marks, Labels, Texts : Word_Lists.Vector;

         procedure Add (Name, Description : Unbounded_String);
         --  Those of one member

         procedure Finish (Name, Description : out Unbounded_String);

         procedure Add (Name, Description : Unbounded_String) is
         begin
            Labels.Append (Name);
            Texts.Append (Description);
         end Add;

         procedure Finish (Name, Description : out Unbounded_String) is
            Written : Word_Lists.Vector;
            List    : Unbounded_String;
         begin
            Name := To_Unbounded_String (Filled (To_String (Labels (1)), ""));
            for L of Labels loop
               declare
                  N : constant Unbounded_String :=
                    To_Unbounded_String
                      (Filled
                         (To_String (L), "" & Sign (To_String (Marks (1)))));
               begin
                  if not Written.Contains (N) then
                     Written.Append (N);
                     Append (List, (if List = "" then "" else " or ") & N);
                  end if;
               end;
            end loop;
            Description :=
              To_Unbounded_String
                (Join
                   (To_String (Common (Texts, Marks)),
                    (if List = Name
                     then ""
                     else To_String (List) & " in the data sheet")));
            Labels.Clear;
            Texts.Clear;
         end Finish;
      begin
         for M of G.Members loop
            Marks.Append (To_Unbounded_String (Mark (D.Peripherals (M))));
         end loop;
         for M of G.Members loop
            Add (Null_Unbounded_String, Open (M).Description);
         end loop;
         Finish (G.Shape.Name, G.Shape.Description);
         G.Shape.Description :=
           To_Unbounded_String
             (Join
                (To_String (G.Shape.Description),
                 "Names are without the "
                 & (if Sign (To_String (Marks (1))) = 'n'
                    then "number"
                    else "letter")
                 & " of the peripheral. Comments say the name of the data sheet, "
                 & "with "
                 & Sign (To_String (Marks (1)))
                 & " for it"));
         for I in G.Shape.Registers.First_Index .. G.Shape.Registers.Last_Index
         loop
            declare
               R : SVD.Register renames G.Shape.Registers (I);
            begin
               for M of G.Members loop
                  Add
                    (Open (M).Registers (I).Name,
                     Open (M).Registers (I).Description);
               end loop;
               Finish (R.Name, R.Description);
               for J in R.Fields.First_Index .. R.Fields.Last_Index loop
                  declare
                     F : SVD.Field renames R.Fields (J);
                  begin
                     for M of G.Members loop
                        Add
                          (Open (M).Registers (I).Fields (J).Name,
                           Open (M).Registers (I).Fields (J).Description);
                     end loop;
                     Finish (F.Name, F.Description);
                     for K in F.Values.First_Index .. F.Values.Last_Index loop
                        for M of G.Members loop
                           Add
                             (F.Values (K).Name,
                              Open (M).Registers (I).Fields (J).Values (K)
                                .Description);
                        end loop;
                        Finish (F.Values (K).Name, F.Values (K).Description);
                     end loop;
                  end;
               end loop;
            end;
         end loop;
      end Complete;

      Found : Boolean;
   begin
      Used.Insert ("interrupts");
      for G of Equal loop
         Used.Include (To_Lower (To_String (G.Name)));
         if G.Members.Length = 1 then
            Find_Names (G.Members (1), Found);
            if Found then
               Add (G.Members (1));
            end if;
         end if;
      end loop;
      for G of Kinds loop
         if not (for some H of Kinds =>
                   Is_Rival (G, H) and then Is_Better (H, Than => G))
         then
            Result.Append (G);
            Complete (Result (Result.Last_Index));
            declare
               P     : SVD.Peripheral renames D.Peripherals (G.Members (1));
               Short : constant String := Identifier (To_String (P.Group));
            begin
               --  SPI of USART0_SPI, if there is no other SPI
               Result (Result.Last_Index).Name :=
                 To_Unbounded_String
                   (Unique
                      ((if P.Group = "" or else Used.Contains (To_Lower (Short))
                        then Identifier (Stem (P))
                        else Short),
                       Used));
            end;
         end if;
      end loop;
      return Result;
   end General_Ones;

end Groups;
