# Visor ffplay

Watch Visor Native Video Output from DJI goggles on Windows. The viewer sends the TCP stream to ffplay and shows the receive bitrate, decoder drops and optional camera settings in the console.

**Experimental.** Longer sessions can skip frames or stall. Sustained full-rate playback has not been verified.

## First run

1. Clone this repository or extract the source ZIP to a writable folder.
2. Install [64-bit Python 3.10 or newer](https://www.python.org/downloads/windows/). The viewer uses the standard library and needs no pip packages.
3. Download a [Windows FFmpeg build](https://ffmpeg.org/download.html#build-windows) that includes ffplay. Add its extracted `bin` directory to PATH, or create a `bin` folder beside `Start Viewer.cmd` and put a standalone `ffplay.exe` there. The local copy takes priority over PATH.
4. Connect the goggles over USB with RNDIS working. Enable **Native Video Output** in Visor and close any other TCP viewer. Only one viewer can use the stream at a time.
5. Double-click **Start Viewer.cmd**. Close the player window or press Ctrl+C in the console to stop.

The default stream is HEVC at 60 fps on `192.168.60.2:9100` with four decoder threads. Choose settings that match the source. The viewer does not enable the feed or change camera settings.

## PowerShell examples

Run these from the repository folder.

```powershell
& '.\Start Viewer.cmd' --no-camera
& '.\Start Viewer.cmd' --codec h264 --fps 120
& '.\Start Viewer.cmd' --host 192.168.60.2 --port 9100 --threads 0
& '.\Start Viewer.cmd' --ffplay 'C:\FFmpeg\bin\ffplay.exe'
& '.\Start Viewer.cmd' --help
```

## Optional camera settings

The viewer reads USB Bulk camera packets when available. This requires the existing compatible 64-bit libusb-win32 driver and Core USB Bulk fanout. Close Companion, Visor Tool and other Bulk readers first. Support varies by firmware and feed.

Use `--no-camera` to leave the USB interface free, or `--usb-dll PATH` to select a compatible driver DLL. Video can run without camera telemetry.

## Goggles 3 network setup

Skip this step if the stream already works. The default PC address on the goggles RNDIS adapter is `192.168.60.1/24`.

**The optional `goggles 3 network setup.cmd` script changes Windows networking as administrator.** It selects a Remote NDIS adapter by name and status. Other USB devices can match. Disconnect unrelated RNDIS devices and verify the displayed adapter before typing `YES`.

The script removes other IPv4 addresses on that adapter, assigns `192.168.60.1/24`, requests a Private network profile and adds an outbound firewall rule for TCP to `192.168.60.2:9100`. Save your previous settings first. The script does not restore them on exit.

## Diagnostics

Each run writes session options, decoder output and statistics under `build/ffplay-logs/`. No video is recorded. Check logs for local paths, network addresses and camera values before sharing. Use `--log-dir PATH` to choose a different folder.

## License

Copyright © 2026 [Shima-YT](https://github.com/Shima-YT). The viewer and scripts are licensed under the [GNU General Public License version 3 only](LICENSE) (`GPL-3.0-only`), without warranty.

[Python](https://docs.python.org/3/license.html), [FFmpeg](https://ffmpeg.org/legal.html) and [libusb-win32](https://github.com/mcuee/libusb-win32) are installed separately and retain their own licenses. The USB binding follows the [libusb-win32 interface declarations](https://github.com/mcuee/libusb-win32/blob/2e8aaf2f1fa0b98a115015419c0689c16be3ec55/libusb/src/lusb0_usb.h).
