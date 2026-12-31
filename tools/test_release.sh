#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# test_release.sh DIR: use the crates of a release from Alire, one chip of each family. DIR was made with
# release.py pack ... --url http://localhost:8000. Needs alr with a compiler
set -e
dir=$(realpath "$1"); port=8000; work=$(mktemp -d)
trap 'kill "$server" 2> /dev/null || true; rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
(cd "$dir" && sha256sum -c --quiet SHA256SUMS)
#  Settings of its own, so the indexes of the user stay as they are. The compiler is in the cache, which is shared
folder() { alr -n version | sed -n "s/^$1 folder: *//p"; }
settings=$(folder settings); cache=$(folder cache)
cp -r "$settings" "$work/settings"
rm -rf "$work/settings/indexes/ada_machine_svd"
export ALIRE_SETTINGS_DIR="$work/settings"
alr -n settings --global --set cache.dir "$cache"
python3 -m http.server -b localhost -d "$dir" "$port" > "$work/server.log" 2>&1 &
server=$!
good() { curl -sf --noproxy localhost "http://localhost:$port/SHA256SUMS" | cmp -s - "$dir/SHA256SUMS"; }
for _ in 1 2 3 4 5 6 7 8 9 10; do good && break; sleep 0.5; done
good || { cat "$work/server.log" >&2; echo "port $port does not serve $dir" >&2; exit 1; }
mkdir "$work/index"; tar -xzf "$dir"/alire-index-*.tar.gz -C "$work/index" --strip-components=1
alr -n index --add "file://$work/index" --name ada_machine_svd
cd "$work"
#  Crate, chip, and a peripheral that only this chip of the family has
while read -r crate device child; do
    alr -n init --bin "use_$crate" > /dev/null
    ( cd "use_$crate"
      alr -n with "$crate"
      printf '\n[configuration.values]\n%s.Device = "%s"\n' "$crate" "$device" >> alire.toml
      printf 'with %s;\nprocedure Use_%s is\nbegin\n   null;\nend Use_%s;\n' "$child" "$crate" "$crate" > "src/use_$crate.adb"
      alr -n build )
    echo "$crate: $device is good"
done <<END
avr_pac attiny817 AVR_PAC.TCD0
rp_pac rp2350 RP_PAC.TICKS
stm32_pac stm32f446 STM32_PAC.SPDIFRX
END
