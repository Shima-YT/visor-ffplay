"""Windows USB transport for camera telemetry.

Interface reference: libusb-win32 lusb0_usb.h, copyright (C) 2017-2024
Peter Dons Tychsen, GNU Lesser General Public License v2 or later.
"""

from __future__ import annotations

import os
from ctypes import (
    POINTER,
    Structure,
    WinDLL,
    c_char,
    c_char_p,
    c_int,
    c_int8,
    c_uint8,
    c_uint16,
    c_uint32,
    c_void_p,
    create_string_buffer,
)
from pathlib import Path


class _Packed:
    _pack_ = 1


class _DeviceDescriptor(Structure, _Packed):
    _fields_ = [
        ("bLength", c_uint8),
        ("bDescriptorType", c_uint8),
        ("bcdUSB", c_uint16),
        ("bDeviceClass", c_uint8),
        ("bDeviceSubClass", c_uint8),
        ("bDeviceProtocol", c_uint8),
        ("bMaxPacketSize0", c_uint8),
        ("idVendor", c_uint16),
        ("idProduct", c_uint16),
        ("bcdDevice", c_uint16),
        ("iManufacturer", c_uint8),
        ("iProduct", c_uint8),
        ("iSerialNumber", c_uint8),
        ("bNumConfigurations", c_uint8),
    ]


class _EndpointDescriptor(Structure, _Packed):
    _fields_ = [
        ("bLength", c_uint8),
        ("bDescriptorType", c_uint8),
        ("bEndpointAddress", c_uint8),
        ("bmAttributes", c_uint8),
        ("wMaxPacketSize", c_uint16),
        ("bInterval", c_uint8),
        ("bRefresh", c_uint8),
        ("bSynchAddress", c_uint8),
        ("extra", POINTER(c_uint8)),
        ("extralen", c_int),
    ]


class _InterfaceDescriptor(Structure, _Packed):
    _fields_ = [
        ("bLength", c_uint8),
        ("bDescriptorType", c_uint8),
        ("bInterfaceNumber", c_uint8),
        ("bAlternateSetting", c_uint8),
        ("bNumEndpoints", c_uint8),
        ("bInterfaceClass", c_uint8),
        ("bInterfaceSubClass", c_uint8),
        ("bInterfaceProtocol", c_uint8),
        ("iInterface", c_uint8),
        ("endpoint", POINTER(_EndpointDescriptor)),
        ("extra", POINTER(c_uint8)),
        ("extralen", c_int),
    ]


class _Interface(Structure, _Packed):
    _fields_ = [
        ("altsetting", POINTER(_InterfaceDescriptor)),
        ("num_altsetting", c_int),
    ]


class _ConfigDescriptor(Structure, _Packed):
    _fields_ = [
        ("bLength", c_uint8),
        ("bDescriptorType", c_uint8),
        ("wTotalLength", c_uint16),
        ("bNumInterfaces", c_uint8),
        ("bConfigurationValue", c_uint8),
        ("iConfiguration", c_uint8),
        ("bmAttributes", c_uint8),
        ("bMaxPower", c_uint8),
        ("interface", POINTER(_Interface)),
        ("extra", POINTER(c_uint8)),
        ("extralen", c_int),
    ]


class _Device(Structure, _Packed):
    pass


class _Bus(Structure, _Packed):
    pass


_Device._fields_ = [
    ("next", POINTER(_Device)),
    ("prev", POINTER(_Device)),
    # The 64-bit DJI/libusb-win32 builds expose a 1024-byte device path while
    # the bus path remains 512 bytes. This must match the DLL-owned structure;
    # a 512-byte filename shifts every descriptor field that follows it.
    ("filename", c_int8 * 1024),
    ("bus", POINTER(_Bus)),
    ("descriptor", _DeviceDescriptor),
    ("config", POINTER(_ConfigDescriptor)),
    ("dev", c_void_p),
    ("devnum", c_uint8),
    ("num_children", c_uint8),
    ("children", POINTER(POINTER(_Device))),
]

_Bus._fields_ = [
    ("next", POINTER(_Bus)),
    ("prev", POINTER(_Bus)),
    ("dirname", c_char * 512),
    ("devices", POINTER(_Device)),
    ("location", c_uint32),
    ("root_dev", POINTER(_Device)),
]


class Libusb0Error(RuntimeError):
    pass


def find_libusb0_dll(system_root: Path | None = None) -> Path | None:
    """Return the first installed libusb-win32 runtime in driver-first order."""
    windows = system_root or Path(os.environ.get("SystemRoot", r"C:\Windows"))
    candidates: list[Path] = []
    driver_store = windows / "System32" / "DriverStore" / "FileRepository"
    if driver_store.is_dir():
        for pattern in (
            "*/libusb0_dji.dll",
            "*/libusb0_device.dll",
            "*/libusb0.dll",
        ):
            candidates.extend(sorted(driver_store.glob(pattern)))
    for directory in (windows / "System32", windows / "SysWOW64"):
        for name in ("libusb0_dji.dll", "libusb0_device.dll", "libusb0.dll"):
            candidates.append(directory / name)
    return next((candidate for candidate in candidates if candidate.is_file()), None)


class WindowsLibusb0Handle:
    def __init__(
        self,
        dll_path: Path,
        vid: int,
        pid: int,
        interface: int,
    ) -> None:
        if os.name != "nt":
            raise Libusb0Error("libusb-win32 transport requires Windows")
        self._library = WinDLL(str(dll_path))
        self._configure()
        self._library.usb_init()
        self._check(self._library.usb_find_busses())
        self._check(self._library.usb_find_devices())
        self._handle = None
        claim_error: str | None = None
        bus_pointer = self._library.usb_get_busses()
        while bool(bus_pointer) and self._handle is None:
            device_pointer = bus_pointer.contents.devices
            while bool(device_pointer):
                descriptor = device_pointer.contents.descriptor
                if (
                    descriptor.idVendor == vid
                    and descriptor.idProduct == pid
                    and self._device_has_interface(device_pointer, interface)
                ):
                    candidate = self._library.usb_open(device_pointer)
                    if candidate:
                        result = self._library.usb_claim_interface(
                            candidate, interface
                        )
                        if result >= 0:
                            self._handle = candidate
                            break
                        claim_error = self._error_detail(result)
                        self._library.usb_close(candidate)
                device_pointer = device_pointer.contents.next
            bus_pointer = bus_pointer.contents.next
        if self._handle is None:
            raise Libusb0Error(
                f"could not claim interface {interface} on "
                f"{vid:04x}:{pid:04x}"
                + (f": {claim_error}" if claim_error else "")
            )
        self.interface = interface

    @staticmethod
    def _device_has_interface(
        device_pointer: POINTER(_Device), interface_number: int
    ) -> bool:
        device = device_pointer.contents
        if not bool(device.config):
            return False
        for config_index in range(device.descriptor.bNumConfigurations):
            config = device.config[config_index]
            if not bool(config.interface):
                continue
            for interface_index in range(config.bNumInterfaces):
                interface = config.interface[interface_index]
                if not bool(interface.altsetting):
                    continue
                for alternate_index in range(interface.num_altsetting):
                    alternate = interface.altsetting[alternate_index]
                    if alternate.bInterfaceNumber == interface_number:
                        return True
        return False

    def bulk_write(self, endpoint: int, data: bytes, timeout_ms: int) -> int:
        buffer = create_string_buffer(data, len(data))
        return self._check(
            self._library.usb_bulk_write(
                self._handle, endpoint, buffer, len(data), timeout_ms
            )
        )

    def bulk_read(self, endpoint: int, size: int, timeout_ms: int) -> bytes:
        buffer = create_string_buffer(size)
        count = self._check(
            self._library.usb_bulk_read(
                self._handle, endpoint, buffer, size, timeout_ms
            )
        )
        return bytes(buffer.raw[:count])

    def close(self) -> None:
        if self._handle is None:
            return
        try:
            self._library.usb_release_interface(
                self._handle, self.interface
            )
        finally:
            self._library.usb_close(self._handle)
            self._handle = None

    def _check(self, result: int) -> int:
        if result is None or result < 0:
            raise Libusb0Error(self._error_detail(result))
        return result

    def _error_detail(self, result: int | None) -> str:
        message = self._library.usb_strerror()
        detail = (
            message.decode("utf-8", errors="replace")
            if message
            else "unknown libusb-win32 error"
        )
        return f"{detail} (code {result})"

    def _configure(self) -> None:
        library = self._library
        library.usb_init.argtypes = []
        library.usb_init.restype = None
        library.usb_find_busses.argtypes = []
        library.usb_find_busses.restype = c_int
        library.usb_find_devices.argtypes = []
        library.usb_find_devices.restype = c_int
        library.usb_get_busses.argtypes = []
        library.usb_get_busses.restype = POINTER(_Bus)
        library.usb_open.argtypes = [POINTER(_Device)]
        library.usb_open.restype = c_void_p
        library.usb_close.argtypes = [c_void_p]
        library.usb_close.restype = c_int
        library.usb_claim_interface.argtypes = [c_void_p, c_int]
        library.usb_claim_interface.restype = c_int
        library.usb_release_interface.argtypes = [c_void_p, c_int]
        library.usb_release_interface.restype = c_int
        library.usb_bulk_read.argtypes = [
            c_void_p, c_int, c_char_p, c_int, c_int
        ]
        library.usb_bulk_read.restype = c_int
        library.usb_bulk_write.argtypes = [
            c_void_p, c_int, c_char_p, c_int, c_int
        ]
        library.usb_bulk_write.restype = c_int
        library.usb_strerror.argtypes = []
        library.usb_strerror.restype = c_char_p
