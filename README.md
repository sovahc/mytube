# MyTube

A personal recommendation algorithm, small enough to read in one sitting. A local model reads
the transcript of every candidate and grades it; a frontier model reads what you marked and the
line you wrote about it, and works out what to look for next. Nothing here is trained on what
other people watched. `SPEC.md` says why each part is the way it is.

## What you need

- `yt-dlp`, a browser logged into YouTube (the feed and the search go through your own account),
  and a socks5 exit — YouTube throttles a bare residential IP within the hour.
- Python with `openai` installed. It is used only as an HTTP client for two OpenAI-compatible
  endpoints.
- A local model behind an OpenAI-compatible server — llama.cpp on `localhost:8080` is what the
  numbers were measured on — and a key for a frontier model.

## First run

Everything that is yours lives in `config.json`. Change these before anything else:

| field | what it is |
|---|---|
| `proxy` | the socks5 exit yt-dlp goes through |
| `cookies` | the browser profile yt-dlp takes cookies from |
| `critic.url`, `critic.model` | the local server and the name it answers to |
| `frontier.url`, `frontier.model`, `frontier.key_file` | the remote model; the key lives in that file, one line, never in git |
| `instruction` | one free line appended to every frontier prompt — how general the queries should be, what you are sick of |
| `context` | `full`, `marks` or `none` — how much of what you marked the frontier sees |
| `from_queries`, `from_feed` | how many videos of each kind the page shows at once |

Then, in this order:

```sh
python feed.py      # the YouTube front page and your watch history into the database
python fetch.py     # transcripts, slowly, until YouTube stops answering
python score.py     # the critic over everything that has a transcript
python page.py      # http://127.0.0.1:8765/
```

`feed.py`, `fetch.py` and `score.py` are three separate long jobs on purpose: the fetcher is
limited by YouTube and runs for hours, the critic is limited by the local model and runs at
about eight seconds a video. Run them again whenever you want more.

## The loop

Mark what you see on the page: **2** landed exactly, **1** was good, **0** is a commodity and
never comes back, **−1** does not fit. Next to a mark, write a line about *why* — that line is
what the frontier follows, and it is usually not what the video was about. An hour after you
stop marking (or on the *frontier* button) every new line goes out as one call, comes back as
search queries, and the next `fetch.py` / `score.py` fills the page with what they found.

The checkbox on a marked video is the steering wheel. Unchecking it keeps the mark and takes the
video out of what the frontier sees, so a whole topic can be subtracted with a few clicks and
brought back the same way.

## If you drop the database

The transcripts in `videos/` are the expensive part, and they are files. A fresh database next
to an old `videos/` picks them up on the next `fetch.py` — metadata plus a non-empty track is
proof enough that the download happened. The critic then has to run again; nothing has to be
downloaded again.

## What to change first

The critic's fourteen criteria are at the top of `critic.py` in plain English, and they are the
whole taste of the system. The frontier's prompt is at the top of `extrapolate.py`. Both are
text: rewrite them and the algorithm changes.
