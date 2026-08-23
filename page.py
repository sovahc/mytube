import html
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import db
import extrapolate

PORT = 8765
LAST_MARK = time.time()
RUNNING = threading.Lock()


def weights(conn):
    row = conn.execute('select json from weights order by created_at desc limit 1').fetchone()
    return json.loads(row[0]) if row else None


def score_of(strengths, weaknesses, learned):
    if learned is None:
        # The model sometimes scores fewer than seven criteria and we do not ask it again:
        # only what it said is stored, so a strength it never scored counts as 5 here.
        # A missing weakness already counts as 0, which is its own neutral.
        return (sum(strengths.values()) + 5 * (7 - len(strengths))
                - sum(weaknesses.values())) / 7
    total = learned.get('bias', 0.0)
    for name, value in {**strengths, **weaknesses}.items():
        total += learned.get(name, 0.0) * value
    return total


def candidates(conn, learned, where, limit):
    rows = conn.execute(
        'select v.id, v.title, v.duration, s.summary, s.strengths, s.weaknesses,'
        ' (select query from hit where video_id = v.id),'
        ' (select slop from slopmark where video_id = v.id)'
        ' from video v join score s on s.video_id = v.id and s.model = ?'
        ' where v.id not in (select video_id from vote) and ' + where, (db.MODEL,)).fetchall()
    items = [{'id': video_id, 'title': title, 'duration': duration, 'summary': summary,
              'query': query, 'vote': None, 'enabled': None, 'slop': slop,
              'score': score_of(json.loads(strengths), json.loads(weaknesses), learned)}
             for video_id, title, duration, summary, strengths, weaknesses, query, slop in rows]
    items.sort(key=lambda item: -item['score'])
    return items[:limit]


def grid(conn):
    """Two intakes, two quotas. Without them the feed wins on volume alone and what the
    frontier searched for is never seen. Watch-later has its own block and does not eat a quota."""
    learned = weights(conn)
    fresh = ('v.id not in (select video_id from later) and '
             'v.id not in (select video_id from slopmark where slop = 1) and ')
    found = candidates(conn, learned, fresh + 'v.id in (select video_id from hit)', db.CONFIG['from_queries'])
    feed = candidates(conn, learned, fresh + 'v.id not in (select video_id from hit)', db.CONFIG['from_feed'])
    return sorted(found + feed, key=lambda item: -item['score'])


def farmed(conn):
    """Flagged as a copy of something else and folded out of the grid. Kept and not deleted:
    what a farm is pushing is itself a reading of what the platform is promoting this week."""
    return candidates(conn, weights(conn),
                      'v.id in (select video_id from slopmark where slop = 1)', None)


def slopped(conn):
    return conn.execute('select count(*) from slopmark where slop = 1').fetchone()[0]


def pool(conn):
    """Everything scored that has not been marked yet — the whole queue the grid draws from."""
    return conn.execute(
        'select count(*) from video v join score s on s.video_id = v.id and s.model = ?'
        ' where v.id not in (select video_id from vote)'
        ' and v.id not in (select video_id from later)'
        ' and v.id not in (select video_id from slopmark where slop = 1)', (db.MODEL,)).fetchone()[0]


def kept(conn):
    """Put aside: no mark, so no zero can take it away, and it stays here until it gets one."""
    items = candidates(conn, weights(conn), 'v.id in (select video_id from later)'
                       ' and v.id not in (select video_id from slopmark where slop = 1)', None)
    for item in items:
        item['later'] = True
    return items


def marked(conn):
    rows = conn.execute(
        'select t.video_id, t.vote, t.note, t.enabled, v.title, v.duration, s.summary'
        ' from vote t join video v on v.id = t.video_id'
        ' left join score s on s.video_id = t.video_id and s.model = ?'
        ' where t.vote != 0 order by t.voted_at desc', (db.MODEL,)).fetchall()
    return [{'id': video_id, 'title': title, 'duration': duration, 'summary': summary,
             'query': None, 'vote': vote, 'note': note, 'enabled': enabled, 'slop': None}
            for video_id, vote, note, enabled, title, duration, summary in rows]


STYLE = '''
body{background:#111;color:#ddd;font:14px/1.4 system-ui,sans-serif;margin:0;padding:18px;padding-right:10vw}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:18px}
.tile{position:relative}
.tile img{width:100%;display:block;border-radius:6px;aspect-ratio:16/9;object-fit:cover;background:#000}
.tile a{color:inherit;text-decoration:none;position:relative;display:block}
.sum{position:absolute;inset:0;background:rgba(0,0,0,.5);border-radius:6px;padding:10px;
     color:#fff;text-shadow:0 1px 3px #000,0 0 8px #000;
     font-size:13px;overflow:hidden;opacity:0;transition:opacity .12s;pointer-events:none}
.tile:hover .sum{opacity:1}
.cap{margin-top:6px}
.cap .t{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.row{margin-top:5px;display:flex;gap:8px;align-items:center}
.dur{color:#888;font-size:12px}
.btn{cursor:pointer;text-decoration:none;border:1px solid #444;border-radius:4px;padding:1px 7px;
     background:#1c1c1c;color:#aaa}
.btn:hover{border-color:#888;color:#fff}
.on-1{background:#3a2222;color:#f99;border-color:#7a4040}
.on0{background:#282828;color:#999;border-color:#555}
.on1{background:#2c3e1c;color:#cf5;border-color:#5a7a2a}
.on2{background:#1c3e3c;color:#5fd;border-color:#2a7a7a}
.onL{background:#3a331c;color:#fc5;border-color:#7a6a2a}
.onS{background:#3a1c2c;color:#f7a;border-color:#7a2a55}
.done img{opacity:.25}
.box{color:#888;font-size:12px;cursor:pointer;margin-left:auto}
.note{width:100%;box-sizing:border-box;margin-top:6px;padding:4px 6px;border:1px solid #444;
      border-radius:4px;background:#1c1c1c;color:#ddd;font:13px system-ui,sans-serif}
.note:focus{outline:none;border-color:#888}
.note.saved{border-color:#5a7a2a}
.sect{margin-bottom:34px}
.sect h2{font-size:13px;font-weight:600;color:#888;text-transform:uppercase;letter-spacing:.09em;margin:0 0 12px}
.from{color:#777;font-size:12px;margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.foot{margin:26px 0 8px;display:flex;gap:14px}
.foot.top{margin:0 0 22px}
.foot .btn{padding:8px 18px;font-size:15px}
hr{border:none;border-top:1px solid #333;margin:46px 0}
'''

SCRIPT = '''
async function post(url, body){await fetch(url,{method:'POST',body:JSON.stringify(body)})}
const SIZES=['maxresdefault','sddefault','hqdefault'];
function thumb(img, loaded){
  // A missing thumbnail comes back as a 120x90 grey card with a 200, so the onload has to look too.
  const step = +img.dataset.step || 0;
  if(loaded && img.naturalWidth > 120) return;
  if(step + 1 >= SIZES.length) return;
  img.dataset.step = step + 1;
  img.src = img.src.replace(SIZES[step], SIZES[step + 1]);
}
function later(id, el){
  const tile = el.closest('.tile');
  const on = 'later' in tile.dataset;
  if(on) delete tile.dataset.later; else tile.dataset.later = 1;
  el.classList.toggle('onL', !on);
  post('/later',{id:id,later:on?0:1});
}
function vote(id, value, el){
  const tile = el.closest('.tile');
  const off = tile.dataset.vote === String(value);
  tile.querySelectorAll('.v').forEach(b=>b.classList.remove('on-1','on0','on1','on2'));
  tile.classList.remove('done');
  if(off){ delete tile.dataset.vote; post('/unvote',{id:id}); return; }
  el.classList.add('on'+value);
  tile.dataset.vote = value;
  if(value === 0) tile.classList.add('done');
  post('/vote',{id:id,vote:value});
}
async function note(id, el){
  await post('/note',{id:id,note:el.value});
  el.classList.add('saved');
}
async function zeros(){
  const tiles=[...document.querySelectorAll('#grid .tile')]
    .filter(t=>!('vote' in t.dataset) && !('later' in t.dataset));
  await post('/zeros',{ids:tiles.map(t=>t.dataset.id)});
  for(const tile of tiles){
    tile.dataset.vote = 0;
    tile.classList.add('done');
    tile.querySelector('.v0').classList.add('on0');
  }
}
function slop(id, el){
  const tile = el.closest('.tile');
  const on = 'slop' in tile.dataset;
  if(on) delete tile.dataset.slop; else tile.dataset.slop = 1;
  el.classList.toggle('onS', !on);
  post('/slop',{id:id,slop:on?0:1});
}
async function frontier(){ await post('/frontier',{}); }
'''


def tile(item):
    minutes = f"{item['duration'] // 60}:{item['duration'] % 60:02d}" if item['duration'] else ''
    origin = f"""<div class="from">← {html.escape(item['query'])}</div>""" if item['query'] else ''
    marks = ''.join(
        f"""<span class="btn v v{value} {'on' + str(value) if item['vote'] == value else ''}"
onclick="vote('{item['id']}',{value},this)">{value}</span>""" for value in (-1, 0, 1, 2))
    keep = f"""<span class="btn{' onL' if item.get('later') else ''}"
title="Keeps it in the grid: no mark, no zero, and it is sent nowhere"
onclick="later('{item['id']}',this)">later</span>""" if item['enabled'] is None else ''
    farm = f"""<span class="btn{' onS' if item.get('slop') else ''}"
title="A copy of something else: it leaves the grid and waits on the slop page"
onclick="slop('{item['id']}',this)">slop</span>""" if item['enabled'] is None else ''
    box = '' if item['enabled'] is None else f"""<label class="box"
title="Unchecked: the mark stays, the frontier stops seeing this video">
<input type="checkbox" {'checked' if item['enabled'] else ''}
onchange="post('/enabled',{{id:'{item['id']}',enabled:this.checked?1:0}})"> frontier</label>"""
    voted = f' data-vote="{item["vote"]}"' if item['vote'] is not None else ''
    return f"""<div class="tile" data-id="{item['id']}"{voted}{' data-later="1"' if item.get('later') else ''}{' data-slop="1"' if item.get('slop') else ''}>
<a href="https://www.youtube.com/watch?v={item['id']}" target="_blank">
<img src="https://i.ytimg.com/vi/{item['id']}/maxresdefault.jpg" loading="lazy"
onerror="thumb(this)" onload="thumb(this,1)">
<div class="sum">{html.escape(item['summary'] or '')}</div></a>
<div class="cap"><div class="t">{html.escape(item['title'] or '')}</div>{origin}
<div class="row"><span class="dur">{minutes}</span>{marks}{keep}{farm}{box}</div>
<input class="note" value="{html.escape(item.get('note') or '')}" placeholder="why this one"
oninput="this.classList.remove('saved')" onchange="note('{item['id']}',this)"></div></div>"""


def section(title, items, ident=''):
    return f"""<div class="sect"{f' id="{ident}"' if ident else ''}><h2>{title}</h2>
<div class="grid">{''.join(tile(item) for item in items)}</div></div>"""


def render(conn, only_slop=False):
    if only_slop:
        items = farmed(conn)
        return f"""<title>MyTube — slop</title><link rel="icon" href="/icon.png">
<style>{STYLE}</style><script>{SCRIPT}</script>
<div class="foot top"><a class="btn" href="/">← back to the grid</a></div>
{section(f'{len(items)} folded away as copies', items, 'grid')}"""
    items, later, notes = grid(conn), kept(conn), marked(conn)
    return f"""<title>MyTube</title><link rel="icon" href="/icon.png">
<style>{STYLE}</style><script>{SCRIPT}</script>
<div class="foot top">
<span class="btn" onclick="zeros()" title="Everything unmarked below becomes a zero and never comes back">all zeros</span>
<span class="btn" onclick="location.reload()" title="Redraw: the unmarked stay and will come back">next →</span>
<a class="btn" href="/slop" title="What was flagged as a copy — still there, and still says what the platform is pushing">slop {slopped(conn)} →</a>
</div>
{section(f'{len(items)} of {pool(conn)} to look at', items, 'grid')}
<hr>
{section(f'{len(later)} watch later', later) + '<hr>' if later else ''}
{section(f'{len(notes)} marked', notes)}
<div class="foot">
<span class="btn" onclick="frontier()" title="Send the new lines to the frontier now, without waiting for the session to end">frontier →</span>
</div>"""


def fire():
    """A frontier run is a call and up to two searches per marked video — minutes of work,
    so it never happens inside a request."""
    if not RUNNING.acquire(blocking=False):
        return

    def work():
        try:
            extrapolate.run(db.connect())
        finally:
            RUNNING.release()

    threading.Thread(target=work, daemon=True).start()


def watch():
    """The session is over when nothing has been marked for an hour. That is when the frontier
    reads the lines written during it."""
    while True:
        time.sleep(60)
        if time.time() - LAST_MARK >= db.CONFIG['session_idle_minutes'] * 60:
            fire()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/icon.png':
            body, kind = open(os.path.join(db.ROOT, 'icon.png'), 'rb').read(), 'image/png'
        else:
            body = render(db.connect(), self.path.startswith('/slop')).encode()
            kind = 'text/html; charset=utf-8'
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        global LAST_MARK
        LAST_MARK = time.time()
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])) or b'{}')
        conn = db.connect()
        if self.path == '/vote':
            conn.execute('insert into vote (video_id, vote, voted_at) values (?,?,?)'
                         ' on conflict(video_id) do update set vote=excluded.vote, voted_at=excluded.voted_at',
                         (payload['id'], payload['vote'], db.now()))
        elif self.path == '/unvote':
            conn.execute('delete from vote where video_id = ?', (payload['id'],))
        elif self.path == '/zeros':
            conn.executemany('insert into vote (video_id, vote, voted_at) values (?,0,?)'
                             ' on conflict(video_id) do update set vote=0, voted_at=excluded.voted_at',
                             [(video_id, db.now()) for video_id in payload['ids']])
        elif self.path == '/note':
            conn.execute('insert into vote (video_id, vote, note, voted_at) values (?,0,?,?)'
                         ' on conflict(video_id) do update set note=excluded.note, asked_at=null',
                         (payload['id'], payload['note'], db.now()))
        elif self.path == '/later':
            if payload['later']:
                conn.execute('insert or ignore into later (video_id, marked_at) values (?,?)',
                             (payload['id'], db.now()))
            else:
                conn.execute('delete from later where video_id = ?', (payload['id'],))
        elif self.path == '/slop':
            conn.execute(
                'insert into slopmark (video_id, slop, by_hand, marked_at) values (?,?,1,?)'
                ' on conflict(video_id) do update set slop=excluded.slop, by_hand=1,'
                ' marked_at=excluded.marked_at',
                (payload['id'], payload['slop'], db.now()))
        elif self.path == '/enabled':
            conn.execute('update vote set enabled = ? where video_id = ?',
                         (payload['enabled'], payload['id']))
        elif self.path == '/frontier':
            fire()
        conn.commit()
        self.send_response(204)
        self.end_headers()


if __name__ == '__main__':
    threading.Thread(target=watch, daemon=True).start()
    print(f'MyTube :: http://127.0.0.1:{PORT}/')
    HTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
