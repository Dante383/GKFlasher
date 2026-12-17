# K-Line baudrate selection

Leave **Desired Baudrate** on **automatic** in the GUI, or omit
`--desired-baudrate` in the CLI. GKFlasher connects at 10400 baud, identifies
the ECU and selects a supported faster rate.

The available speed depends on the ECU firmware and adapter. OpenGK firmware
can support rates up to 750000 baud. Stock firmware can have a lower limit.
Discovery does not patch the firmware.

## Manual selection

```console
python gkflasher.py --protocol kline --interface COM3 --desired-baudrate 0x05 --read-calibration
```

| Selector | Rate |
|---|---|
| `0x01` | 10400 baud |
| `0x02` | 19231 baud |
| `0x03` | 39474 baud |
| `0x04` | 57692 baud |
| `0x05` | 125000 baud |
| `0x06` | Custom rate |

For normal KWP with compatible firmware, provide the custom rate explicitly:

```console
python gkflasher.py --protocol kline --interface COM3 --desired-baudrate 0x06 --session-baudrate 750000 --read-calibration
```

A preset can use a different physical rate on some firmware.
`--session-baudrate` overrides the host rate for the selected preset.
Use this only when you know the ECU's actual rate.

## MTOS, RSW and BSL

MTOS and K-Line RSW select their RAM-loader rate separately from the initial
diagnostic rate. They use automatic selection by default.
For these modes, `--desired-baudrate 0x06` selects 750000 baud unless
`--session-baudrate` supplies another rate.

BSL uses its own **Automatic** setting. Use `--bsl-baudrate` for a manual rate.
See [BSL](bsl.md), [MTOS](mtos.md) and [RSW](rsw.md).

## Request pacing

GKFlasher applies the request timing needed by each backend. J2534 adapters
round a positive byte-gap request up to their timing resolution.
For an explicit override, use `--kline-p4-min` in milliseconds.
Keep the default unless you need to change pacing for a specific ECU.

If a manual rate gives timeout, echo or checksum errors, return to automatic
or select a lower rate. A short discovery check does not guarantee that every
long read or write will remain reliable.
