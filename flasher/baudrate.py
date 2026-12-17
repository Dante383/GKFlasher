"""Read-only SIMK K-Line baud discovery, independent of firmware identifiers."""
from gkbus.protocol import kwp2000

from ecu_definitions import BAUDRATES, BAUDRATE_ALTERNATIVES, FAST_KWP_BAUDRATES
from .ecu import DesiredBaudrate, enable_security_access
from .memory import FAST_KWP_ADDRESS, FAST_KWP_MARKER

RESPONSE_TIMEOUT = 0.08
RESTORE_TIMEOUT = 1.0


def _discover_baudrate(ecu, log, programming=False):
    """Check candidates from fastest to slowest; retain only a matching read."""
    bus = ecu.bus
    channel = bus.transport.channel
    response_timeout = getattr(channel, 'discovery_response_timeout', RESPONSE_TIMEOUT)
    session = kwp2000.enums.DiagnosticSession.FLASH_REPROGRAMMING
    startup = DesiredBaudrate(None, 10400)
    startup_rate = startup.baudrate
    if channel.get_baudrate() != startup.baudrate:
        raise ValueError('Automatic baud discovery requires a 10400-baud session')
    address = ecu.get_region('calibration').read.address + 0x10
    confirmed_rate = startup.baudrate

    def execute(command, timeout=response_timeout, retries=0):
        # Repeat samples only. A session request can change the UART even when
        # its reply is lost, so it must not be replayed at the previous rate.
        return bus.execute(command, retries=retries, timeout=timeout)

    def read_sample():
        nonlocal confirmed_rate
        command = kwp2000.commands.ReadMemoryByAddress(address, 8)
        try:
            response = execute(command, retries=1)
        except kwp2000.Kwp2000NegativeResponseException as exc:
            # A valid refusal also establishes which UART rate answered.
            confirmed_rate = channel.get_baudrate()
            if exc.status.identifier != 0x33:
                raise
            # A session change can revoke access. Discovery must not wait out a
            # security delay; normal connection setup retains its usual policy.
            enable_security_access(bus, timeout=0)
            response = execute(command, retries=1)
        confirmed_rate = channel.get_baudrate()
        data = bytes(response.get_data())
        if len(data) != 8:
            raise ValueError('Incomplete baud discovery read')
        return data

    def restore_startup(rates):
        # Recover without a new fast init or waiting for session expiry.
        last_error = None
        # The ECU may have switched despite a lost session reply. Include the
        # candidate rates as well as the last confirmed and startup rates.
        for rate in dict.fromkeys((*rates, confirmed_rate, startup_rate)):
            try:
                channel.set_baudrate(rate)
                channel.reset_buffers()
                execute(kwp2000.commands.StartDiagnosticSession(
                    kwp2000.enums.DiagnosticSession.DEFAULT), timeout=RESTORE_TIMEOUT)
                channel.set_baudrate(startup_rate)
                channel.reset_buffers()
                execute(kwp2000.commands.StartDiagnosticSession(session))
                if read_sample() != baseline:
                    raise RuntimeError('Startup sample differs after baud discovery')
                return
            except IOError as exc:
                last_error = exc
                channel.reset_buffers()
        raise RuntimeError('Could not restore startup communication after baud discovery') from last_error

    log('[*] Discovering K-Line baudrate')
    try:
        baseline = read_sample()
    except kwp2000.Kwp2000NegativeResponseException as exc:
        # Recovery/identification operations may lack readable calibration data.
        # Leave them at their known startup speed; never guess a faster rate.
        log('[!] Baud discovery unavailable: {}. Keeping 10400 baud.'.format(exc))
        return startup

    max_baudrate = getattr(channel, 'max_discovery_baudrate', None)
    if programming:
        write_limit = getattr(channel, 'max_unpaced_write_baudrate', None)
        if write_limit is not None:
            # A lower UART rate can transfer bulk data faster when the adapter
            # would otherwise insert a whole millisecond between payload bytes.
            max_baudrate = min(max_baudrate or write_limit, write_limit)
    candidates = [
        (selector, (rate, *BAUDRATE_ALTERNATIVES.get(selector, ())))
        for selector, rate in sorted(BAUDRATES.items(), reverse=True)
        if rate > startup.baudrate and (max_baudrate is None or rate <= max_baudrate)
    ]
    # Stock custom-rate parsers can accept selector 6 but apply another rate.
    # Only try it when the firmware advertises the corrected high-speed handler.
    try:
        marker = execute(kwp2000.commands.ReadMemoryByAddress(
            FAST_KWP_ADDRESS, len(FAST_KWP_MARKER))).get_data()
        if bytes(marker) == FAST_KWP_MARKER:
            rates = dict.fromkeys(min(rate, max_baudrate or rate) for rate in FAST_KWP_BAUDRATES)
            candidates[:0] = [(0x06, (rate,)) for rate in rates if rate > max(BAUDRATES.values())]
    except (IOError, kwp2000.Kwp2000NegativeResponseException):
        pass
    check_echo = getattr(channel, 'check_baudrate_echo', None)
    if check_echo is not None:
        probe = kwp2000.commands.TesterPresent(kwp2000.enums.ResponseType.NOT_REQUIRED)
        frame = bus.transport.build_payload(bytes([probe.get_service_identifier()]) + probe.get_data())
    for selector, rates in candidates:
        if check_echo is not None:
            # Check the cable before handing the ECU a rate it cannot transmit.
            # TesterPresent needs no reply; the subsequent read still qualifies
            # the ECU's response and data at the selected rate.
            rates = tuple(rate for rate in rates if check_echo(rate, frame))
            if not rates:
                continue
        try:
            requested = DesiredBaudrate(selector, rates[0])
            try:
                execute(requested.session_command(session))
            except kwp2000.Kwp2000NegativeResponseException:
                # A rejection leaves the ECU at its known startup rate.
                continue
            for rate in rates:
                channel.set_baudrate(rate)
                channel.reset_buffers()
                try:
                    sample = read_sample()
                except IOError:
                    continue
                if sample != baseline:
                    raise ValueError('Calibration differs at candidate baudrate')
                log('[*] Automatically selected {} baud'.format(rate))
                # Retain the rate actually proven on the wire, including when a
                # preset's nominal rate differs from its physical UART divider.
                return DesiredBaudrate(selector, rate)
        except (IOError, ValueError):
            pass
        restore_startup(rates)
    log('[*] Automatically selected 10400 baud')
    return startup


def discover_baudrate(ecu, log=print, programming=False):
    """Try candidates with short response waits; resume keepalive only on a proven link."""
    bus = ecu.bus
    original_timeout = bus.transport.timeout
    thread = getattr(bus, '_keepalive_thread', None)
    restart_keepalive = thread is not None and thread.is_alive()
    bus._stop_keepalive()
    try:
        bus.transport.set_timeout(RESPONSE_TIMEOUT)
        selected = _discover_baudrate(ecu, log, programming=programming)
    finally:
        bus.transport.set_timeout(original_timeout)
    if restart_keepalive:
        bus._start_keepalive()
    return selected
