# Build the loader assets

Release packages include the generated loader binaries. A source checkout must
build them before BSL, MTOS or RSW can run.

## Build and check

Install the normal requirements and the assembler version used by this release:

```sh
python3 -m pip install -r requirements.txt openc166==0.7.95
python3 tools/build.py
```

On Windows, use `python` instead of `python3`. If make is installed,
`make build` runs the same build.

Run the build again after a source update. The output files are placed in
`build/out/assets/`. Assembly listings and symbol maps are placed in
`build/out/listings/`. `build/out/SHA256SUMS` contains the file hashes.

Normal operations load these generated assets. They do not assemble code and
do not require openc166 at runtime. If an asset is missing, rebuild the checkout
or reinstall the release package.

## Source layout

| Location | Purpose |
|---|---|
| `assets/kernel/` | Bootstrap, command kernel and flash drivers |
| `assets/mtos/` | RAM entry loaders, transports and memory helpers |
| `assets/rsw/` | Native RSW sources |
| `tools/build.py` | Shared asset build |
| `flasher/mtos/payloads.py` | Load generated payloads and fill their parameters |

The build creates the bootstrap, kernel, flash drivers, CAN stage, RAM
transports, compression helpers and payload manifest. GitHub builds these assets
before it creates the Windows package.

See [flash drivers](driver.md) for driver selection, and the
[BSL](bsl.md), [MTOS](mtos.md) and [RSW](rsw.md) guides for operation.
