"""
Load built MTOS payloads and set data parameters for Siemens SIMK43 ECUs.

MTOS ("MT" OS) is a stock Siemens diagnostic feature that lets a tester upload a
short routine into RAM at 0xC000 and execute it via KWP2000
StartRoutineByLocalIdentifier(0xFA). This module provides:

  * crc16_mtos()  - the exact checksum the firmware validates the blob with
  * build_blob()  - wrap a body of machine code in the MTOS header the
                    firmware expects (signature, 'MT' magic, CRC, CRC range)
  * ready-made payload/loader generators that load built assets and set data
    parameters. tools/build.py assembles the Keil A166 sources in assets/mtos

MTOS execution contract (reverse engineered from ca663056, validator @0x003460):

  Blob is uploaded to RAM starting at 0xC000. Header (little-endian):

    0xC000  u16  stored CRC16 of the body (seed 0x544D, poly 0xA001 reflected)
    0xC002  u16  unused on the 0xFA path
    0xC004  u32  CRC range START, 24-bit linear (offset in low word, segment hi)
    0xC008  u32  CRC range END, inclusive, same encoding
    0xC00C  6    signature - must equal the firmware's flash bytes at 0x3FE8
    0xC012  u8   'M' (0x4D)
    0xC013  u8   'T' (0x54)
    0xC014  ...  entry point; firmware does a far `calls 0xC014`

  The payload is entered at 0xC014 via an inter-segment call and MUST terminate
  with a single `rets`. While it runs the firmware is blocked, so the payload
  has exclusive use of the ASC0 UART (= the K-line).

  Entry rules:
    * terminate with rets (RET inside a PROC FAR)
    * DPP0 is left at 0x24 by the validator; DPP3 stays 3. Use the 0xC000-0xFFFF
      window and SFRs directly; use EXTP for anything else.
    * preserve r0 (stack pointer); save/restore GPRs you clobber
    * SFRs are always reachable (DPP3==3 maps 0xFE00-0xFFFF to itself)

  The signature at 0x3FE8 is firmware-version specific, so callers should read it
  live from the ECU (ReadMemoryByAddress 0x3FE8, 6 bytes) rather than hardcoding.
"""

import json
import hashlib
import struct

from ..kernel import load_asset

MTOS_BASE = 0xC000  # where the blob is uploaded
MTOS_ENTRY = 0xC014  # firmware entry point (calls 0xC014)
MTOS_HEADER_LEN = MTOS_ENTRY - MTOS_BASE  # 0x14
MTOS_SIGNATURE_ADDRESS = 0x3FE8  # flash location of the 6-byte reference signature
MTOS_SIGNATURE_LENGTH = 6
CRC_SEED = 0x544D  # the 'MT' word; firmware seeds the CRC with it
CRC_POLY = 0xA001
MTOS_BAUDRATE = 125000
MTOS_TRANSFER_SIZE = 240  # room for ACK echo and final CRC in a 256-byte receive FIFO
# The firmware uses diagnostic RAM from here; reader code must stay below it.
MTOS_CODE_LIMIT = 0xC166

# A convenient, known-executable scratch area for a second stage (XRAM 0xE000-0xE7FF).
# kernel_handoff.a66 and stage2_hello.a66 are assembled for it
STAGE2_ADDRESS = 0xE000


def crc16_mtos(data: bytes, seed: int = CRC_SEED) -> int:
	"""Reproduce the firmware CRC routine at 0x000E32 byte-for-byte.

	Per byte: for each of 8 bits, test (crc ^ (byte>>i)) & 1; if set,
	crc = (crc>>1) ^ 0xA001, else crc >>= 1.
	"""
	crc = seed & 0xFFFF
	for byte in data:
		bb = byte & 0xFF
		for _ in range(8):
			if (crc ^ bb) & 1:
				crc = (crc >> 1) ^ CRC_POLY
			else:
				crc = crc >> 1
			crc &= 0xFFFF
			bb >>= 1
	return crc & 0xFFFF


def build_blob(body: bytes, signature: bytes,
               crc_start: int = MTOS_ENTRY, segment: int = 0) -> bytes:
	"""Wrap `body` (machine code starting at 0xC014) in the MTOS header.

	`signature` must be the 6 bytes read from the target ECU at 0x3FE8.
	"""
	if len(signature) != MTOS_SIGNATURE_LENGTH:
		raise ValueError('signature must be %d bytes (read live from 0x%X)'
		                 % (MTOS_SIGNATURE_LENGTH, MTOS_SIGNATURE_ADDRESS))
	if not body:
		raise ValueError('empty body')

	crc_end = crc_start + len(body) - 1
	crc = crc16_mtos(body)

	header = bytearray(MTOS_HEADER_LEN)
	struct.pack_into('<H', header, 0x00, crc)                      # 0xC000
	struct.pack_into('<H', header, 0x02, 0x0000)                   # 0xC002 unused
	struct.pack_into('<I', header, 0x04, (segment << 16) | crc_start)  # 0xC004
	struct.pack_into('<I', header, 0x08, (segment << 16) | crc_end)    # 0xC008
	header[0x0C:0x12] = signature                                  # 0xC00C..0xC011
	header[0x12] = 0x4D  # 'M'
	header[0x13] = 0x54  # 'T'
	return bytes(header) + bytes(body)


# ---------------------------------------------------------------------------
# Ready-made payloads, written as Keil A166 source in assets/mtos and assembled
# by tools/build.py. Each MTOS payload returns the body (code from 0xC014); wrap
# it with build_blob(body, signature).
# ---------------------------------------------------------------------------

#: what kline_hello.a66 sends
KLINE_HELLO = b'MTOS'

def _code(name: str, address: int, **values: int) -> bytes:
	'''Load a built payload and fill its declared 16-bit data parameters.'''
	if values.pop('FAST', 0):
		name += '_fast'
	if values.pop('CODE_ADDRESS', address) != address:
		raise ValueError('Payload code address does not match its entry point')
	if name == 'memory_stream' and address == 0xF800:
		name += '_f800'
	manifest = json.loads(load_asset('assets/mtos_payloads.json'))
	if name not in manifest or manifest[name]['address'] != address:
		raise ValueError('No built {} payload at 0x{:X}'.format(name, address))
	spec = manifest[name]
	data = bytearray(load_asset('assets/mtos_{}.bin'.format(name)))
	if hashlib.sha256(data).hexdigest() != spec['sha256']:
		raise ValueError('MTOS asset and parameter table differ; rebuild or reinstall GKFlasher')
	if 'START' in values:
		start = values.pop('START')
		values.update(START_OFFSET=start & 0x3FFF, START_PAGE=start >> 14)
	for key, value in values.items():
		if key not in spec['parameters'] or not 0 <= value <= 0xFFFF:
			raise ValueError('Invalid {} payload parameter {}'.format(name, key))
		offset = spec['parameters'][key]
		if not 0 <= offset <= len(data) - 2:
			raise ValueError('Invalid {} parameter table; rebuild or reinstall GKFlasher'.format(name))
		struct.pack_into('<H', data, offset, value)
	if not data or (address == MTOS_ENTRY and address + len(data) > MTOS_CODE_LIMIT):
		raise ValueError('MTOS payload overlaps firmware diagnostic RAM')
	return bytes(data)


def payload_marker(marker: int = 0xBEEF, address: int = 0xC002) -> bytes:
	"""Proof-of-execution with no I/O: write `marker` to RAM and return.

	Verify by reading `address` back with ReadMemoryByAddress; it changes from
	the uploaded header value to `marker`.
	"""
	return _code('marker', MTOS_ENTRY, MARKER=marker, TARGET=address)


def mtos_baudrate(baudrate: int) -> int:
	'''Nearest ASC0 rate on the supported 24 MHz platform, with BRS=0.'''
	if not 10400 <= baudrate <= 750000:
		raise ValueError('MTOS baudrate must be between 10400 and 750000')
	return round(750000 / round(750000 / baudrate))


def payload_kline_hello(fast: bool = False, entry_baudrate: int = 10400, baudrate: int = MTOS_BAUDRATE) -> bytes:
	"""Proof-of-I/O: send KLINE_HELLO over the K-line, then return."""
	return _code('kline_hello', MTOS_ENTRY, FAST=int(fast), ENTRY_RELOAD=round(750000 / entry_baudrate) - 1,
		BAUD_RELOAD=round(750000 / mtos_baudrate(baudrate)) - 1)


def payload_memory_dump(address: int, length: int) -> bytes:
	"""Sample larger payload: stream `length` bytes starting at 24-bit linear
	`address` out of the K-line, then return."""
	if length <= 0 or length > 0xFFFF:
		raise ValueError('length must be 1..0xFFFF')
	if not 0 <= address <= 0xFFFFFF:
		raise ValueError('address must be 24-bit')
	if (address & 0x3FFF) + length > 0x4000:
		raise ValueError('dump must stay within one 16KB page for this sample')
	return _code('memory_dump', MTOS_ENTRY, START=address, LENGTH=length)


def payload_calibration_read(address: int, length: int, entry_baudrate: int = 10400,
                             baudrate: int = MTOS_BAUDRATE, *, code_address: int = MTOS_ENTRY,
                             block_size: int = MTOS_TRANSFER_SIZE) -> bytes:
	'''CRC-protected, flow-controlled memory stream on the 24 MHz C167 platform.'''
	if not 1 <= length <= 0x10000 or not 0 <= address <= 0xFFFFFF - length + 1:
		raise ValueError('Calibration stream requires 1..65536 bytes within 24-bit memory')
	if not 1 <= block_size <= 0xFFFF:
		raise ValueError('Memory stream block size must fit a 16-bit counter')
	return _code('memory_stream', code_address, CODE_ADDRESS=code_address, START=address, LENGTH=length & 0xFFFF,
		BAUD_RELOAD=round(750000 / mtos_baudrate(baudrate)) - 1, BLOCK_SIZE=block_size,
		ENTRY_RELOAD=round(750000 / entry_baudrate) - 1)


def payload_loader(stage2_address: int = STAGE2_ADDRESS, fast: bool = False, entry_baudrate: int = 10400, baudrate: int = MTOS_BAUDRATE) -> bytes:
	"""Small K-line loader (stage 1).

	MTOS only gives us a tiny RAM window at 0xC000, so instead of uploading a
	large payload through the slow WriteMemoryByAddress path we upload this
	loader once and then stream the real ("stage 2") code to it over the
	K-line at full ASC0 speed.

	With fast=True, the loader sends MT75 at entry baud, switches to the selected baudrate,
	and waits for A5 before receiving stage 2. It restores the UART when stage 2 returns.
	The default retains the original loader protocol for externally authored tooling.

	Protocol (after the optional handshake):

	    host -> ecu : u16 length, little-endian
	    host -> ecu : <length> bytes of stage-2 machine code
	    ecu         : runs the stage (far call), which may talk on the K-line
	    ecu  -> host : nothing added by the loader itself

	The loader copies the stream to `stage2_address`, far-calls it (so the stage
	returns to the loader with `rets`), then returns to the firmware.

	`stage2_address` must be writable RAM reachable through DPP3 (0xC000-0xFBFF);
	XRAM 0xE000 is the verified choice. The second stage must end with `rets`.

	Every receive services the watchdog, so the loader can wait indefinitely
	between bytes without the C167 resetting.
	"""
	if not (0xC000 <= stage2_address <= 0xFBFF):
		raise ValueError('stage2 must sit in the DPP3 window (0xC000-0xFBFF)')
	return _code('loader', MTOS_ENTRY, STAGE2=stage2_address, FAST=int(fast),
		ENTRY_RELOAD=round(750000 / entry_baudrate) - 1,
		BAUD_RELOAD=round(750000 / mtos_baudrate(baudrate)) - 1)


def payload_bsl_kernel_shim(kernel: bytes) -> bytes:
	"""Second stage for the loader that turns the halted firmware into a BSL
	session: a short prologue (kernel_handoff.a66) followed by the OpenGK SIMK4x BSL
	kernel (assets/simk4x_kernel.bin), which then talks the usual BSL protocol
	over the K-line at the current ASC0 baudrate.

	The kernel is position independent (relative jumps only, and its CALL
	command builds the return address from a pushed IP), so it runs in place
	right behind the prologue. The prologue gives it the environment the boot
	ROM would have given it, minus the parts the running firmware already
	set up (SYSCON, BUSCON0/1 - locked or fine as they are):

	  * interrupts off for good - the firmware never gets the CPU back, the
	    session ends with the kernel's software reset (C_SWRESET)
	  * longest watchdog period (WDTCON 0x0001, ~335-420 ms). The kernel
	    services it while waiting for host bytes, not while transmitting, so
	    the host keeps every reply below that
	  * system stack at 0xF300-0xF5FF and register bank at 0xF200, clear of
	    the flash driver (0xF600) and the data buffer (0xFC00). The bounds are
	    widened first so the switch can't trip a stack trap
	  * DPP3 is 3 at runtime, which the kernel's CALL relies on

	Never returns to the loader. Size stays even so the kernel stays aligned.
	"""
	if not kernel or len(kernel) % 2:
		raise ValueError('kernel must be a non-empty, even number of bytes')

	stage2 = _code('kernel_handoff', STAGE2_ADDRESS) + bytes(kernel)
	if STAGE2_ADDRESS + len(stage2) > 0xE800:
		raise ValueError('second stage does not fit the XRAM scratch area')
	return stage2


def payload_stage2_hello() -> bytes:
	"""Sample stage-2 payload for the loader: frame "OK" on the K-line.

	Emits AA 55 C2 'OK' so the host can spot it unambiguously, then rets back
	to the loader. Because it only touches ASC0 SFRs and uses relative jumps,
	it is position independent and runs correctly at `STAGE2_ADDRESS`.
	"""
	return _code('stage2_hello', STAGE2_ADDRESS)


if __name__ == '__main__':
	# Offline format checks. CPU and UART behavior is checked in the simulator.
	manifest = json.loads(load_asset('assets/mtos_payloads.json'))
	for name, spec in manifest.items():
		data = load_asset('assets/mtos_{}.bin'.format(name))
		assert hashlib.sha256(data).hexdigest() == spec['sha256']
		assert all(0 <= offset <= len(data) - 2 for offset in spec['parameters'].values())
		if spec['address'] == MTOS_ENTRY:
			assert MTOS_ENTRY + len(data) <= MTOS_CODE_LIMIT
	assert crc16_mtos(b'') == CRC_SEED
	signature = b'111663'
	for body in (payload_marker(), payload_kline_hello(), payload_memory_dump(0x86000, 0x200),
			payload_loader(), payload_loader(0xC800, fast=True, baudrate=750000),
			payload_calibration_read(0x90000, 0x10000, baudrate=750000)):
		blob = build_blob(body, signature)
		assert blob[12:18] == signature and blob[18:20] == b'MT'
		assert struct.unpack_from('<H', blob)[0] == crc16_mtos(body)
		assert struct.unpack_from('<I', blob, 4)[0] == MTOS_ENTRY
		assert struct.unpack_from('<I', blob, 8)[0] == MTOS_ENTRY + len(body) - 1
	marker = payload_marker(0x1234, 0xC004)
	parameters = manifest['marker']['parameters']
	assert struct.unpack_from('<H', marker, parameters['MARKER'])[0] == 0x1234
	assert struct.unpack_from('<H', marker, parameters['TARGET'])[0] == 0xC004
	first = payload_calibration_read(0x90000, 65536)
	second = payload_calibration_read(0x83FF0, 520, baudrate=750000, block_size=220)
	writable = {offset + byte for offset in manifest['memory_stream']['parameters'].values()
		for byte in (0, 1)}
	assert len(first) == len(second)
	assert all(a == b or index in writable for index, (a, b) in enumerate(zip(first, second)))
	for invalid in (lambda: payload_memory_dump(0x83FF0, 32), lambda: payload_loader(0xBFFF),
			lambda: payload_calibration_read(0xFFFFFF, 2), lambda: payload_marker(0x10000),
			lambda: _code('marker', MTOS_ENTRY, UNKNOWN=0)):
		try:
			invalid()
			raise AssertionError('Invalid payload parameters were accepted')
		except ValueError:
			pass
	driver = load_asset('assets/simk4x_driver_i4_a29fx00bx.bin')
	assert driver[0x106:0x10A] == bytes.fromhex('bb94cc00')
	assert len(payload_stage2_hello()) and len(payload_bsl_kernel_shim(b'\xCC\x00'))
	print('All payload format checks passed')
