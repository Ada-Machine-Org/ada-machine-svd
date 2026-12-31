--  SPDX-License-Identifier: Apache-2.0

with Ada.Characters.Handling; use Ada.Characters.Handling;

package body Roles is

   use type Ada.Containers.Count_Type;

   package Word_Lists is new
     Ada.Containers.Vectors (Positive, Unbounded_String);

   function Words (Name : Unbounded_String) return Word_Lists.Vector;
   --  TIM1, BRK and TIM9 of TIM1_BRK_TIM9

   function Join (List : Word_Lists.Vector) return String;

   function Is_Same (A, B : String) return Boolean
   is (To_Upper (A) = To_Upper (B));

   function Letters (S : String) return Natural
   is (if S = "" or else S (S'Last) not in '0' .. '9'
       then S'Length
       else Letters (S (S'First .. S'Last - 1)));
   --  How many characters are in front of the number at the end

   procedure Remove
     (From : in out Word_Lists.Vector;
      Part : Word_Lists.Vector;
      Done : out Boolean);
   --  Takes the words of Part out of From, if all of them are there. They may be
   --  apart: IO_IRQ_BANK0 is the interrupt of IO_BANK0

   function Short_Name
     (D : SVD.Device; P : SVD.Peripheral; X : SVD.Interrupt) return String;
   --  The name of X without those of P and of other peripherals

   -----------
   -- Words --
   -----------

   function Words (Name : Unbounded_String) return Word_Lists.Vector is
      Result : Word_Lists.Vector;
      Word   : Unbounded_String;
      Text   : constant String := To_String (Name) & '_';
   begin
      for C of Text loop
         if C /= '_' then
            Append (Word, C);
         elsif Word /= "" then
            Result.Append (Word);
            Word := Null_Unbounded_String;
         end if;
      end loop;
      return Result;
   end Words;

   ----------
   -- Join --
   ----------

   function Join (List : Word_Lists.Vector) return String is
      Result : Unbounded_String;
   begin
      for W of List loop
         Append (Result, (if Result = "" then "" else "_") & W);
      end loop;
      return To_String (Result);
   end Join;

   ------------
   -- Remove --
   ------------

   procedure Remove
     (From : in out Word_Lists.Vector;
      Part : Word_Lists.Vector;
      Done : out Boolean)
   is
      Rest : Word_Lists.Vector := From;
   begin
      Done := False;
      for W of Part loop
         Done := False;
         for I in Rest.First_Index .. Rest.Last_Index loop
            if Is_Same (To_String (Rest (I)), To_String (W)) then
               Rest.Delete (I);
               Done := True;
               exit;
            end if;
         end loop;
         exit when not Done;
      end loop;
      if Done then
         From := Rest;
      end if;
   end Remove;

   ----------------
   -- Short_Name --
   ----------------

   function Short_Name
     (D : SVD.Device; P : SVD.Peripheral; X : SVD.Interrupt) return String
   is
      Name : constant String := To_String (P.Name);
      Rest : Word_Lists.Vector := Words (X.Name);
      Done : Boolean;
   begin
      Remove (Rest, Words (P.Name), Done);
      if not Done then
         --  OTG_FS_WKUP is that of OTG_FS_GLOBAL
         for W of Words (P.Name) loop
            exit when
              Rest.Is_Empty
              or else
                not Is_Same (To_String (Rest.First_Element), To_String (W));
            Rest.Delete_First;
            Done := True;
         end loop;
      end if;
      if not Done and then not Rest.Is_Empty then
         --  USART_RX may be that of USART0, and TIMER1_OVF that of TC1
         declare
            First  : constant String := To_String (Rest.First_Element);
            Number : constant String :=
              Name (Name'First + Letters (Name) .. Name'Last);
         begin
            if Number /= ""
              and then
                (Is_Same (First & Number, Name)
                 or else First (First'First + Letters (First) .. First'Last)
                         = Number)
            then
               Rest.Delete_First;
            elsif Number = ""
              and then Rest.Length > 1
              and then Is_Same (First, Name & "0")
            then
               --  USART0_RX may be that of USART
               Rest.Delete_First;
            end if;
         end;
      end if;
      for Q of D.Peripherals loop
         if not Is_Same (To_String (Q.Name), Name) then
            Remove (Rest, Words (Q.Name), Done);
         end if;
      end loop;
      return
        (if Is_Same (Join (Rest), "IRQ") or else Is_Same (Join (Rest), "INT")
         then ""
         else Join (Rest));
   end Short_Name;

   --------------
   -- Roles_Of --
   --------------

   function Roles_Of
     (D : SVD.Device; Members : Index_Vectors.Vector) return Role_Vectors.Vector
   is
      Result : Role_Vectors.Vector;
      Only   : constant Boolean :=
        (for all M of Members => D.Peripherals (M).Interrupts.Length <= 1);
      --  Then it needs no name

      function Name_Of
        (P : SVD.Peripheral; X : SVD.Interrupt) return Unbounded_String;

      function Name_Of
        (P : SVD.Peripheral; X : SVD.Interrupt) return Unbounded_String
      is
         Name  : constant String := (if Only then "" else Short_Name (D, P, X));
      begin
         --  Two names of the same number are for the same
         return
           (if not Only
              and then
                (for some Y of P.Interrupts =>
                   Y.Number /= X.Number
                   and then Is_Same (Short_Name (D, P, Y), Name))
            then X.Name
            else To_Unbounded_String (Name));
      end Name_Of;

   begin
      for I in Members.First_Index .. Members.Last_Index loop
         declare
            P : SVD.Peripheral renames D.Peripherals (Members (I));
         begin
            for X of P.Interrupts loop
               declare
                  Name : constant Unbounded_String := Name_Of (P, X);
                  At_K : Natural := 0;
               begin
                  for K in Result.First_Index .. Result.Last_Index loop
                     if At_K = 0
                       and then
                         Is_Same (To_String (Result (K).Name), To_String (Name))
                       and then
                         Result (K).Numbers (I) in No_Interrupt | X.Number
                     then
                        At_K := K;
                     end if;
                  end loop;
                  if At_K = 0 then
                     Result.Append
                       (Role'
                          (Name    => Name,
                           Remark  => Null_Unbounded_String,
                           Numbers =>
                             Number_Vectors.To_Vector
                               (No_Interrupt, Members.Length)));
                     At_K := Result.Last_Index;
                  end if;
                  if Members.Length = 1 then
                     Result (At_K).Remark :=
                       X.Name
                       & (if Result (At_K).Remark = ""
                          then
                            (if X.Description = "" then "" else ": ")
                            & X.Description
                          else ", " & Result (At_K).Remark);
                  elsif Index
                          (", " & Result (At_K).Remark & ",",
                           ", " & To_String (X.Name) & ",")
                    = 0
                  then
                     Append
                       (Result (At_K).Remark,
                        (if Result (At_K).Remark = "" then "" else ", ")
                        & X.Name);
                  end if;
                  Result (At_K).Numbers (I) := X.Number;
               end;
            end loop;
         end;
      end loop;
      return Result;
   end Roles_Of;

end Roles;
