#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# one.sh SVD OUT: make the packages of one chip, compile them, compare them with the SVD
here=$(dirname "$(realpath "$0")"); svd=$(realpath "$1"); name=$(basename "$1" .svd)
rm -rf "$2/$name"; mkdir -p "$2/$name"; cd "$2/$name" || exit 1
{ "$here/../bin/svdgen" pac "$svd" Regs . 2> note.txt &&
  "$here/../bin/svdgen" pac --check "$svd" Regs . 2> note.txt &&
  gcc -c -gnatc -gnatwae -gnat2022 ./*.ads > gcc.txt 2>&1 &&
  python3 -I "$here/check_pac.py" "$svd" . > check.txt; } ||
{ echo "FAILED $name"; head -3 note.txt gcc.txt check.txt 2> /dev/null; exit 1; }
