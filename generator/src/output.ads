--  SPDX-License-Identifier: Apache-2.0
--
--  Ada source text: put together, formatted by gnatformat, and written

with Ada.Strings.Unbounded;

package Output is

   type Source is private;

   Format_Error : exception;

   procedure Put (To : in out Source; Line : String);

   procedure Comment (To : in out Source; Text : String; Indent : Natural);
   --  Text as a comment with lines of up to 79 characters, or nothing if Text is
   --  empty. gnatformat leaves the length of comments alone

   function Join (A, B : String) return String
   is (if A = ""
       then B
       elsif B = ""
       then A
       elsif A (A'Last) = '.'
       then A & " " & B
       else A & ". " & B);
   --  Two parts of a comment

   function Raw (S : Source) return String;

   function Contents (S : Source) return String;
   --  As gnatformat formats it. The formatter is part of this program, so its
   --  version does not depend on what is installed. Raises Format_Error if S is
   --  not Ada

   function Write (Path, Contents : String; Check : Boolean) return Boolean;
   --  Whether the file has these contents already. Writes it if not, unless Check

private

   type Source is record
      Text : Ada.Strings.Unbounded.Unbounded_String;
   end record;

end Output;
