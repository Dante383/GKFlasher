"""CRC-checked memory streaming shared by MTOS payloads and the RAM kernel.

One host acknowledgement authorizes each bounded block. Reusing the existing
reader avoids command, parameter and checksum exchanges for every kernel block.
"""
import struct

from ..kernel import C_CALL, DONE, KernelError, load_asset
from .payloads import crc16_mtos

# Shared scratch RAM above the flash driver, below the resynchronisation trap.
# Keep the BSL codec at E400:E7FF intact between streamed and compressed reads.
CODE_ADDRESS = 0xF800
CODE_LIMIT = 0xF9F0


def receive(channel, length, block_size, progress=None):
    data = bytearray()
    while len(data) < length:
        channel.write(b'\xA5')
        data.extend(channel.read(min(block_size, length - len(data)), timeout=2))
        if progress:
            progress(len(data))
    stored_crc = int.from_bytes(channel.read(2, timeout=2), 'little')
    if crc16_mtos(data, seed=0xFFFF) != stored_crc:
        raise KernelError('MTOS memory read CRC mismatch; no BIN saved')
    return bytes(data)


def read_memory(kernel, address, size, progress=None):
    """Call the existing 64 KiB reader without restarting the firmware between pages."""
    channel = kernel.link.channel
    if channel.max_read_size <= 20:
        raise KernelError('Channel receive limit is too small for a memory stream')
    code = load_asset('assets/kernel_memory_stream.bin')
    if not code or CODE_ADDRESS + len(code) > CODE_LIMIT:
        raise KernelError('Memory stream exceeds its RAM allocation')
    data = bytearray()
    while len(data) < size:
        kernel.check_stop()
        length = min(0x10000, size - len(data))
        block_size = min(240, channel.max_read_size)
        # Only the final block shares its reply with CRC and the kernel return.
        if (length - 1) % block_size + 21 > channel.max_read_size:
            block_size = channel.max_read_size - 20
        kernel.write_memory(CODE_ADDRESS, code)
        if kernel.read_memory(CODE_ADDRESS, len(code)) != code:
            raise KernelError('Memory stream RAM readback failed')
        kernel._command(C_CALL, 'Memory stream')
        start = address + len(data)
        reload = round(getattr(kernel, 'uart_clock', 750000) / channel.get_baudrate()) - 1
        registers = (start & 0x3FFF, start >> 14, length & 0xFFFF, reload, 0, block_size, 0, 0)
        kernel.link.send(CODE_ADDRESS.to_bytes(3, 'little') + struct.pack('<8H', *registers))
        if kernel.link.read(4, 1) != b'MTRD':
            raise KernelError('Memory stream did not announce readiness')
        offset = len(data)
        advance = (lambda count: progress(offset + count)) if progress else None
        data.extend(receive(channel, length, block_size, advance))
        # The payload drains its final CRC using one dummy byte, then the
        # ordinary C_CALL return sends eight registers and DONE.
        result = kernel._expect(18, 2, 'Memory stream return')
        if result[0] != 0 or result[-1] != DONE:
            raise KernelError('Memory stream did not return to the kernel')
    return bytes(data)
