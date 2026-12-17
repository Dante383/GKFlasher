# RSW flashing

RSW uses the ECU's native recovery loader to write selected flash regions.
CAN uses the native CCP path. K-Line loads and runs the native RSW code in RAM;
it does not replace the flash operation with MTOS programming.

## Requirements

Use a supported ECU layout and an adapter with raw K-Line or CAN support.
Plain ELM327 interpreters cannot run native RSW. OBDLink SX uses its separate
supported backend.

K-Line RSW requires the installed firmware's Siemens key. The current K-Line
loader supports the SIMK43 I4 layout. Supply a complete BIN that matches the
ECU flash capacity.

## GUI

1. Select the interface and bus.
2. Open the **RSW** tab and select the BIN.
3. For K-Line, enter the Siemens key.
4. Select the region to flash.
5. Review the confirmation and keep power connected until completion.

Leave Desired Baudrate on **automatic** for K-Line. CAN uses the configured
bus bitrate.

## CLI

The K-Line key below is an example. Replace it with your firmware's key.

```console
python gkflasher.py --protocol kline --interface COM3 --rsw-cal image.bin --rsw-key 0x12345678
python gkflasher.py --protocol canbus --interface pcan:PCAN_USBBUS1 --rsw-cal image.bin
```

| Option | Region |
|---|---|
| `--rsw-cal image.bin` | Calibration |
| `--rsw-asw image.bin` | Application program |
| `--rsw-boot1 image.bin` | Boot1 |
| `--rsw-boot2 image.bin` | Boot2 |
| `--rsw-full image.bin` | Complete image set |
| `--rsw-virginize` | CAN-only virginization |

K-Line virginization is not supported.
See [baudrate selection](high-speed-kline.md) for manual K-Line rates.

## Verification and recovery

The console reports native RSW startup, flashing, verification and completion.
RSW performs its native checksum validation before the ECU restarts.
It does not perform an additional full-region readback.

If a write fails, keep ECU power connected and follow the recovery message.
For a K-Line RAM session, the message can direct you to MTOS
`--mtos-attach` at the same rate. If power was lost and the ECU no longer
boots, use [BSL recovery](bsl.md).
