"""Select a completed replay from the church's public Sunday playlist."""
import json
import re
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

PLAYLIST = "PLCvoph-bhBnNLj_RQziglMms29ENiAflq"
CHANNEL_URL = "https://www.youtube.com/@NewHopeIntCC/streams?hl=en"
PLAYLIST_URL = f"https://www.youtube.com/playlist?list={PLAYLIST}&hl=en"
UNITS = dict(second=1, minute=60, hour=3600, day=86400, week=604800,
             month=2629800, year=31557600)


class YouTubeDataError(RuntimeError):
    """YouTube returned no usable structured data."""


def named_values(tree, key):
    if isinstance(tree, dict):
        if key in tree:
            yield tree[key]
        for value in tree.values():
            yield from named_values(value, key)
    elif isinstance(tree, list):
        for value in tree:
            yield from named_values(value, key)


def items(html):
    # YouTube has used both a variable and window-property assignments.
    # An unexpected consent/interstitial page may contain neither.
    pattern = r"""(?:\bwindow\s*\[\s*['"]ytInitialData['"]\s*\]|\b(?:window\.)?ytInitialData)\s*=\s*"""
    found = False
    for match in re.finditer(pattern, html):
        found = True
        try:
            data, _ = json.JSONDecoder().raw_decode(html[match.end():])
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get('contents'), (dict, list)):
            return [
                item for item in named_values(data['contents'], 'lockupViewModel')
                if isinstance(item, dict)
            ]
    if not found:
        raise YouTubeDataError('YouTube page did not contain ytInitialData')
    raise YouTubeDataError('YouTube page did not contain usable playlist/channel JSON')


def video_details(item):
    video = item.get('contentId')
    if not isinstance(video, str) or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video):
        return None
    titles = named_values(item.get('metadata'), 'lockupMetadataViewModel')
    for metadata in titles:
        if not isinstance(metadata, dict):
            continue
        title = metadata.get('title')
        if isinstance(title, dict) and isinstance(title.get('content'), str):
            if title['content'].strip():
                return {'video': video, 'title': title['content']}
    return None


def item_badges(item):
    return [
        badge for badge in named_values(item.get('contentImage'), 'thumbnailBadgeViewModel')
        if isinstance(badge, dict)
    ]


def badge_text(badge):
    value = badge.get('text')
    return value if isinstance(value, str) else ''


def channel_live(html):
    for item in items(html):
        details = video_details(item)
        if details and any(is_live_badge(badge) for badge in item_badges(item)):
            return details
    return None


def service_manifest(html, streams_html=None):
    recordings = []
    live = None
    upcoming = None
    for item in items(html):
        details = video_details(item)
        if not details:
            continue
        badges = item_badges(item)
        if any(is_live_badge(b) for b in badges):
            live = details
            continue
        if any(badge_text(b).lower() == 'upcoming' for b in badges):
            if upcoming is None:
                upcoming = details
            continue
        if not any(re.fullmatch(r'\d+(?::\d\d){1,2}', badge_text(b)) for b in badges):
            continue
        for label in named_values(item.get('metadata'), 'accessibilityLabel'):
            if not isinstance(label, str):
                continue
            age = re.fullmatch(r'Streamed (\d+) (second|minute|hour|day|week|month|year)s? ago', label, re.I)
            if age:
                recordings.append((int(age[1]) * UNITS[age[2].lower()], details))
                break
    if not recordings:
        raise YouTubeDataError('YouTube did not return a dated, completed service')
    services = [service for _, service in sorted(recordings, key=lambda entry: entry[0])]
    if streams_html and not live:
        live = channel_live(streams_html)
    manifest = {'video': services[0]['video'], 'services': services, 'upcoming': upcoming, 'live': live}
    if live:
        manifest['liveCheckedAt'] = int(time.time())
    return manifest


def is_live_badge(badge):
    return (badge_text(badge).upper() in ('LIVE', 'LIVE NOW')
            or badge.get('badgeStyle') == 'THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE')


def read_page(url):
    request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'en-US,en'})
    with urlopen(request, timeout=30) as response:
        return response.read().decode()


def read_and_parse(url, parser, attempts=3):
    """Retry both network and parsing failures with bounded backoff."""
    for attempt in range(1, attempts + 1):
        try:
            return parser(read_page(url))
        except (OSError, UnicodeError, YouTubeDataError) as error:
            print(f'Attempt {attempt}/{attempts} for {url}: {error}', file=sys.stderr)
            if attempt == attempts:
                raise YouTubeDataError(f'Unable to refresh {url} after {attempts} attempts') from error
            time.sleep(2 ** attempt)


def refresh(path=Path('watch/latest.json')):
    # Do not write anything until a valid completed service is confirmed.
    # If every playlist attempt fails, the last published recording stays intact.
    manifest = read_and_parse(PLAYLIST_URL, service_manifest)
    if not manifest['live']:
        try:
            live = read_and_parse(CHANNEL_URL, channel_live)
        except YouTubeDataError as error:
            # The channel lookup is supplemental; a good playlist is still usable.
            print(f'::warning::Channel listing unavailable: {error}', file=sys.stderr)
        else:
            if live:
                manifest['live'] = live
                manifest['liveCheckedAt'] = int(time.time())
    path.write_text(json.dumps(manifest) + '\n')
    print('Completed services:', len(manifest['services']), 'Live:', manifest['live'])
    return manifest


if __name__ == '__main__':
    try:
        refresh()
    except YouTubeDataError as error:
        print(f'::error::{error}. Last published recording retained.', file=sys.stderr)
        sys.exit(1)
