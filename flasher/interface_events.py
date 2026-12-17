"""Notify Qt of device changes without opening diagnostic interfaces.

Windows supplies WM_DEVICECHANGE. Linux supplies udev events through a socket
notifier. A one-shot delay groups events while USB ports finish enumeration.
"""
import logging
import sys

from PyQt5.QtCore import (
    QAbstractNativeEventFilter, QCoreApplication, QObject, QSocketNotifier,
    QTimer, pyqtSignal,
)

logger = logging.getLogger(__name__)


class _WindowsDeviceEvents(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            from ctypes.wintypes import MSG
            event = MSG.from_address(int(message))
            # WM_DEVICECHANGE: devnodes changed, device arrival or removal.
            if event.message == 0x0219 and event.wParam in (0x0007, 0x8000, 0x8004):
                self.callback()
        return False, 0


class InterfaceEvents(QObject):
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._native_filter = self._monitor = self._notifier = None
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(300)
        self._settle.timeout.connect(self.changed)
        try:
            if sys.platform == 'win32':
                self._native_filter = _WindowsDeviceEvents(self._settle.start)
                QCoreApplication.instance().installNativeEventFilter(self._native_filter)
            elif sys.platform.startswith('linux'):
                import pyudev
                self._monitor = pyudev.Monitor.from_netlink(pyudev.Context())
                for subsystem in ('usb', 'tty', 'net'):
                    self._monitor.filter_by(subsystem=subsystem)
                self._monitor.start()
                self._notifier = QSocketNotifier(self._monitor.fileno(), QSocketNotifier.Read, self)
                self._notifier.activated.connect(self._udev_ready)
        except (ImportError, OSError) as error:
            logger.warning('Device notifications unavailable; use Refresh interfaces: %s', error)

    def _udev_ready(self):
        if self._monitor is None:
            return
        try:
            while self._monitor.poll(timeout=0) is not None:
                pass
        except OSError as error:
            logger.warning('Device notifications stopped: %s', error)
            self.close()
            return
        self._settle.start()

    def close(self):
        self._settle.stop()
        if self._native_filter is not None:
            QCoreApplication.instance().removeNativeEventFilter(self._native_filter)
            self._native_filter = None
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier = None
        self._monitor = None
