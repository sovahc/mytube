import json
import os
import sys
import time

import critic
import db

MIN_CHARS = 800


def transcript_path(video_id):
    return next(iter(db.subtitles(video_id).values()), None)


def queue(conn):
    """What the frontier's queries found comes first: it is the answer to something the viewer
    asked for. The rest of the feed follows, newest first."""
    return [row[0] for row in conn.execute(
        "select id from video where id in (select video_id from fetch where status='ok')"
        " and id not in (select video_id from score where model=?)"
        " order by id in (select video_id from hit) desc, first_seen desc", (db.MODEL,))]


if __name__ == '__main__':
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10 ** 9
    conn = db.connect()

    ids = queue(conn)
    print(f"to review: {len(ids)}")
    for position, video_id in enumerate(ids[:limit], 1):
        path = transcript_path(video_id)
        if path is None:
            continue
        meta = os.path.join(db.VIDEOS, video_id + '.info.json')
        started = time.time()
        try:
            result = critic.critique_video(path, meta if os.path.exists(meta) else None)
        except Exception as error:
            print(f"[{position}/{len(ids)}] {video_id} broke down: {error}")
            continue
        if result is None:
            continue
        if result['chars'] < MIN_CHARS:
            conn.execute("update fetch set status='short' where video_id=?", (video_id,))
            conn.commit()
            print(f"[{position}/{len(ids)}] {video_id} short, {result['chars']} chars")
            continue
        conn.execute(
            'insert or replace into score (video_id, model, category, strengths, weaknesses,'
            ' summary, chars, scored_at) values (?,?,?,?,?,?,?,?)',
            (video_id, db.MODEL, result['category'], json.dumps(result['strengths'], ensure_ascii=False),
             json.dumps(result['weaknesses'], ensure_ascii=False), result['summary'], result['chars'], db.now()))
        conn.commit()
        print(f"[{position}/{len(ids)}] {video_id} {time.time() - started:.1f}s")
