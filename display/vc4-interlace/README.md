# VC4 module with interlaced DPI

The stock `vc4` driver rejects interlaced modes on the DPI output. `vc4-dpi-allow-interlace.patch` removes that check, and the 576i renderer needs a `vc4.ko` built with it, installed as an override beside the stock module. The patch is GPL-2.0, like the kernel.

## Build

On the Pi:

```sh
bash display/vc4-interlace/build-module
```

This installs the running kernel's headers, downloads that kernel's Raspberry Pi OS source package, applies the patch and builds only the `vc4` driver. It needs about 1.5 GB free while it runs and leaves `~/vc4-build/vc4.ko`. Pass a kernel version (`uname -r` format) to build for a kernel that isn't running yet.

## Check and install

```sh
bash display/vc4-interlace/check-module ~/vc4-build/vc4.ko
sudo install -D -m 0644 ~/vc4-build/vc4.ko /lib/modules/$(uname -r)/updates/crt-576i/vc4.ko
sudo depmod && sudo reboot
```

`check-module` doesn't load anything. It checks the stock module path, `vermagic`, imported symbol CRCs and that no initramfs carries its own `vc4.ko`, then prints the new `srcversion`. After the reboot, `cat /sys/module/vc4/srcversion` should print the same value; put it in `CRT_VC4_SRCVERSION`.

Try it from a spare microSD card first.

## Known working

- Raspberry Pi 4, Raspberry Pi OS Bookworm, kernels `6.12.109+rpt-rpi-v8` and `6.12.119+rpt-rpi-v8`
- `build-module` has been run for `6.12.119+rpt-rpi-v8` in a Bookworm arm64 container, not yet on a Pi

## Kernel updates

A new kernel loads the stock module, `start-576i` exits and the progressive receiver starts. Run `build-module` and the steps above again, and update `CRT_VC4_SRCVERSION`. Alternatively, hold the kernel package with `apt-mark hold`.

## Revert to stock

```sh
sudo rm /lib/modules/$(uname -r)/updates/crt-576i/vc4.ko
sudo depmod && sudo reboot
```
