"""Read-only SIMK K-Line baud discovery, independent of firmware identifiers."""
from gkbus.protocol import kwp2000

from .ecu import DesiredBaudrate, enable_security_access
from .memory import FAST_KWP_ADDRESS, FAST_KWP_MARKER

RESPONSE_TIMEOUT = 0.08


def _discover_baudrate(ecu, log):
    """Check candidates from fastest to slowest; retain only a matching read."""
    bus = ecu.bus
    channel = bus.transport.channel
    session = kwp2000.enums.DiagnosticSession.FLASH_REPROGRAMMING
    startup = DesiredBaudrate(None, 10400)
    if channel.get_baudrate() != startup.baudrate:
        raise ValueError('Automatic baud discovery requires a 10400-baud session')
    address = ecu.get_region('calibration').read.address + 0x10
    confirmed_rate = startup.baudrate

    def execute(command):
        return bus.execute(command, timeout=RESPONSE_TIMEOUT)

    def read_sample():
        nonlocal confirmed_rate
        command = kwp2000.commands.ReadMemoryByAddress(address, 8)
        try:
            response = execute(command)
        except kwp2000.Kwp2000NegativeResponseException as exc:
            # A valid refusal also establishes which UART rate answered.
            confirmed_rate = channel.get_baudrate()
            if exc.status.identifier != 0x33:
                raise
            # A session change can revoke access. Discovery must not wait out a
            # security delay; normal connection setup retains its usual policy.
            enable_security_access(bus, timeout=0)
            response = execute(command)
        confirmed_rate = channel.get_baudrate()
        data = bytes(response.get_data())
        if len(data) != 8:
            raise ValueError('Incomplete baud discovery read')
        return data

    def restore_startup():
        # Recover from the last rate that actually answered, without a new fast
        # init or waiting for the ECU's inactivity timer.
        channel.set_baudrate(confirmed_rate)
        channel.reset_buffers()
        execute(kwp2000.commands.StartDiagnosticSession(kwp2000.enums.DiagnosticSession.DEFAULT))
        channel.set_baudrate(10400)
        channel.reset_buffers()
        execute(kwp2000.commands.StartDiagnosticSession(session))
        if read_sample() != baseline:
            raise RuntimeError('Could not restore startup communication after baud discovery')

    log('[*] Discovering K-Line baudrate')
    try:
        baseline = read_sample()
    except kwp2000.Kwp2000NegativeResponseException as exc:
        # Recovery/identification operations may lack readable calibration data.
        # Leave them at their known startup speed; never guess a faster rate.
        log('[!] Baud discovery unavailable: {}. Keeping 10400 baud.'.format(exc))
        return startup

    # Generic selector/rate candidates, not a firmware lookup. The same selector
    # can produce different physical rates on different UART clock configurations.
    candidates = ((5, (125000, 107143)), (4, (57692,)),
                  (3, (39474, 37500)), (2, (19231,)))
    # Stock custom-rate parsers can accept selector 6 but apply another rate.
    # Only try it when the firmware advertises the corrected high-speed handler.
    try:
        marker = execute(kwp2000.commands.ReadMemoryByAddress(
            FAST_KWP_ADDRESS, len(FAST_KWP_MARKER))).get_data()
        if bytes(marker) == FAST_KWP_MARKER:
            candidates = ((6, (750000,)),) + candidates
    except (IOError, kwp2000.Kwp2000NegativeResponseException):
        pass
    for selector, rates in candidates:
        handoff_accepted = False
        try:
            requested = DesiredBaudrate(selector, rates[0])
            execute(requested.session_command(session))
            handoff_accepted = True
            try:
                # Some V6 firmware echoes the selector without changing speed.
                # Prove that before touching the adapter's UART configuration.
                if read_sample() == baseline:
                    continue
                raise ValueError('Calibration differs at startup baudrate')
            except kwp2000.Kwp2000NegativeResponseException:
                # The ECU answered at startup speed, even though memory access
                # failed. Do not mistake that for a completed baud handoff.
                raise
            except IOError:
                pass
            for rate in rates:
                channel.set_baudrate(rate)
                channel.reset_buffers()
                try:
                    sample = read_sample()
                except IOError:
                    continue
                if sample != baseline:
                    raise ValueError('Calibration differs at candidate baudrate')
                log('[+] Automatically selected {} baud'.format(rate))
                # Retain the rate actually proven on the wire, including when a
                # preset's nominal rate differs from its physical UART divider.
                return DesiredBaudrate(selector, rate)
        except kwp2000.Kwp2000NegativeResponseException:
            # An explicitly rejected request never changed the UART. Keep the
            # working startup session instead of reopening and rereading it.
            if not handoff_accepted:
                continue
        except (IOError, ValueError):
            pass
        restore_startup()
    log('[+] Automatically selected 10400 baud')
    return startup


def discover_baudrate(ecu, log=print):
    """Try candidates with short response waits; resume keepalive only on a proven link."""
    bus = ecu.bus
    original_timeout = bus.transport.timeout
    thread = getattr(bus, '_keepalive_thread', None)
    restart_keepalive = thread is not None and thread.is_alive()
    bus._stop_keepalive()
    try:
        bus.transport.set_timeout(RESPONSE_TIMEOUT)
        selected = _discover_baudrate(ecu, log)
    finally:
        bus.transport.set_timeout(original_timeout)
    if restart_keepalive:
        bus._start_keepalive()
    return selected
