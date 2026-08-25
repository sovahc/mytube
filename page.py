import html
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import db
import yt

PORT = 8765


def picked(conn):
    """What the agent put in front of the owner and he has not answered yet. Nothing expires
    on its own: a pick leaves the grid when it gets a mark, and only the owner marks."""
    rows = conn.execute(
        'select p.video_id, p.reason, v.title, v.duration, c.name, s.summary, t.note from pick p'
        ' join video v on v.id = p.video_id'
        ' left join channel c on c.channel_id = v.channel_id'
        ' left join score s on s.video_id = p.video_id and s.model = ?'
        ' left join vote t on t.video_id = p.video_id'
        ' where p.video_id not in (select video_id from vote where vote is not null)'
        ' and p.video_id not in (select video_id from later)'
        ' order by p.picked_at desc', (db.MODEL,)).fetchall()
    return [{'id': video_id, 'title': title, 'duration': duration, 'summary': summary,
             'channel': name, 'reason': reason, 'vote': None, 'enabled': None, 'note': note}
            for video_id, reason, title, duration, name, summary, note in rows]


def kept(conn):
    """Put aside by hand, and taken off by hand only: a mark does not remove it and the zero
    sweep does not see it. This is the one shelf the agent never touches."""
    rows = conn.execute(
        'select l.video_id, v.title, v.duration, c.name, s.summary, t.vote, t.note,'
        ' (select reason from pick where video_id = l.video_id) from later l'
        ' join video v on v.id = l.video_id'
        ' left join channel c on c.channel_id = v.channel_id'
        ' left join score s on s.video_id = l.video_id and s.model = ?'
        ' left join vote t on t.video_id = l.video_id'
        ' order by l.marked_at desc', (db.MODEL,)).fetchall()
    return [{'id': video_id, 'title': title, 'duration': duration, 'summary': summary,
             'channel': name, 'reason': reason, 'vote': vote, 'enabled': None, 'note': note,
             'later': True}
            for video_id, title, duration, name, summary, vote, note, reason in rows]


DOWNLOADING, FAILED = set(), set()


def downloaded():
    """A finished file is <id>.<ext>; what yt-dlp is still working on carries a format code
    or a .part on top of that, so a second dot means not done."""
    names = os.listdir(db.DOWNLOADS) if os.path.isdir(db.DOWNLOADS) else []
    stems = [name.rsplit('.', 1)[0] for name in names if name.count('.') == 1]
    return {stem for stem in stems if yt.VIDEO_ID.match(stem)}


def pull(video_id):
    """Off the request thread: a download is minutes and the page has to stay up."""
    FAILED.discard(video_id)
    DOWNLOADING.add(video_id)
    try:
        yt.download(video_id)
    except Exception:
        pass
    DOWNLOADING.discard(video_id)
    if video_id not in downloaded():
        FAILED.add(video_id)


def marked(conn):
    rows = conn.execute(
        'select t.video_id, t.vote, t.note, t.enabled, v.title, v.duration, c.name, s.summary,'
        ' (select reason from pick where video_id = t.video_id)'
        ' from vote t join video v on v.id = t.video_id'
        ' left join channel c on c.channel_id = v.channel_id'
        ' left join score s on s.video_id = t.video_id and s.model = ?'
        ' where t.vote != 0 order by t.voted_at desc', (db.MODEL,)).fetchall()
    return [{'id': video_id, 'title': title, 'duration': duration, 'summary': summary,
             'channel': name, 'reason': reason, 'vote': vote, 'note': note, 'enabled': enabled}
            for video_id, vote, note, enabled, title, duration, name, summary, reason in rows]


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
.onL{background:#2a2440;color:#c9f;border-color:#554a80}
.onD{background:#1c3a1c;color:#8f8;border-color:#3a6a3a}
.onF{background:#3a1c1c;color:#f88;border-color:#6a3a3a}
.busy{background:#3a3420;color:#fd8;border-color:#6a5a2a}
.done img{opacity:.25}
.box{color:#888;font-size:12px;cursor:pointer;margin-left:auto}
.note{width:100%;box-sizing:border-box;margin-top:6px;padding:4px 6px;border:1px solid #444;
      border-radius:4px;background:#1c1c1c;color:#ddd;font:13px system-ui,sans-serif}
.note:focus{outline:none;border-color:#888}
.note.saved{border-color:#5a7a2a}
.sect{margin-bottom:34px}
.sect h2{font-size:13px;font-weight:600;color:#888;text-transform:uppercase;letter-spacing:.09em;margin:0 0 12px}
.why{color:#9b8;font-size:13px;margin-top:5px}
.chan{color:#777;font-size:12px;margin-top:3px}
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
let timer;
function watch(){
  clearInterval(timer);
  timer = setInterval(async ()=>{
    const state = await (await fetch('/downloads')).json();
    for(const el of document.querySelectorAll('.d')){
      const id = el.closest('.tile').dataset.id;
      el.classList.toggle('busy', state.busy.includes(id));
      el.classList.toggle('onD', state.done.includes(id));
      el.classList.toggle('onF', state.failed.includes(id));
    }
    if(!state.busy.length) clearInterval(timer);
  }, 4000);
}
function download(id, el){
  el.classList.remove('onF');
  el.classList.add('busy');
  post('/download',{id:id});
  watch();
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
'''


def tile(item, done):
    length = f"{item['duration'] // 60}:{item['duration'] % 60:02d}" if item['duration'] else ''
    why = f"""<div class="why">{html.escape(item['reason'])}</div>""" if item['reason'] else ''
    channel = f"""<div class="chan">{html.escape(item['channel'])}</div>""" if item['channel'] else ''
    marks = ''.join(
        f"""<span class="btn v v{value} {'on' + str(value) if item['vote'] == value else ''}"
onclick="vote('{item['id']}',{value},this)">{value}</span>""" for value in (-1, 0, 1, 2))
    box = '' if item['enabled'] is None else f"""<label class="box"
title="Unchecked: the mark stays, the agent stops seeing this video">
<input type="checkbox" {'checked' if item['enabled'] else ''}
onchange="post('/enabled',{{id:'{item['id']}',enabled:this.checked?1:0}})"> profile</label>"""
    keep = f"""<span class="btn{' onL' if item.get('later') else ''}"
title="Watch later: it leaves the grid and waits below until you take it off"
onclick="later('{item['id']}',this)">later</span>""" if item['enabled'] is None else ''
    state = (' onD' if item['id'] in done else ' busy' if item['id'] in DOWNLOADING
             else ' onF' if item['id'] in FAILED else '')
    grab = f"""<span class="btn d{state}" title="Pull the file into downloads/"
onclick="download('{item['id']}',this)">↓</span>"""
    voted = f' data-vote="{item["vote"]}"' if item['vote'] is not None else ''
    return f"""<div class="tile" data-id="{item['id']}"{voted}{' data-later="1"' if item.get('later') else ''}>
<a href="https://www.youtube.com/watch?v={item['id']}" target="_blank">
<img src="https://i.ytimg.com/vi/{item['id']}/maxresdefault.jpg" loading="lazy"
onerror="thumb(this)" onload="thumb(this,1)">
<div class="sum">{html.escape(item['summary'] or '')}</div></a>
<div class="cap"><div class="t">{html.escape(item['title'] or '')}</div>{channel}{why}
<div class="row"><span class="dur">{length}</span>{marks}{keep}{grab}{box}</div>
<input class="note" value="{html.escape(item.get('note') or '')}" placeholder="why this one"
oninput="this.classList.remove('saved')" onchange="note('{item['id']}',this)"></div></div>"""


def section(title, items, done, ident=''):
    return f"""<div class="sect"{f' id="{ident}"' if ident else ''}><h2>{title}</h2>
<div class="grid">{''.join(tile(item, done) for item in items)}</div></div>"""


def render(conn):
    items, later, notes, done = picked(conn), kept(conn), marked(conn), downloaded()
    return f"""<title>MyTube</title><link rel="icon" href="/icon.png">
<style>{STYLE}</style><script>{SCRIPT}</script>
<div class="foot top">
<span class="btn" onclick="zeros()" title="Everything unmarked below becomes a zero and never comes back">all zeros</span>
<span class="btn" onclick="location.reload()" title="Redraw: the unmarked stay and will come back">next →</span>
</div>
{section(f'{len(items)} picked for you', items, done, 'grid')}
<hr>
{section(f'{len(later)} watch later', later, done) + '<hr>' if later else ''}
{section(f'{len(notes)} marked', notes, done)}"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/icon.png':
            body, kind = open(os.path.join(db.ROOT, 'icon.png'), 'rb').read(), 'image/png'
        elif self.path == '/downloads':
            body = json.dumps({'done': sorted(downloaded()), 'busy': sorted(DOWNLOADING),
                               'failed': sorted(FAILED)}).encode()
            kind = 'application/json'
        else:
            body, kind = render(db.connect()).encode(), 'text/html; charset=utf-8'
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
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
            conn.execute('insert into vote (video_id, note, voted_at) values (?,?,?)'
                         ' on conflict(video_id) do update set note=excluded.note',
                         (payload['id'], payload['note'], db.now()))
        elif self.path == '/later':
            if payload['later']:
                conn.execute('insert or ignore into later (video_id, marked_at) values (?,?)',
                             (payload['id'], db.now()))
            else:
                conn.execute('delete from later where video_id = ?', (payload['id'],))
        elif self.path == '/download':
            threading.Thread(target=pull, args=(payload['id'],), daemon=True).start()
        elif self.path == '/enabled':
            conn.execute('update vote set enabled = ? where video_id = ?',
                         (payload['enabled'], payload['id']))
        conn.commit()
        self.send_response(204)
        self.end_headers()


if __name__ == '__main__':
    print(f'MyTube :: http://127.0.0.1:{PORT}/')
    HTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
