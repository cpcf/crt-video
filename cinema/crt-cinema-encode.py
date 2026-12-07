#!/usr/bin/env python3
"""Prepare a film for the CRT: 720x576 25 fps H.264 plus a crt.json metadata sidecar.

Runs on any x86_64 or arm64 machine with Docker (default) or a local ffmpeg.
  CRT_ENCODER=docker  ffmpeg/ffprobe from the Jellyfin image (jellyfin-ffmpeg has zscale,
                      tonemap, loudnorm and libfdk_aac), started as a throwaway container
                      with the library mounted read-only. Override with CRT_FFMPEG_IMAGE.
  CRT_ENCODER=local   ffmpeg/ffprobe from PATH. Needs zscale (libzimg); uses libfdk_aac
                      when present, otherwise ffmpeg's built-in aac encoder.
CRT_LIB is the videos root (for example holding Film/ and TV/), CRT_OUT the CRT output tree.
CRT_AUDIO_ORDER (e.g. "jpn,eng") lists preferred audio languages first; CRT_SUB_LANGS
(default "eng") the subtitle languages to keep.

  crt-cinema-encode.py "$CRT_LIB/Film/Example Film (1950)"
  crt-cinema-encode.py --start 600 --duration 120 --suffix clip "<film dir>"
  crt-cinema-encode.py --name "Example Series/S01E01" --series "Example Series" --season 1 --episode 1 \
      --tune film "$CRT_LIB/TV/Example Series/Season 1/<episode file>"
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections import Counter

LIB = Path(os.environ.get('CRT_LIB', '/srv/media/videos'))
OUT = Path(os.environ.get('CRT_OUT', '/srv/media/videos/CRT'))
CPUS = os.environ.get('CRT_CPUS', '4')
THREADS = os.environ.get('CRT_THREADS', '4')
LOCAL = os.environ.get('CRT_ENCODER', 'docker') == 'local'
IMAGE = os.environ.get('CRT_FFMPEG_IMAGE', 'jellyfin/jellyfin:latest')
FFBIN = '/usr/lib/jellyfin-ffmpeg'
# Paths as ffmpeg sees them: container mounts, or the real folders for a local ffmpeg.
IN_ROOT = str(LIB) if LOCAL else '/in'
OUT_ROOT = str(OUT) if LOCAL else '/out'
AUDIO_ORDER = [x for x in os.environ.get('CRT_AUDIO_ORDER', '').split(',') if x]
SUB_LANGS = {x for x in os.environ.get('CRT_SUB_LANGS', 'eng').split(',') if x}

# 720x576 raster at 13.5 MHz, so BT.601 625-line pixel aspect applies.
PAR = 59 / 54
# Visible area verified on the reference TV (desktop inset 640x544 at 38,14). Adjust for yours.
SAFE = (38, 14, 640, 544)
# DVD-like: full 4:3 active width (702 samples), centred on the same point.
FULL_W = 702


def even(x):
    return int(round(x / 2)) * 2


def run_tool(tool, args, capture=True, log=None):
    """Run ffmpeg/ffprobe locally or inside a throwaway container."""
    # --cpu-shares: docker ignores the caller's nice, so yield to other containers this way.
    cmd = [tool] + args if LOCAL else ['docker', 'run', '--rm', '-i', '--label', 'crt-cinema=1', '--cpus', CPUS, '--cpu-shares', '256',
           '--network', 'none',
           '-v', f'{LIB}:/in:ro', '-v', f'{OUT}:/out',
           '--entrypoint', f'{FFBIN}/{tool}', IMAGE] + args
    if capture:
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    with open(log, 'a') if log else open(os.devnull, 'w') as f:
        f.write('$ ' + shlex.join(cmd) + '\n')
        f.flush()
        ionice = ['ionice', '-c3'] if shutil.which('ionice') else []
        return subprocess.run(['nice', '-n', '15'] + ionice + cmd, stdin=subprocess.DEVNULL,
                              stdout=f, stderr=f).returncode


def probe(path):
    return json.loads(run_tool('ffprobe', ['-v', 'error', '-show_streams', '-show_format', '-of', 'json', path]))


def detect_crop(path, w, h, duration, hdr):
    """Find the picture inside any baked-in letterbox from 20 short samples across the film."""
    limit = '0.1' if hdr else '24'     # 10-bit PQ needs a fractional limit
    times = [duration * (i + 0.5) / 20 for i in range(20)]
    script = '; '.join(
        f'{FFBIN}/ffmpeg -hide_banner -nostats -ss {t:.1f} -i "$1" -frames:v 6 -an -sn '
        f'-vf cropdetect=limit={limit}:round=2:reset=1 -f null - 2>&1 | grep -o "crop=[0-9:]*" | tail -1'
        for t in times)
    if LOCAL:
        script = script.replace(f'{FFBIN}/ffmpeg', 'ffmpeg')
        cmd = ['/bin/sh', '-c', script, 'sh', path]
    else:
        cmd = ['docker', 'run', '--rm', '-i', '--label', 'crt-cinema=1', '--cpus', CPUS, '--network', 'none',
               '-v', f'{LIB}:/in:ro', '--entrypoint', '/bin/sh', IMAGE, '-c', script, 'sh', path]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout
    crops = Counter(re.findall(r'crop=(\d+:\d+:\d+:\d+)', out))
    # Tallest crop seen in at least 3 samples: dark scenes crop too tightly, so prefer the largest
    # common picture rather than the most frequent one.
    best = None
    for c, n in crops.items():
        cw, ch, cx, cy = map(int, c.split(':'))
        if n >= 3 and cw >= w * 0.9 and ch >= h * 0.6 and (best is None or ch > best[1]):
            best = (w, ch, 0, cy)        # keep full width: dark edges fool cropdetect
    return best or (w, h, 0, 0)


def layout(dar, mode):
    """Picture rectangle (x, y, w, h) inside the 720x576 raster for a display aspect."""
    if mode == 'safe':
        sx, sy, sw, sh = SAFE
        w = sw
        h = even(w * PAR / dar)
        if h > sh:
            h = sh
            w = even(h * dar / PAR)
    else:  # full
        sx, sy, sw, sh = 9, 0, FULL_W, 576
        w = FULL_W
        h = even(w * PAR / dar)
        if h > 576:
            h = 576
            w = even(h * dar / PAR)
    cx, cy = SAFE[0] + SAFE[2] / 2, SAFE[1] + SAFE[3] / 2  # 358, 286: the TV's centre
    return (even(cx - w / 2), even(cy - h / 2), w, h)


def pick_audio(streams):
    """First non-commentary track per language; CRT_AUDIO_ORDER languages first, then source order."""
    seen, picks = set(), []
    for s in streams:
        if s['codec_type'] != 'audio':
            continue
        tags = s.get('tags', {})
        title = tags.get('title', '')
        if re.search(r'comment', title, re.I):
            continue
        lang = tags.get('language', 'und')
        if lang in seen:
            continue
        seen.add(lang)
        picks.append(s)
    order = {lang: i for i, lang in enumerate(AUDIO_ORDER)}
    return sorted(picks, key=lambda s: order.get(s.get('tags', {}).get('language', 'und'), len(order)))


def pick_subs(streams):
    """Subtitle tracks in CRT_SUB_LANGS (up to three), skipping commentary."""
    picks = []
    for s in streams:
        if s['codec_type'] != 'subtitle':
            continue
        tags = s.get('tags', {})
        if tags.get('language') not in SUB_LANGS or re.search(r'comment', tags.get('title', ''), re.I):
            continue
        if s['codec_name'] not in ('dvd_subtitle', 'hdmv_pgs_subtitle', 'ass', 'subrip', 'ssa', 'mov_text'):
            continue
        picks.append(s)
    return picks[:3]


def aac_encoder():
    if not LOCAL:
        return 'libfdk_aac'
    try:
        encoders = subprocess.run(['ffmpeg', '-hide_banner', '-encoders'], capture_output=True, text=True).stdout
    except OSError:
        sys.exit('CRT_ENCODER=local needs ffmpeg on PATH')
    return 'libfdk_aac' if ' libfdk_aac ' in encoders else 'aac'


AAC = 'libfdk_aac'


def main():
    global AAC
    AAC = aac_encoder()
    ap = argparse.ArgumentParser()
    ap.add_argument('source', help='film directory, or a video file with --name')
    ap.add_argument('--name', help='output path under CRT_OUT, e.g. "Example Series/S01E01"')
    ap.add_argument('--series')
    ap.add_argument('--season', type=int)
    ap.add_argument('--episode', type=int)
    ap.add_argument('--episode-title', default='')
    ap.add_argument('--frame', choices=('safe', 'full'), default='safe')
    ap.add_argument('--tune', default='animation')
    ap.add_argument('--crf', default='16')
    ap.add_argument('--start', type=float)
    ap.add_argument('--duration', type=float)
    ap.add_argument('--suffix', default='')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()

    source = Path(a.source)
    if source.is_dir():
        vids = sorted(p for p in source.iterdir() if p.suffix.lower() in ('.mkv', '.mp4', '.m4v', '.avi'))
        if not vids:
            sys.exit(f'No video in {source}')
        src, name = vids[0], source.name
    else:
        if not a.name:
            sys.exit('--name is required for a single video file')
        src, name = source, a.name
    if a.name:
        name = a.name
    if '..' in Path(name).parts or name.startswith('/'):
        sys.exit('Bad --name')
    rel = IN_ROOT + '/' + str(src.relative_to(LIB))
    info = probe(rel)
    streams = info['streams']
    v = next(s for s in streams if s['codec_type'] == 'video' and s.get('disposition', {}).get('attached_pic') != 1)
    w, h = int(v['width']), int(v['height'])
    num, den = map(int, v['r_frame_rate'].split('/'))
    fps = num / den
    hdr = v.get('color_transfer') in ('smpte2084', 'arib-std-b67')
    duration = float(info['format']['duration'])
    sar = v.get('sample_aspect_ratio', '1:1')
    sn, sd = (map(int, sar.split(':')) if sar not in ('0:1', 'N/A') else (1, 1))

    if 23.5 < fps < 24.5:
        speed = 25 / fps          # PAL speed-up, pitch preserved
    elif 24.5 <= fps <= 25.5:
        speed = 1.0
    else:
        speed = 1.0               # 30/60 fps sources: drop frames to 25 instead

    interlaced = v.get('field_order') in ('tt', 'bb', 'tb', 'bt')
    print(f'{name}: {w}x{h} {fps:.3f} fps, HDR={hdr}, interlaced={interlaced}, {duration/60:.1f} min, '
          f'speed x{speed:.5f}', flush=True)
    # PAL standard-definition 4:3 (DVD rips): already sampled for this raster, so pass it
    # through pixel for pixel, centred, with no scaling. The TV's overscan crops it the way
    # broadcasts were meant to be seen.
    native = (24.5 <= fps <= 25.5 and 680 <= w <= 720 and 540 <= h <= 576 and not hdr
              and 1.22 <= w * sn / (h * sd) <= 1.45)
    vf = ['bwdif=mode=send_frame'] if interlaced else []
    vf += [f'fps={num}/{den}'] if speed != 1.0 else ['fps=25']
    if native:
        cw, ch, cx, cy = w, h, 0, 0
        dar = w * sn / (h * sd)
        pw, ph = w, h
        x, y = even((720 - w) / 2), even((576 - h) / 2)
        a.frame = 'native'
    else:
        cw, ch, cx, cy = detect_crop(rel, w, h, duration, hdr)
        dar = cw * sn / (ch * sd)
        x, y, pw, ph = layout(dar, a.frame)
    print(f'  crop {(cw, ch, cx, cy)} -> picture {pw}x{ph} at {x},{y} ({a.frame}), display aspect {dar:.3f}',
          flush=True)
    if (cw, ch) != (w, h):
        vf.append(f'crop={cw}:{ch}:{cx}:{cy}')
    if hdr:
        # HDR10 -> SDR with 100-nit reference white and a Mobius curve. On one 4K HDR test title,
        # tonemapx/bt2390 left diffuse white at ~50% grey; this reads as a normal SDR grade.
        # Shrink to ~1.5x the target width first (still PQ) so the float tone mapping is cheap.
        vf += [f'zscale=w={even(pw * 1.5)}:h={even(pw * 1.5 * ch / cw)}:filter=spline36',
               'zscale=t=linear:npl=100', 'format=gbrpf32le', 'zscale=p=bt709',
               'tonemap=mobius:param=0.3:desat=0', 'zscale=t=bt709:m=bt709:r=tv', 'format=yuv420p']
    if native:
        vf += ['format=yuv420p', f'pad=720:576:{x}:{y}:black', 'setsar=59/54']
    else:
        vf += [f'zscale=w={pw}:h={ph}:filter=spline36:min=709:pin=709:tin=709:rin=tv'
               f':m=470bg:p=709:t=709:r=tv',
               'format=yuv420p', f'pad=720:576:{x}:{y}:black', 'setsar=59/54']
    if speed != 1.0:
        vf.append('setpts=N/(25*TB)')

    audio = pick_audio(streams)
    subs = pick_subs(streams)
    out_name = name + (f' [{a.suffix}]' if a.suffix else '')
    base = Path(out_name).name
    out_dir = OUT / out_name
    out_file = f'{OUT_ROOT}/{out_name}/{base}.mkv'
    tmp_file = f'{OUT_ROOT}/{out_name}/.{base}.partial.mkv'
    log = out_dir / 'encode.log'

    args = ['-hide_banner', '-nostdin', '-y', '-stats_period', '30']
    seek = []
    if a.start:
        seek += ['-ss', str(a.start)]
    if a.duration:
        seek += ['-t', str(a.duration)]
    args += seek + ['-i', rel]
    if subs:
        args += seek + ['-itsscale', f'{1/speed:.9f}', '-i', rel]
    args += ['-map', '0:v:0', '-vf', ','.join(vf),
             '-c:v', 'libx264', '-preset', 'slow', '-crf', a.crf, '-tune', a.tune,
             '-profile:v', 'high', '-level', '3.1', '-g', '50', '-keyint_min', '25',
             '-x264-params', f'threads={THREADS}',
             '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt470bg', '-color_range', 'tv',
             '-r', '25']
    meta_audio = []
    for i, s in enumerate(audio):
        tags = s.get('tags', {})
        ch_in = int(s.get('channels', 2))
        af = []
        if ch_in > 2:
            af.append('aresample=out_chlayout=stereo:clev=1.0:slev=0.7:lfe_mix_level=0')
        elif ch_in == 1:
            af.append('aresample=out_chlayout=stereo')
        if speed != 1.0:
            af.append(f'atempo={speed:.9f}')
        af += ['loudnorm=I=-16:LRA=7:TP=-1.5', 'aresample=48000']
        args += ['-map', f'0:{s["index"]}', f'-filter:a:{i}', ','.join(af),
                 f'-c:a:{i}', AAC, f'-b:a:{i}', '160k', f'-ac:a:{i}', '2',
                 f'-metadata:s:a:{i}', f'language={tags.get("language", "und")}']
        if tags.get('title'):
            args += [f'-metadata:s:a:{i}', f'title={tags["title"]}']
        meta_audio.append({'stream': i, 'language': tags.get('language', 'und'),
                           'title': tags.get('title', ''), 'source_channels': ch_in})
    meta_subs = []
    for i, s in enumerate(subs):
        tags = s.get('tags', {})
        text = s['codec_name'] in ('ass', 'subrip', 'ssa', 'mov_text')
        args += ['-map', f'1:{s["index"]}', f'-c:s:{i}', 'srt' if s['codec_name'] == 'mov_text' else 'copy',
                 f'-metadata:s:s:{i}', 'language=eng']
        if tags.get('title'):
            args += [f'-metadata:s:s:{i}', f'title={tags["title"]}']
        canvas = None
        if not text:
            cwid, chei = s.get('width'), s.get('height')
            canvas = [int(cwid), int(chei)] if cwid and chei else [w, 1080 if w == 1920 else h]
        meta_subs.append({'stream': i, 'title': tags.get('title', ''), 'kind': 'text' if text else 'bitmap',
                          'codec': s['codec_name'], 'canvas': canvas})
    args += ['-map_chapters', '-1',
             '-metadata', f'title={a.series or name}', '-f', 'matroska', tmp_file]

    meta = {
        'title': a.series or re.sub(r'\s*\(\d{4}\)$', '', name),
        'year': None if a.series else (re.search(r'\((\d{4})\)$', name) or [None, None])[1],
        'file': f'{base}.mkv', 'source': str(src), 'source_video': f'{w}x{h} {v["codec_name"]} {fps:.3f}fps',
        'hdr_tonemapped': hdr, 'speed': speed, 'frame': a.frame,
        'source_crop': [cw, ch, cx, cy], 'source_picture': [w, h],
        'picture': {'x': x, 'y': y, 'w': pw, 'h': ph},
        'duration': ((a.duration or (duration - (a.start or 0))) / speed),
        'audio': meta_audio, 'subtitles': meta_subs,
        'encoded': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
    }
    if a.series:
        meta.update({'series': a.series, 'season': a.season, 'episode': a.episode,
                     'episode_title': a.episode_title})
    if a.dry_run:
        print(shlex.join(args))
        print(json.dumps(meta, indent=1))
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    rc = run_tool('ffmpeg', args, capture=False, log=log)
    if rc:
        sys.exit(f'ffmpeg failed ({rc}); see {log}')
    os.replace(out_dir / f'.{base}.partial.mkv', out_dir / f'{base}.mkv')
    meta['encode_seconds'] = round(time.time() - t0)
    # A still for the remote's film list, from a third of the way in.
    run_tool('ffmpeg', ['-v', 'error', '-y', '-ss', f'{meta["duration"] * 0.33:.1f}', '-i', out_file,
                        '-vf', f'crop={pw}:{ph}:{x}:{y},scale=480:{even(480 / dar)}', '-frames:v', '1', '-q:v', '4',
                        f'{OUT_ROOT}/{out_name}/still.jpg'], capture=False, log=log)
    (out_dir / 'crt.json').write_text(json.dumps(meta, indent=1) + '\n')
    print(f'  done in {meta["encode_seconds"]} s -> {out_dir}', flush=True)


if __name__ == '__main__':
    main()
