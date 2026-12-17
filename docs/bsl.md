# BSL recovery

Use BSL to read or restore a supported C167 ECU when normal diagnostics do not
work. BSL starts from the CPU boot ROM and does not require working flash
firmware. Use a K-Line adapter with raw-loader support.

## Bench wiring

Switch ECU power off before you connect a boot-mode ground.
Check the schematic for your board.

For the SIMK43 5WY19 C167CS board:

- Pull CPU pin 104 (P0L.4) low to select BSL.
- Pull CPU pin 15 (P8.6) low to select the header K-Line path.
- Use a separate 1 kΩ resistor in each ground branch.
- Connect the adapter to the ECU header K-Line terminal, `J1.b36` in the
  5WY19 schematic. Connect adapter ground to ECU ground.

These are CPU pin numbers, not ECU connector pin numbers. Other boards can
require different connections. Some V6 boards require only the BSL ground.

Do not connect a 12 V OBD K-Line output directly to CPU pin 78.
Use the ECU header and its line-interface circuit.

## GUI

1. Connect the adapter and select its K-Line entry.
2. Apply the required boot-mode grounds with ECU power off.
3. Switch the ECU on.
4. Open the **BSL** tab. Leave baudrate on **Automatic** and flash driver on
   **Auto**.
5. Select hardware information, external-flash read, internal-ROM read or write.
6. For a write, select a complete BIN that matches the flash capacity.
7. Review the confirmation before you continue.

## CLI

Replace `COM3` with your interface. Linux serial ports use names such as
`/dev/ttyUSB0`. For other adapter types, use the
[gkbus interface instructions](https://github.com/Dante383/gkbus#devices).

```console
python gkflasher.py --bsl --interface COM3 --bsl-mode hwinfo
python gkflasher.py --bsl --interface COM3 --bsl-mode read --output flash.bin
python gkflasher.py --bsl --interface COM3 --bsl-mode readint --output internal-rom.bin
python gkflasher.py --bsl --interface COM3 --bsl-mode write --bsl-image image.bin
```

| Option | Purpose |
|---|---|
| `--bsl-baudrate 57600` | Use an explicit rate instead of automatic selection |
| `--bsl-driver auto` | Select the driver automatically; `i4` and `v6` are manual overrides |
| `--bsl-rom-size 0x8000` | Set the number of internal-ROM bytes to read |
| `--output file.bin` | Set the read filename or write-backup filename |
| `--skip-backup` | Do not save a write backup |
| `--force-write` | Rewrite all sectors, including sectors that match |
| `--no-verify` / `--skip-verify` | Skip write readback verification |

Backup and verification are enabled by default. Compression is automatic and
does not require a firmware update.

## Repeated operations

Automatic selection starts at the entry rate and chooses a faster supported
transfer rate. After a successful automatic operation, the kernel returns to
57600 baud for the next connection. You can run the same command again without
a power cycle.

An explicit baudrate remains selected. If an interrupted operation leaves the
kernel at another rate, use the rate printed in its recovery message.

The kernel stays running after a BSL operation. To start normal firmware,
switch ECU power off, release the boot-mode grounds and switch power on.

## If an operation fails

Check power, boot-mode grounds, K-Line wiring and the selected rate.
After an interrupted write, repeat the write with a valid image at the
reported kernel rate. BSL can also start again after a power cycle.

Bottom-boot AMD AM29F200/400/800 and supported ST M29F200/400 chips support
writing. Top-boot variants are read-only.

Galletto EOBD BSL on Linux has a reported startup fault that is under
investigation. Use another supported adapter for Linux BSL until it is resolved.
Ross-Tech currently requires Windows. See the
[gkbus adapter instructions](https://github.com/Dante383/gkbus#devices).

Source checkouts must [build the loader assets](kernel.md#build-and-check)
before use. Release packages include them.
