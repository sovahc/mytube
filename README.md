# MyTube v2

A personal recommendation algorithm where the loop is an agent.

## How it works, in one paragraph

An agent is given the tools to work YouTube — the personal feed, search, channels, a transcript
fetcher, a local critic, its own journal — and one standing task: find what is worth watching
next. It reads what the owner marked and the line he wrote about it, decides where to look, and
puts videos in front of him with a reason for each. A local model reads every transcript and
grades it, so the agent chooses between cards rather than between titles. Nothing here is
trained on what other people watched.

## Why

No social platform will spend as much computation on your recommendations as you can spend on
them yourself. That is why the standard recommendation is built on the behaviour of the crowd,
and averaged. A platform needs the maximum of airtime to fill with advertising, so handing you
one worthwhile video is against its interest; its interest is to pour in tons of rubbish kept
slightly above the line of usefulness. The videos uploaded to a platform belong to the people
who uploaded them, not to the platform.

`SPEC.md` is the design of record, including what v1 had and this deliberately does not.

## What you need

- `yt-dlp`, and a browser logged into YouTube: the feed, the history and the subscriptions are
  the owner's own account, and there is no API that serves them.
- Python with `openai` installed, used only as an HTTP client.
- A local model behind an OpenAI-compatible server — llama.cpp on `localhost:8080` is what the
  numbers were measured on.
- An agent harness with a shell. The frontier model is the agent; it is not configured here and
  no key for it lives in this directory.

## First run

Change `config.json` first:

| field | what it is |
|---|---|
| `proxy` | the exit yt-dlp goes through, `socks5://host:port`; an empty string is a direct connection |
| `cookies` | the browser profile yt-dlp takes cookies from |
| `critic.url`, `critic.model` | the local server and the name it answers to |
| `instruction` | one free line the agent is shown in `mytube profile` — how general to go, what you are sick of |
| `search_depth` | results per search |

Then:

```sh
./mytube feed          # the front page, the history and the subscriptions
./mytube fetch         # transcripts, then the critic. Hours.
python page.py         # http://127.0.0.1:8765/
```

After that the agent runs the loop and `page.py` stays up.

Transcripts are files: `videos/<id>.vtt` next to a trimmed `videos/<id>.info.json`. Point
`videos/` at another copy — v1's, for instance — and the next `fetch` adopts everything in it
without downloading anything again.

## The owner's side

The page shows what the agent picked, each tile carrying **the reason it was chosen**. That
line is the thing to read: it is where the agent's judgement is visible and correctable.

Mark what you see: **2** landed exactly, **1** was good, **0** is a commodity and never comes
back, **−1** does not fit. Next to a mark, write a line about *why* — that line is what the
agent follows, and it is usually not what the video was about. *all zeros* marks everything
unmarked on the page as a zero; *next* redraws and keeps them.

*later* puts a tile on the watch-later shelf below the grid: it leaves the grid, *all zeros*
stops seeing it, and only the same button takes it off again. *↓* pulls the file into
`downloads/` at up to 1080p — the button goes yellow while yt-dlp works, green when the file is
there, red if it did not come. This one needs `node` on the machine: without a JS runtime
YouTube hands yt-dlp no usable formats.

The checkbox on a marked video is the steering wheel. Unchecking it keeps the mark and takes the
video out of what the agent sees, so a whole topic can be subtracted with a few clicks and
brought back the same way.

## The agent's side

**Your standing task: find videos worth watching, and put them in front of the owner with a
reason.** One session at a time. Read the marks and the journal first, work, close by writing a
journal entry.

```
./mytube profile                   marks with the owner's lines, and what he watched
./mytube shelf [n]                 candidates with a critic card, best first
./mytube video <id>                one video whole, transcript included
./mytube journal [n]               the last entries
./mytube status                    what is ready, what is queued, what is unread

./mytube feed [n]                  pull the front page, the history and the subscriptions
./mytube search <query>            one search, recorded
./mytube channel <id|@handle|url>  a channel's uploads

./mytube fetch [<id>...]           transcripts, then the critic

./mytube note <text>               a line into this session's journal
./mytube pick <id> --why <text>    put a video in front of the owner
```

### `fetch` blocks for hours. Do not time it out.

It downloads against YouTube's rate limit — about ninety attempts an hour, backing off and
cooling down when the wall comes up — and then runs the local critic over everything that
arrived at about eight seconds a video. It does not queue and it does not return early; the
counts come back when the work is done, and the detail is in `runner.log`. A run of several
hours is normal and is the design, not a hang. Give the call no timeout, or the largest one the
harness has.

Everything else returns in seconds, except the three network pulls, which take a minute or two.

### What you may not do

Marks, the owner's lines and the checkboxes are his. Read them, never write them. There is no
command that marks a video as unwanted, and that is deliberate: the only negative signal in the
system is the one the owner wrote himself, which is why it is worth more than its share.

Picks are never zeroed automatically — they wait on the page until he answers. `status` reports
how many are still unmarked; if that number is climbing, you are running ahead of your reader
and the useful work is elsewhere.

A pick without a reason is refused. The reason is the point of the pick.

### The shape of a session

Read `status`, `profile` and `journal`. Decide what is missing. Pull the feed, search for what
the marks point at, look through a channel that keeps landing. Order transcripts for what looks
promising and wait out `fetch`. Read the shelf, pick, say why. Write down in `note` what you
tried and what it gave — that is the only thing you will remember next session.

## What to change next

The critic's fourteen criteria are at the top of `critic.py` in plain English, and they are the
whole taste of the system. Rewrite them and the algorithm changes. The agent's own instructions
are this file.
