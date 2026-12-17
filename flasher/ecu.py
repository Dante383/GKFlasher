import logging
import time
from typing import Self
from gkbus.protocol import kwp2000
from gkbus.channel import KLineChannel
from gkbus.device import SerialKLineChannel
from gkbus.exceptions import ChannelException, TimeoutException
from ecu_definitions import ECU_IDENTIFICATION_TABLE, IOIdentifier, AccessLevel, ADAPTIVE_VALUE_OPTIONS
from dataclasses import dataclass, replace

logger = logging.getLogger(__name__)

kwp_ecu_identification_parameters = [
	{'value': 0x86, 'name': 'DCS ECU Identification'},
	{'value': 0x87, 'name': 'DCX/MMC ECU Identification'},
	{'value': 0x88, 'name': 'VIN (original)'},
	{'value': 0x89, 'name': 'Diagnostic Variant Code'},
	{'value': 0x90, 'name': 'VIN (current)'},
	{'value': 0x96, 'name': 'Calibration identification'},
	{'value': 0x97, 'name': 'Calibration Verification Number'},
	{'value': 0x9A, 'name': 'ECU Code Fingerprint'},
	{'value': 0x9B, 'name': 'ECU Data Fingerprint'},
	{'value': 0x9C, 'name': 'ECU Code Software Identification'},
	{'value': 0x9D, 'name': 'ECU Data Software Identification'},
	{'value': 0x9E, 'name': 'ECU Boot Software Identification'},
	{'value': 0x9F, 'name': 'ECU Boot Fingerprint'},
	{'value': 0x8A, 'name': 'System supplier specific'},
	{'value': 0x8B, 'name': 'System supplier specific'},
	{'value': 0x8C, 'name': 'Bootloader version'},
	{'value': 0x8D, 'name': 'Program code version'},
	{'value': 0x8E, 'name': 'Calibration version'},
	{'value': 0x8F, 'name': 'System supplier specific'},
]

def fetch_ecu_identification (bus):
	values = {}
	for parameter in kwp_ecu_identification_parameters:
		try:
			value = bus.execute(kwp2000.commands.ReadEcuIdentification(parameter['value'])).get_data()
		except kwp2000.Kwp2000NegativeResponseException:
			continue
		values[parameter['value']] = {'name': parameter['name'], 'value': value[1:]}
	return values

def calculate_key (concat11_seed):
    key = 0x9360
    
    for index in range(0x24):
        key = key * 2 ^ concat11_seed
        
    return key & 0xFFFF

# this stays for now instead of the method built in the ECU class
# @todo - after moving ecu definitions to classes, either start 
# with an empty ECU object that'll implement security access (and then fill the object upon identification),
# or better, come up with an identification way that doesn't require memory reading access
def request_security_seed (bus: kwp2000.Kwp2000Protocol, access_level: int = 1, timeout: float = 30.0):
	'''Wait for an ECU-required security delay; propagate every other refusal.'''
	deadline = time.perf_counter() + timeout
	waiting = False
	while True:
		try:
			return bus.execute(kwp2000.commands.SecurityAccess().request_seed(access_level=access_level)).get_data()[1:]
		except kwp2000.Kwp2000NegativeResponseException as exc:
			if exc.status.identifier != 0x37 or time.perf_counter() >= deadline:
				raise
			if not waiting:
				logger.info('ECU security delay active; waiting for permission to request a seed')
				waiting = True
			time.sleep(0.5)

def enable_security_access (bus: kwp2000.Kwp2000Protocol, timeout: float = 30.0):
	seed = request_security_seed(bus, timeout=timeout)

	if (sum(seed) == 0):
		logging.info('ECU returned seed=0. Either it\'s unlocked, or previous diagnostics session was still active')
		return

	key = calculate_key(int.from_bytes(seed, 'big')).to_bytes(2, 'big')

	bus.execute(kwp2000.commands.SecurityAccess().send_key(key))

# the SIMK43 advertises p3min=0 in the flash session but drops requests that arrive too soon
# after its response (measured on a bench: 7 ms fails, 10 ms works), so keep a margin floor.
# 10 ms passed repeated full reads; keep this floor above the unreliable 7 ms case.
KWP_RESPONSE_TIMEOUT = 2.0
# Session entry should answer promptly; long erase/verify waits keep the normal timeout.
KWP_STARTUP_TIMEOUT = 0.5
P3_MIN_FLOOR_MS = 10.0

def configure_kline(channel, p4_min: float = 0.001) -> None:
	"""Set request pacing; serial channels also check echoes and bound byte gaps."""
	if isinstance(channel, KLineChannel):
		timing = replace(channel.get_timing(), p4_min=p4_min)
		if isinstance(channel, SerialKLineChannel):
			timing = replace(timing, p4_max=18.0 if p4_min > 0 else None)
		channel.default_timing = timing
		channel.set_timing(timing)


def negotiate_timing (bus: kwp2000.Kwp2000Protocol) -> bool:
	'''
	Switch the ECU to the fastest timing it allows and shorten the host's pause before each
	request to match - that's what speeds bulk reads up. Lasts until the next
	StartDiagnosticSession: the ECU and gkbus both go back to default timing then, so call this
	again after returning to the flash session. Flash session only - in the default session
	the SIMK43 offers different limits, and using them broke communication on the bench

	:return: False if the ECU doesn't support it, timing stays at the defaults
	'''
	try:
		limits = bus.execute(
			kwp2000.commands.AccessTimingParameters().read_limits_of_possible_timing_parameters()
		).get_data()[1:]
		if len(limits) != 5:
			return False
		bus.execute(
			kwp2000.commands.AccessTimingParameters().set_timing_parameters_to_given_values(*limits)
		)
	except kwp2000.Kwp2000NegativeResponseException:
		return False

	channel = getattr(bus.transport, 'channel', None)
	if isinstance(channel, KLineChannel):
		# p2min p2max >p3min< p3max p4min, 0.5 ms per bit: the flash session's default p3min
		# of 0x6e is the 55 ms the SIMK43 was measured to need
		ecu_p3min = limits[2] / 2
		adapter_floor = getattr(channel, 'p3_min_floor_ms', P3_MIN_FLOOR_MS)
		channel.set_timing(replace(channel.get_timing(), p3_min=max(ecu_p3min, adapter_floor)))
	return True

def release_timing (bus: kwp2000.Kwp2000Protocol) -> None:
	'''
	Undo negotiate_timing before letting go of the ECU. Negotiating also raises P3max - how long
	the session outlives the last request - from 5 s to ~63 s, and a session left at a higher
	baudrate ignores the next 10400 baud init that long (each try restarts the countdown).
	Does nothing unless timing was negotiated, errors are ignored. Never call it while MTOS code
	is running - it would take the request for its own input
	'''
	channel = getattr(bus.transport, 'channel', None)
	if not isinstance(channel, KLineChannel) or channel.get_timing() == channel.default_timing:
		return
	timeout = bus.transport.get_timeout()
	bus.transport.set_timeout(1)
	try:
		bus.execute(kwp2000.commands.AccessTimingParameters().set_timing_parameters_to_default_values())
	except (IOError, kwp2000.Kwp2000Exception):
		pass
	finally:
		bus.transport.set_timeout(timeout)


def end_diagnostic_session(bus: kwp2000.Kwp2000Protocol) -> bool:
	"""Release normal diagnostics so the other interface can connect immediately.

	Only call while KWP owns the ECU, never against a running OpenGK kernel.
	CAN uses the default session; StopCommunication is absent on some SIMK CAN paths.
	"""
	if not bus.transport.is_open():
		return True
	bus._stop_keepalive()
	timeout = bus.transport.get_timeout()
	bus.transport.set_timeout(1)
	try:
		release_timing(bus)
		bus.execute(kwp2000.commands.StartDiagnosticSession(kwp2000.enums.DiagnosticSession.DEFAULT))
		channel = bus.transport.channel
		if isinstance(channel, KLineChannel):
			channel.set_baudrate(10400)
			try:
				bus.execute(kwp2000.commands.StopCommunication())
			except kwp2000.Kwp2000NegativeResponseException:
				# Returning to the default session still restores the normal timeout.
				logger.debug('StopCommunication is not supported by this ECU')
		return True
	except (IOError, kwp2000.Kwp2000Exception, AttributeError) as exc:
		logger.warning('Could not end diagnostic communication: %s', str(exc) or type(exc).__name__)
		return False
	finally:
		bus.transport.set_timeout(timeout)


@dataclass
class DesiredBaudrate:
	'''
	Index is the value sent with StartDiagnosticSession, baudrate is the serial interface baudrate
	'''
	index: int | None
	baudrate: int | None

	def session_command (self, session_type: kwp2000.enums.DiagnosticSession) -> kwp2000.commands.StartDiagnosticSession:
		'''Build a session request, including the three-byte rate for selector 0x06.'''
		command = kwp2000.commands.StartDiagnosticSession(session_type, self.index)
		if self.index == 0x06:
			command.append_data(self.baudrate.to_bytes(3, 'big'))
		return command


def start_flash_session(bus, desired_baudrate: DesiredBaudrate) -> None:
	"""Enter the flash session before enabling paced bulk transfers.

	A lost baud-change reply may mean the ECU already switched rates. Retry that
	request at the selected rate, rather than replaying it at the startup rate.
	"""
	channel = bus.transport.channel
	maximum = getattr(channel, 'max_baudrate', None)
	if maximum and desired_baudrate.baudrate and desired_baudrate.baudrate > maximum:
		raise ValueError('The selected interface supports at most {} baud'.format(maximum))
	timing = channel.default_timing if isinstance(channel, SerialKLineChannel) else None
	if timing is not None:
		channel.default_timing = replace(timing, p4_min=0, p4_max=None, p4_prefix=None)
		channel.reset_timing()
	command = desired_baudrate.session_command(kwp2000.enums.DiagnosticSession.FLASH_REPROGRAMMING)
	try:
		try:
			bus.execute(command, timeout=KWP_STARTUP_TIMEOUT)
		except ChannelException as exc:
			if desired_baudrate.index is not None:
				if not isinstance(exc, TimeoutException):
					raise
				channel.set_baudrate(desired_baudrate.baudrate)
			elif timing is not None and not isinstance(exc, TimeoutException):
				# A damaged startup frame needs a fresh wake-up. This recovery is
				# only for session entry, never programming commands.
				logger.info('Repeating K-Line initialization after a startup error')
				bus._stop_keepalive()
				time.sleep(0.3)
				bus.init(kwp2000.commands.StartCommunication(),
					keepalive_command=bus.keepalive_command,
					keepalive_delay=bus.keepalive_delay)
			if isinstance(channel, KLineChannel):
				channel.reset_buffers()
			bus.execute(command, timeout=KWP_STARTUP_TIMEOUT)
		if desired_baudrate.index is not None:
			channel.set_baudrate(desired_baudrate.baudrate)
	finally:
		if timing is not None:
			channel.default_timing = timing
			channel.reset_timing()


@dataclass
class RegionOffsets:
	address: int
	size: int

@dataclass
class Region:
	read: RegionOffsets
	write: RegionOffsets

class ECU:
	# static vars block, probably should be uppercase'd
	name: str
	eeprom_size_bytes: int
	bin_offset: int
	regions: dict

	bus: kwp2000.Kwp2000Protocol
	desired_baudrate: DesiredBaudrate
	diagnostic_session_type: kwp2000.enums.DiagnosticSession 
	access_level: AccessLevel

	def __init__ (self, 
		name: str, 
		eeprom_size_bytes: int,
		bin_offset: int,
		regions: dict
		):
		self.name = name
		self.eeprom_size_bytes = eeprom_size_bytes
		self.bin_offset = bin_offset
		self.regions = regions
		self.desired_baudrate = DesiredBaudrate(index=None, baudrate=10400)

	def get_name (self) -> str:
		return self.name 

	def get_eeprom_size_bytes (self) -> int:
		return self.eeprom_size_bytes

	def get_region (self, name: str) -> Region:
		return Region(
			read=RegionOffsets(
				**self.regions[name]['read']
			),
			write=RegionOffsets(
				**self.regions[name]['write']
			)
		)

	def set_bus (self, bus: kwp2000.Kwp2000Protocol) -> Self:
		self.bus = bus
		return self

	def get_desired_baudrate (self) -> DesiredBaudrate:
		return self.desired_baudrate

	def set_desired_baudrate (self, desired_baudrate: DesiredBaudrate) -> Self:
		'''
		This only sets an attribute, it does not change the currently active baudrate
		'''
		self.desired_baudrate = desired_baudrate
		return self

	def get_diagnostic_session_type (self) -> kwp2000.enums.DiagnosticSession:
		return self.diagnostic_session_type

	def set_diagnostic_session_type (self, diagnostic_session_type: kwp2000.enums.DiagnosticSession) -> Self:
		'''
		This only sets an attribute, it does not change the currently active diagnostic session
		'''
		self.diagnostic_session_type = diagnostic_session_type
		return self

	def calculate_bin_offset (self, offset: int) -> int:
		return offset + self.bin_offset

	def calculate_memory_write_offset (self, offset: int) -> int:
		# @todo: find out why this byte shift is needed
		# this happens only for the calibration zone
		return (0x80000 << 4) + offset

	def _security_access_hyundai (self) -> None:
		seed = request_security_seed(self.bus)

		if (sum(seed) == 0):
			logging.info('ECU returned seed=0. Either it\'s unlocked, or previous diagnostics session was still active')
			return

		key = calculate_key(int.from_bytes(seed, 'big')).to_bytes(2, 'big')

		self.bus.execute(kwp2000.commands.SecurityAccess().send_key(key))

	def _security_access_siemens (self) -> bool:
		logger.info('Attempting privilege escalation via the IOCLID')
		
		self.bus.execute(self.desired_baudrate.session_command(kwp2000.enums.DiagnosticSession.DEFAULT))
		
		try:
			self.bus.execute(
				kwp2000.commands.InputOutputControlByLocalIdentifier(
					IOIdentifier._OPENGK_PATCH_PRIVILEGE_ESCALATION.value, 
					kwp2000.enums.InputOutputControlParameter.LONG_TERM_ADJUSTMENT
				)
			)
			return True
		except kwp2000.Kwp2000NegativeResponseException as e:
			if e.status == kwp2000.Kwp2000NegativeStatusIdentifierEnum.REQUEST_OUT_OF_RANGE:
				logger.debug('Privilege escalation: Received 0x31 out of range, pretty standard - patch likely not present')
			logger.error(str(e))
		except TimeoutException:
			logger.error('Received a timeout while trying to escalate privileges. This might indicate that something went wrong with the patch and the ECU is now being restarted by watchdog.')
		finally:
			self._restore_session()

		return False

	def _restore_session (self) -> None:
		'''
		Back to the ECU's own diagnostic session after a detour to the default one. The session
		change dropped the negotiated timing, so negotiate it again to keep bulk reads fast
		'''
		self.bus.execute(self.desired_baudrate.session_command(self.diagnostic_session_type))
		if self.diagnostic_session_type == kwp2000.enums.DiagnosticSession.FLASH_REPROGRAMMING:
			negotiate_timing(self.bus)

	def security_access (self, access_level: AccessLevel = AccessLevel.HYUNDAI_0x1) -> bool:
		if access_level == AccessLevel.HYUNDAI_0x1:
			self._security_access_hyundai()
		elif access_level == AccessLevel.SIEMENS_0xFD:
			if not self._security_access_siemens():
				# Returning to the flash session clears the normal read unlock.
				self._security_access_hyundai()
				return False
		
		self.access_level = access_level
		return True

	def get_calibration (self) -> str:
		calibration = self.read_memory_by_address(offset=self.get_region('calibration').read.address, size=8)
		return ''.join([chr(x) for x in list(calibration)])

	def get_calibration_description (self) -> str:
		description = self.read_memory_by_address(offset=self.get_region('calibration').read.address+0x40, size=8)
		return ''.join([chr(x) for x in list(description)])

	def read_memory_by_address (self, offset: int, size: int, retry_callback=None) -> bytes:
		data = bytes()
		channel = self.bus.transport.channel
		timeout = None
		if isinstance(channel, KLineChannel) and channel.get_timing().p4_max is not None:
			# Include reply wire time at low baudrates as well as ECU processing time.
			wire_time = (size + 6) * 10 / channel.get_baudrate()
			timeout = min(0.25 + 2 * wire_time, self.bus.transport.get_timeout())

		try:
			response = self.bus.execute(
				kwp2000.commands.ReadMemoryByAddress(
					offset=offset, 
					size=size
				), retries=2, timeout=timeout, retry_callback=retry_callback
			)
			data = response.get_data()
			if response.frame.status != 0x63 or len(data) != size:
				raise kwp2000.Kwp2000Exception('Unexpected memory-read response')
		except kwp2000.Kwp2000NegativeResponseException as e:
			if e.status.identifier == kwp2000.Kwp2000NegativeStatusIdentifierEnum.CANT_UPLOAD_FROM_SPECIFIED_ADDRESS.value:
				if size == 1:
					raise
				logger.warning('Can\'t upload from %s! This might be a restricted area or more commonly, offset where eeprom pages switch. I\'m gonna try reading 1 byte at a time for the next 16 bytes', hex(offset))
				try:
					one_at_a_time_amount = min(16, size)
					for x in range(one_at_a_time_amount):
						data += self.read_memory_by_address(offset+x, size=1, retry_callback=retry_callback)
					data += self.read_memory_by_address(offset+one_at_a_time_amount, size=size-one_at_a_time_amount, retry_callback=retry_callback)
				except kwp2000.Kwp2000NegativeResponseException as e:
					raise e
			else:
				raise e
		return data

	def clear_adaptive_values (self, identifier: IOIdentifier = IOIdentifier.ADAPTIVE_VALUES):
		'''Reset the selected adaptive values. The default resets all adaptive values.'''
		if identifier not in (option[0] for option in ADAPTIVE_VALUE_OPTIONS.values()):
			raise ValueError('Invalid adaptive values identifier')
		self.bus.execute(self.desired_baudrate.session_command(kwp2000.enums.DiagnosticSession.DEFAULT))
		self.bus.execute(kwp2000.commands.InputOutputControlByLocalIdentifier(identifier.value, kwp2000.enums.InputOutputControlParameter.RESET_TO_DEFAULT))
		self._restore_session()

	def clear_dtcs (self, group: kwp2000.enums.DtcGroup = kwp2000.enums.DtcGroup.POWERTRAIN) -> None:
		self.bus.execute(self.desired_baudrate.session_command(kwp2000.enums.DiagnosticSession.DEFAULT))
		try:
			self.bus.execute(kwp2000.commands.ClearDiagnosticInformation().set_data(group.value.to_bytes(2, 'big')))
		finally:
			self._restore_session()

	def _reset_version_configuration (self, identifier: IOIdentifier) -> None:
		self.bus.execute(self.desired_baudrate.session_command(kwp2000.enums.DiagnosticSession.DEFAULT))
		try:
			self.bus.execute(kwp2000.commands.InputOutputControlByLocalIdentifier(identifier.value, kwp2000.enums.InputOutputControlParameter.LONG_TERM_ADJUSTMENT, 0x00))
		finally:
			self._restore_session()

	def reset_transmission_configuration (self) -> None:
		self._reset_version_configuration(IOIdentifier.VERSION_CONFIGURATION_AUTOMATIC_TRANSAXLE)

	def reset_tcs_configuration (self) -> None:
		self._reset_version_configuration(IOIdentifier.VERSION_CONFIGURATION_TRACTION_CONTROL_SYSTEM)

class ECUIdentificationException (Exception):
	pass

def identify_ecu_layout(read, size: int) -> ECU:
	"""Resolve an image layout using the signatures in ecu_definitions.py."""
	for identifier in ECU_IDENTIFICATION_TABLE:
		definition = identifier['ecu']
		if definition['eeprom_size_bytes'] != size:
			continue
		offset = identifier.get('image_offset', identifier['offset'] + definition['bin_offset'])
		if offset < 0:
			continue
		if any(read(offset, len(expected)) == expected for expected in identifier['expected']):
			return ECU(**definition)
	raise ECUIdentificationException('BIN identification does not match ecu_definitions.py')


def identify_ecu_image(image: bytes) -> ECU:
	return identify_ecu_layout(lambda offset, size: image[offset:offset + size], len(image))


def calibration_identification(read, size: int, layout: ECU | None = None) -> str:
	"""Format the same eight-byte calibration fields used by ECU diagnostics."""
	try:
		layout = identify_ecu_layout(read, size)
	except ECUIdentificationException:
		if layout is None or layout.get_eeprom_size_bytes() != size:
			return 'unknown'
	start = layout.calculate_bin_offset(layout.get_region('calibration').read.address)
	fields = []
	for offset in (start, start + 0x40):
		data = read(offset, 8)
		fields.append(data.decode('ascii').strip() if len(data) == 8 and all(32 <= byte <= 126 for byte in data) else 'unknown')
	return ', '.join(fields)


def identify_ecu (bus: kwp2000.Kwp2000Protocol) -> ECU:
	# Several layouts share an identification address. Read its longest signature
	# once, then retain the table's matching order and compare each prefix.
	sizes = {}
	for identifier in ECU_IDENTIFICATION_TABLE:
		offset = identifier['offset']
		sizes[offset] = max(sizes.get(offset, 0), *(len(value) for value in identifier['expected']))
	reads = {}
	def read_identifier(offset, size):
		key = (offset, size)
		if key not in reads:
			try:
				data = bus.execute(kwp2000.commands.ReadMemoryByAddress(
					offset=offset, size=size), retries=2).get_data()
				reads[key] = data if len(data) == size else b''
			except kwp2000.Kwp2000NegativeResponseException:
				reads[key] = b''
		return reads[key]

	for ecu_identifier in ECU_IDENTIFICATION_TABLE:
		offset = ecu_identifier['offset']
		result = read_identifier(offset, sizes[offset])
		if not result:
			# Preserve ECUs that permit a short field but deny a wider read.
			result = read_identifier(offset, len(ecu_identifier['expected'][0]))
		if any(result[:len(expected)] == expected for expected in ecu_identifier['expected']):
			ecu = ECU(**ecu_identifier['ecu'])
			ecu.set_bus(bus)
			return ecu
	raise ECUIdentificationException('Failed to identify ECU!')
