#!/usr/bin/env python3
"""Native Video Output -> ffplay, with rolling bitrate and passive USB camera values."""
from __future__ import annotations
import argparse
from collections import Counter, deque
from datetime import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import re
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bulk-client'))
from camera_duml import DumlReader, camera_values


class RollingRate:
    """Sample the receive counter off the video path, keeping only one second."""
    def __init__(self, now: float, total: int = 0):
        self.samples = deque([(now, total)])

    def sample(self, now: float, total: int) -> float:
        self.samples.append((now, total))
        while len(self.samples) > 2 and self.samples[1][0] <= now - 1:
            self.samples.popleft()
        start, before = self.samples[0]
        return (total - before) * 8 / max(now - start, 0.001) / 1_000_000


class State:
    def __init__(self):
        # No console/file writes or locks in the video relay.
        self.total = self.written = 0
        self.write_seconds = self.write_longest = self.write_started = 0.0
        self.video = 'connecting'
        self.camera = (0.0, 'waiting for camera packets', None)
        self.usb = {'bytes': 0, 'frames': 0, 'camera_frames': 0, 'parsed': 0, 'commands': {}}
        self.ffplay_drops = None
        self.log_error = ''


class RunLogs:
    """Bounded diagnostics; video bytes are never logged here."""
    def __init__(self, root, args):
        self.path = Path(root) / (datetime.now().strftime('%Y%m%d-%H%M%S') + f'-{os.getpid()}')
        self.path.mkdir(parents=True)
        self.stats = RotatingFileHandler(self.path/'stats.ndjson', maxBytes=4*1024*1024, backupCount=1, encoding='utf-8')
        self.decoder = RotatingFileHandler(self.path/'ffplay.log', maxBytes=4*1024*1024, backupCount=1, encoding='utf-8')
        (self.path/'session.json').write_text(json.dumps({'started': datetime.now().astimezone().isoformat(),
            'options': vars(args), 'ffplay_command': player_command(args)}, indent=2), encoding='utf-8')

    @staticmethod
    def emit(handler, text):
        handler.handle(logging.LogRecord('viewer', logging.INFO, '', 0, text, (), None))

    def sample(self, row):
        self.emit(self.stats, json.dumps({'time': time.time(), **row}))

    def close(self):
        self.stats.close()
        self.decoder.close()


def drain_ffplay(pipe, logs, state):
    """Always drain stderr on its own thread; never print on the video path."""
    pending = ''
    while True:
        block = pipe.read(4096)
        if not block:
            break
        text = block.decode('utf-8', errors='replace').replace('\r', '\n')
        pending += text
        lines = pending.split('\n')
        pending = lines.pop()
        if len(pending) > 16384:
            lines.append(pending); pending = ''
        for line in lines:
            if not line.strip():
                continue
            dropped = re.search(r'\bfd=\s*(\d+)', line)
            if dropped:
                state.ffplay_drops = int(dropped[1])
            try:
                logs.emit(logs.decoder, f'{time.time():.3f} {line}')
            except OSError as error:
                state.log_error = str(error)
    if pending:
        logs.emit(logs.decoder, pending)


def player_command(args, source='pipe:0'):
    return [args.ffplay, '-hide_banner', '-loglevel', 'verbose' if args.verbose else 'info', '-stats',
            # Keep the probed bootstrap packets: discarding them can lose GDR
            # references before a disarmed stream has ever supplied an IDR.
            '-autoexit', '-an', '-sn', '-fflags', '+genpts',
            '-flags', '+output_corrupt', '-err_detect', 'ignore_err',
            '-threads', str(args.threads), '-thread_type', 'frame+slice', '-framedrop', '-sync', 'ext',
            '-noinfbuf', '-probesize', '32768', '-analyzeduration', '1',
            '-fpsprobesize', '0', '-f', args.codec, '-framerate', str(args.fps),
            '-i', source, '-filter_threads', '1', '-vf', 'setpts=time(0)/TB',
            '-window_title', 'Native Video Output']


def relay(stream, pipe, state, stop):
    """Forward immediately, without an application queue or video parsing."""
    try:
        while not stop.is_set():
            try:
                chunk = stream.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                state.video = 'source closed'
                break
            state.total += len(chunk)
            state.video = 'receiving'
            # FileIO writes can be short. Keep every compressed byte in order.
            remaining = memoryview(chunk)
            while remaining and not stop.is_set():
                began = time.monotonic()
                state.write_started = began
                try:
                    count = pipe.write(remaining)
                finally:
                    duration = time.monotonic() - began
                    state.write_seconds += duration
                    state.write_longest = max(state.write_longest, duration)
                    state.write_started = 0.0
                if not count:
                    raise BrokenPipeError('ffplay input closed')
                state.written += count
                remaining = remaining[count:]
    except (OSError, ValueError) as error:
        if not stop.is_set():
            state.video = f'video ended: {error}'
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def camera_reader(state, stop, dll):
    handle = None
    try:
        if os.name != 'nt':
            raise RuntimeError('USB camera display currently requires Windows; use --no-camera')
        from windows_libusb0 import WindowsLibusb0Handle, find_libusb0_dll, Libusb0Error
        library = Path(dll) if dll else find_libusb0_dll()
        if library is None:
            raise RuntimeError('libusb-win32 DLL not found; pass --usb-dll')
        handle = WindowsLibusb0Handle(library, 0x2ca3, 0x0020, 4)
        reader = DumlReader()
        usb_bytes = frames = camera_frames = parsed = 0
        commands = Counter()
        state.camera = (0.0, 'USB connected; waiting for camera 02:81 pushes', None)
        while not stop.is_set():
            try:
                data = handle.bulk_read(0x85, 4096, 250)
            except Libusb0Error as error:
                if 'timeout' in str(error).lower() or 'code -116' in str(error):
                    continue
                raise
            usb_bytes += len(data)
            for frame in reader.feed(data):
                frames += 1
                camera_frames += int((frame[4] & 31) == 1)
                key = f'{frame[4]:02x}->{frame[5]:02x} {frame[9]:02x}:{frame[10]:02x}'
                commands[key if key in commands or len(commands) < 32 else 'other'] += 1
                values = camera_values(frame)
                if values is not None:
                    parsed += 1
                    state.camera = (time.monotonic(), f'camera {frame[4]:02x}', values)
            state.usb = {'bytes': usb_bytes, 'frames': frames, 'camera_frames': camera_frames,
                         'parsed': parsed, 'pending_bytes': len(reader.buffer), 'commands': dict(commands)}
    except Exception as error:
        state.camera = (0.0, f'unavailable: {error}', None)
    finally:
        if handle:
            handle.close()


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--host', default='192.168.60.2')
    p.add_argument('--port', type=int, default=9100)
    p.add_argument('--codec', choices=['hevc', 'h264'], default='hevc')
    p.add_argument('--fps', type=float, default=60, help='source frame rate (default 60)')
    p.add_argument('--threads', type=int, default=4, help='decoder threads (default 4; 0 = automatic)')
    p.add_argument('--seconds', type=float, default=0, help='stop after N seconds (0 = until closed)')
    local_player = Path(__file__).resolve().parents[2] / 'bin' / 'ffplay.exe'
    p.add_argument('--ffplay', default=str(local_player) if local_player.is_file() else 'ffplay',
                   help='player executable (default: bin/ffplay.exe, then ffplay on PATH)')
    p.add_argument('--no-camera', action='store_true', help='do not claim the USB Bulk interface')
    p.add_argument('--usb-dll', help='optional libusb-win32 DLL path')
    p.add_argument('--verbose', action='store_true', help='include verbose decoder details in ffplay.log')
    p.add_argument('--log-dir', default=str(Path(__file__).resolve().parents[2]/'build/ffplay-logs'),
                   help='parent directory for timestamped, bounded diagnostics (no video recording)')
    args = p.parse_args(argv)
    if not 1 <= args.port <= 65535 or not 0 < args.fps <= 240 or not 0 <= args.threads <= 64 or args.seconds < 0:
        p.error('port must be 1..65535, fps >0 and <=240, threads 0..64, seconds >=0')
    return args


def main(argv=None):
    args = arguments(argv)
    player_path = shutil.which(args.ffplay)
    if not player_path:
        print(f'Cannot find {args.ffplay}. Put ffplay.exe in bin, add it to PATH, or use --ffplay PATH.', file=sys.stderr)
        return 1
    args.ffplay = player_path
    state, stop = State(), threading.Event()
    player = stream = logs = None
    workers = []
    try:
        logs = RunLogs(args.log_dir, args)
        print(f'Logs: {logs.path}', flush=True)
        player = subprocess.Popen(player_command(args), stdin=subprocess.PIPE, bufsize=0,
                                  stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE)
        stream = socket.create_connection((args.host, args.port), timeout=5)
        stream.settimeout(0.25)
        workers.append(threading.Thread(target=relay, args=(stream, player.stdin, state, stop), daemon=True))
        if args.no_camera:
            state.camera = (0.0, 'disabled', None)
        else:
            workers.append(threading.Thread(target=camera_reader, args=(state, stop, args.usb_dll), daemon=True))
        workers.append(threading.Thread(target=drain_ffplay, args=(player.stderr, logs, state), daemon=True))
        for worker in workers:
            worker.start()
        print(f'Viewing {args.host}:{args.port} ({args.codec}, {args.fps:g} fps). Close ffplay or press Ctrl+C to stop.')
        print('Bitrate = compressed video received over the last ~1s, excluding network overhead.')
        if not args.no_camera:
            print('Camera: passive USB Bulk reader; close Companion/Tool/other Bulk readers first. No queries sent.')
        rate = RollingRate(time.monotonic(), state.total)
        output_rate = RollingRate(time.monotonic(), state.written)
        next_print = 0.0
        deadline = time.monotonic() + args.seconds if args.seconds else float('inf')
        while player.poll() is None and workers[0].is_alive():
            now = time.monotonic()
            if now >= deadline:
                state.video = 'duration complete'
                break
            mbps = rate.sample(now, state.total)
            written_mbps = output_rate.sample(now, state.written)
            if now >= next_print:
                stamp, status, values = state.camera
                inflight_ms = (now - state.write_started)*1000 if state.write_started else 0
                row = {'received_mbps': mbps, 'written_mbps': written_mbps, 'video': state.video,
                       'received_bytes': state.total, 'written_bytes': state.written,
                       'pipe_write_seconds': state.write_seconds, 'pipe_write_max_ms': state.write_longest*1000,
                       'pipe_write_inflight_ms': inflight_ms, 'ffplay_dropped_frames': state.ffplay_drops,
                       'usb': state.usb, 'camera_status': status, 'camera_age': now-stamp if stamp else None,
                       'camera_values': values, 'log_error': state.log_error}
                logs.sample(row)
                drops = '?' if state.ffplay_drops is None else str(state.ffplay_drops)
                print(f'Video: {mbps:6.2f} Mbps RX / {written_mbps:6.2f} Mbps to ffplay | '
                      f'pipe wait {inflight_ms:.0f}ms | ffplay drops {drops}', flush=True)
                if not args.no_camera:
                    if values:
                        age = now - stamp
                        freshness = 'STALE ' if age > 3 else ''
                        print(f'Camera [{freshness}{age:.1f}s]: ' + ' | '.join(f'{k}={v}' for k, v in values.items()), flush=True)
                    else:
                        usb = state.usb
                        print(f'Camera: {status} | USB {usb["bytes"]} bytes, {usb["frames"]} valid frames, '
                              f'{usb["camera_frames"]} from camera', flush=True)
                next_print = now + 0.5
            stop.wait(0.1)  # Console/meter only; receive and pipe have no sleeps.
        print(state.video)
        return 0 if player.poll() in (None, 0) else 1
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        if logs:
            logs.sample({'event': 'error', 'error': str(error)})
        print(str(error), file=sys.stderr)
        return 1
    finally:
        stop.set()
        if stream:
            stream.close()
        if player and player.poll() is None:
            player.terminate()  # Also unblocks a writer if playback was paused.
        for worker in workers:
            worker.join(timeout=1)
        if player:
            try:
                player.wait(timeout=2)
            except subprocess.TimeoutExpired:
                player.kill()
                player.wait()
        if logs:
            logs.sample({'event': 'stopped', 'video': state.video, 'received_bytes': state.total,
                         'written_bytes': state.written, 'usb': state.usb,
                         'ffplay_exit': player.returncode if player else None})
            logs.close()


if __name__ == '__main__':
    raise SystemExit(main())
