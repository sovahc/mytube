# MyTube — specification

## 1. What this is

A personal recommendation algorithm, small enough that its owner can read all of it
and change any part of it. Two models do the work. A local one reads transcripts and
grades videos; a remote one reads what the owner marked and, more importantly, *why*,
and works out where to look next. Neither of them is asked to be a recommender in the
usual sense: nothing here is trained on crowd behaviour.

The point of the concept is the loop, not the volume. What no platform will do for one
person — spend a top model's expensive calls on the recommendations of one viewer, and take
that viewer's own reason for liking something as an instruction — this does.

## 2. The circuit

```
   YouTube feed ──┐
                  ├──► candidates ──► fetcher ──► transcripts ──► critic ──► scores
   YouTube search ┘        ▲                                                    │
      ▲                    │                                                    ▼
      │                    └────────────────────────────────────── page (sorted grid)
      │                                                                         │
   queries ◄── frontier ◄── marked videos, their reasons, the tail ◄── marks ───┘
```

One pass: the feed is pulled, the searches from the last frontier run are pulled,
everything new gets a transcript, the critic scores it, the page shows the best of it.
The owner marks what he sees and writes a line about the ones that landed. When the
session ends, the frontier reads those lines and produces the next round of searches.

## 3. The parts

| file | what it is |
|---|---|
| `README.md` | how to run it, what to change first |
| `config.json` | keys, endpoints, proxy, quotas, the frontier's extra instruction |
| `db.py` | schema and shared storage odds and ends |
| `feed.py` | intake: the YouTube front page, the watch history, and the frontier's searches |
| `fetch.py` | transcripts, greedily, up to YouTube's wall |
| `critic.py` | the local critic: fourteen criteria, a category, a summary |
| `score.py` | the critic over the queue |
| `extrapolate.py` | the frontier: marks and reasons in, search queries out |
| `page.py` | the control module — the grid, the marks, the lines |
| `slop.py` | the filter: what in a search is a farm, and which one of it was copied from |

Ten files. Anything that cannot justify itself in that list does not belong in the
concept.

## 4. The two models

**The local critic** is unchanged from the measured version: Gemma 4 26B-A4B QAT Q4,
8.5 s per video, AUC 0.792 on the labelled set. It never chooses what to watch — it
only says what a video is and how well it is made.

**The frontier model** never sees a transcript and never scores anything. It gets the
marked videos with the owner's own lines and one video in focus, and answers with a
direction and one or two search queries. Measured on GLM 5.3 against the local models:
where the owner's line named a concrete object (a Strida folding bike), the local model
answered with motorcycles and scooters, and the frontier answered with Strida
conversions and small-wheel drives. That gap is why this step is remote.

Both are addressed by url, key and model name in `config.json`. The critic can be run
by key instead of locally with no change to the code: 2.16 calls and 8–10k input tokens
per video, 1.2–1.4k output — measured over 1127 videos.

## 5. What the frontier receives

Every call ends with the same tail:

- the video in focus: title, category, summary, the owner's mark and his line;
- the question — what would be worth watching after this one, marked like that.

What comes before the tail is a switch, `context` in the config:

| value | the body of the prompt |
|---|---|
| `full` | every enabled marked video: title, summary, mark, the owner's line |
| `marks` | the same without summaries — four times shorter, and enough for most lines |
| `none` | nothing; the tail alone |

Measured: with summaries the frontier names a phenomenon (the Oberth effect, the
Dzhanibekov effect), without them it names a category (counterintuitive physics
explained). The local model answers the same either way, which is one more reason this
step is not local.

Two more things reach the model. `instruction` from the config is one free line the
owner writes himself — how general the queries should be, what to avoid, what he is
sick of. And the negative marks: a video marked **−1** with its line is given as a
subtraction — *this one does not fit, and here is why in his own words*. Nothing else
in the loop produces negative evidence, so it is worth more than its share.

## 6. The marks

| mark | meaning |
|---|---|
| **2** | landed exactly |
| **1** | good |
| **0** | commodity — the default for everything not marked |
| **−1** | does not fit, and the line says why |

A mark is written to the database on click. A line can be written next to any marked
video and is written on leaving the field.

Beside every marked video there is a checkbox. Unchecking it keeps the mark and takes
the video out of what the frontier sees. That is the whole steering wheel: a topic is
subtracted by unchecking a few boxes, and it comes back the same way. Nothing needs to
be deleted and nothing is lost.

## 7. The control page

One page, one local server, no live updating and no build step.

**The grid.** Candidates sorted by score, best first, filled from two intakes by the two
quotas in the config: so many from the frontier's queries, so many from the YouTube feed.
Without a quota the feed wins on volume alone and the queries never get seen.

On a tile: the thumbnail, the title, the length, the summary on hover, the marks −1 / 0 / 1 / 2, and the line that
found it — the query it came from, or the feed. A click opens YouTube in a new tab.
At the bottom: *all zeros* — everything unmarked in the grid becomes a zero and never
comes back; *next* — the same page without writing zeros, the unmarked will return; *frontier* —
send the new lines now instead of waiting for the session to end. Every button says what it does
in its tooltip, because a button that writes zeros to the database should not have to be tried
to be understood.

**The marked list.** Everything with a mark other than zero: the mark, the checkbox,
the owner's line, newest first. This is where the algorithm is actually steered.

**The settings are not here.** Endpoints, keys, the proxy, the two quotas, the context
switch and the frontier's extra instruction are all in `config.json`, edited by hand. A page
that can rewrite the keys and the quotas is a page that can break the run from a stray click,
and the file is read once at start — there is nothing a form would add.

## 8. When the frontier runs

After the session: an hour with no mark written, or the button. One call per video
marked in that session that still has its checkbox on and a line written. Videos with
no line are skipped — there is nothing to follow.

## 9. Storage

The split is by what survives a mistake.

**Files, because they never change once written:** transcripts `videos/<id>.vtt`,
metadata `videos/<id>.info.json`, and `config.json` with the keys and the endpoints.
A key in a file can be copied, kept out of git and swapped without a database client.

**The database `mytube.db`, because it is what the algorithm is made of:** the marks,
the lines, the checkboxes, the scores, the weights. It survives being dropped: a fresh database
next to an old `videos/` adopts what is on disk on the next fetch — metadata plus a non-empty
track is proof enough that the download happened — so nothing is downloaded twice, only scored
again, and re-marking a couple of hundred videos is an evening.

| table | fields |
|---|---|
| `video` | id, title, duration, first_seen, source |
| `history` | video_id, watched_at |
| `fetch` | video_id, status (ok/nosub/short/music/fail), lang, tried_at |
| `score` | video_id, model, 14 scores, category, summary, chars, scored_at |
| `hit` | query, video_id, origin_id, found_at |
| `vote` | video_id, vote (−1/0/1/2), note, enabled, voted_at, asked_at |
| `weights` | version, created_at, json |
| `slop` | query, model, farm, similarity, score, reason, winner, judged_at |
| `slopmember` | query, model, video_id, source, cluster |
| `slopmark` | video_id, slop, by_hand — the flag itself; set by hand it outranks the model |
| `subscription` | channel_id, name |

`asked_at` is when the frontier was last asked about this video. Editing the line clears it,
which is how a video is put back in front of the frontier.

## 10. Folding

One score per video: `s = w·x + b`, linear in the critic's fourteen scores, the
logarithm of the duration and the category. The starting weights are 1/7 per strength
and −1/7 per weakness, zero on the rest.

Training them on marks is left out on purpose. It was tried on 492 labelled videos:
0.721 by fivefold cross-validation against 0.661 for the starting formula, with ±0.073
between folds. At that sample size the gain is not resolved, and a weights table that
nobody can check is worse than a formula everybody can read. The table stays so that a
better set can be dropped in.

## 11. Numbers

Measured on the previous stage, on the same code:

| quantity | value |
|---|---|
| front page per pass | 320 videos |
| fetch rate through the exit IP | ~90 attempts/hour, ~1150/day |
| attempts that yield a transcript | 90% excluding music |
| critic, one video | 8.5 s |
| frontier, one call | ~4k tokens in with summaries, ~1k without |
| queries from one marked video | 1–2, five candidates each |

The last full pass: 20 marked videos with lines → 37 queries → 172 candidates → 155
transcripts → 141 on the page.

## 12. What this deliberately does not have

- **Training on marks.** See section 10.
- **A baseline measurement.** Whether this beats the front page is a separate question
  from whether it works; measuring it needs a control group and weeks of marking.
- **Its own list of interests.** The marked videos with their checkboxes are the list.
  A second one, written by hand and kept up to date, would be a third thing to maintain
  and the first thing to go stale.
- **Any pushing back to YouTube.** No playlists, no watch-later, no account writes.
- **A record of what was shown.** It answers only measurement questions, and there is no
  measurement here — see the baseline above.
- **A second machine.** The fetcher runs at home behind a socks5 exit, which is what
  the 1150/day was measured on. It is one file with one function and it can be moved
  to the machine that holds the exit — but a concept that needs two machines to start
  is not a concept.
