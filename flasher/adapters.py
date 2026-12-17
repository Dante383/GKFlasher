"""Adapter-setting prompts shared by the CLI and GUI."""

import os
import sys

from gkbus.device import SerialKLineDevice
from gkbus.device.serial.ftdi_settings import (
	elevate_latency_timer, get_latency_timer, set_latency_timer,
)
from gkbus.exceptions import DeviceException


def recommend_adapter_timing(device, confirm=None, log_callback=print):
	"""Offer the FTDI latency setting without making it a connection requirement."""
	if not isinstance(device, SerialKLineDevice):
		return
	latency = get_latency_timer(device.port)
	if latency is None or latency <= 1:
		return
	message = (
		'We strongly recommend reducing the FTDI latency timer on {} from {} ms to 1 ms '
		'to improve performance.\n\nAllow GKFlasher to change this setting? '
		'Windows may ask for administrator permission for this setting only.'
	).format(device.port, latency)
	if confirm is None:
		if not sys.stdin.isatty():
			log_callback('[!] FTDI latency timer is {} ms; 1 ms is recommended for better performance.'.format(latency))
			return
		confirm = lambda text: input('[?] {} [y/N]: '.format(text)).strip().lower() in ('y', 'yes')
	try:
		accepted = confirm(message)
	except EOFError:
		return
	if not accepted:
		return
	try:
		if not set_latency_timer(device.port, 1):
			if os.name != 'nt':
				raise DeviceException('Could not change the FTDI latency timer')
			elevate_latency_timer(device.port)
		if get_latency_timer(device.port) != 1:
			raise DeviceException('Could not confirm that the FTDI latency timer was saved as 1 ms')
	except DeviceException as exc:
		log_callback('[!] {}. Continuing with the existing adapter settings.'.format(exc))
	else:
		log_callback('[*] FTDI latency timer saved as 1 ms')


