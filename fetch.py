import datetime
import glob
import json
import os
import random
import subprocess
import sys
import time

import db

LOG = os.path.join(db.ROOT, 'fetch.log')
SUB_LANGS = 'en-orig,ru-orig'
RETRY_AFTER = datetime.timedelta(hours=12)
PAUSE_START = 20.0
PAUSE_MIN, PAUSE_MAX = 30.0, 180.0
CALM_STREAK = 4
FAIL_STREAK_LIMIT = 5
COOLDOWN = 900

KEEP_FIELDS = (
    'id', 'title', 'uploader', 'channel', 'channel_id', 'duration', 'upload_date',
    'description', 'categories', 'tags', 'language',
    'view_count', 'like_count', 'comment_count', 'channel_follower_count',
)

LANG_ORDER = ('ru-orig', 'en-orig', 'en', 'ru')


def log(message):
    line = f"{time.strftime('%H:%M:%S')} {message}"
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def adopt(conn):
    """A finished download is a fact on disk, and the database can be started empty next to an
    old videos/. Metadata plus a non-empty track is a transcript; metadata alone is a video
    YouTube has no captions for. Either way the fetcher does not go back for it."""
    known = {row[0] for row in conn.execute('select video_id from fetch')}
    videos, fetched = [], []
    for path in glob.glob(os.path.join(db.VIDEOS, '*.info.json')):
        video_id = os.path.basename(path)[:-len('.info.json')]
        if video_id in known or not os.path.getsize(path):
            continue
        with open(path, encoding='utf-8') as f:
            info = json.load(f)
        tracks = [lang for lang, track in db.subtitles(video_id).items() if os.path.getsize(track)]
        status = 'music' if 'Music' in (info.get('categories') or []) else 'ok' if tracks else 'nosub'
        videos.append((video_id, info.get('title'), info.get('duration')))
        fetched.append((video_id, status, tracks[0] if tracks else None, db.now()))
    db.add_videos(conn, videos, 'disk')
    conn.executemany('insert or replace into fetch (video_id, status, lang, tried_at) values (?,?,?,?)',
                     fetched)
    conn.commit()
    return len(fetched)


def load_queue(conn):
    """Candidates from every source but history, minus what was watched and what was already tried.
    Only a failure is repeated: any other status is a final verdict. What the frontier's queries
    found goes first — it is the answer to something the viewer actually asked for."""
    return conn.execute(
        "select id, title from video where source <> 'history'"
        " and id not in (select video_id from history)"
        " and id not in (select video_id from fetch where status <> 'fail')"
        " order by id in (select video_id from hit) desc, first_seen desc, rowid").fetchall()


def late_subtitles(conn):
    """YouTube does not generate auto-captions right away: a video taken on its upload day
    may not have them yet. One retry half a day later — after it the attempt day is
    provably past the upload day, so there is never a third time."""
    now = datetime.datetime.now()
    late = []
    for video_id, title, tried_at in conn.execute(
            "select v.id, v.title, f.tried_at from video v join fetch f on f.video_id = v.id"
            " where f.status='nosub' and f.tried_at is not null"):
        path = os.path.join(db.VIDEOS, video_id + '.info.json')
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as f:
            uploaded = json.load(f).get('upload_date')
        if not uploaded:
            continue
        uploaded = datetime.datetime.strptime(uploaded, '%Y%m%d').date()
        attempt = datetime.datetime.strptime(tried_at, '%Y-%m-%d %H:%M:%S')
        if attempt.date() == uploaded and now - attempt >= RETRY_AFTER:
            late.append((video_id, title))
    return late


def record(conn, video_id, status, lang):
    conn.execute('insert or replace into fetch (video_id, status, lang, tried_at) values (?,?,?,?)',
                 (video_id, status, lang, db.now()))
    conn.commit()


def fetch(video_id):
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


if __name__ == '__main__':
    os.makedirs(db.VIDEOS, exist_ok=True)
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10 ** 9

    conn = db.connect()
    adopted = adopt(conn)
    late = late_subtitles(conn)
    queue = load_queue(conn) + late
    log(f"queue: {len(queue)} videos, of them {len(late)} retries for late subtitles"
        f"{f', adopted {adopted} from disk' if adopted else ''}")

    fail_streak, calm_streak, fetched, nosub, music = 0, 0, 0, 0, 0
    pause = PAUSE_START
    for position, (video_id, title) in enumerate(queue[:limit], 1):
        try:
            result = fetch(video_id)
        except subprocess.TimeoutExpired:
            result = None

        subtitle = keep_one_subtitle(video_id) if result is not None else None
        if subtitle is None and (result is None or result.returncode != 0):
            error = (result.stderr.strip().splitlines() or ['timeout'])[-1] if result else 'timeout'
            fail_streak, calm_streak = fail_streak + 1, 0
            pause = min(pause * 1.4, PAUSE_MAX)
            log(f"[{position}/{len(queue)}] FAIL {video_id} (pause {pause:.0f}s) :: {error[:160]}")
            record(conn, video_id, 'fail', None)
            if fail_streak >= FAIL_STREAK_LIMIT:
                log(f"{FAIL_STREAK_LIMIT} in a row — cooling down for {COOLDOWN // 60} minutes")
                time.sleep(COOLDOWN)
                fail_streak, pause = 0, PAUSE_MAX
        else:
            fail_streak, calm_streak = 0, calm_streak + 1
            if calm_streak >= CALM_STREAK:
                calm_streak, pause = 0, max(pause * 0.85, PAUSE_MIN)
            categories = store_metadata(video_id)
            if 'Music' in categories:
                music += 1
                record(conn, video_id, 'music', None)
                log(f"[{position}/{len(queue)}] music {video_id} {title[:70]}")
            elif subtitle:
                fetched += 1
                record(conn, video_id, 'ok', subtitle)
                log(f"[{position}/{len(queue)}] ok {video_id} [{subtitle}] {title[:70]}")
            else:
                nosub += 1
                record(conn, video_id, 'nosub', None)
                log(f"[{position}/{len(queue)}] nosub {video_id} {title[:70]}")

        time.sleep(pause * random.uniform(0.75, 1.35))

    log(f"total: transcripts {fetched}, no subtitles {nosub}, music {music}")
