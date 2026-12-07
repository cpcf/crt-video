# Slideshow

Shows photos when nothing else is playing: each slide holds for 60 s and crossfades over 3 s, dimmed to 75% to limit wear on the tube. AirPlay and films take over the screen when they start.

## Needs

- [Setup](setup.md) with 576i
- `ffmpeg` on the Pi

## Install

A slideshow is a folder of 720×576 JPEGs with numbered names (`001.jpg`, `002.jpg`, ...) and a `manifest.json` listing them in order: `[{"file": "001.jpg"}, {"file": "002.jpg"}]`. Try it with the demo deck:

```sh
python3 tools/make-demo-assets.py build/demo
sudo install -d /var/lib/crt-576i/slides
sudo cp build/demo/slides/* /var/lib/crt-576i/slides/
sudo systemctl restart uxplay-576i
```

Slides are shown full-frame, so leave a border for overscan. To convert a photo into the same 640×544 area as films:

```sh
ffmpeg -i photo.jpg -vf "scale=640:544:force_original_aspect_ratio=decrease,pad=640:544:(ow-iw)/2:(oh-ih)/2:black,pad=720:576:38:14:black" -q:v 3 001.jpg
```

The folder is set by `CRT_SLIDES`. Dimming is `DIM` in `renderer/idle_slideshow.py`.

## Check

`journalctl -u uxplay-576i -f` shows `Slide Projector: 1/6`, then `2/6` a minute later. After an AirPlay session, the slideshow comes back about 8 s after the last frame.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Invalid slideshow manifest` | It needs two or more unique names of three or more digits plus `.jpg`, such as `001.jpg` |
| `Unexpected slide frame size` | Convert the slide to exactly 720×576 |
