"""Select a completed replay from the church's public Sunday playlist."""
import json
import re
from pathlib import Path
from urllib.request import Request, urlopen

PLAYLIST = "PLCvoph-bhBnNLj_RQziglMms29ENiAflq"
UNITS = dict(second=1, minute=60, hour=3600, day=86400, week=604800,
             month=2629800, year=31557600)


def named_values(tree, key):
    if isinstance(tree, dict):
        if key in tree:
            yield tree[key]
        for value in tree.values():
            yield from named_values(value, key)
    elif isinstance(tree, list):
        for value in tree:
            yield from named_values(value, key)


def service_manifest(html):
    match = re.search(r'var ytInitialData\s*=\s*', html)
    data, _ = json.JSONDecoder().raw_decode(html[match.end():])
    recordings = []
    upcoming = None
    for item in named_values(data['contents'], 'lockupViewModel'):
        video = item.get('contentId', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video):
            continue
        badges = list(named_values(item.get('contentImage'), 'thumbnailBadgeViewModel'))
        if upcoming is None and any(b.get('text', '').lower() == 'upcoming' for b in badges):
            upcoming = {'video': video, 'title': item['metadata']['lockupMetadataViewModel']['title']['content']}
        if not any(re.fullmatch(r'\d+(?::\d\d){1,2}', b.get('text', '')) for b in badges):
            continue
        for label in named_values(item.get('metadata'), 'accessibilityLabel'):
            age = re.fullmatch(r'Streamed (\d+) (second|minute|hour|day|week|month|year)s? ago', label, re.I)
            if age:
                title = item['metadata']['lockupMetadataViewModel']['title']['content']
                recordings.append((int(age[1]) * UNITS[age[2].lower()], {'video': video, 'title': title}))
                break
    if not recordings:
        raise RuntimeError('YouTube did not return a dated, completed service')
    services = [service for _, service in sorted(recordings, key=lambda entry: entry[0])]
    return {'video': services[0]['video'], 'services': services, 'upcoming': upcoming}


if __name__ == '__main__':
    request = Request(f'https://www.youtube.com/playlist?list={PLAYLIST}&hl=en',
                      headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'en-US,en'})
    with urlopen(request, timeout=30) as response:
        manifest = service_manifest(response.read().decode())
    Path('watch/latest.json').write_text(json.dumps(manifest) + '\n')
    print('Completed services:', len(manifest['services']))
