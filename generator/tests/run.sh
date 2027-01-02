#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# run.sh SVD...: test the generator with these chips, with the rare cases in cases.svd
# and mistakes in it, and with a sensor behind I2C
here=$(dirname "$(realpath "$0")"); out=$here/../build/tests; mkdir -p "$out/remote"
printf '%s\n' "$@" | xargs -P "$(nproc)" -I{} sh "$here/one.sh" {} "$out" || bad=1
sh "$here/one.sh" "$here/cases.svd" "$out" || bad=1
"$here/../bin/svdgen" pac --check "$here/cases.svd" Cases "$here/cases" 2> "$out/note.txt" ||
{ cat "$out/note.txt"; echo "tests/cases is not what svdgen makes now"; bad=1; }
for test in twins general place; do
  ( mkdir -p "$out/$test" && cd "$out/$test" &&
    gnatmake -q -I. -I"$here/cases" -gnat2022 -gnata -gnatwae "$here/$test.adb" && "./$test" ) || bad=1
done
#  GNAT must warn of a wrong Base
( cd "$out/place" && printf 'with Cases.CAN;\npackage Wrong is\n' > wrong.ads &&
  printf '   package Here is new Cases.CAN.Instance (16#4000_0002#);\nend Wrong;\n' >> wrong.ads &&
  ! gcc -c -I"$here/cases" -gnat2022 -gnatwae wrong.ads 2> wrong.txt &&
  grep -q "inconsistent with alignment" wrong.txt ) || { echo "GNAT accepts a wrong Base"; bad=1; }
sh "$here/words.sh" "$out" || bad=1
python3 "$here/errors.py" || bad=1
( cd "$out/remote" && "$here/../bin/svdgen" remote "$here/bme280.svd" BME280 . &&
  gnatmake -q -I. -gnat2022 -gnata "$here/remote.adb" && ./remote ) || bad=1
[ -z "$bad" ] && echo "$# chips, the rare cases and the remote sensor are good"
