"""Assemble OpenGK loader assets and write binaries/listings under build/out.

Like opengk-custom-firmware, this uses the pinned openc166 assembler with source
files as the authority. Packaging consumes generated binaries, never source-tree
copies. --check compares an existing build without changing it.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'build' / 'out'
sys.path.insert(0, str(ROOT))

from tools.assembler import assemble as _assemble
from flasher.rsw.kline import RSW_SHA256
from flasher.lzss import BSL_LAYOUT, MTOS_LAYOUT
from flasher.kernel import DRIVER_ENTRY


def build():
    assemblies = {}

    def assemble(name, directory, address, **values):
        result = _assemble(name, source_directory=directory, **values)
        image = result.image()
        if image.base != address:
            raise ValueError('{} starts at 0x{:X}, expected 0x{:X}'.format(name, image.base, address))
        assemblies[name] = result
        return image.data

    kernel = assemble('simk4x_kernel', 'assets/kernel', 0xFA60)
    if not kernel or len(kernel) % 2 or 0xFA60 + len(kernel) > 0xFC00:
        raise ValueError('UART kernel must be word-aligned and fit below the transfer buffer at 0xFC00')
    bootstrap = assemble('simk4x_bootstrap', 'assets/kernel', 0xFA40, KERNEL_SIZE=len(kernel))
    if len(bootstrap) != 32:
        raise ValueError('The C167 boot ROM requires a 32-byte bootstrap loader')
    if not bootstrap.startswith(bytes.fromhex('00 93')):
        raise ValueError('The bootstrap must start with the adapter-compatible 00 93 instruction')
    artifacts = {'simk4x_bootstrap': bootstrap, 'simk4x_kernel': kernel}
    probe = assemble('flash_probe', 'assets/kernel', 0xF600)
    if not probe or 0xF600 + len(probe) > 0xF9F0:
        raise ValueError('The flash identification probe exceeds the driver RAM area')
    artifacts['flash_probe'] = probe
    for variant in ('i4', 'v6'):
        name = 'simk4x_driver_{}_a29fx00bx'.format(variant)
        driver = assemble(name, 'assets/kernel', 0xF600)
        if assemblies[name].symbols['FlashEntry'].value != 0xF640 or 0xF600 + len(driver) > 0xF9F0:
            raise ValueError('{} overlaps kernel RAM or changes the driver entry point'.format(name))
        artifacts[name] = driver

    rsw = assemble('simk43_rsw_fl2', 'assets/rsw', 0x82000)
    if len(rsw) != 0x5FFF or hashlib.sha256(rsw).hexdigest() != RSW_SHA256:
        raise ValueError('RSW changed: review its header and audited K-Line relocations before rebuilding')
    artifacts['simk43_rsw_fl2'] = rsw

    probe = assemble('baud_probe', 'assets/mtos', 0xF600)
    if not probe or 0xF600 + len(probe) > 0xF800:
        raise ValueError('Baud probe exceeds its RAM allocation')
    # Store the clock entry address before the executable image.
    artifacts['baud_probe'] = struct.pack('<H', assemblies['baud_probe'].symbols['MeasureClock'].value) + probe

    for name, layout in (('bsl_lzss', BSL_LAYOUT), ('mtos_lzss', MTOS_LAYOUT)):
        result = _assemble('lzss_codec', source_directory='assets', CODE_ADDRESS=layout.code,
                           WITH_ENCODER=int(layout.encoder), WITH_PROGRAM=1, DRIVER=DRIVER_ENTRY)
        image = result.image()
        if image.base != layout.code or image.base + len(image.data) > layout.code_limit:
            raise ValueError('{} exceeds its RAM allocation'.format(name))
        assemblies[name] = result
        entries = [result.symbols[label].value if label in result.symbols else 0
                   for label in ('Encode', 'Decode', 'Program')]
        artifacts[name] = struct.pack('<4H', image.base, *entries) + image.data

    stream = assemble('memory_stream', 'assets/mtos', 0xF800, CODE_ADDRESS=0xF800, KERNEL_CALL=1)
    if not stream or 0xF800 + len(stream) > 0xF9F0:
        raise ValueError('Memory stream exceeds its RAM allocation')
    artifacts['kernel_memory_stream'] = stream

    payloads = {}
    definitions = {
        'marker': {'MARKER': 'ParamMarker', 'TARGET': 'ParamTarget'},
        'memory_dump': {'START_OFFSET': 'ParamStartOffset', 'START_PAGE': 'ParamStartPage', 'LENGTH': 'ParamLength'},
        'memory_stream': {'START_OFFSET': 'ParamStartOffset', 'START_PAGE': 'ParamStartPage',
                          'LENGTH': 'ParamLength', 'ENTRY_RELOAD': 'ParamEntryReload',
                          'BAUD_RELOAD': 'ParamBaudReload', 'BLOCK_SIZE': 'ParamBlockSize'},
        'loader': {'STAGE2': 'ParamStage2', 'ENTRY_RELOAD': 'ParamEntryReload', 'BAUD_RELOAD': 'ParamBaudReload'},
        'kline_hello': {'ENTRY_RELOAD': 'ParamEntryReload', 'BAUD_RELOAD': 'ParamBaudReload'},
        'kernel_handoff': {}, 'can_loader': {}, 'stage2_hello': {},
    }
    for source, parameters in definitions.items():
        variants = [(source, {})]
        if source in ('loader', 'kline_hello'):
            variants.append((source + '_fast', {'FAST': 1}))
        if source == 'memory_stream':
            variants.append((source + '_f800', {'CODE_ADDRESS': 0xF800}))
        for name, values in variants:
            result = _assemble(source, **values)
            image = result.image()
            limit = 0xC166 if image.base == 0xC014 else (0xF9F0 if image.base == 0xF800 else 0xE800)
            if not image.data or image.base + len(image.data) > limit:
                raise ValueError('{} exceeds its RAM allocation'.format(name))
            offsets = {key: result.symbols[label].value - image.base for key, label in parameters.items()}
            if any(offset < 0 or offset + 2 > len(image.data) for offset in offsets.values()):
                raise ValueError('{} has a parameter outside its image'.format(name))
            artifacts['mtos_' + name] = image.data
            assemblies['mtos_' + name] = result
            payloads[name] = {'address': image.base, 'parameters': offsets,
                              'sha256': hashlib.sha256(image.data).hexdigest()}
    artifacts['mtos_payloads.json'] = (json.dumps(payloads, indent=2, sort_keys=True) + '\n').encode('ascii')

    bridge = assemble('kline_rpc', 'assets/rsw', 0xE400)
    if not bridge or 0xE400 + len(bridge) > 0xE800:
        raise ValueError('RSW serial bridge exceeds its RAM allocation')
    artifacts['rsw_kline_rpc'] = bridge
    can_io = assemble('can_link', 'assets/mtos', 0xE200)
    symbols = assemblies['can_link'].symbols
    startup = assemble('can_stage2', 'assets/mtos', 0xE000, CAN_INIT=symbols['CanInit'].value)
    can_kernel = assemble('simk4x_kernel_can', 'assets/kernel', 0xE000 + len(startup),
                          KERNEL_BASE=0xE000 + len(startup),
                          CAN_TX=symbols['CanTx'].value, CAN_RX=symbols['CanRx'].value,
                          CAN_FLUSH=symbols['CanFlush'].value)
    stage2 = startup + can_kernel
    if len(stage2) > 0x200 or len(can_io) > 0x400:
        raise ValueError('MTOS CAN kernel exceeds its RAM allocation')
    artifacts['mtos_can_stage2'] = stage2 + bytes(0x200 - len(stage2)) + can_io
    return artifacts, assemblies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--check', action='store_true', help='verify an existing build without rewriting files')
    action.add_argument('--clean', action='store_true', help='remove this repository\'s build/out directory')
    args = parser.parse_args()
    if args.clean:
        # Keep cleanup confined to the literal build output directory, including on Windows.
        if OUTPUT.exists():
            if OUTPUT.resolve() != ROOT.resolve() / 'build' / 'out':
                parser.error('Refusing to clean an output directory redirected outside the repository')
            shutil.rmtree(OUTPUT)
        return

    artifacts, assemblies = build()
    checksums = []
    mismatches = []
    for name, data in artifacts.items():
        relative = Path('assets') / (name if name.endswith('.json') else name + '.bin')
        path = OUTPUT / relative
        if args.check:
            matches = path.is_file() and path.read_bytes() == data
            if not matches:
                mismatches.append(relative.as_posix())
            state = 'matches' if matches else 'DIFFERS'
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            state = 'built'
        print('{}: {} bytes, {}'.format(relative.name, len(data), state))
        checksums.append('{}  {}'.format(hashlib.sha256(data).hexdigest(), relative.as_posix()))
    if mismatches:
        parser.exit(1, 'Generated assets differ or are missing; run python tools/build.py: {}\n'.format(', '.join(mismatches)))
    if not args.check:
        listing_dir = OUTPUT / 'listings'
        listing_dir.mkdir(parents=True, exist_ok=True)
        for name, result in assemblies.items():
            (listing_dir / (name + '.lst')).write_text(result.listing, encoding='utf-8', newline='\n')
            symbols = sorted((s.value, s.name) for s in result.all_symbols if s.kind in ('label', 'proc'))
            (listing_dir / (name + '.map')).write_text(
                ''.join('0x{:06X} {}\n'.format(address, symbol) for address, symbol in symbols), encoding='utf-8', newline='\n')
        (OUTPUT / 'SHA256SUMS').write_text('\n'.join(checksums) + '\n', encoding='ascii', newline='\n')


if __name__ == '__main__':
    main()
