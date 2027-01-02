#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# test_release.sh DIR: use the crates of a release, one chip of each family, with Alire and then without it, as their
# README says. DIR was made with release.py pack. Needs alr with a compiler
set -e
dir=$(realpath "$1"); work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
(cd "$dir" && sha256sum -c --quiet SHA256SUMS)
cd "$work"
#  Crate, chip, and a peripheral that only this chip of the family has. nrf51 has only one chip, so any will do there
while read -r crate device child; do
    mkdir -p "$crate" "plain/use_$crate"
    tar -xzf "$dir/$crate"-*.tar.gz -C "$crate" --strip-components=1
    tar -xzf "$dir/$crate"-*.tar.gz -C plain
    alr -n init --bin "use_$crate" > /dev/null
    ( cd "use_$crate"
      #  First the chip: alr with --use fails without it
      printf '\n[configuration.values]\n%s.Device = "%s"\n' "$crate" "$device" >> alire.toml
      alr -n with "$crate" --use="../$crate"
      printf 'with %s;\nprocedure Use_%s is\nbegin\n   null;\nend Use_%s;\n' "$child" "$crate" "$crate" > "src/use_$crate.adb"
      alr -n build
      cd "../plain/use_$crate"
      for d in ../"$crate"-*; do
          mkdir "$d/config"
          sed -n "/^abstract project/,/^end/{s/Device := .*/Device := \"$device\";/;p}" "$d/README.md" > "$d/config/${crate}_config.gpr"
          grep '^with "' "$d/README.md" > plain.gpr
      done
      printf 'project Plain is\n   for Source_Dirs use ("../../use_%s/src");\n' "$crate" >> plain.gpr
      printf '   for Object_Dir use "obj";\n   for Main use ("use_%s.adb");\nend Plain;\n' "$crate" >> plain.gpr
      cd "../../use_$crate" && alr -n exec -- gprbuild -q -p -P "../plain/use_$crate/plain.gpr" )
    echo "$crate: $device is good"
done <<END
avr_pac attiny817 AVR_PAC.TCD0
cortexm_pac cortex_m33 CORTEXM_PAC.SAU
esp_pac esp32s3 ESP_PAC.LCD_CAM
nrf51_pac nrf51 NRF51_PAC.LPCOMP
nrf52_pac nrf52840 NRF52_PAC.QSPI
nxp_pac mimxrt1062 NXP_PAC.SEMC
rp_pac rp2350 RP_PAC.TICKS
samd_pac atsamd21g18a SAMD_PAC.OTP4
stm32_pac stm32f446 STM32_PAC.SPDIFRX
END
