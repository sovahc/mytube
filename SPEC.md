# MyTube v2 — specification

## 1. What this is

A personal recommendation algorithm in which the loop itself is an agent, not a Python
script. A frontier model is given the tools to work YouTube — the feed, search, channels,
the transcript fetcher, the local critic, its own journal — and one standing task: find
what is worth watching next. It reads the profile, reads the feed, searches, looks at what
was already watched and at what was marked and why, and decides where to go. Nothing here
is trained on what other people watched.

v1 was the same circuit with the branching written in Python: the frontier saw marks and
lines and answered with search queries, and everything else was fixed. v2 removes the
fixed part. The gain is that the branch can depend on what was seen — "this channel has
forty videos and three of them fit" is a move v1 could not make, because every branch had
to be written in advance.

The cost is that the algorithm can no longer be measured. v1 has numbers: AUC 0.792 for
the critic, 0.721 against 0.661 on cross-validation. In v2 the algorithm is a prompt and a
trajectory, and there is nothing to hold fixed while one part is varied. This is accepted,
not solved. The owner judges the feed by watching it.

## 2. The circuit

```
    ┌──────────────────────────── the agent ───────────────────────────┐
    │                                                                  │
    │   profile ─► feed ─► search ─► channel ─► shelf ─► pick          │
    │      ▲          └──────► fetch (hours) ──────┘        │          │
    │      │                                                │          │
    │   journal ◄────────────── note ◄──────────────────────┘          │
    └──────────────────────────────────────────────────────────────────┘
                                                            │
                                                            ▼
                                   page (picks with reasons) ─► marks, lines
                                                            │
                                                            ▼
                                                         profile
```

One session: the agent reads the profile and its own journal, pulls the feed, runs the
searches it decides on, orders transcripts for what looks promising, waits out the fetcher
and the critic, reads the cards that came back, picks what goes in front of the owner and
writes why. The owner marks. The next session starts from those marks and from the journal.

## 3. The session

The agent runs one session at a time and closes it by writing a journal entry. Between
sessions nothing runs except the owner marking on the page.

The one blocking call is `mytube fetch`. It runs the fetcher against YouTube until the
list is done or the wall comes up — hours — then runs the critic over everything that
arrived, then returns a summary. It does not queue and it does not return early. Two
consequences are accepted by design:

- After a pause of that length the model's KV cache is gone, and the return from the tool
  call is a full prefill. This is the price of not building a second process.
- The harness must be told not to time the call out. That instruction lives in `README.md`,
  which is also the agent's skill file.

There is no background runner and no daemon. If the blocking call turns out to be
unworkable in practice, the runner moves out of the CLI into its own process and `fetch`
becomes a queue — the storage does not change either way.

## 4. The tools

Eleven commands, one executable, plain text on stdout.

### Reading — local, free, instant

| command | what it returns |
|---|---|
| `mytube profile` | every enabled marked video: title, mark, the owner's line; plus the watch history |
| `mytube shelf [n]` | candidates that have a transcript and a critic card, unpicked and unwatched, best first |
| `mytube video <id>` | one video whole: metadata, critic card, transcript, where it came from |
| `mytube journal [n]` | the last N session entries |
| `mytube status` | the shelf depth, unfetched and unscored counts, the fetcher's last wall, subscriptions, and how many picks are still unmarked |

`status` is what stops the agent from planning work it cannot get and from dumping a new
set of picks on top of a set the owner has not read.

### Network — cheap, minutes

| command | what it does |
|---|---|
| `mytube feed [n]` | pulls the YouTube front page, the watch history and the subscriptions, returns what is new |
| `mytube search <query>` | one query at `search_depth`, returns the rows, records the query |
| `mytube channel <id\|url>` | the channel's uploads; records the channel |

A search records the query, the date and the yield. The result set itself is not stored —
it is cheap to get again, and what must survive is the knowledge that this query was
already asked.

### Slow — blocking, hours

| command | what it does |
|---|---|
| `mytube fetch [<id>...]` | fetches transcripts for the given videos, or for the whole queue; then runs the critic over what arrived; returns counts |

### Writing — the agent's own state only

| command | what it does |
|---|---|
| `mytube note <text>` | appends a line to the current journal entry |
| `mytube pick <id> --why <text>` | puts a video in front of the owner with the reason it was chosen |

## 5. What the agent may not write

Marks, the owner's lines and the enabled checkboxes are the steering wheel and only the
owner turns it. The agent reads them and never writes them. In particular the agent does
not mark anything as unwanted, does not disable a marked video, and does not delete. The
only negative signal in the system is the one the owner wrote himself, which is why it is
worth more than its share and why it is not diluted with the agent's guesses.

Picks are never zeroed automatically. They accumulate on the page until the owner marks
them or presses the button that zeroes the rest. `status` reports the backlog so the agent
can see that it is running ahead of the reader.

## 6. The two models

**The local critic** is unchanged from v1: fourteen criteria, a category and a summary out
of a transcript, ~8.5 s per video, AUC 0.792 on the labelled set. It never chooses what to
watch. It is a background resource like the fetcher, and the agent does not invoke it
per video — `fetch` runs it over whatever arrived. The agent can raise a video's priority
in the fetch queue; it cannot spend its own turns driving a local model.

**The frontier model** is the agent. It is not configured here: no url, no key, no model
name. It is whatever harness the owner runs the session under, and the key belongs to that
harness. This is one whole config block and two key files that v1 had and v2 does not.

## 7. Storage

The split is by what survives a mistake, as in v1.

| what | where | lifetime |
|---|---|---|
| transcripts, metadata | `videos/<id>.vtt`, `videos/<id>.info.json` | forever, immutable |
| critic cards | `score` | forever, per model |
| marks, lines, checkboxes | `vote` | forever, written by the owner only |
| endpoints, proxy, cookies, instruction | `config.json` | forever, edited by hand |
| queries — text, date, yield | `query` | forever; this is the dedup of searching |
| search result sets | nowhere | discarded |
| session journal | `journal` | forever, append-only, written by the agent |
| channels, named and flagged as subscribed | `channel` | forever |
| picks with their reasons | `pick` | forever; this is also the record of what was shown |
| watch later | `later` | forever, written by the owner only |
| downloaded files | `downloads/<id>.mp4` | forever, deleted by hand |
| the feed | `video.source='rec'` | refreshed |
| subscriptions | `channel.subscribed` | refreshed whole, cheap |
| the fetcher's queue and wall | `fetch` | working state |

### Schema

```
video (id, title, duration, channel_id, first_seen, source)
history (video_id, watched_at)
channel (channel_id, name, subscribed, seen_at)
fetch (video_id, status, lang, tried_at)          -- ok / nosub / short / music / fail
score (video_id, model, category, strengths, weaknesses, summary, chars, scored_at)
query (query, asked_at, found, new)
hit (query, video_id)
vote (video_id, vote, note, enabled, voted_at)
pick (video_id, session, reason, picked_at)
journal (session, written_at, text)
later (video_id, marked_at)
```

A session is a day. Two runs on the same day are one day's work and share a journal entry;
nothing in the loop needs a finer boundary, and a finer one would need state of its own.

Three tables are new — `channel`, `pick`, `journal`; v1's `subscription` folds into `channel`
as one column, and the verdict and note columns first drafted on `channel` are gone because no
command writes them. `query` splits out of v1's `hit` so
that a query is a fact with a date of its own rather than a column repeated on every row.
`video` gains `channel_id`, which was always in the metadata and never in the database.

### Ordering the shelf

One score per video, the plain formula from v1 with no weights table:

```
s = (sum(strengths) + 5 * (7 - len(strengths)) - sum(weaknesses)) / 7
```

The critic names only the criteria that stand out; the unmentioned ones count as five.
Training the weights was tried in v1 on 492 labelled videos and did not resolve above the
fold variance, so the table that held them is dropped rather than carried empty.

## 8. The page

One page, one local server, no build step. The grid shows picks — everything the agent put
there and the owner has not marked yet — newest first, with the thumbnail, the title, the
length, the summary on hover, the marks −1 / 0 / 1 / 2, and **the agent's reason for
choosing this one**. That last field is new and is the main thing to read: it is where the
agent's judgement becomes visible and correctable.

Below the grid, the watch-later shelf, then the marked list: mark, checkbox, the owner's line,
newest first. That is where the algorithm is steered.

Each tile also carries a download button. It runs yt-dlp into `downloads/` off the request
thread; the file on disk is the whole state, and there is no table for it.

The quotas are gone. v1 filled the grid from two intakes by two numbers in the config
because Python could not judge; in v2 the agent decides what goes on the page and says why.

## 9. Ported, rewritten, dropped

| v1 | v2 |
|---|---|
| `db.py` | ported, schema trimmed and extended |
| `fetch.py` | ported nearly whole into `runner.py` — the pacing, the backoff, the cooldown, `adopt`, the late-subtitle retry, the metadata trim. This is the expensive part and it works |
| `critic.py` | ported verbatim |
| `feed.py` | folded into `yt.py` as three flat pulls: feed, search, channel |
| `score.py` | folded into `runner.py`; it was a driver loop, not a component |
| `page.py` | rewritten: picks with reasons instead of two quota-filled intakes |
| `extrapolate.py` | dropped. The agent is the frontier |
| `slop.py` | dropped. See below |
| `weights` table | dropped |
| `later` table | ported. The shelf the owner fills by hand and only he empties |
| `subscription` table | folded into `channel.subscribed` |
| `context`, `from_queries`, `from_feed`, `session_idle_minutes` | dropped from the config |
| `frontier` block, `.zai_key`, `.openrouter_key` | dropped |

**Why the slop detector goes.** It existed because a search came back blind: Python could
not see that eight results were eight copies from eight channels, so a local model was
pointed at each result set to find the farm. The agent reads the result set itself and can
see that in one look. Keeping a subsystem to do what the new loop does for free is the
exact kind of thing this rewrite is for. What is lost is the *slop page* — the deliberate
view of what the farms are pushing this week, which was a reading of the platform rather
than a filter. If that view is wanted back it returns as a note in the journal, not as
three tables and a model call.

## 10. The files

| file | what it is |
|---|---|
| `SPEC.md` | this |
| `README.md` | how to run it, and the agent's skill: the tools, the rules, the no-timeout instruction |
| `config.json` | proxy, cookies, the critic's endpoint, search depth, the owner's instruction |
| `db.py` | schema and shared storage odds and ends |
| `yt.py` | every yt-dlp call: the three flat pulls and the single-video fetch |
| `critic.py` | the local critic |
| `runner.py` | the long job: the fetch loop against the wall, then the critic over what arrived |
| `mytube` | the CLI: eleven commands |
| `page.py` | the grid, the marks, the lines |

Nine files. v1 had ten and did less.

## 11. What this deliberately does not have

- **A measurement.** See section 1. It is not that it is postponed; the architecture
  removes the thing that could be measured.
- **A standing profile document.** The journal accumulates and the marks are the list. A
  written-out description of the owner's taste, maintained by the agent, was considered and
  refused: it is the first thing to go stale and the second thing nobody checks.
- **Training on marks.** As v1.
- **A background daemon.** Section 3.
- **Any writing back to YouTube.** No playlists, no watch-later, no account writes.
- **Agent-written negative state.** Section 5.
