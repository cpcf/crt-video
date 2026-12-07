#!/usr/bin/env python3
"""Export film and series metadata plus poster paths from Jellyfin, for the CRT remote's catalogue.

Runs on the Jellyfin host. Reads a private copy of jellyfin.db (never the live file), writes
catalog.json and art.tar (original posters) into OUT. build-catalog.sh resizes the posters and ships
both to the Pi. Tested against one Jellyfin 10.x database; the schema may differ in other versions.

  JELLYFIN_CONFIG   Jellyfin's config folder on the host (default /srv/appdata/jellyfin)
  JELLYFIN_LIBRARY  library root as Jellyfin's container sees it (default /data/videos/)
"""
import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile

JF = os.environ.get('JELLYFIN_CONFIG', '/srv/appdata/jellyfin')
VIDEOS = os.environ.get('JELLYFIN_LIBRARY', '/data/videos/')   # as Jellyfin's container sees it
TYPES = {'MediaBrowser.Controller.Entities.Movies.Movie': 'film',
         'MediaBrowser.Controller.Entities.TV.Series': 'series'}


def main(out):
    with tempfile.TemporaryDirectory() as tmp:
        for name in os.listdir(f'{JF}/data'):
            if name.startswith('jellyfin.db'):
                shutil.copy2(f'{JF}/data/{name}', tmp)
        db = sqlite3.connect(f'file:{tmp}/jellyfin.db?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        items, posters = [], {}
        rows = db.execute('select Id, Type, Name, Path, Genres, OfficialRating, ProductionYear, RunTimeTicks, '
                          'Tagline, Overview, CommunityRating from BaseItems where Type in (?, ?)', tuple(TYPES))
        for r in rows:
            path = r['Path'] or ''
            if not path.startswith(VIDEOS):
                continue
            rel = path[len(VIDEOS):]
            kind = TYPES[r['Type']]
            # The CRT library names films after their source folder and series after the series folder.
            folder = os.path.basename(os.path.dirname(rel)) if kind == 'film' else os.path.basename(rel)
            item = {
                'kind': kind, 'title': r['Name'], 'year': r['ProductionYear'], 'folder': folder,
                'genres': [g for g in (r['Genres'] or '').split('|') if g][:3],
                'rating': r['OfficialRating'],
                'runtime': round((r['RunTimeTicks'] or 0) / 6e8) or None,
                'tagline': r['Tagline'], 'overview': r['Overview'],
                'score': round(r['CommunityRating'], 1) if r['CommunityRating'] else None,
            }
            if kind == 'series':
                item['episodes'] = db.execute("select count(*) from BaseItems where SeriesId=? and Type like '%.Episode'",
                                              (r['Id'],)).fetchone()[0]
            img = db.execute('select Path from BaseItemImageInfos where ItemId=? and ImageType=0', (r['Id'],)).fetchone()
            if img and img[0].startswith('/config/'):
                local = f"{JF}/{img[0][len('/config/'):]}"
                if os.path.isfile(local):
                    name = r['Id'].replace('-', '').lower()
                    posters[name] = local
                    item['art'] = name
            items.append(item)
    items.sort(key=lambda i: i['title'].lower())
    os.makedirs(out, exist_ok=True)
    with open(f'{out}/catalog.json', 'w') as f:
        json.dump(items, f, ensure_ascii=False, separators=(',', ':'))
    with tarfile.open(f'{out}/art.tar', 'w') as t:
        for name, local in posters.items():
            t.add(local, arcname=name + os.path.splitext(local)[1].lower())
    print(f'{len(items)} titles, {len(posters)} posters', file=sys.stderr)


if __name__ == '__main__':
    main(sys.argv[1])
