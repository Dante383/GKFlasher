# GKFlasher

CLI flashing tool for SIMK41/SIMK43/SIM2K based vehicles. This project is a result of research gathered by black-box reverse engineering.

It can read & write ecu calibration data / program code, correct EEPROM checksums, clear adaptive values and program the immobilizer. It also provides BSL support for your ECU ([docs/bsl.md](docs/bsl.md)).

This project is supported by [OpenGK.org](https://opengk.org/)

![GUI interface](assets/gkflasher_gui.png)
![Reading over CANbus](assets/gkflasher_canbus_read.png)

## Installation 

We have precompiled MSI install packages available from the GitHub releases page.

Alternatively:

Clone the repository

`git clone https://github.com/Dante383/GKFlasher`

Install Python 3.12 for your specific operating system
https://www.python.org/downloads/

Install required packages

`python3 -m pip install -r requirements.txt`

Assemble the loader binaries from source (required when running from a checkout):

`python3 tools/build.py`

Alternatively, `make build` runs the same build process. Release packages already
include the generated assets.

## Supported interfaces

Connectivity is handled by the [GKBus](https://github.com/Dante383/gkbus) library, and that's where you'll find the most up to date list of supported hardware.

- KKL/FTDI cables - supports both genuine and knockoff (usually CH340) adapters. A genuine FTDI adapter is recommended for best performance. K+CAN adapters are supported, but only for K-Line - currently it's impossible to use CANBus through such an adapter, you'll need a separate CANBus interface or a J2534.

- SocketCAN - native CAN (e.g. `can0`) interfaces on Linux. Recommended: Canable with Candlelight firmware

- python-can - every CANBus interface supported by [python-can](https://python-can.readthedocs.io/en/stable/interfaces.html) - such as Kvaser, PCAN, Vector, CANsub, etc.

- OpenPort 2.0 - works on all platforms via the [openport-j2534 driver](https://github.com/bisak/openport-j2534) (bundled in)

## Supported ECUs

### SIMK41 ✅ - **Full support**

Keep in mind that SIMK41 does not support KWP2000 over CAN or CCP - K-Line only.

### SIMK43 ✅ - **Full support**

Full support, including 8mbit dev ECUs and [OpenGK custom firmware](https://github.com/OpenGK-org/opengk-custom-firmware)

### SIM2K-47 ✅

**Full support**, including immobilizer. Tested only on 2008 i30 FD, units from other cars might fail to autoidentify but should still work fully - please let us know if you run into it.
BSL not tested but should work - same CPU and EEPROM.

### SIM2K-141 - ⚠️ no support yet

**No support yet**, but trivial to implement - same security algo, same protocol, CCP turned on by default with no key validation as in other ECUs. We have almost everything needed and support should be added soon. Only missing thing is offsets for the checksum - algo is believed to be the same. Contributions regarding the checksum definitions are welcome, hop on our discord!

### ME7 (1.6 Tiburon) - ❌ not supported, see below

Experimental support was achieved on a dev branch but due to massive differences compared to the Siemens/Continental units, it likely won't be merged upstream. BSL should work - same CPU and EEPROM

## Usage 

Connect your K-line/CANbus/J2534 adapter to your computer and the vehicle (or ECU for bench setup).
Pinouts for the Tiburon can be found at https://opengk.org. 

### GUI

Launch `python3 gui.py` 

Linux uses Qt's Fusion style with the system UI and monospace fonts. Windows
uses its native UI rendering and installed Consolas font. No font files or
separate font installation are required.


### CLI

See [Command line interface overview](docs/cli.md) for documentation 

### OpenGK high-speed K-Line

See [OpenGK high-speed K-Line](docs/high-speed-kline.md) for firmware requirements,
transfer timing and MTOS options.

### Optional KWP compression

Compatible OpenGK firmware advertises `OGKLZS01` and enables CRC16-checked LZSS
for ordinary calibration/program reads and writes, in both CLI and GUI. No new
option is needed. Other firmware retains standard KWP transfers. Compressed
blocks fit the existing KWP frame size; write acknowledgements are never blindly
replayed. The matching custom firmware extension is required for KWP, whereas
BSL uploads its shared codec to RAM without changing ECU firmware.

### Kernel sources

The OpenGK bootstrap, command kernel, flash drivers and SIMK43 RSW are maintained
as assembly source. The build generates their binaries and the MTOS CAN stage
under `build/out`; GitHub builds them before packaging.
See the [kernel and build instructions](docs/kernel.md) and [flash-driver documentation](docs/driver.md).
