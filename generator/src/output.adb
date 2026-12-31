--  SPDX-License-Identifier: Apache-2.0

with Ada.Directories;
with Ada.Streams.Stream_IO;

with Gnatformat.Configuration;
with Gnatformat.Formatting;
with Langkit_Support.Diagnostics;
with Libadalang.Analysis;

package body Output is

   use Ada.Strings.Unbounded;

   Width : constant := 79;

   ---------
   -- Put --
   ---------

   procedure Put (To : in out Source; Line : String) is
   begin
      Append (To.Text, Line & ASCII.LF);
   end Put;

   ---------
   -- Raw --
   ---------

   function Raw (S : Source) return String
   is (To_String (S.Text));

   -------------
   -- Comment --
   -------------

   procedure Comment (To : in out Source; Text : String; Indent : Natural) is
      Room  : constant Positive := Width - Indent - 4;
      First : Positive := Text'First;
      Last  : Natural;
   begin
      while First <= Text'Last loop
         Last := Natural'Min (First + Room - 1, Text'Last);
         if Last < Text'Last and then Text (Last + 1) /= ' ' then
            for I in reverse First .. Last loop
               if Text (I) = ' ' then
                  Last := I - 1;
                  exit;
               end if;
            end loop;
         end if;
         Put (To, [1 .. Indent => ' '] & "--  " & Text (First .. Last));
         First := Last + 1;
         if First <= Text'Last and then Text (First) = ' ' then
            First := First + 1;
         end if;
      end loop;
   end Comment;

   --------------
   -- Contents --
   --------------

   function Contents (S : Source) return String is
      Context : constant Libadalang.Analysis.Analysis_Context :=
        Libadalang.Analysis.Create_Context;
      Unit    : constant Libadalang.Analysis.Analysis_Unit :=
        Context.Get_From_Buffer
          ("generated.ads", Buffer => To_String (S.Text));
   begin
      if Unit.Has_Diagnostics then
         raise Format_Error
           with
             Langkit_Support.Diagnostics.To_Pretty_String
               (Unit.Diagnostics (1));
      end if;
      return
        To_String
          (Gnatformat.Formatting.Format
             (Unit,
              Gnatformat.Configuration.Default_Format_Options,
              Gnatformat.Configuration.Default_Unparsing_Configuration));
   end Contents;

   -----------
   -- Write --
   -----------

   function Write (Path, Contents : String; Check : Boolean) return Boolean is
      use Ada.Streams.Stream_IO;
      File : File_Type;
   begin
      if Ada.Directories.Exists (Path)
        and then Integer (Ada.Directories.Size (Path)) = Contents'Length
      then
         declare
            Old : String (Contents'Range);
         begin
            Open (File, In_File, Path);
            String'Read (Stream (File), Old);
            Close (File);
            if Old = Contents then
               return True;
            end if;
         end;
      end if;
      if not Check then
         Create (File, Out_File, Path);
         String'Write (Stream (File), Contents);
         Close (File);
      end if;
      return False;
   end Write;

end Output;
