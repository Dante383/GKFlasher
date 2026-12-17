"""Bounded LZSS blocks and CRC-checked RAM helpers shared by flash transports."""
from collections import defaultdict
import struct
import time
from dataclasses import dataclass

from .kernel import DRIVER_ENTRY, FLASH_READ_BASE, DATA_BUFFER, Flash, KernelError, Progress, load_asset
from .mtos.payloads import crc16_mtos

OUTPUT_ADDRESS = 0xC400  # C167CS 6 KiB XRAM; the application is stopped.
INPUT_ADDRESS = 0xCC00
BLOCK_SIZE = 0x800
CODE_ADDRESS = 0xE600  # Above the CAN shim, below its state at E7C0.


def encode(data):
	"""Eight LSB-first flags: literal=1; match=0, followed by distance/length."""
	positions = defaultdict(list)
	out = bytearray()
	cursor = 0
	while cursor < len(data):
		flag_at = len(out)
		out.append(0)
		for bit in range(8):
			if cursor == len(data):
				break
			length = distance = 0
			maximum = min(66, len(data) - cursor)
			if maximum >= 3:
				for previous in reversed(positions[data[cursor:cursor + 3]][-128:]):
					if cursor - previous > 1024:
						break
					match = 3
					while match < maximum and data[previous + match] == data[cursor + match]:
						match += 1
					if match > length:
						length, distance = match, cursor - previous
					if length == maximum:
						break
			if length >= 3:
				out.extend(struct.pack('<H', distance - 1 | (length - 3) << 10))
				advance = length
			else:
				out[flag_at] |= 1 << bit
				out.append(data[cursor])
				advance = 1
			for index in range(cursor, cursor + advance):
				if index + 3 <= len(data):
					positions[data[index:index + 3]].append(index)
			cursor += advance
	return bytes(out)


def decode(data: bytes, size: int) -> bytes:
	"""Reject truncated tokens, invalid history, overruns and trailing input."""
	if not 0 <= size <= BLOCK_SIZE:
		raise ValueError('Invalid LZSS output size')
	out = bytearray()
	cursor = 0
	while len(out) < size:
		if cursor == len(data):
			raise ValueError('Truncated LZSS flags')
		flags = data[cursor]
		cursor += 1
		for bit in range(8):
			if len(out) == size:
				break
			count = 1 if flags & (1 << bit) else 2
			if cursor + count > len(data):
				raise ValueError('Truncated LZSS token')
			if count == 1:
				out.append(data[cursor])
			else:
				word = int.from_bytes(data[cursor:cursor + 2], 'little')
				distance, length = (word & 1023) + 1, (word >> 10) + 3
				if distance > len(out) or len(out) + length > size:
					raise ValueError('LZSS history or output range invalid')
				for _ in range(length):
					out.append(out[-distance])
			cursor += count
	if cursor != len(data):
		raise ValueError('Trailing LZSS input')
	return bytes(out)


@dataclass(frozen=True)
class CodecLayout:
	output: int
	input: int
	block_size: int
	input_capacity: int
	code: int
	code_limit: int
	extended_xram: bool = True
	encoder: bool = False
	label: str = 'MTOS'


MTOS_LAYOUT = CodecLayout(OUTPUT_ADDRESS, INPUT_ADDRESS, BLOCK_SIZE, BLOCK_SIZE, CODE_ADDRESS, 0xE7C0)
# Standard 2 KiB XRAM: output E000:E3FF, code E400:E7FF; stock input FC00:FDFF.
BSL_LAYOUT = CodecLayout(0xE000, DATA_BUFFER, 0x400, 0x200, 0xE400, 0xE800,
	extended_xram=False, encoder=True, label='BSL')


class RamCodec:
	"""Qualify scratch RAM and keep encoded data separate from executable code."""

	def __init__(self, kernel, layout: CodecLayout):
		self.kernel, self.layout = kernel, layout
		self.entries = {}

	def upload(self):
		kernel, layout = self.kernel, self.layout
		if not kernel.read_word(0xFF12) & 4:
			return
		if layout.extended_xram and not kernel.read_word(0xF024) & 2:
			return
		if layout not in (BSL_LAYOUT, MTOS_LAYOUT):
			raise KernelError('No built LZSS helper for this RAM layout')
		asset = load_asset('assets/{}_lzss.bin'.format('bsl' if layout == BSL_LAYOUT else 'mtos'))
		if len(asset) <= 8:
			raise KernelError('Invalid LZSS helper asset; rebuild or reinstall GKFlasher')
		base, encode, decode, program = struct.unpack_from('<4H', asset)
		code = asset[8:]
		entries = dict(Encode=encode, Decode=decode, Program=program)
		if (base != layout.code or base + len(code) > layout.code_limit
				or any(not base <= entry < base + len(code)
					for name, entry in entries.items() if name != 'Encode' or layout.encoder)):
			raise KernelError('Invalid LZSS helper asset; rebuild or reinstall GKFlasher')
		buffers = ((layout.output, layout.block_size), (layout.input, layout.input_capacity))
		probes = [(address, (bytes(range(256)) * ((size + 255) // 256))[:size])
			for address, size in buffers]
		probes[1] = (probes[1][0], bytes(value ^ 255 for value in probes[1][1]))
		for address, data in (*probes, (layout.code, code)):
			kernel.write_memory(address, data)
		for address, data in (*probes, (layout.code, code)):
			if kernel.read_memory(address, len(data)) != data:
				raise KernelError('{} LZSS RAM verification failed; flash has not been erased'.format(layout.label))
		self.entries = {name: entry for name, entry in entries.items() if entry}

	def _read_raw(self, address, size, progress=None):
		# Command-based adapters benefit from one ACK per block instead of a
		# READ_BLOCK command, parameters and checksum exchange for every block.
		# Slow boot-ROM links retain their original UART/BRS configuration.
		if size >= 1024 and self.kernel.baudrate > 57600 and getattr(
			self.kernel.link.channel, 'prefer_streaming_reads', False):
			from .mtos.stream import read_memory
			return read_memory(self.kernel, address, size, progress)
		return self.kernel.read_memory(address, size, progress)

	def read_memory(self, address, size, progress=None):
		if 'Encode' not in self.entries:
			return self._read_raw(address, size, progress)
		out = bytearray()
		raw_until = 0
		sample_at = 0
		while len(out) < size:
			self.kernel.check_stop()
			source = address + len(out)
			count = min(BLOCK_SIZE, size - len(out), 0x10000 - (source & 0xFFFF))
			if len(out) < raw_until:
				count = min(raw_until - len(out), size - len(out))
				offset = len(out)
				advance = (lambda value: progress(offset + value)) if progress else None
				out.extend(self._read_raw(source, count, advance))
				continue
			if len(out) >= sample_at:
				# A small raw sample avoids running the CPU encoder on dense code.
				data = self.kernel.read_memory(source, min(256, size - len(out)))
				out.extend(data)
				sample_at = min(size, len(out) + 0x4000)
				if len(encode(data)) > len(data) // 4:
					raw_until = sample_at
				if progress:
					progress(len(out))
				continue
			started = time.monotonic()
			result = self.kernel.call(self.entries['Encode'], [source & 0xFFFF, source >> 16,
				count, self.layout.output, self.layout.block_size, 0, 0, 0])
			encoding_time = time.monotonic() - started
			consumed, packed_size, crc = result[:3]
			if result[7] or not 0 < consumed <= count or not 0 < packed_size <= self.layout.block_size:
				raise KernelError('Invalid compressed-read result')
			# If encoding costs more than the wire time it saves, read the next
			# 16 KiB raw, then sample again for a change to compressible data.
			wire_saving = max(0, consumed - packed_size) * 10 / self.kernel.baudrate
			if encoding_time >= wire_saving:
				raw_until = min(size, len(out) + 0x4000)
			if packed_size >= consumed:
				data = self._read_raw(source, count)
			else:
				packed = self.kernel.read_memory(self.layout.output, packed_size)
				data = decode(packed, consumed)
				if crc16_mtos(data, seed=0xFFFF) != crc:
					raise KernelError('Compressed-read CRC mismatch')
			out.extend(data)
			if progress:
				progress(len(out))
		return bytes(out)


class CompressedFlash(Flash):
	"""Retain the stock flash driver, erase ordering and readback verification."""

	def __init__(self, kernel, driver, layout=MTOS_LAYOUT):
		super().__init__(kernel, driver)
		self.codec = RamCodec(kernel, layout)

	def upload(self):
		super().upload()
		self.codec.upload()
		if 'Program' in self.codec.entries:
			self.buffer_address = self.codec.layout.output
			self.program_block_size = self.codec.layout.block_size
			self.log('[*] {} programming: {}-byte blocks with LZSS/raw selection'.format(
				self.codec.layout.label, self.program_block_size))

	def read(self, label):
		if 'Encode' not in self.codec.entries:
			return super().read(label)
		progress = Progress(self.kernel.progress_callback, self.chip.size, label)
		try:
			return self.codec.read_memory(FLASH_READ_BASE, self.chip.size, progress)
		finally:
			progress.finish()

	def _program_block(self, offset, data):
		if 'Program' not in self.codec.entries:
			return super()._program_block(offset, data)
		packed = encode(data)
		layout = self.codec.layout
		if len(packed) > min(layout.input_capacity, len(data) - max(64, len(data) // 8)):
			return super()._program_block(offset, data)
		address = FLASH_READ_BASE + offset
		self.kernel.write_memory(layout.input, packed)
		registers = [layout.input, len(packed), layout.output, len(data),
			crc16_mtos(data, seed=0xFFFF), address & 0xFFFF, address >> 16, 0]
		return self.kernel.call(self.codec.entries['Program'], registers)[7]
