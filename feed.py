import re
import subprocess
import sys

import db

FEEDS = {'rec': ':ytrec', 'history': 'https://www.youtube.com/feed/history'}
VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')


def pull(url, limit):
    out = subprocess.run([
        'yt-dlp', '--flat-playlist', '--no-warnings',
        '--proxy', db.CONFIG['proxy'], '--cookies-from-browser', db.CONFIG['cookies'],
        '--print', '%(id)s\t%(duration)s\t%(title)s',
        '--playlist-end', str(limit), url,
    ], capture_output=True, text=True, timeout=900)
    rows = []
    for line in out.stdout.splitlines():
        parts = line.split('\t')
        if len(parts) == 3 and VIDEO_ID.match(parts[0]):
            rows.append((parts[0], parts[2], int(float(parts[1])) if parts[1] not in ('NA', 'None') else None))
    return rows


def search(conn, query, origin_id):
    """One query from the frontier. The origin is kept: it is the marked video the query grew from."""
    depth = db.CONFIG['search_depth']
    rows = pull(f'ytsearch{depth}:{query}', depth)
    db.add_videos(conn, rows, 'search')
    conn.executemany('insert or ignore into hit (query, video_id, origin_id, found_at) values (?,?,?,?)',
                     [(query, row[0], origin_id, db.now()) for row in rows])
    conn.commit()
    return len(rows)


if __name__ == '__main__':
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    conn = db.connect()

    for source, url in FEEDS.items():
        rows = pull(url, limit)
        known = {row[0] for row in conn.execute('select id from video')}
        fresh = [row for row in rows if row[0] not in known]
        db.add_videos(conn, rows, source)
        if source == 'history':
            conn.executemany('insert or ignore into history (video_id, watched_at) values (?,?)',
                             [(row[0], db.now()) for row in rows])
            conn.commit()
        overlap = 100 * (len(rows) - len(fresh)) // max(len(rows), 1)
        print(f"{source}: got {len(rows)}, new {len(fresh)}, overlap {overlap}%")

    total, = conn.execute('select count(*) from video').fetchone()
    ready, = conn.execute(
        "select count(*) from video v where v.source <> 'history'"
        " and v.id not in (select video_id from history)"
        " and v.id not in (select video_id from fetch)").fetchone()
    print(f"{total} in database, {ready} awaiting a transcript")
