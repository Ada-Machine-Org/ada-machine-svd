--  SPDX-License-Identifier: Apache-2.0
--
--  A unit whose body alone may use the registers of its private child

package State
  with SPARK_Mode, Preelaborate, Abstract_State => (Hardware with External)
is
   procedure Start
   with Global => (In_Out => Hardware);
end State;
