# MyTube

A personal recommendation algorithm.

## How it works, in one paragraph

A local model reads the transcript of every candidate and grades it; a frontier model reads
what you marked and the line you wrote about it, and works out what to look for next. Nothing
here is trained on what other people watched.

## Why

No social platform will spend as much computation on your recommendations as you can spend on
them yourself. That is why the standard recommendation is built on the behaviour of the crowd,
and averaged. A platform needs the maximum of airtime to fill with advertising, so handing you
one worthwhile video is against its interest; its interest is to pour in tons of rubbish kept
slightly above the line of usefulness — so that your cost is as high as it can be while you
still do not leave. The phenomenon is known as enshittification. A platform rewards content
that is almost useless and hard to stop watching, that closes a feedback loop, and creators who
were fine to begin with are made to play by the rules of hype and constant output or end up at
the bottom of the results.

The videos uploaded to a platform belong to the people who uploaded them, not to the platform.

## Why a frontier model

A local model of the Gemma 4 class does pattern matching and the classification of a video
well, but at that size it holds neither the breadth of knowledge nor the finer reasoning. Good
recommendations need a model of the GLM 5.3 class, and a key is the simplest way to one.
`SPEC.md` gives some of the examples and the numbers.

Size matters here: on the same twelve marked videos DeepSeek V4 Flash stayed more general than
GLM 5.3, which may well be enough for some.

## What you need

- `yt-dlp`, a browser logged into YouTube (the feed and the search go through your own account).
- Python with `openai` installed. It is used only as an HTTP client for two OpenAI-compatible
  endpoints.
- A local model behind an OpenAI-compatible server — llama.cpp on `localhost:8080` is what the
  numbers were measured on — and a key for a frontier model.

## First run

Change `config.json` before anything else:

| field | what it is |
|---|---|
| `proxy` | the exit yt-dlp goes through, `socks5://host:port`; an empty string is a direct connection |
| `cookies` | the browser profile yt-dlp takes cookies from |
| `critic.url`, `critic.model` | the local server and the name it answers to |
| `frontier.url`, `frontier.model`, `frontier.key_file` | the remote model; the key lives in that file |
| `instruction` | one free line appended to every frontier prompt — how general the queries should be, what you are sick of, etc. |
| `context` | `full`, `marks` or `none` — how much of what you marked the frontier sees |
| `from_queries`, `from_feed` | how many videos of each kind the page shows at once |

Then, in this order:

```sh
python feed.py      # the YouTube front page and your watch history into the database
python fetch.py     # transcripts, slowly, until YouTube stops answering
python score.py     # the critic over everything that has a transcript
python slop.py subs # the list of channels you are subscribed to, once
python slop.py      # the slop detector over the searches
python page.py      # http://127.0.0.1:8765/
```

python feed.py && python fetch.py && python score.py && python slop.py subs && python slop.py


`feed.py`, `fetch.py` and `score.py` are three separate long jobs on purpose: the fetcher is
limited by YouTube and runs for hours, the critic is limited by the local model and runs at
about eight seconds a video. Run them again whenever you want more.

## The loop

Mark what you see on the page: **2** landed exactly, **1** was good, **0** is a commodity and
never comes back, **−1** does not fit. Next to a mark, write a line about *why* — that line is
what the frontier follows, and it is usually not what the video was about. An hour after you
stop marking (or on the *frontier* button) every new line goes out as one call, comes back as
search queries, and the next `fetch.py` / `score.py` fills the page with what they found.

A search that returns the same video eight times from eight channels has found a content farm.
The slop detector reads each search as a set, decides whether it is one, and keeps only what the
rest was copied from. The copies are flagged, not deleted: they go to their own page behind the
*slop* button, because what a farm is pushing is itself a reading of what the platform promotes
this week. Any video moves either way with one click, and a flag you set by hand outranks the
detector.

The checkbox on a marked video is the steering wheel. Unchecking it keeps the mark and takes the
video out of what the frontier sees, so a whole topic can be subtracted with a few clicks and
brought back the same way.

## What to change next

The critic's fourteen criteria are at the top of `critic.py` in plain English, and they are the
whole taste of the system. The frontier's prompt is at the top of `extrapolate.py`. Both are
text: rewrite them and the algorithm changes.

## If you drop the database

The transcripts in `videos/` are the expensive part, and they are files. A fresh database next
to an old `videos/` picks them up on the next `fetch.py` — metadata plus a non-empty track is
proof enough that the download happened. The critic then has to run again; nothing has to be
downloaded again.

