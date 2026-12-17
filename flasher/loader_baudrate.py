"""Firmware-independent UART qualification for the shared RAM kernel."""
import struct
import time

from gkbus.exceptions import ChannelNotSupportedException

from .kernel import ACK, C_CALL, C_TEST_COMM, DONE, VERIFY_FAILED, Kernel, KernelLink, KernelError, load_asset

STARTUP_BAUDRATE = 57600
LOADER_BAUDRATES = (750000, 375000, 250000, 187500, 125000, 107143, 83333, 57692, 38462, 19231, 10417)


def _selected(kernel, rate):
    kernel.log('[+] Automatically selected {} baud for the RAM loader'.format(rate))
    callback = getattr(kernel, 'progress_callback', None)
    if callback is not None:
        callback.emit((rate, 0, 'baudrate'))
    return rate


def locate_loader(channel, log_callback=None, allow_bootstrap=False):
    """Identify ROM/kernel at a known entry rate, without blind UART scanning."""
    channel.reset_buffers()
    kernel = Kernel(KernelLink(channel), log_callback=log_callback)
    try:
        kernel.link.send(b'\x00')
    except KernelError:
        if not allow_bootstrap or not callable(getattr(channel, 'prepare_bootstrap', None)):
            raise
    response = kernel.link.read(1, 0.3)
    extra = kernel.link.drain(quiet=0.02)
    if not extra and response in (b'\xA5', b'\xC5', b'\xD5'):
        return kernel, response
    if response and response[0] in (ACK, DONE, VERIFY_FAILED) and kernel.test_comm():
        return kernel, None
    if allow_bootstrap and callable(getattr(channel, 'prepare_bootstrap', None)):
        prefix = channel.prepare_bootstrap()
        kernel = Kernel(KernelLink(channel), log_callback=log_callback)
        if kernel.test_comm():
            return kernel, None
        # The adapter reports startup bytes already delivered to the ROM.
        # TEST_COMM supplies the next byte when no command kernel is running.
        kernel.bootstrap_prefix = prefix + bytes([C_TEST_COMM])
        return kernel, b''
    raise KernelError('No loader at the entry rate; select an existing kernel\'s baudrate explicitly')


def _probe_size(kernel):
    return min(256, getattr(kernel.link.channel, 'max_read_size', 256))


def _clock_samples(kernel):
    # Keep the 16-bit timer sum in range even at slow bootstrap entry rates.
    return min(8, max(1, int(65535 * kernel.link.rate * 16 / (50000000 * 9))))


def _helper(kernel):
    asset = load_asset('assets/baud_probe.bin')
    if len(asset) <= 2:
        raise KernelError('Invalid baud probe asset; rebuild or reinstall GKFlasher')
    entry = struct.unpack_from('<H', asset)[0]
    data = asset[2:]
    if not data or 0xF600 + len(data) > 0xF800 or not 0xF600 <= entry < 0xF600 + len(data):
        raise KernelError('Invalid baud probe asset; rebuild or reinstall GKFlasher')
    # WRITE_BLOCK checks each RAM byte and the transfer checksum. Read the
    # full helper again after handoff, at the qualified transfer rate.
    kernel.write_memory(0xF600, data)
    return data, entry


def _measure_clock(kernel, entry):
    samples = _clock_samples(kernel)
    kernel._command(C_CALL, 'UART clock measurement')
    kernel.link.send(entry.to_bytes(3, 'little') + struct.pack('<8H', 0, samples, 0, 0, 0, 0, 0, 0))
    if kernel.link.read(1, 1) != b'\x55':
        raise KernelError('UART clock measurement did not announce readiness')
    kernel.link.send(bytes(samples))
    result = _reply(kernel)
    if result[7]:
        raise KernelError('Could not measure the RAM-loader clock')
    # T3 measures nine-bit low pulses, excluding inter-byte adapter gaps.
    clock = round(result[0] * 16 * kernel.link.rate / (9 * samples) / 1000000) * 1000000
    if not 8000000 <= clock <= 50000000:
        raise KernelError('Unexpected RAM-loader clock measurement')
    kernel.uart_clock = clock / 32
    kernel.log('[*] RAM-loader clock: {:.1f} MHz'.format(clock / 1000000))


def _start(kernel, rate, baseline, commit):
    # Boot-ROM sessions may use BRS=1; MTOS normally enters with BRS=0.
    # S0BG itself is not a reliable copy of the configured reload.
    clock = kernel.uart_clock
    entry_clock = clock * 2 / 3 if kernel.read_word(0xFFB0) & 0x2000 else clock
    kernel._command(C_CALL, 'UART baud probe')
    registers = [round(clock / rate) - 1, _probe_size(kernel), int(commit), round(entry_clock / baseline) - 1, 0, 0, 0, 0]
    kernel.link.send((0xF600).to_bytes(3, 'little') + struct.pack('<8H', *registers))
    if kernel.link.read(1, 1) != b'\x5A':
        raise KernelError('UART baud probe did not acknowledge the handoff')
    kernel.link.channel.set_baudrate(rate)
    kernel.link.channel.reset_buffers()


def _reply(kernel, data=b''):
    if len(data) < 17:
        data += kernel._expect(17 - len(data), 2, 'UART baud probe')
    if data[-1] != DONE:
        raise KernelError('UART baud probe did not return to the kernel')
    return struct.unpack('<8H', data[:16])


def _finish_trial(kernel):
    # A complete loopback means the UART is already returning to entry speed.
    # Retry only the harmless acknowledgement if the helper is still finishing;
    # never replay a partial reply or a programming command.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        kernel.link.send(b'\xA5')
        data = kernel.link.read(17, 0.2)
        if data:
            return _reply(kernel, data)
    raise KernelError('UART baud probe did not acknowledge restoration')


def restore_loader_baudrate(kernel, rate=STARTUP_BAUDRATE):
    """Leave automatic BSL sessions at their known reconnect rate, without reset."""
    _helper(kernel)
    _start(kernel, rate, kernel.link.channel.get_baudrate(), True)
    if _reply(kernel)[0] or not kernel.test_comm():
        raise KernelError('Could not restore the loader entry baudrate')
    kernel.baudrate = rate
    kernel.block_size = kernel.link.read_block_size


def discover_loader_baudrate(kernel, candidates=None, clock_callback=None):
    """Round-trip data at each trial rate, restoring UART before every verdict.

    Only commit a passed rate; no reset, flash operation or firmware lookup.
    The helper is temporary and precedes flash drivers that reuse internal RAM.
    """
    channel, link = kernel.link.channel, kernel.link
    baseline = channel.get_baudrate()
    helper, clock_entry = _helper(kernel)
    _measure_clock(kernel, clock_entry)
    if clock_callback is not None:
        clock_callback()
    entry_clock = kernel.uart_clock * 2 / 3 if kernel.read_word(0xFFB0) & 0x2000 else kernel.uart_clock
    baseline = round(entry_clock / max(1, round(entry_clock / baseline)))
    pattern = bytes(value ^ 0x55 for value in range(_probe_size(kernel)))
    expected = pattern + bytes([DONE])

    kernel.log('[*] Discovering RAM-loader baudrate')
    maximum = getattr(channel, 'max_loader_baudrate', max(LOADER_BAUDRATES))
    rates = dict.fromkeys(round(kernel.uart_clock / max(1, round(kernel.uart_clock / rate)))
                         for rate in (candidates or LOADER_BAUDRATES) if candidates or rate <= maximum)
    for rate in rates:
        if rate < baseline:
            continue
        # Some pass-thru adapters silently substitute their default rate.
        # Qualify the adapter before asking the ECU to change its UART.
        previous_rate = channel.get_baudrate()
        try:
            channel.set_baudrate(rate)
        except ChannelNotSupportedException:
            continue
        finally:
            channel.set_baudrate(previous_rate)
        _start(kernel, rate, baseline, False)
        started = time.monotonic()
        received = b''
        interrupted = False
        try:
            if link.read(1, 1) != b'\x55':
                raise KernelError('UART baud probe did not announce readiness')
            for _ in range(4):
                link.send(b'\x55\xAA\x00\xDB\x00')
                if link.read(1, 0.5) != bytes([DONE]):
                    raise KernelError('UART baud probe turnaround failed')
            link.send(pattern)
            received = link.read(len(expected), 0.8)
        except (IOError, KernelError):
            pass
        except KeyboardInterrupt:
            interrupted = True
        finally:
            # The trial restores its saved UART independently of host reception.
            if received != expected or interrupted:
                time.sleep(max(0, 3 - (time.monotonic() - started)))
            channel.set_baudrate(baseline)
            channel.reset_buffers()
        result = _finish_trial(kernel)
        if interrupted:
            raise KeyboardInterrupt
        if result[0] or received != expected:
            continue
        _start(kernel, rate, baseline, True)
        if _reply(kernel)[0]:
            raise KernelError('Qualified UART handoff failed')
        kernel.baudrate = rate
        kernel.block_size = link.read_block_size
        if not kernel.test_comm() or kernel.read_memory(0xF600, len(helper)) != helper:
            raise KernelError('Kernel readback failed after UART handoff at {} baud'.format(rate))
        return _selected(kernel, rate)
    return _selected(kernel, baseline)
