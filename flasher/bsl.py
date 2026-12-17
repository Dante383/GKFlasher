'''
BSL: the C167's bootstrap loader, with the ECU held in boot mode, starts the SIMK4x
kernel (kernel.py). Reads the external flash or the internal ROM, writes the external
flash, including the boot sectors. Recovery uses the CPU's boot ROM and does not
require valid firmware in external flash.

Over any gkbus K-line channel (a KKL cable or a J2534 adapter), at a fixed baudrate the
boot ROM picks up from the first byte.

The boot ROM takes 32 bytes (assets/simk4x_bootstrap.bin) and runs them. That loader
takes the kernel and runs it. A kernel a previous run left behind is picked up instead:
nothing resets the ECU at the end, the kernel stays until the ECU is switched off.
'''
import time
from .lzss import CompressedFlash, RamCodec, BSL_LAYOUT

from .kernel import (
	ACK, CHIPS, DONE, DRIVER_ADDRESS, DRIVER_I4, DRIVER_V6, DRIVERS, FLASH_READ_BASE,
	KERNEL_ASSET, KERNEL_STARTED, VERIFY_FAILED, Flash, Kernel, KernelError, KernelLink, Progress, enter,
	identification, load_asset, log, read_block_size, read_flash, run_session, save, write_flash,
)
from .ecu import calibration_identification

BOOTSTRAP_ASSET = 'assets/simk4x_bootstrap.bin'
BOOTSTRAP_SIZE = 32
# The generated bootstrap loads the kernel at 0xFA60, below the 0xFC00 data buffer.
MAX_KERNEL_SIZE = 0xFC00 - 0xFA60
# the bootstrap loader's first words once it runs
LOADER_STARTED = 0x01

DEFAULT_BAUDRATE = 750000
BAUDRATES = (750000, 57600, 38400, 19200, 9600)
BSL_READ_BLOCK_SIZE = 0x2000
FAST_PROGRAM_THRESHOLD = 57600
FAST_PROGRAM_BUFFER = 0xE000
FAST_PROGRAM_BLOCK = 0x800
MODES = ('hwinfo', 'read', 'readint', 'write')
DRIVER_CHOICES = ('auto',) + tuple(DRIVERS)

# the boot ROM's answer to the first 0x00
CPU_IDS = {
	0xA5: 'C167 (old)',
	0xC5: 'SAK-C167CR-LM',
	0xD5: 'SAK-C167CS-LM',
}
IDCHIP = 0xF07C  # C167CS hardware identifier; its high byte is 0x0C.

SYSCON = 0xFF12
# ROMEN = 0: the external flash from 0x000000
SYSCON_EXTERNAL = 0xE204
# ROMEN = 1, ROMS1 = 1: the internal ROM at 0x010000
SYSCON_INTERNAL_ROM = 0xF604
# CS0, the flash: 16 bit demultiplexed bus, 2 wait states
BUSCON0 = 0xFF0C
BUSCON0_FLASH = 0x04AD
# CS1, the flash's write strobe, at 0x400000
ADDRSEL1 = 0xFE18
ADDRSEL1_FLASH = 0x4008
BUSCON1 = 0xFF14
BUSCON1_FLASH = 0x848E

INTERNAL_ROM = 0x010000
INTERNAL_ROM_SIZE = 0x8000

# a failed write is picked up where it stopped
ATTACH_HINT = 'the same BSL command again, it picks up the running kernel. Powering off is safe too: BSL starts from scratch, it doesn\'t need the flash'

# an over-read image
TRAILING_BYTES = 16


def load_image (filename: str) -> bytes:
	'''
	The whole external flash, checked as far as it can be before the chip is known
	'''
	with open(filename, 'rb') as file:
		image = file.read()
	sizes = sorted({chip.size for chip in CHIPS.values()})
	if not any(size <= len(image) <= size + TRAILING_BYTES for size in sizes):
		raise KernelError('{} is {} bytes, a whole flash image is {}'.format(
			filename, len(image), ', '.join('0x{:X}'.format(size) for size in sizes)))
	if image[:4] == b'\xff' * 4:
		raise KernelError('{} has no reset vector (erased at 0x0), not a flash image'.format(filename))
	return image


def fit_image (flash: Flash, image: bytes) -> bytes:
	'''
	`image` for the chip that was found, a few trailing bytes cut off
	'''
	size = flash.chip.size
	if not size <= len(image) <= size + TRAILING_BYTES:
		raise KernelError('The image is {} bytes, the {} is {} bytes'.format(len(image), flash.chip.name, size))
	if len(image) > size:
		flash.log('[!] Ignoring {} trailing byte(s) past 0x{:X} in the image'.format(len(image) - size, size))
	return image[:size]


def bootstrap (kernel: Kernel, initial_reply=None, prefix=b'') -> str | None:
	'''
	The kernel up and answering: started through the boot ROM, or one a previous run left
	running.

	:return: the CPU reported by the boot ROM, or None if no identifier was received
	'''
	if prefix:
		kernel.log('[*] Boot ROM synchronized by the adapter at {} baud'.format(kernel.baudrate))
		_upload_kernel(kernel, prefix)
		return None
	link = kernel.link
	# a kernel finishing a block, or the adapter switching to K-line. Whatever it is,
	# the boot ROM has to get 0x00 first: it measures the baudrate on it
	junk = link.drain(quiet=0.02 if link._serial else 0.3) if initial_reply is None else b''
	if junk:
		kernel.log('[*] Ignoring {} byte(s) on the line'.format(len(junk)))

	# to a kernel it's a no-op command, or the last byte of one it was waiting for
	if initial_reply is None:
		link.send(b'\x00')
		reply = link.read(1, 1.0)
	else:
		reply = initial_reply
	if not reply:
		kernel.log('[*] No answer, checking for a running kernel')
		return _find_kernel(kernel)
	if link.drain(quiet=0.02 if link._serial else 0.2):
		kernel.log('[*] More than the boot ROM would say, looking for a kernel left running')
		return _find_kernel(kernel)

	if reply[0] in (ACK, DONE, VERIFY_FAILED):
		if not kernel.test_comm():
			return _find_kernel(kernel)
		kernel.log('[*] Kernel already running')
		return None

	cpu = CPU_IDS.get(reply[0])
	if cpu is None:
		kernel.log('[!] Unknown CPU ID 0x{:02X}, carrying on'.format(reply[0]))
		cpu = 'unknown (0x{:02X})'.format(reply[0])
	else:
		kernel.log('[*] Boot ROM answered: {} (0x{:02X})'.format(cpu, reply[0]))

	_upload_kernel(kernel)
	return cpu


def _upload_kernel(kernel: Kernel, prefix=b'') -> None:
	'''Send the complete ROM loader, accounting for any adapter-supplied prefix.'''
	link = kernel.link
	loader = load_asset(BOOTSTRAP_ASSET)
	code = load_asset(KERNEL_ASSET)
	if len(loader) != BOOTSTRAP_SIZE or not code or len(code) % 2 or len(code) > MAX_KERNEL_SIZE:
		raise KernelError('Broken install: bootstrap must be {} bytes; kernel must be nonempty, word-aligned and at most {} bytes'.format(
			BOOTSTRAP_SIZE, MAX_KERNEL_SIZE))
	if not loader.startswith(prefix):
		raise KernelError('Unsupported adapter bootstrap prefix')

	kernel.log('[*] Sending the bootstrap loader')
	link.send(loader[len(prefix):])
	_expect_started(link, LOADER_STARTED, 'bootstrap loader')
	kernel.log('[*] Sending the kernel')
	link.send(code)
	_expect_started(link, KERNEL_STARTED, 'kernel')
	if not kernel.test_comm():
		raise KernelError('The kernel started but doesn\'t answer')
	kernel.log('[+] Kernel running')


def _expect_started (link: KernelLink, code: int, what: str) -> None:
	reply = link.read(1, 1.0)
	if reply != bytes([code]):
		raise KernelError('The {} didn\'t start ({} instead of {:02x})'.format(what, reply.hex() or 'no answer', code))


def _find_kernel (kernel: Kernel) -> None:
	if not kernel.resync(timeout=2.0):
		raise KernelError('No answer at {} baud. Switch the ECU off, then on in boot mode (BSL pin), and try again. '
			'A kernel left running only answers at the baudrate it was started at'.format(kernel.baudrate))
	kernel.log('[*] Kernel already running')
	return None


def configure (kernel: Kernel, internal_rom: bool = False) -> None:
	'''
	The bus the way the firmware would set it up: the flash on CS0, its write strobe on
	CS1. Or the internal ROM mapped in instead
	'''
	# BSL can read beyond the programming buffer, but each reply must still fit
	# the channel's receive limit (including during driver and codec readback).
	kernel.block_size = min(read_block_size(kernel.baudrate, BSL_READ_BLOCK_SIZE),
		getattr(kernel.link.channel, 'max_read_size', BSL_READ_BLOCK_SIZE))
	if internal_rom:
		registers = (('SYSCON', SYSCON, SYSCON_INTERNAL_ROM),)
	else:
		registers = (
			('SYSCON', SYSCON, SYSCON_EXTERNAL),
			('BUSCON0', BUSCON0, BUSCON0_FLASH),
			('ADDRSEL1', ADDRSEL1, ADDRSEL1_FLASH),
			('BUSCON1', BUSCON1, BUSCON1_FLASH),
		)
	for name, address, value in registers:
		# some bits read back different, what matters is that the flash answers
		kernel.write_word(address, value, verify=False)
		readback = kernel.read_word(address)
		if readback != value:
			kernel.log('[!] {} reads 0x{:04X} after writing 0x{:04X}'.format(name, readback, value))


def load_flash (kernel: Kernel, driver: str = 'auto') -> Flash:
	'''
	Identify the flash wiring with a small RAM probe, then upload the selected driver.
	'''
	configure(kernel)
	if driver != 'auto':
		flash = CompressedFlash(kernel, DRIVERS[driver], layout=BSL_LAYOUT)
		flash.upload()
		flash.identify()
		return flash

	kernel.log('[*] Detecting the flash data-line wiring')
	probe = load_asset('assets/flash_probe.bin')
	kernel.write_memory(DRIVER_ADDRESS, probe)
	if kernel.read_memory(DRIVER_ADDRESS, len(probe)) != probe:
		raise KernelError('The flash identification probe reads back different')
	tried = []
	for candidate in (DRIVER_V6, DRIVER_I4):
		# Keep the existing safe order. The straight sequence cannot program
		# or erase a chip with crossed data lines.
		registers = kernel.call(DRIVER_ADDRESS, [int(candidate.crossed)] + [0] * 7)
		ids = tuple(candidate.uncross(word) & 0xFF for word in registers[:2])
		if ids in CHIPS:
			kernel.log('[*] Selected the {} flash driver'.format(candidate.name))
			flash = CompressedFlash(kernel, candidate, layout=BSL_LAYOUT)
			flash.upload()
			flash.identify(ids=ids)
			return flash
		found = '0x{:02X}/0x{:02X}'.format(*ids)
		tried.append('{}: {}'.format(candidate.name, found))
	raise KernelError('No flash driver gets known chip IDs ({}). Not a SIMK4x, or the flash doesn\'t answer'.format(', '.join(tried)))


# -- jobs -------------------------------------------------------------------

def log_cpu (kernel: Kernel, cpu: str | None) -> None:
	if cpu is None:
		chip_id = kernel.read_word(IDCHIP)
		cpu = ('Infineon C167CS' if chip_id >> 8 == 0x0C
			else 'C167 family (boot-ROM identifier unavailable)')
	elif cpu == CPU_IDS[0xD5]:
		cpu = 'Infineon C167CS'
	kernel.log('[*] CPU: {}'.format(cpu))


def hwinfo (kernel: Kernel, driver: str) -> None:
	flash = load_flash(kernel, driver)
	ident = calibration_identification(lambda offset, size: kernel.read_memory(FLASH_READ_BASE + offset, size), flash.chip.size)
	kernel.log('[*] Calibration identification: {}'.format(ident))


def read (kernel: Kernel, output_filename: str, driver: str) -> None:
	flash = load_flash(kernel, driver)
	read_flash(flash, output_filename)


def read_internal_rom (kernel: Kernel, output_filename: str, size: int) -> None:
	configure(kernel, internal_rom=True)
	codec = RamCodec(kernel, BSL_LAYOUT)
	codec.upload()
	progress = Progress(kernel.progress_callback, size, 'Reading the internal ROM')
	started_at = time.monotonic()
	try:
		data = codec.read_memory(INTERNAL_ROM, size, progress)
	finally:
		progress.finish()
	save(output_filename, data, kernel.log_callback, started_at=started_at)


def prepare_programming (flash: Flash) -> None:
	'''Qualify the C167's 2 KiB XRAM staging area before any erase at high serial speeds.'''
	kernel = flash.kernel
	if isinstance(flash, CompressedFlash) and flash.codec.entries:
		return  # Keep the qualified codec workspace clear of raw 2 KiB staging.
	if not kernel.link._serial or kernel.baudrate <= FAST_PROGRAM_THRESHOLD:
		return
	probe = bytes(range(256)) * (FAST_PROGRAM_BLOCK // 256)
	kernel.write_memory(FAST_PROGRAM_BUFFER, probe)
	if kernel.read_memory(FAST_PROGRAM_BUFFER, FAST_PROGRAM_BLOCK) != probe:
		raise KernelError('BSL XRAM staging verification failed; flash has not been erased')
	flash.buffer_address = FAST_PROGRAM_BUFFER
	flash.program_block_size = FAST_PROGRAM_BLOCK


def write (kernel: Kernel, image: bytes, backup_filename: str, confirm, driver: str,
           skip_verify: bool = False, skip_backup: bool = False, force: bool = False) -> None:
	flash = load_flash(kernel, driver)
	flash.check_writable()
	prepare_programming(flash)
	write_flash(flash, fit_image(flash, image), backup_filename, confirm,
		skip_verify=skip_verify, skip_backup=skip_backup, force=force)


def cli_confirm (message: str) -> bool:
	return input('[?] {} [y/N] '.format(message)).strip().lower() in ('y', 'yes')


def bsl_handler (channel, mode: str, image_filename: str | None = None, output_filename: str | None = None,
                 driver: str = 'auto', rom_size: int = INTERNAL_ROM_SIZE, confirm=cli_confirm,
                 skip_verify: bool = False, log_callback=None, progress_callback=None,
                 skip_backup: bool = False, force: bool = False, auto_baudrate: bool = False) -> bool:
	'''
	Run `mode` (MODES) over BSL on an open K-line channel at the boot ROM's baudrate.

	:return: whether it went through
	'''
	if mode not in MODES:
		log('[!] Unknown BSL mode {}, one of {}'.format(mode, ', '.join(MODES)), log_callback)
		return False
	if driver not in DRIVER_CHOICES:
		log('[!] Unknown flash driver {}, one of {}'.format(driver, ', '.join(DRIVER_CHOICES)), log_callback)
		return False
	if not 0 < rom_size <= 0x100000:
		log('[!] Internal ROM size 0x{:X} makes no sense'.format(rom_size), log_callback)
		return False

	image = None
	if mode == 'write':
		if not image_filename:
			log('[!] BSL write needs the image to write', log_callback)
			return False
		try:
			image = load_image(image_filename)
		except (KernelError, OSError) as e:
			log('[!] {}'.format(e), log_callback)
			return False
		log('[*] Image {}: {} bytes, {}'.format(image_filename, len(image), identification(image)), log_callback)

	previous = enter(channel, log_callback)
	try:
		link = KernelLink(channel)
		kernel = Kernel(link, log_callback=log_callback, progress_callback=progress_callback)
		log('[*] Trying to start BSL with automatic baudrate discovery' if auto_baudrate else
			'[*] BSL at {} baud: switch the ECU on in boot mode first'.format(kernel.baudrate), log_callback)
		try:
			requested_rate = channel.get_baudrate()
			if auto_baudrate or callable(getattr(channel, 'prepare_bootstrap', None)):
				from .loader_baudrate import locate_loader, discover_loader_baudrate
				kernel, reply = locate_loader(channel, log_callback, allow_bootstrap=True)
				kernel.progress_callback = progress_callback
				cpu = bootstrap(kernel, reply, getattr(kernel, 'bootstrap_prefix', b'')) if reply is not None else None
				clock_callback = lambda: log_cpu(kernel, cpu)
				if auto_baudrate:
					discover_loader_baudrate(kernel, clock_callback=clock_callback)
				elif channel.get_baudrate() != requested_rate:
					selected = discover_loader_baudrate(kernel, candidates=(requested_rate,), clock_callback=clock_callback)
					expected = round(kernel.uart_clock / max(1, round(kernel.uart_clock / requested_rate)))
					if selected != expected:
						raise KernelError('The requested transfer rate failed qualification; kernel remains at {} baud'.format(selected))
				else:
					log_cpu(kernel, cpu)
			else:
				cpu = bootstrap(kernel)
				log_cpu(kernel, cpu)
		except KernelError as e:
			log('[!] {}'.format(e), log_callback)
			return False

		stamp = time.strftime('%Y%m%d_%H%M%S')
		if mode == 'hwinfo':
			job = lambda kernel: hwinfo(kernel, driver)
		elif mode == 'read':
			job = lambda kernel: read(kernel, output_filename or 'bsl_read_{}.bin'.format(stamp), driver)
		elif mode == 'readint':
			job = lambda kernel: read_internal_rom(kernel, output_filename or 'bsl_irom_{}.bin'.format(stamp), rom_size)
		else:
			job = lambda kernel: write(kernel, image, output_filename or 'bsl_backup_{}.bin'.format(stamp),
				confirm or (lambda message: False), driver,
				skip_verify=skip_verify, skip_backup=skip_backup, force=force)

		hint = ('the same BSL command with --bsl-baudrate {}'.format(kernel.baudrate)
			if auto_baudrate else ATTACH_HINT)
		finished = run_session(kernel, job, reset_when_done=False, attach_hint=hint)
		if finished and auto_baudrate and channel.get_baudrate() != 57600:
			from .loader_baudrate import restore_loader_baudrate
			restore_loader_baudrate(kernel)
		if finished:
			log('[*] Done!', log_callback)
		return finished
	finally:
		try:
			channel.set_timing(previous)
		except Exception:
			pass
