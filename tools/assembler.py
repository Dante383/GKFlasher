"""Build-only A166 assembly support for the generated loader assets.

Replace selected EQU defaults before assembly. Runtime operations use the
built images and do not import this module.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def assemble(name: str, source_directory: str = 'assets/mtos', **values: int):
    '''Assemble <source_directory>/<name>.a66 and return its openc166.Result.

    Keil A166 can't set a symbol from outside, so each of `values` goes into the
    source instead, in place of the value on that symbol's EQU line: START=0x86000
    turns `START EQU 8100H` into `START EQU 086000H`. Raises
    openc166.AssemblyError if the source has errors'''
    import openc166

    path = str(ROOT / source_directory / (name + '.a66'))
    with open(path, 'rb') as file:
        source = file.read().decode('ascii')
    for symbol, value in values.items():
        if value < 0:
            raise ValueError('{} must not be negative'.format(symbol))
        source, count = re.subn(r'(?im)^({}\s+EQU\s+)\S+'.format(re.escape(symbol)),
            lambda match: '{}0{:X}H'.format(match.group(1), value), source)
        if count != 1:
            raise ValueError('{} has no {} EQU line'.format(path, symbol))
    result = openc166.assemble(source, file_name=path)
    if not result.ok:
        raise openc166.AssemblyError(result)
    return result

