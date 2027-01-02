#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# words.sh OUT [--update]: registers as words, for Ada and for assembler, must be those in tests/words
here=$(dirname "$(realpath "$0")"); out=$1; check=--check; [ "$2" = --update ] && check=
words() { mode=$1; shift; "$here/../bin/svdgen" "$mode" $check "$@" || bad=1; }
all="VALUES.FLAGS &NAMES.A{KEY_FIELD,KEY} BASES.MANY PATHS|PATH.CR|NONE BASES.S0|SA..SB{}"
words private "$here/cases.svd" Words "$here/words" $all 'Third=BASES.MANY[2]' 'ODD1.PAIR' 'VALUES.PORT_OUT+0x2000' \
  'VALUES.STATUS{DONE,Ready=DONE}' 'VALUES.CONTROL{*}'
words private --also="$here/other.svd" "$here/cases.svd" Words.Both "$here/words" 'VALUES|VALUE.CONTROL' \
  'VALUES|VALUE.MIXED{MODE@CASES,MODE.SLOW,CASES_FAST=MODE.FAST@CASES,Wide=MODE@other,MORE}' \
  'VALUES|VALUE.FLAGS@Other' 'VALUES|VALUE.STATUS{}' BASES.MANY 'First=BASES.MANY[0]' 'BASES.GAPS[1]'
words private "$here/cases.svd" Words_Addresses "$here/words" '&BASES.MANY' '&BASES.MANY[1]' '&VALUES.MIXED{MODE.FAST}'
words private --part-of=Hardware --file=state-regs.ads "$here/cases.svd" State.Registers "$here/words" VALUES.CONTROL
words header "$here/cases.svd" words.h "$here/words" $all 'VALUES.MIXED{MODE,MODE.FAST}' 'VALUES.PORT_OUT+0x2000'
rm -rf "$out/words"; mkdir -p "$out/words"; cd "$out/words" || exit 1
gcc -c -gnatc -gnatwae -gnatw.X -gnat2022 -I"$here/words" "$here"/words/words*.ads "$here/words/state.ads" || bad=1
gcc -c -gnatc -gnat2022 -I"$here/words" -gnatec="$here/words/names.adc" "$here/words/state-regs.ads" || bad=1
printf '#include "words.h"\n.long VALUES_MIXED_MODE_FAST + NAMES_A, BASES_MANY\n' > words.S
gcc -c -I"$here/words" words.S && objcopy -O binary -j .text words.o words.bin &&
  [ "$(od -An -tx4 words.bin | tr -d ' ')" = 4000300740000030 ] || bad=1
[ -z "$bad" ] || { echo "registers as words: FAILED"; exit 1; }
