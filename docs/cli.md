# Command-line interface

Run `python gkflasher.py --help` for all options.
Choose the bus and interface, then add one operation.

```console
python gkflasher.py --protocol kline --interface COM3 --read-calibration --output calibration.bin
```

GKFlasher identifies the ECU before the operation. Check the detected ECU and
input file before you confirm a write.

## Interface

Use `--protocol kline` or `--protocol canbus`. Use `--interface` to select
an interface provided by gkbus.

| Bus | Example |
|---|---|
| K-Line on Windows | `--protocol kline --interface COM3` |
| K-Line on Linux | `--protocol kline --interface /dev/ttyUSB0` |
| SocketCAN on Linux | `--protocol canbus --interface can0` |

Other adapter types use prefixes defined by gkbus. See the
[gkbus adapter instructions](https://github.com/Dante383/gkbus#devices)
for ELM327, OBDLink SX, VAG K+CAN, Ross-Tech and J2534 setup.

## Reads and identification

| Option | Operation |
|---|---|
| `--id` | Display ECU identification |
| `--read` | Read flash |
| `--read-calibration` | Read the calibration region |
| `--read-program` | Read the program region |
| `--read-dtcs` | Read diagnostic trouble codes |
| `--clear-dtcs` | Clear diagnostic trouble codes |
| `--output file.bin` | Set the output filename |
| `--address-start 0x90000 --address-stop 0x94000` | Set a read range; the stop address is excluded |

Normal KWP reads save a full-size BIN. Unread regions are filled with
`0xFF`. A calibration read can therefore create a file larger than the
number of bytes transferred. Keep the original file offsets when you edit it.

## Flashing

```console
python gkflasher.py --protocol kline --interface COM3 --flash-calibration image.bin
```

| Option | Region |
|---|---|
| `--flash-calibration image.bin` | Calibration |
| `--flash-program image.bin` | Program |
| `--flash image.bin` | Calibration and program through normal KWP |

Supply a complete BIN that matches the selected ECU capacity and layout.
GKFlasher checks the input before erase. Normal KWP flashing is not a replacement
for a boot-sector recovery operation. Use [MTOS](mtos.md), [RSW](rsw.md) or
[BSL](bsl.md) where appropriate.

## Baudrate

Omit `--desired-baudrate` for automatic K-Line selection. To select a preset:

```console
python gkflasher.py --protocol kline --interface COM3 --desired-baudrate 0x05 --read-calibration
```

For preset values, custom rates and RAM-loader selection, see
[K-Line baudrate selection](high-speed-kline.md).
CAN uses the bitrate in the configuration file.

## MTOS, BSL and RSW

| Mode | Main options | Instructions |
|---|---|---|
| MTOS | `--mtos --mtos-key KEY --mtos-mode MODE` | [MTOS](mtos.md) |
| BSL | `--bsl --bsl-mode MODE` | [BSL](bsl.md) |
| RSW | `--rsw-cal image.bin` or another region option | [RSW](rsw.md) |

MTOS and BSL write options are
`[--no-verify] [--skip-backup] [--force-write]`.
MTOS also provides `--override-safety-checks`.
Keep the defaults unless you need to change them. Each mode's guide explains
the effect of these options.

## Clear adaptive values

Omit the selection to clear all supported adaptive values:

```console
python gkflasher.py --protocol kline --interface COM3 --clear-adaptive-values
python gkflasher.py --protocol kline --interface COM3 --clear-adaptive-values knock
```

| Selection | Adaptive values |
|---|---|
| `all` | All groups below |
| `altitude` | Ambient pressure / altitude |
| `knock` | Knock and torque ratio |
| `tps-idle` | Throttle idle position |
| `lambda-cold` | Lambda cold-start counter |
| `idle-torque` | Idle torque |
| `ign-roughness` | Ignition roughness |
| `purge` | Purge valve duty |
| `misfire` | Misfire thresholds |
| `cam-edges` | Cam reference edges |

The ECU must support the selected group. A rejected individual reset does not
cause a reset of all groups. After a successful reset, switch ignition off
for 10 seconds.

In the GUI, click **Clear adaptive values**, select the groups and click
**Clear selected**. **Clear all** is selected by default.

## Other options

| Option | Purpose |
|---|---|
| `--config file.yml` | Use another configuration file |
| `--correct-checksum image.bin` | Correct supported BIN checksums |
| `--bin-to-sie image.bin` | Convert BIN to SIE |
| `--sie-to-bin image.sie` | Convert SIE to BIN |
| `--immo` | Open immobilizer functions |
| `--logger` | Start the KWP logger |
| `--reset-transmission-configuration` | Reset the transmission configuration |
| `--reset-tcs-configuration` | Reset the traction control configuration |
| `--verbose` | Enable additional logging |

## Stop or recover

Press Ctrl+C once to request a stop. During a kernel flash, the operation stops
at a safe point. A second Ctrl+C stops immediately and can interrupt a write.

If a kernel write fails, keep ECU power connected and follow the recovery
command shown in the console. Do not start normal diagnostics against a running
RAM kernel.
