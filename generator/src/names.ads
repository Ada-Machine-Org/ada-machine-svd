--  SPDX-License-Identifier: Apache-2.0
--
--  Ada identifiers from the names in an SVD

with Ada.Containers.Indefinite_Ordered_Sets;
with Interfaces;

package Names is

   package Sets is new Ada.Containers.Indefinite_Ordered_Sets (String);

   function Identifier (S : String) return String;
   --  S with what Ada doesn't allow replaced: 2_WIRE is N2_WIRE, and a reserved
   --  word gets _K

   function Unique
     (S : String; Used : in out Sets.Set; Also : Sets.Set := Sets.Empty_Set)
      return String;
   --  S, or S_2, S_3 .. if S is in Used or Also, in any case. Adds the result to
   --  Used

   function Hex (X : Interfaces.Unsigned_64) return String;
   --  16#4000_0000#

   function Image (N : Natural) return String;

end Names;
