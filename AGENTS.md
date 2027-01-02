# Instructions for coding agents

This file is for AI agents that change this repository. It has the rules that are easy to break, and the
commands to check your work. What the files are for is in [README.md](README.md), and how the generator works in
[generator/README.md](generator/README.md). Read the first one for any change, and the second one before you
change `generator/`.

## Skills for the GNAT tools

The generator `svdgen` is an Ada program, and it writes Ada packages for SPARK programs. AdaCore publishes skills
for its tools: [AdaCore/skills](https://github.com/AdaCore/skills). Use them. They know options and limits of the
tools that are newer than your training data. Do not work from memory when there is a skill.

| Skill | Use it here |
|---|---|
| [`alire`](https://github.com/AdaCore/skills/blob/main/plugins/adacore/skills/alire/SKILL.md) | to build `generator/`, for an `alire.toml`, for the crates of a release, or any question about `alr` |
| [`gnatprove`](https://github.com/AdaCore/skills/blob/main/plugins/adacore/skills/gnatprove/SKILL.md) | before you change what svdgen writes for SPARK: volatile objects, aspects such as `Effective_Reads`, generics, addresses. Also to try the packages with GNATprove |
| [`gnattest`](https://github.com/AdaCore/skills/blob/main/plugins/adacore/skills/gnattest/SKILL.md), [`gnatfuzz`](https://github.com/AdaCore/skills/blob/main/plugins/adacore/skills/gnatfuzz/SKILL.md), [`gnatdoc`](https://github.com/AdaCore/skills/blob/main/plugins/adacore/skills/gnatdoc/SKILL.md) | only if a maintainer asks for one of these tools. This repository does not use them now |

In Claude Code, install them with `claude plugin marketplace add AdaCore/skills` and
`claude plugin install adacore@adacore-skills`, or with `/plugin` in a session. The [README of the skills](https://github.com/AdaCore/skills#installation)
says how to do it in other agents. If you cannot install them, read the `SKILL.md` behind the link.

If a skill and this file say different things, follow this file. The tests of the generator are the scripts in
`generator/tests`: add a case there, not a harness of AUnit or GNATtest. No check here runs GNATprove, so say in the
pull request if you did, with which version, and for which chips.

## What you may edit

| Files | Edit them? |
|---|---|
| `FAMILY/peripherals/`, `FAMILY/devices/`, `FAMILY/memories.yaml` | No. `tools/import_avr.py` and `tools/import_svd.py` make them from the files of the vendor. Only in `cortexm` they are made by hand |
| `FAMILY/device.svd` | Yes, but this is rare. It has what is the same in every SVD of the family. Run the import after a change |
| `FAMILY/patches/` | Yes. A correction of the vendor goes here |
| `FAMILY/additions/`, `avr/memories-additions.yaml` | Yes. For a chip without a file of the vendor |
| `FAMILY/interrupts.yaml` | Yes. Which peripheral an interrupt belongs to. After a change for AVR, run `tools/import_avr.py` |
| `FAMILY/sources.json` | Yes, for a new version of the files of the vendor. Then run the import |
| `FAMILY/differences.txt` | Yes, but only after you found out who is right. Write the reason there |
| `generator/tests/cases/`, `generator/tests/words/` | No. svdgen writes them, see below. Only `state.ads` and `names.adc` are made by hand |
| SVDs and Ada packages | They do not belong in this repository. `build/` is ignored by git |

## Rules that are easy to break

- **Every value needs a source.** Never fill a gap with a register, a bit or a reset value from memory. A patch or an
  addition begins with `source`, `status` and `owner`, and `source` names the document, its revision and the
  section. If you cannot find a source, leave the value out and say so. Some files here name general knowledge as
  their source: do not copy this.
- **`status: unverified`** is right for everything that nobody has tried on the chip. Write
  `verified-CHIP-YYYY-MM-DD` only if somebody did this, not because a check or a simulator passed.
- **Check the licence before you copy.** CI may read some headers that we may not copy, for example the old ones of
  NXP. The table at the end of the README says where the data is from.
- **Patch the smallest thing,** and name all chips that have the same mistake in `devices`. Look for it in the other
  families, too.
- **Other repositories use the names.** The [runtimes](https://github.com/Ada-Machine-Org/ada-machine-runtimes) and
  programs use the names and types that svdgen makes. If a change renames a register, a field or a package, or gives
  it another type, say so in the commit message and in the pull request, with the old and the new name.
- **Simple English** in documents and comments. Many readers are not native speakers: short sentences, common words.
  Describe how it is now, not how it was before.

## Check your work

You need Python 3.10 or later, PyYAML, `xmllint`, and svdtools in the version of `tools/tools.env`.
[.github/actions/tools/action.yml](.github/actions/tools/action.yml) shows how CI installs them.
The generator also needs Alire 2.1 and `libgmp-dev`, and the commands in `check.yml` need `jq`.

After every change of the data:

```bash
python3 tools/svd.py check
```

If you changed `sources.json`, `interrupts.yaml` or an import tool, check that the fragments are what the import makes.
This downloads the files of the vendors to `.cache/`:

```bash
python3 tools/import_avr.py --check
```

```bash
python3 tools/import_svd.py --check cortexm esp nrf51 nrf52 nxp rp samd stm32
```

The other checks read the SVDs in `build/svd`. Build them again after each change:

```bash
python3 tools/svd.py build
```

CI compares the SVDs with the C headers of each vendor, with `tools/check_*.py`.
[.github/workflows/check.yml](.github/workflows/check.yml) has the commands for each family. Run the one for the family
that you changed. The commands download the headers into the current directory, where git does not ignore them. Put
them below `build/`, and never commit them.

Every SVD has to give packages that compile. Build the generator, and test the chips that you changed:

```bash
cd generator && alr -n build
```

```bash
cd generator && alr -n exec -- sh tests/run.sh ../build/svd/atmega328p.svd ../build/svd/stm32f407.svd
```

The first build of the generator compiles libadalang and gnatformat and takes a long time. After a change in
`generator/src`, test all chips: `../build/svd/*.svd`. If the change is meant to change the packages, write
the expected files again, and read the difference before you commit it:

```bash
cd generator && alr -n exec -- bin/svdgen pac tests/cases.svd Cases tests/cases
```

```bash
cd generator && alr -n exec -- sh tests/words.sh build/tests --update
```

If a check fails, find the reason. Do not remove or weaken a check, and do not put a difference into `differences.txt`
only to make it pass.

## Commits and pull requests

- `main` only moves forward: no merge commits, and no changes to commits that are there.
- The first line of a commit message names the part: `avr: ...`, `svdgen: ...`, `release: ...`. The text says what
  changed, why, and how you checked it. Lines have at most 76 characters.
- Sign your commits if you can.
- Do not start the workflow `release` with `publish` unless a maintainer asks for it. The version comes from the date
  and the tags: do not write it into a file.
