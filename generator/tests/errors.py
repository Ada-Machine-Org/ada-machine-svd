# SPDX-License-Identifier: Apache-2.0
"""Mistakes in an SVD must give a message with the place, and no packages"""
import pathlib
import subprocess
import sys
import tempfile

here = pathlib.Path(__file__).resolve().parent
good = (here / 'cases.svd').read_text()
S0 = '<addressOffset>0x10</addressOffset>'
Q = '<register><name>Q</name><addressOffset>0</addressOffset>'
#  What to replace, with what, and a part of the message
cases = [
    ('<baseAddress>0x40001000</baseAddress>', '', 'PATHS: has no baseAddress'),
    ('<baseAddress>0x40001000</baseAddress>', '<baseAddress>4x</baseAddress>', 'PATHS: baseAddress "4x" is not a number'),
    ('<name>TWICE</name><value>5</value>', '<name>TWICE</name>', 'PATHS.TWICE: has no value'),
    ('<name>TWICE</name><value>5</value>', '<name>TWICE</name><value>4294967296</value>', 'out of range'),
    ('<name>TWICE</name><value>4</value>', '<name>shared</name><value>4</value>', 'has two numbers in this peripheral'),
    (Q, '<register><name>Q</name>', 'Z.Q: has no addressOffset'),
    (Q, Q + '<size>12</size>', 'Z.Q: has 12 bits'),
    (Q, Q + '<size>0</size>', 'Z.Q: size 0 is out of range'),
    (Q, Q + '<size>0x80000000</size>', 'Z.Q: size 0x80000000 is out of range'),
    (Q, Q + '<access>banana</access>', 'Z.Q: access "banana" is unknown'),
    ('<bitRange>[9:9]</bitRange>', '', 'NAMES.A.Reserved_8: has no bitOffset'),
    ('<bitRange>[9:9]</bitRange>', '<bitRange>9</bitRange>', 'NAMES.A.Reserved_8: bitRange 9 is wrong'),
    ('<bitRange>[9:9]</bitRange>', '<bitRange>[9:10]</bitRange>', 'NAMES.A.Reserved_8: ends before it starts'),
    ('<bitRange>[9:9]</bitRange>', '<bitRange>[32:9]</bitRange>', 'NAMES.A.Reserved_8: is outside'),
    ('<bitRange>[9:9]</bitRange>', '<bitOffset>9</bitOffset><bitWidth>0</bitWidth>', 'bitWidth 0 is out of range'),
    ('<bitRange>[9:9]</bitRange>', '<bitOffset>0x100000000</bitOffset>', 'bitOffset 0x100000000 is out of range'),
    ('<dimIndex>A,B</dimIndex>', '<dimIndex>A,B,C</dimIndex>', 'dimIndex A,B,C is not for 2 copies'),
    ('<dimIndex>A,B</dimIndex>', '<dimIndex>0-5</dimIndex>', 'dimIndex 0-5 is not for 2 copies'),
    ('<dim>3</dim>', '<dim>0</dim>', 'dim 0 is out of range'),
    ('derivedFrom="SB"', 'derivedFrom="SC"', 'BASES.ONE: derived from SC, which is not there'),
    ('derivedFrom="SB"', 'derivedFrom="ONE"', 'BASES.ONE: derived from ONE, which is not there'),
    ('<register><name>R0</name>', '<register derivedFrom="R1"><name>R0</name>', None),
    ('<peripheral><name>Z</name>', '<peripheral derivedFrom="z"><name>Z</name>', 'Z: is derived from itself'),
    ('<cluster><name>PATHS</name>', '<cluster derivedFrom="CH0"><name>PATHS</name>', None),
    ('<name>CTRL</name>', '<name>CTRL</name></register><cluster derivedFrom="CH%s"><name>IN</name><addressOffset>4</addressOffset>'
     '</cluster><register><name>CTRL</name>', 'derived from what it is in'),
    ('<bitRange>[9:9]</bitRange>', '<bitRange>19:10</bitRange>', 'NAMES.A.Reserved_8: bitRange 19:10 is wrong'),
    ('<bitRange>[9:9]</bitRange>', '<bitRange>[1073741831:0]</bitRange>', 'is wrong'),
    ('<cluster><name>LAST</name>', '<cluster><name>MIDDLE</name><addressOffset>0</addressOffset><register derivedFrom="CTRL">'
     '<name>X</name><addressOffset>0</addressOffset></register></cluster><cluster><name>LAST</name>', None),
    ('<register derivedFrom="CR"><name>CR2</name>', '<register derivedFrom="COUNT"><name>CR2</name>', None),
    ('<register derivedFrom="CR"><name>CR2</name>', '<register derivedFrom="SR"><name>CR2</name>',
     'BASES.LAST.CR2: derived from SR, which can be FLAG0.SR or FLAG1.SR'),
    ('<addressOffset>0x28</addressOffset>', '', 'BASES.ONE: has no addressOffset'),
    ('<addressOffset>0x28</addressOffset>', '<addressOffset>0xFFFFFFFFFFFFFFFC</addressOffset>', 'is out of range'),
    ('<value>0b11</value>', '<value>1x</value>', 'value "1x" is not a number'),
    ('encoding="utf-8"', 'encoding="foo"', 'foo'),
    ('<value>0b11</value>', '<value>4</value>', 'VALUES.MIXED.MODE: value FAST is too large'),
    ('<value>0b11</value>', '<value>0b1z</value>', 'value "0b1z" is not a number'),
    ('<?xml version', '<?xml', 'bad.svd: '),
    (good[good.index('<peripherals>'):], '<peripherals/></device>', 'bad.svd: has no registers'),
]
#  What can be wrong with an ITEM, with a second chip
items = [
    ('Z', '"Z" is not PERIPHERAL.REGISTER'),
    ('Z.Q{F}', 'there is no field Z.Q.F'),
    ('Z.Q{', '"Z.Q{": something is missing at {'),
    ('Z.Q{A', 'the } is missing'),
    ('Z.', 'a name is missing'),
    ('Z.X|', 'a name is missing'),
    ('BASES.R0..', 'something is missing at ..'),
    ('=Z.Q', 'something is missing at ='),
    ('Z.Q{*}', 'there is no field Z.Q.*'),
    ('VALUES.CONTROL@cases/nobody', 'there is no device nobody'),
    ('Z.Q+4z', '"4z" is not a number'),
    ('Z.Q[0]', 'Z.Q[0]: there are 1 of it in CASES'),
    ('BASES.MANY[4]', 'BASES.MANY[4]: there are 4 of it in CASES'),
    ('BASES.MANY[0', 'the index is wrong'),
    ('BASES.R1..R0', 'BASES.R1..R0 is no range in CASES'),
    ('BASES.R0..SA', 'BASES.R0..SA has a gap in CASES at offset 16#8#'),
    ('VALUES.MIXED{MODE.NONE}', 'there is no field VALUES.MIXED.MODE.NONE'),
    ('VALUES.MIXED{MORE}', 'there is no field VALUES.MIXED.MORE'),
    ('VALUES|VALUE.MIXED{MODE}', 'VALUES|VALUE.MIXED.MODE is not the same in OTHER'),
    ('VALUES|VALUE.MIXED{MODE.FAST}', 'VALUES|VALUE.MIXED.MODE.FAST is not the same in OTHER'),
    ('VALUES|VALUE.FLAGS', 'VALUES|VALUE.FLAGS has another address or size in OTHER'),
    ('VALUE.FLAGS@cases', 'there is no register VALUE.FLAGS'),
    ('BASES.GAPS', 'BASES.GAPS has gaps in OTHER'),
    ('BASES.GAPS[3]', 'there are 3 of it in OTHER'),
    ('BASES.R0..R1', 'BASES.R0..R1 are other registers in OTHER'),
    ('BASES.R0..R1@cases{G}', 'there is no field BASES.R0..R1.G'),
    ('BASES.R0..R1@cases{F.A}', 'there is no field BASES.R0..R1.F.A'),
    ('VALUE.TWINS', 'has two fields X in OTHER'),
    ('VALUE.TWINS{Y.A}', 'has two numbers in OTHER'),
    ('VALUES.MIXED@cases{MODE.SLOW,MODE_SLOW=MODE}', 'two things are called VALUES_MIXED_MODE_SLOW')]
bad = 0
with tempfile.TemporaryDirectory() as d:
    path = pathlib.Path(d, 'bad.svd')

    def run(mode, *more):
        return subprocess.run([here / '../bin/svdgen', mode, path, 'Cases', f'{d}/out', *more],
                              capture_output=True, text=True, timeout=20)

    def expect(what, r, message):
        global bad
        ok = (r.returncode == 0 if message is None else
              r.returncode == 1 and message in r.stderr and len(r.stderr.splitlines()) < 4)
        if not ok or 'raised' in r.stderr:
            bad += 1
            print(f'{what}: {r.returncode} {r.stderr}', file=sys.stderr)

    for old, new, message in cases:
        assert good.count(old) == 1, old
        path.write_text(good.replace(old, new))
        expect(new or 'without ' + old, run('pac'), message)
    path.write_text(good)
    expect('no register', run('private', 'Z.X'), 'Cases: there is no register Z.X')
    expect('no word', run('private', 'Z.Q', 'TIM0.COUNT'), 'TIM0.COUNT is not a word')
    for item, message in items:
        expect(item, run('private', f'--also={here}/other.svd', item), message)
    expect('several', run('remote'), 'several times')
    expect('good', run('pac'), None)
    old = pathlib.Path(d, 'out/cases-old.ads')
    old.write_text(pathlib.Path(d, 'out/cases-z.ads').read_text())
    expect('a file too many', run('pac', '--check'), 'cases-old.ads is not made any more')
    path.unlink()
    expect('no file', run('pac'), 'bad.svd')
total = len(cases) + len(items) + 6
print(f'{total - bad} of {total} mistakes are found')
sys.exit(bool(bad))
