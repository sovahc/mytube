import contextlib
import datetime
import glob
import json
import os
import random
import re
import sys
import time

import critic
import db
import yt

LOG = os.path.join(db.ROOT, 'runner.log')
RETRY_AFTER = datetime.timedelta(hours=12)
PAUSE_START = 20.0
PAUSE_MIN, PAUSE_MAX = 30.0, 180.0
CALM_STREAK = 4
FAIL_STREAK_LIMIT = 5
COOLDOWN = 900
MIN_CHARS = 800

VERBOSE = False
ANSI = re.compile(r'\x1b\[[0-9;]*m')


class Plain:
    """The critic paints its output; that is for the screen, and in the log it is noise to read past."""

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        return self.stream.write(ANSI.sub('', text))

    def flush(self):
        self.stream.flush()


def log(message):
    line = f"{time.strftime('%H:%M:%S')} {message}"
    if VERBOSE:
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
        videos.append((video_id, info.get('title'), info.get('duration'),
                       info.get('channel_id'), info.get('channel') or info.get('uploader')))
        fetched.append((video_id, status, tracks[0] if tracks else None, db.now()))
    db.add_videos(conn, videos, 'disk')
    conn.executemany('insert or replace into fetch (video_id, status, lang, tried_at) values (?,?,?,?)',
                     fetched)
    conn.commit()
    return len(fetched)


def load_queue(conn):
    """Candidates from every source but history, minus what was watched and what was already tried.
    Only a failure is repeated: any other status is a final verdict. What a search found goes
    first — it is the answer to something that was actually asked."""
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


def download(conn, queue):
    counts = {'ok': 0, 'nosub': 0, 'music': 0, 'fail': 0}
    fail_streak, calm_streak = 0, 0
    pause = PAUSE_START
    for position, (video_id, title) in enumerate(queue, 1):
        try:
            result = yt.grab(video_id)
        except Exception:
            result = None

        subtitle = yt.keep_one_subtitle(video_id) if result is not None else None
        if subtitle is None and (result is None or result.returncode != 0):
            error = (result.stderr.strip().splitlines() or ['timeout'])[-1] if result else 'timeout'
            fail_streak, calm_streak = fail_streak + 1, 0
            pause = min(pause * 1.4, PAUSE_MAX)
            counts['fail'] += 1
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
            categories = yt.store_metadata(video_id)
            status = 'music' if 'Music' in categories else 'ok' if subtitle else 'nosub'
            counts[status] += 1
            record(conn, video_id, status, subtitle if status == 'ok' else None)
            log(f"[{position}/{len(queue)}] {status} {video_id} {(title or '')[:70]}")

        time.sleep(pause * random.uniform(0.75, 1.35))
    return counts


def unscored(conn):
    return [row[0] for row in conn.execute(
        "select id from video where id in (select video_id from fetch where status='ok')"
        " and id not in (select video_id from score where model=?)"
        " order by id in (select video_id from hit) desc, first_seen desc", (db.MODEL,))]


def review(conn, ids):
    counts = {'scored': 0, 'short': 0, 'broke': 0}
    for position, video_id in enumerate(ids, 1):
        path = next(iter(db.subtitles(video_id).values()), None)
        if path is None:
            continue
        meta = os.path.join(db.VIDEOS, video_id + '.info.json')
        started = time.time()
        try:
            result = critic.critique_video(path, meta if os.path.exists(meta) else None)
        except Exception as error:
            counts['broke'] += 1
            log(f"[{position}/{len(ids)}] {video_id} broke down: {error}")
            continue
        if result is None:
            counts['broke'] += 1
            continue
        if result['chars'] < MIN_CHARS:
            counts['short'] += 1
            conn.execute("update fetch set status='short' where video_id=?", (video_id,))
            conn.commit()
            log(f"[{position}/{len(ids)}] {video_id} short, {result['chars']} chars")
            continue
        conn.execute(
            'insert or replace into score (video_id, model, category, strengths, weaknesses,'
            ' summary, chars, scored_at) values (?,?,?,?,?,?,?,?)',
            (video_id, db.MODEL, result['category'],
             json.dumps(result['strengths'], ensure_ascii=False),
             json.dumps(result['weaknesses'], ensure_ascii=False),
             result['summary'], result['chars'], db.now()))
        conn.commit()
        counts['scored'] += 1
        log(f"[{position}/{len(ids)}] {video_id} {time.time() - started:.1f}s")
    return counts


def run(conn, ids=None, limit=None):
    """The whole long job: everything that can be downloaded, then the critic over what arrived.
    The critic streams its reviews to stdout, and this runs inside a tool call — so the detail
    goes to runner.log and only the counts come back."""
    os.makedirs(db.VIDEOS, exist_ok=True)
    adopt(conn)
    if ids:
        titles = dict(conn.execute('select id, title from video'))
        queue = [(video_id, titles.get(video_id)) for video_id in ids]
    else:
        queue = load_queue(conn) + late_subtitles(conn)
    queue = queue[:limit] if limit else queue

    log(f"fetch: {len(queue)} videos")
    with open(LOG, 'a', encoding='utf-8') as stream:
        with contextlib.nullcontext() if VERBOSE else contextlib.redirect_stdout(Plain(stream)):
            fetched = download(conn, queue)
            adopt(conn)
            scored = review(conn, unscored(conn))
    log(f"done: {fetched} {scored}")
    return {**fetched, **scored}


if __name__ == '__main__':
    VERBOSE = True
    print(run(db.connect(), limit=int(sys.argv[1]) if len(sys.argv) > 1 else None))
