# CRT Video

Films, TV and AirPlay on a CRT television, from a Raspberry Pi over RGB SCART.

- AirPlay mirroring from a Mac or iPhone
- Films and TV episodes, re-encoded once on another computer and played from the Pi with a phone remote
- A photo slideshow when nothing is playing

## Hardware

Tested with a Sony KV-14T1U (14" Trinitron), a Raspberry Pi 4 and an OSA Electronics RGBerry SCART adapter (Rev. A1), at 576i/50 Hz. Nothing else has been tested end to end. It needs a TV with RGB on SCART that accepts a 15.625 kHz, 50 Hz signal, which in practice means a PAL set; there's no NTSC preset. [docs/hardware.md](docs/hardware.md) covers other TVs, adapters and Pi models.

## How it fits together

One process, `renderer/mirror-576i.py`, owns the picture. It switches the Pi's DPI output to 576i and shows a film, AirPlay or the slideshow, in that order of priority. The film player and phone remote are separate services.

576i needs a rebuilt `vc4` kernel module. Without it, AirPlay still works in a progressive 288p mode, but films and the slideshow don't.

## Setup

Start with [docs/setup.md](docs/setup.md). Everything else is optional:

- [AirPlay](docs/airplay.md)
- [Slideshow](docs/slideshow.md) (needs 576i)
- [Films and the phone remote](docs/films.md) (needs 576i), then [remote access](docs/remote-access.md)
- [Network library](docs/network-library.md), for films on an SMB share
- [Bluetooth headphones](docs/headphones.md)

All settings are listed in [docs/configuration.md](docs/configuration.md).

## Status

- Verified on the reference TV: 576i with the flicker filter, AirPlay, prepared films, the network library and headphones. See [what has been verified](docs/hardware.md#what-has-been-verified).
- Direct playback of unprepared files is experimental and has been tried with one SD episode.
- The install steps are adapted from the reference build and haven't been run on a freshly flashed Pi.

## Tests

```sh
tests/run-headless.sh
```

Runs without a Pi or TV. Needs Python 3.10+, a C compiler, ffmpeg with libx264 and Node. It covers the renderer's C helpers, the slideshow, the film player against a simulated 50 Hz display, the remote's access checks and the encoder. It doesn't check the picture on a TV.

`tools/make-demo-assets.py` generates demo slides, a film, a two-episode series and a catalogue from ffmpeg test sources. No real photos or films are included.

## Licence

MIT, see [LICENSE](LICENSE). The Archivo font in `controller/web/fonts/` is under the SIL Open Font License (`OFL.txt`). The VC4 kernel module change is GPL-2.0, like the kernel it modifies.
