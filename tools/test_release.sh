#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# test_release.sh DIR: use the crates of a release from Alire, one chip of each family. DIR was made with
# release.py pack. Needs alr with a compiler
set -e
dir=$(realpath "$1"); work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
(cd "$dir" && sha256sum -c --quiet SHA256SUMS)
cd "$work"
#  Crate, chip, and a peripheral that only this chip of the family has
while read -r crate device child; do
    mkdir "$crate"; tar -xzf "$dir/$crate"-*.tar.gz -C "$crate" --strip-components=1
    alr -n init --bin "use_$crate" > /dev/null
    ( cd "use_$crate"
      #  First the chip: alr with --use fails without it
      printf '\n[configuration.values]\n%s.Device = "%s"\n' "$crate" "$device" >> alire.toml
      alr -n with "$crate" --use="../$crate"
      printf 'with %s;\nprocedure Use_%s is\nbegin\n   null;\nend Use_%s;\n' "$child" "$crate" "$crate" > "src/use_$crate.adb"
      alr -n build )
    echo "$crate: $device is good"
done <<END
avr_pac attiny817 AVR_PAC.TCD0
cortexm_pac cortex_m33 CORTEXM_PAC.SAU
esp_pac esp32s3 ESP_PAC.LCD_CAM
nrf52_pac nrf52840 NRF52_PAC.QSPI
nxp_pac mimxrt1062 NXP_PAC.SEMC
rp_pac rp2350 RP_PAC.TICKS
samd_pac atsamd21g18a SAMD_PAC.OTP4
stm32_pac stm32f446 STM32_PAC.SPDIFRX
mpfs_pac mpfs MPFS_PAC.SYSREG
END
