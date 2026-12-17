# MTOS

MTOS runs a temporary loader in ECU RAM. Use it to read flash, write calibration
or restore a complete image on a supported ECU that can still start diagnostics.
Use [BSL](bsl.md) if normal firmware no longer starts.

## Requirements

- A supported ECU, powered in normal mode.
- An adapter with raw K-Line or CAN support. Plain ELM327 interpreters cannot
  run MTOS. OBDLink SX uses its own supported backend.
- The four-byte Siemens key for the installed firmware.
- For writing, a complete BIN with the correct layout and flash capacity.

Close other ECU tools before you start. Keep power connected until the
operation and ECU restart finish.

## GUI

1. Select the interface and bus.
2. Open the **MTOS** tab.
3. Enter the Siemens key.
4. Select a mode.
5. Select an input file for a write, or an output filename for a read.
6. Click **Run MTOS** and review any confirmation.

Leave Desired Baudrate on **automatic** for K-Line. CAN uses its configured
bus bitrate.

## Modes

| Mode | Operation |
|---|---|
| `hello` | Check that a small RAM routine can run |
| `probe` | Display flash hardware information |
| `read` | Read the complete external flash |
| `read-calibration` | Read calibration and save it in a full-size BIN |
| `flash-calibration` | Write the calibration region from a complete BIN |
| `fullflash` | Write the complete flash, including boot sectors |
| `dump` | Read a specified address and length |
| `payload` | Run a custom RAM payload; K-Line only |
| `loader` | Run a custom second stage; K-Line only |

Custom payloads are executable RAM code. A full firmware BIN belongs in
`fullflash`, not `loader`.

## CLI

The key below is an example. Replace it with your firmware's Siemens key.
Replace `COM3` with your interface.

```console
python gkflasher.py --protocol kline --interface COM3 --mtos --mtos-key 0x12345678 --mtos-mode read --output flash.bin
python gkflasher.py --protocol kline --interface COM3 --mtos --mtos-key 0x12345678 --mtos-mode read-calibration --output calibration.bin
python gkflasher.py --protocol kline --interface COM3 --mtos --mtos-key 0x12345678 --mtos-mode flash-calibration --mtos-payload image.bin
python gkflasher.py --protocol kline --interface COM3 --mtos --mtos-key 0x12345678 --mtos-mode fullflash --mtos-payload image.bin
```

For CAN, use `--protocol canbus` and the CAN interface name.
For a manual K-Line rate, see [baudrate selection](high-speed-kline.md).

## Write options

| GUI option | CLI option | Effect |
|---|---|---|
| Skip backup | `--skip-backup` | Do not save a backup; reads required to preserve shared sectors still run |
| Force write all sectors | `--force-write` | Rewrite all selected sectors |
| Skip verification | `--no-verify` or `--skip-verify` | Skip sector and final readback checks |
| Override BIN checks | `--override-safety-checks` | Allow an unrecognized BIN identifier; capacity and other hardware checks remain |

All options are off by default. Calibration writes preserve bytes outside the
selected calibration region. BIN checks do not establish that a calibration
is suitable for an engine, and do not replace checksum correction.

## Completion and recovery

A successful operation restarts the ECU and restores diagnostic communication.
The console shows the transfer duration, throughput and output filename.

If a read loses the connection, recovery stops after a short timeout.
Check the connection and follow the power-cycle instruction if shown.

If a write fails, keep the ECU powered. Use the exact recovery command printed
by GKFlasher. It includes `--mtos-attach` and the required transfer rate.
This reconnects to the RAM kernel without starting another diagnostic session.

If ECU power was lost, the RAM loader is gone. Use BSL if the firmware no longer
boots. Keep a known-good complete backup available.
