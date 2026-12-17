# OpenGK flash drivers

BSL and MTOS use the generated OpenGK flash drivers to identify, erase and
program supported flash chips.

## Driver selection

Leave **Flash driver** on **Auto** in the BSL tab.
The CLI default is `--bsl-driver auto`.

Use a manual override only if you know the board's flash wiring:

| Selection | Board type |
|---|---|
| `i4` | SIMK43 2.0 crossed-data-line layout |
| `v6` | V6 linear-data-line layout |

The detected chip capacity must match the image. Top-boot chips are read-only.

## Source builds

The sources are in `assets/kernel/`:

- `flash_driver.inc` contains shared flash operations.
- `simk4x_driver_i4_a29fx00bx.a66` selects the I4 driver.
- `simk4x_driver_v6_a29fx00bx.a66` selects the V6 driver.

Use the [shared build](kernel.md#build-and-check) to generate the driver files.
Release packages include them. BSL and MTOS use the same I4 driver, including
watchdog servicing during erase.
