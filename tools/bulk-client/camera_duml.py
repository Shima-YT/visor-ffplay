"""Passively decode camera 02:81 packets without sending queries or settings."""
from __future__ import annotations
import struct


def _checksum(data: bytes, value: int, polynomial: int) -> int:
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (polynomial if value & 1 else 0)
    return value


class DumlReader:
    """Retain split USB frames; validate both CRCs before parsing payloads."""
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data: bytes):
        self.buffer.extend(data)
        while self.buffer:
            at = self.buffer.find(b'\x55')
            if at < 0:
                self.buffer.clear()
                break
            del self.buffer[:at]
            if len(self.buffer) < 4:
                break
            size = (self.buffer[1] | self.buffer[2] << 8) & 1023
            if (self.buffer[2] >> 2 != 1 or size < 13 or
                    _checksum(self.buffer[:3], 0x77, 0x8C) != self.buffer[3]):
                del self.buffer[0]
                continue
            if len(self.buffer) < size:
                break
            frame = bytes(self.buffer[:size])
            if _checksum(frame[:-2], 0x3692, 0x8408) != int.from_bytes(frame[-2:], 'little'):
                del self.buffer[0]
                continue
            del self.buffer[:size]
            yield frame


def shutter(data: bytes, offset: int) -> str:
    word = struct.unpack_from('<H', data, offset)[0]
    value = (word & 0x7fff) + data[offset + 2] / 10
    if not value:
        return 'unknown'
    return f'1/{value:g}s' if word & 0x8000 else f'{value:g}s'


def camera_values(frame: bytes) -> dict[str, str] | None:
    # DUML's wire host is type in low five bits, instance in high three bits.
    if len(frame) < 13 or frame[8] & 7 or (frame[4] & 31) != 1 or frame[5] != 0x0a or frame[9:11] != b'\x02\x81':
        return None
    data = frame[11:-2]
    if len(data) < 48:
        return None
    modes = {1: 'Auto', 2: 'Shutter priority', 3: 'Aperture priority', 4: 'Manual'}
    iso_setting = {0: 'Auto', 1: 'Auto high', **{i: str(50 << (i - 2)) for i in range(2, 12)}}
    # Preserve unmapped modes/EV/color/FPS IDs rather than guessing their labels.
    result = {
        'mode': modes.get(data[20], f'code {data[20]}'),
        'ISO': str(struct.unpack_from('<I', data, 43)[0] or 'unknown'),
        'ISO setting': iso_setting.get(data[5], f'code {data[5]}'),
        'shutter': shutter(data, 40),
        'WB code': str(data[23]),
        'temperature': f'{data[24] * 100}K' if data[24] else 'unknown',
        'EV code': str(data[6]),
        'sharpness': str(struct.unpack_from('<b', data, 27)[0]),
        'color code': str(data[31]),
        'video format/FPS codes': f'{data[13]}/{data[14]}',
    }
    if len(data) >= 104:
        result['denoise'] = str(struct.unpack_from('<b', data, 103)[0])
    return result
