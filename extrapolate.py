import critic
import db
import feed

SYSTEM = ('You are working out what one particular viewer finds worth their time. You are not selling '
          'anything and not flattering anyone. You answer plainly and specifically.')

HEAD = '''Here is what this viewer has marked lately: the mark, the title, and the line he wrote himself.
A mark of 2 means it landed exactly, 1 means it was good, and -1 means the video does not fit — the
line there says what put him off, and it subtracts from the set instead of pointing anywhere.

{CONTEXT}

'''

TAIL = '''And now this one video, in full.

{TITLE} ({CATEGORY})
Summary: {SUMMARY}
Viewer: {NOTE}

The task is to work out what would be interesting to watch after this video, marked with exactly
this comment. His line says what he took from it, and that is often not what the video is about —
follow the line. Propose the direction, then write a search query for it, or two.

DIRECTION: one sentence, in the language of his line
QUERY: a search query
QUERY: another one, if a second direction is worth taking

Write the queries in the language such videos are made in. If the line points at nothing that can
be searched for — he is only saying that he liked it, or he is dismissing the video — answer SKIP
on a single line.'''


def marked(conn):
    """Everything the frontier is allowed to see: a mark other than zero, checkbox on."""
    return conn.execute(
        'select t.video_id, t.vote, t.note, t.asked_at, v.title, s.category, s.summary'
        ' from vote t join video v on v.id = t.video_id'
        ' left join score s on s.video_id = t.video_id and s.model = ?'
        ' where t.vote != 0 and t.enabled = 1 order by t.voted_at desc', (db.MODEL,)).fetchall()


def context(rows, focus_id):
    """The switch from config.json. With the summaries the frontier names a phenomenon, without
    them a category, and with nothing at all it has only the video in focus to go on."""
    mode = db.CONFIG['context']
    if mode == 'none':
        return ''
    lines = []
    for video_id, vote, note, _, title, _, summary in rows:
        if video_id == focus_id:
            continue
        lines.append(f'[{vote}] {title}' + (f' — {note}' if note else ''))
        if mode == 'full' and summary:
            lines.append('    ' + ' '.join(summary.split()))
    return '\n'.join(lines)


def prompt_for(rows, row):
    video_id, _, note, _, title, category, summary = row
    body = context(rows, video_id)
    text = (HEAD.replace('{CONTEXT}', body) if body else '') + TAIL
    text = (text.replace('{TITLE}', title).replace('{CATEGORY}', category or '?')
            .replace('{SUMMARY}', ' '.join((summary or '—').split())).replace('{NOTE}', note))
    instruction = db.CONFIG['instruction'].strip()
    return text + ('\n\n' + instruction if instruction else '')


def run(conn):
    """One call per marked video that has a line and has not been asked about yet. Editing the
    line clears asked_at, which is how a video is put back in front of the frontier."""
    rows = marked(conn)
    fresh = [row for row in rows if (row[2] or '').strip() and not row[3]]
    if not fresh:
        return 0
    print(f'{len(rows)} marked, {len(fresh)} of them new to the frontier')
    model = critic.LLM(**db.CONFIG['frontier'])
    found = 0
    for row in fresh:
        video_id, note, title = row[0], row[2], row[4]
        print(f'\n{title}\n  {note}', flush=True)
        for line in model.call(prompt_for(rows, row), system=SYSTEM).splitlines():
            line = line.strip()
            if line.startswith('DIRECTION:'):
                print(f"  → {line[len('DIRECTION:'):].strip()}", flush=True)
            elif line.startswith('QUERY:'):
                query = line[len('QUERY:'):].strip()
                count = feed.search(conn, query, video_id)
                found += count
                print(f'  {count} :: {query}', flush=True)
        conn.execute('update vote set asked_at = ? where video_id = ?', (db.now(), video_id))
        conn.commit()
    return found


if __name__ == '__main__':
    print(f'\n{run(db.connect())} candidates found')
