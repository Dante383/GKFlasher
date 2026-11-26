# OpenGK high-speed K-Line

## Selecting a baudrate

Omit `--desired-baudrate` for automatic selection. Normal K-Line diagnostics
identify the ECU at 10400 baud, then compare short calibration samples at faster
rates, up to 750000 baud, within a one-second probing budget. No firmware-version
lookup or firmware patch is used. The GUI's automatic option follows the same
process and displays the selected rate. CAN bitrate is unchanged.

An explicit selector bypasses discovery: `0x01` keeps 10400 baud, while `0x05`
selects the nominal 125000-baud preset. Actual preset rates depend on the firmware.
For normal KWP, selector `0x06` requires a custom rate:

```powershell
python gkflasher.py --protocol kline --interface COM69 --desired-baudrate 0x06 --session-baudrate 750000 --read-calibration
```

`--session-baudrate` normally overrides only the adapter's physical session
speed. With `0x06`, it also sends that rate to the ECU as three big-endian bytes.
Custom rates require compatible firmware; the GUI provides a 750000-baud option.

Discovery checks whether a selector actually changes speed rather than merely
being echoed. If no faster rate is confirmed within the budget, it retains
10400 baud. Failed handoffs are recovered from the last responding rate;
discovery stops if recovery cannot be confirmed. Denied calibration reads also
retain 10400 baud. Explicit selection can test rates not reached within the budget.
The budget limits probing, but cannot interrupt a blocked adapter or OS call.
A short read sample does not establish write reliability for every firmware.

Startup negotiates supported timing before security and identification, reusing
identification reads shared by ECU layouts. Timing is negotiated again after
discovery because session changes reset it.

## Request timing

`--kline-p4-min` overrides the gap between request bytes, from 0 inclusive to
18 ms exclusive. Positive values enable serial echo pacing: each byte's echo
is checked before the next gap and byte. An 18 ms gap guard leaves margin below
the tested ECU's 22 ms receive deadline. Startup sends contiguous frames before
applying pacing at the selected session speed.

Paced memory reads allow up to three attempts, with response waits accounting
for wire time. Programming commands are not automatically replayed after a
response timeout. These settings affect the connection, not the installed FTDI
driver or its persistent settings, and apply to normal KWP rather than BSL/MTOS.
For example, when firmware requires a 107143-baud physical rate for selector `0x05`:

```powershell
python gkflasher.py --protocol kline --interface COM69 --desired-baudrate 0x05 --session-baudrate 107143 --kline-p4-min 0.2 --read-calibration
```

## OpenGK KWP support

OpenGK firmware with the 125k baud preset and fast KWP echo handler supports:

```powershell
python gkflasher.py --protocol kline --interface COM69 --desired-baudrate 0x05 --read-calibration
```

Serial requests use echo pacing by default, and timing negotiation retains a
10 ms minimum between requests. `--kline-p4-min` remains available for an
explicit override. The updated OpenGK firmware is required for the 125000-baud
preset; unmodified CA663057 uses a different physical rate.

The matching custom boot receiver and gkbus serial burst support also accelerate
`--flash-calibration` and `--flash-program`. GKFlasher checks the receiver's
capability before erasing; ordinary speeds and other firmware keep the normal
write path. The matching custom receiver is required: host pacing alone cannot
fix an older receiver that blocks boot housekeeping at 10400 baud.
After erase, download setup uses the channel's normal turnaround interval;
bulk transfers resume the negotiated timing. This applies equally to GUI and CLI.
Bench transfers reached about 5,500 B/s writing and 5,050 B/s reading at 125k.
KWP completion messages time erase and transfer, stopping before the final
`0x02` verification routine. The result is displayed after verification succeeds.

## RAM loaders

MTOS starts KWP communication at 10400 baud, then uses the selected Desired
Baudrate for RAM transfers. Omit the selection for automatic discovery, use
`--desired-baudrate 0x05` for 125000 baud, or `0x06` for 750000 baud.
`--session-baudrate` overrides the MTOS transfer rate. These settings do not
change the initial KWP baudrate and do not require a firmware high-speed KWP
selector. The GUI uses the same options through its Desired Baudrate dropdown.

For a calibration read at 750000 baud:

```powershell
python gkflasher.py --protocol kline --interface COM69 --mtos --mtos-key 0x2d381c78 --mtos-mode read-calibration --desired-baudrate 0x06
```

Use the Siemens key for your ECU. The read stream checks CRC16 before saving.

MTOS and K-Line RSW qualify their RAM-loader speed independently of KWP when
no rate is selected. BSL has its own automatic selection, starting at 57600 baud
and qualifying candidates up to 750000 baud; see [BSL](bsl.md).


MTOS `read`, `fullflash` and `flash-calibration` support matching 4/8 Mbit BINs.
The MTOS modes and write options are shared by CLI and GUI. MTOS and BSL write
checkboxes have CLI equivalents: `--skip-backup`, `--force-write`, and
`--no-verify` (also `--skip-verify`).

MTOS also offers `--override-safety-checks` / **Override BIN checks** to allow
unrecognized BIN identifiers. Size, reset-vector and hardware checks remain.
Temporary OpenGK definitions cover complete 512 KiB and 1 MiB images.
