"""The slop filter: what in a search is a content farm, and which one of it was copied from.

A group is one query the frontier asked, filled out from the library — a farm's other copies are
often already downloaded under a different query. Every card says where it came from, whether
the viewer subscribes to its channel, and what an earlier group decided about it.

Three calls per group, deliberately independent. A search result is not one cluster — YouTube
pads a niche query with whatever it has — so the model first cuts the one obvious cluster out of
the list, and only that cluster is judged and picked from. What loses is flagged, never deleted:
slop is still a reading of what the platform is pushing this week.
"""
import json
import os
import random
import re
import subprocess
import sys

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

import critic
import db

MIN_MEMBERS = 4
MIN_CLUSTER = 3
NEAR = 0.35
EXTRA = 10

SYSTEM = '''You analyse how a set of videos came to exist. You are looking for content farms:
one operator producing many near-identical videos, often across several channels, to harvest
views. You are not judging whether the topic is interesting.'''

CLUSTER = '''These videos are what YouTube returned for one search. They are not all about the
same thing — a search gets padded with whatever the platform had to hand.

{LIST}

Find the single largest and most obvious set of near-duplicates in this list: videos that repeat
one another — the same claims in the same order, titles that are near-copies of each other.
Everything that stands on its own is not part of it.

A channel the viewer subscribes to is a channel he chose himself. Its video is not part of the
set even when it covers the same subject as the set does.

Two or three sentences on what the set is, then its numbers on one line:
<cluster>3, 7, 12, 18</cluster>

If nothing in the list repeats itself, answer <cluster>none</cluster>.'''

VERDICT = '''These videos are near-duplicates of each other. Decide how they came to exist.

{LIST}

A content farm shows itself as a set, not as one video:
- titles that are near-copies of each other across different channels;
- summaries describing the same claims in the same order, with nothing any one of them adds;
- uploads bunched into a short window;
- young channels with few subscribers and a thin catalogue, with no identity of their own.

These are NOT a farm:
- several authors covering one topic from different angles, at different lengths, over years;
- one popular video with replies, reactions and rebuttals around it;
- one channel that simply posts often on its subject.

Answer with two or three sentences of reasoning naming the specific videos that made you decide,
then the four tags, each on its own line:
<farm>yes or no</farm>
<similarity>0 to 10, how alike the content is</similarity>
<slop>0 to 10, how much this set looks manufactured for views</slop>
<reason>one sentence, the deciding evidence</reason>'''

PICK = '''These videos copy one another. Usually one of them is the one the rest copied from: it
came first, it has the audience the copies never got, and its channel exists for more than this
one subject. That one is shown to the viewer and the copies are folded away behind it.

{LIST}

Which of them is the original? Weigh the upload dates, the size of each channel's audience, and
whether the channel looks like it was made for anything beyond this video. Slop is lazy — it does
not find its own subject, it reworks somebody else's — so the original is the one the timeline
and the audience point at, not the one with the best title.

If every one of them is a copy and nobody here did the work first, say so.

One sentence on the reason, then either the number or none:
<best>4</best>
<best>none</best>'''


def subscriptions(conn):
    """The list of channels the viewer chose himself, straight off his own subscriptions page."""
    out = subprocess.run([
        'yt-dlp', '--flat-playlist', '--no-warnings',
        '--proxy', db.CONFIG['proxy'], '--cookies-from-browser', db.CONFIG['cookies'],
        '--print', '%(channel_id)s|%(channel)s', 'https://www.youtube.com/feed/channels',
    ], capture_output=True, text=True, timeout=900)
    rows = [tuple(line.split('|', 1)) for line in out.stdout.splitlines() if line.startswith('UC')]
    conn.executemany('insert or replace into subscription (channel_id, name) values (?,?)', rows)
    conn.commit()
    return len(rows)


def card(conn, video_id, origin, prior, subs):
    row = conn.execute(
        'select v.title, s.category, s.summary from video v'
        ' join score s on s.video_id = v.id and s.model = ? where v.id = ?',
        (db.MODEL, video_id)).fetchone()
    path = os.path.join(db.VIDEOS, video_id + '.info.json')
    if not row or not os.path.exists(path):
        return None
    title, category, summary = row
    with open(path, encoding='utf-8') as f:
        meta = json.load(f)
    date = meta.get('upload_date') or '????????'
    seconds = meta.get('duration') or 0
    lines = [
        title,
        f"   channel: {meta.get('channel') or '?'} "
        f"({meta.get('channel_follower_count') or 0} subscribers)",
        f"   uploaded: {date[:4]}-{date[4:6]}-{date[6:]}, "
        f"{seconds // 60}:{seconds % 60:02d} long, {meta.get('view_count') or 0} views",
        f"   category: {category}",
        f"   found: {'in this search' if origin == 'search' else 'already in the library'}",
    ]
    if meta.get('channel_id') in subs:
        lines.append('   the viewer subscribes to this channel')
    if prior is not None:
        lines.append(f'   an earlier group holding this video scored {prior}/10 for slop')
    lines.append(f"   summary: {' '.join((summary or '').split())}")
    return '\n'.join(lines)


def library(conn):
    """Title and summary of everything the critic has described: one model, one prompt, so the
    wording is canonical and plain lexical overlap carries further than it would in free text."""
    rows = conn.execute(
        'select v.id, v.title, s.summary from video v'
        ' join score s on s.video_id = v.id and s.model = ?', (db.MODEL,)).fetchall()
    ids = [row[0] for row in rows]
    matrix = TfidfVectorizer(stop_words='english', sublinear_tf=True).fit_transform(
        [f'{row[1]} {row[2] or ""}' for row in rows])
    return ids, {video_id: position for position, video_id in enumerate(ids)}, matrix


def nearby(ids, index, matrix, seeds, limit):
    rows = [index[video_id] for video_id in seeds if video_id in index]
    if not rows:
        return []
    best = {}
    for row in linear_kernel(matrix[rows], matrix):
        for position, value in enumerate(row):
            if value >= NEAR and ids[position] not in seeds:
                best[ids[position]] = max(best.get(ids[position], 0.0), value)
    return [video_id for video_id, _ in sorted(best.items(), key=lambda item: -item[1])[:limit]]


def prior(conn, video_id, query):
    row = conn.execute(
        'select max(s.score) from slopmember m join slop s'
        ' on s.query = m.query and s.model = m.model'
        ' where m.video_id = ? and m.model = ? and m.query <> ? and m.cluster = 1',
        (video_id, db.MODEL, query)).fetchone()
    return row[0]


def pending(conn):
    return [row[0] for row in conn.execute(
        'select distinct query from hit where query not in'
        ' (select query from slop where model = ?)', (db.MODEL,))]


def tag(name, text, default=None):
    # A stream cut one character short loses the closing bracket, so an unterminated tag counts.
    match = (re.search(rf'<{name}>(.*?)</{name}>', text, re.DOTALL)
             or re.search(rf'<{name}>([^<]*)$', text, re.DOTALL))
    return ' '.join(match.group(1).split()) if match else default


def number(name, text):
    match = re.search(r'-?\d+', tag(name, text, '') or '')
    return int(match.group()) if match else None


def listing(cards):
    return '\n\n'.join(f'{n}. {text}' for n, text in enumerate(cards, 1))


def cut(model, cards):
    """The numbers of the one cluster worth judging, or an empty list."""
    reply = model.call(CLUSTER.replace('{LIST}', listing(cards)), system=SYSTEM)
    raw = tag('cluster', reply, '') or ''
    picked = sorted({int(n) for n in re.findall(r'\d+', raw) if 1 <= int(n) <= len(cards)})
    return picked, ' '.join(reply.split())[-400:]


def judge(model, ids, cards):
    verdict = model.call(VERDICT.replace('{LIST}', listing(cards)), system=SYSTEM)
    farm = 1 if (tag('farm', verdict, '') or '').lower().startswith('y') else 0
    chosen = model.call(PICK.replace('{LIST}', listing(cards)), system=SYSTEM) if farm else ''
    index = number('best', chosen)
    return {
        'farm': farm,
        'similarity': number('similarity', verdict),
        'score': number('slop', verdict),
        'reason': tag('reason', verdict, ''),
        'winner': ids[index - 1] if index and 1 <= index <= len(ids) else None,
        'pick_reason': ' '.join(chosen.split())[-400:],
    }


def collect(conn, query, shelf, subs):
    """The search first, then what the library adds to it."""
    found = [row[0] for row in conn.execute('select video_id from hit where query = ?', (query,))]
    ids, index, matrix = shelf
    group = [(video_id, 'search') for video_id in found]
    group += [(video_id, 'library') for video_id in nearby(ids, index, matrix, set(found), EXTRA)]
    described = [(video_id, origin, card(conn, video_id, origin, prior(conn, video_id, query), subs))
                 for video_id, origin in group]
    return [row for row in described if row[2]]


def flag(conn, cluster_ids, winner):
    """Everything the farm copied is flagged; what it copied from is not. A flag set by hand
    outranks the model — the viewer moves a video either way and it stays where he put it."""
    conn.executemany(
        'insert into slopmark (video_id, slop, by_hand, marked_at) values (?,1,0,?)'
        ' on conflict(video_id) do update set slop=1, marked_at=excluded.marked_at'
        ' where by_hand = 0',
        [(video_id, db.now()) for video_id in cluster_ids if video_id != winner])


def run(conn, shuffle=False):
    model = critic.LLM(**db.CONFIG['critic'])
    shelf = library(conn)
    subs = {row[0] for row in conn.execute('select channel_id from subscription')}
    queue = pending(conn)
    print(f'{len(queue)} queries to judge, library of {len(shelf[0])}, {len(subs)} subscriptions')
    for position, query in enumerate(queue, 1):
        group = collect(conn, query, shelf, subs)
        if shuffle:
            random.Random(query).shuffle(group)
        if len(group) < MIN_MEMBERS:
            print(f'[{position}/{len(queue)}] only {len(group)} described :: {query}')
            continue
        picked, why = cut(model, [row[2] for row in group])
        chosen = [group[n - 1] for n in picked]
        if len(chosen) < MIN_CLUSTER:
            result = {'farm': 0, 'similarity': None, 'score': 0, 'winner': None, 'pick_reason': '',
                      'reason': 'nothing in the search results repeats itself'}
        else:
            result = judge(model, [row[0] for row in chosen], [row[2] for row in chosen])
        conn.execute(
            'insert or replace into slop (query, model, members, farm, similarity, score,'
            ' reason, winner, pick_reason, cut_reason, judged_at) values (?,?,?,?,?,?,?,?,?,?,?)',
            (query, db.MODEL, len(chosen), result['farm'], result['similarity'], result['score'],
             result['reason'], result['winner'], result['pick_reason'], why, db.now()))
        conn.executemany(
            'insert or replace into slopmember (query, model, video_id, source, cluster)'
            ' values (?,?,?,?,?)',
            [(query, db.MODEL, video_id, origin, 1 if n in picked else 0)
             for n, (video_id, origin, _) in enumerate(group, 1)])
        if result['farm']:
            flag(conn, [row[0] for row in chosen], result['winner'])
        conn.commit()
        print(f"\n[{position}/{len(queue)}] cluster {len(chosen)}/{len(group)}"
              f" farm={result['farm']} slop={result['score']} :: {query}", flush=True)


def report(conn):
    rows = conn.execute(
        'select query, members, farm, similarity, score, reason, winner'
        ' from slop where model = ? order by score desc, similarity desc', (db.MODEL,)).fetchall()
    flagged, = conn.execute('select count(*) from slopmark where slop = 1').fetchone()
    print(f'{len(rows)} queries judged, {flagged} videos flagged\n')
    for query, size, farm, similarity, score, reason, winner in rows:
        best = conn.execute('select title from video where id = ?', (winner,)).fetchone()
        print(f"slop {score}  sim {similarity}  {'FARM' if farm else '    '}  n={size}  {query[:60]}")
        print(f'    {reason}')
        if winner:
            print(f'    kept: {best[0][:70]}')
        print()


if __name__ == '__main__':
    conn = db.connect()
    command = sys.argv[1] if len(sys.argv) > 1 else 'run'
    if command == 'subs':
        print(f'{subscriptions(conn)} subscriptions')
    elif command == 'report':
        report(conn)
    else:
        run(conn, '--shuffle' in sys.argv)
