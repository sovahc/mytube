import json
import os
import re
import subprocess

import db

FEEDS = {'rec': ':ytrec', 'history': 'https://www.youtube.com/feed/history'}
SUBSCRIPTIONS = 'https://www.youtube.com/feed/channels'
VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
SUB_LANGS = 'en-orig,ru-orig'
LANG_ORDER = ('ru-orig', 'en-orig', 'en', 'ru')

KEEP_FIELDS = (
    'id', 'title', 'uploader', 'channel', 'channel_id', 'duration', 'upload_date',
    'description', 'categories', 'tags', 'language',
    'view_count', 'like_count', 'comment_count', 'channel_follower_count',
)


def pull(url, limit):
    """A flat listing of anything YouTube calls a playlist: the front page, the history,
    a search, a channel. Cookies are what makes the first two personal."""
    out = subprocess.run([
        'yt-dlp', '--flat-playlist', '--no-warnings',
        '--proxy', db.CONFIG['proxy'], '--cookies-from-browser', db.CONFIG['cookies'],
        '--print', '%(id)s\t%(duration)s\t%(channel_id,playlist_channel_id)s'
        '\t%(channel,playlist_channel)s\t%(title)s',
        '--playlist-end', str(limit), url,
    ], capture_output=True, text=True, timeout=900)
    rows = []
    for line in out.stdout.splitlines():
        parts = line.split('\t', 4)
        if len(parts) != 5 or not VIDEO_ID.match(parts[0]):
            continue
        duration = int(float(parts[1])) if parts[1] not in ('NA', 'None') else None
        rows.append((parts[0], parts[4], duration,
                     parts[2] if parts[2].startswith('UC') else None,
                     None if parts[3] == 'NA' else parts[3]))
    return rows


def feed(conn, limit):
    counts = {}
    for source, url in FEEDS.items():
        rows = pull(url, limit)
        known = {row[0] for row in conn.execute('select id from video')}
        db.add_videos(conn, rows, source)
        if source == 'history':
            conn.executemany('insert or ignore into history (video_id, watched_at) values (?,?)',
                             [(row[0], db.now()) for row in rows])
            conn.commit()
        counts[source] = (len(rows), len([row for row in rows if row[0] not in known]))
    return counts


def subscriptions(conn):
    """The channels the viewer chose himself. Cheap, so it is refreshed whole rather than
    merged — a channel dropped from the page is a channel he unsubscribed from."""
    out = subprocess.run([
        'yt-dlp', '--flat-playlist', '--no-warnings',
        '--proxy', db.CONFIG['proxy'], '--cookies-from-browser', db.CONFIG['cookies'],
        '--print', '%(channel_id)s\t%(channel)s', SUBSCRIPTIONS,
    ], capture_output=True, text=True, timeout=900)
    rows = [tuple(line.split('\t', 1)) for line in out.stdout.splitlines() if line.startswith('UC')]
    conn.execute('update channel set subscribed = 0')
    conn.executemany(
        'insert into channel (channel_id, name, subscribed, seen_at) values (?,?,1,?)'
        ' on conflict(channel_id) do update set name=excluded.name, subscribed=1',
        [(channel_id, name, db.now()) for channel_id, name in rows])
    conn.commit()
    return len(rows)


def search(conn, text):
    depth = db.CONFIG['search_depth']
    rows = pull(f'ytsearch{depth}:{text}', depth)
    known = {row[0] for row in conn.execute('select id from video')}
    fresh = len([row for row in rows if row[0] not in known])
    db.add_videos(conn, rows, 'search')
    conn.executemany('insert or ignore into hit (query, video_id) values (?,?)',
                     [(text, row[0]) for row in rows])
    conn.execute('insert into query (query, asked_at, found, new) values (?,?,?,?)'
                 ' on conflict(query) do update set asked_at=excluded.asked_at,'
                 ' found=excluded.found, new=excluded.new',
                 (text, db.now(), len(rows), fresh))
    conn.commit()
    return rows


def channel_url(reference):
    if reference.startswith('UC'):
        reference = 'https://www.youtube.com/channel/' + reference
    elif reference.startswith('@'):
        reference = 'https://www.youtube.com/' + reference
    return reference if reference.endswith('/videos') else reference.rstrip('/') + '/videos'


def channel(conn, reference, limit):
    rows = pull(channel_url(reference), limit)
    db.add_videos(conn, rows, 'channel')
    return rows


def grab(video_id):
    """One video, metadata and captions only. No cookies here on purpose: the bulk work runs
    for hours and has no business carrying the account."""
    return subprocess.run([
        'yt-dlp',
        '--proxy', db.CONFIG['proxy'],
        '--skip-download', '--no-warnings', '--no-progress',
        '--ignore-no-formats-error',
        '--write-info-json', '--write-subs', '--write-auto-subs',
        '--sub-langs', SUB_LANGS, '--sub-format', 'vtt',
        '--extractor-args', 'youtube:player_client=ios',
        '--sleep-requests', '5',
        '--retries', '5', '--retry-sleep', 'http:exp=10:300',
        '-o', os.path.join(db.VIDEOS, '%(id)s.%(ext)s'),
        f'https://www.youtube.com/watch?v={video_id}',
    ], capture_output=True, text=True, timeout=300)


def keep_one_subtitle(video_id):
    """yt-dlp writes one file per language; the critic takes whichever comes first."""
    found = db.subtitles(video_id)
    if not found:
        return None
    ranked = sorted(found, key=lambda lang: LANG_ORDER.index(lang) if lang in LANG_ORDER else len(LANG_ORDER))
    for lang in ranked[1:]:
        os.remove(found[lang])
    return ranked[0]


def store_metadata(video_id):
    """A full info.json from YouTube is hundreds of kilobytes of format lists, and about
    one and a half fields are needed. Returns the categories: music is filtered out by them."""
    path = os.path.join(db.VIDEOS, video_id + '.info.json')
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        info = json.load(f)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({k: info[k] for k in KEEP_FIELDS if k in info}, f, ensure_ascii=False)
    return info.get('categories') or []


def download(video_id):
    """The whole video onto disk, at the owner's click. web_embedded needs a JS runtime to
    solve the player challenge — without it yt-dlp falls through to ios, which offers no
    formats at all, and the clients it picks by itself hand back URLs that answer 403."""
    os.makedirs(db.DOWNLOADS, exist_ok=True)
    return subprocess.run([
        'yt-dlp',
        '--proxy', db.CONFIG['proxy'],
        '--no-warnings', '--no-progress',
        '--js-runtimes', 'node',
        '--extractor-args', 'youtube:player_client=web_embedded,ios',
        '-f', 'bv*[height<=1080]+ba/b[height<=1080]/b',
        '--merge-output-format', 'mp4',
        '--retries', '5', '--retry-sleep', 'http:exp=10:300',
        '-o', os.path.join(db.DOWNLOADS, '%(id)s.%(ext)s'),
        f'https://www.youtube.com/watch?v={video_id}',
    ], capture_output=True, text=True, timeout=3600)
