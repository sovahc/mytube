from openai import OpenAI
import xml.etree.ElementTree as ET
import json
import os
import re
import sys
import time

import db

# The critic: a transcript (.vtt/.srt/.txt) plus yt-dlp metadata (.info.json) go in,
# analysis -> synthesis -> fourteen scores extracted into XML come out.
#
# There is no gatekeeper. Every video goes through the full review and all fourteen scores
# are kept, because which of them matter is a question for the marks, not for a rubric.
#
# Deliberately NOT passed to the model: view, like and subscriber counts.
# Those are indicators of popularity, not quality, and an LLM judge falls for them.

CHUNK_FOR_LLM = 50 * 1024

RULES = '''You judge from the transcript. You cannot see the picture. Hence the hard rules:

1. Do not confuse eloquence with substance. Smooth speech is not a merit. Tongue-tiedness,
   pauses, repetitions from nerves, poor diction are not a flaw. You are grading what the
   person did and what they know, not how they talk.
2. Delivery is not graded at all. A screaming title, superlatives, hype, the host's emotions,
   the editing, the music — neither a plus nor a minus. Valuable material is routinely
   presented loudly, because otherwise nobody watches it. Separate WHAT is said from HOW it
   is presented, and judge only the first.
3. Judge demonstration by verbal traces: "let me show you", "you can see it here",
   numbers read off instruments, brands, dimensions, settings, tolerances, a description of
   what went wrong.
4. Tell what was built from what was drawn. A render, a concept, an animation, a slide deck,
   "planned" and "will be" are not a result. A real device, a real run, a real measurement
   is a result.
5. If a criterion cannot be judged from the transcript — give it 5 and write "not visible
   from the transcript". Do not invent and do not fill in the gaps.
6. Length means neither quality nor its absence.
7. The fame of the channel and the author does not affect the grade. If you recognised the
   author — forget who it is.
8. Do not smooth things over. Do not give an average score by default: if a criterion is
   failed, score it low; if it is met brilliantly, score it high.'''

# --- Category guidance ----------------------------------------------------------

CATEGORY_GUIDANCE = {
    'making': '''"Firsthand" is the main criterion here — if the person actually worked with
their hands, that outweighs tongue-tiedness and bad editing. Look for traces of the work:
numbers off instruments, material brands, dimensions, settings, what broke and why. The lack
of a script is not a minus. The minus is pretending to have done it.''',

    'tech-analysis': '''The bar is higher than anywhere else. "Firsthand" here means: does the
author have access, experience, their own run, their own data or their own practice that the
viewer does not have. Retelling releases, articles and other people's posts is low firsthand
value, even if smooth and confident. "Rarity" weighs more than usual: if the same claim can be
heard in ten other videos the same week, this is not analysis, this is noise.''',

    'explanation': '''The main criteria are "Depth of command" and honesty about the limits.
Check whether the author answers "but why" two levels down or stops at an analogy and moves on.
An analogy with no mechanism behind it is a sign of shallowness.''',

    'news': '''"Durability" is low here by default — state that, but do not turn it into a
separate charge. The main question: what remains if the news peg is removed? If nothing, this
is a feed, not analysis.''',

    'conversation': '''Judge by the guest and by whether the host asks uncomfortable questions
or plays along. Count "Density" over the best twenty minutes, not the average: in a good
interview half of it is warm-up, and that is fine.''',

    'drama': '''Conflict around people is not a verdict in itself: an exposé can rest on
documents and verification, or on indignation. Tell those two cases apart by whether anything
checkable is presented, not by the heat.''',

    'letsplay': '''A playthrough with commentary. "Firsthand" is trivially satisfied here — the
person is playing — and therefore tells you nothing: score it on whether they show something a
viewer could not get by playing themselves, not on the fact of playing. Look for a technique
demonstrated, a mechanic taken apart, a discovery, a route or a solution explained. If the video
is the playthrough plus reactions, "Rarity" and "Durability" are low, and that is the honest
answer rather than a charge. Do not mistake enthusiasm for density. A person talking over a game
is not a conversation — put an interview or a podcast in `conversation`, this goes here.''',

    'other': '''The category is undetermined. Stick to the general criteria, be more careful
with conclusions.''',
}

CATEGORY_BLOCK = '\n\n'.join(
    f"- `{name}`: {text}" for name, text in CATEGORY_GUIDANCE.items())

# --- Intermediate digest for long videos -----------------------------------------

SYSTEM_PROMPT_DIGEST = '''You are digesting a video transcript for a later critical review.
Write compactly and factually, without judgements.'''

USER_PROMPT_DIGEST = '''Digest this fragment of the transcript. Strictly by section, no judgements:

### What is claimed
(Claims as a list)

### Specifics
(Numbers, brands, dimensions, settings, names, references to sources — write them out verbatim)

### Traces of own work
(Signs that the author personally did/measured/used it: "let me show you", "it worked for me",
descriptions of breakages and mistakes. If there are no such traces, say so)

### Doubts and self-criticism
(Places where the author says they were wrong, what did not work, what they do not know,
where they argue with themselves)

### Filler
(Lead-ins, repetitions, promises to tell later, off-topic digressions — with examples)

Fragment:
<text>
{TEXT}
</text>'''

# --- Critic ----------------------------------------------------------------------

SYSTEM_PROMPT_CRITIC = '''You are a strict critic of video content. You defend other people's time.
You are not impressed by a confident tone, production quality or the author's fame.
One thing interests you: will the viewer learn something real that they did not know.'''

USER_PROMPT_CRITIC = '''Review the video and assign scores.

{RULES}

---

### Step 1. Category and gist

On the first line of your answer output <category>name</category>, on the second —
<summary>gist</summary>: two or three sentences on what the video actually contains.
Not a judgement and not a retelling of the intro, but the thing a person will decide by
whether to watch. No superlatives.
After that, judge with the correction stated for that category.

{CATEGORIES}

---

### Step 2. Strengths (the higher the score, the better)

1. **Firsthand** — the author personally made, measured, broke, lived through or applied it.
   Did not retell it.
2. **Checkable specifics** — numbers, brands, dimensions, settings, sources. It can be
   repeated or verified.
3. **Honesty and self-criticism** — says what did not work out, where it fails, what they do
   not know; goes through their own mistakes; tells "I know" from "I think"; argues with
   themselves, not only with opponents. Taking apart someone else's major error with the
   analysis shown belongs here too.
4. **Density** — signal per minute. The thought moves rather than treads water.
5. **Depth of command** — knows the subject noticeably deeper than this video requires.
   Visible in details they could have left out.
6. **Rarity** — there is little of this and it is poorly covered: a non-obvious angle, an
   unpopular topic, personal experience, something not found in the first twenty search
   results. Rough, strange and plainly not made for an audience is a plus on this criterion,
   not a minus.
7. **Durability** — will this still be useful in three years.

### Step 3. Weaknesses (the higher the score, the worse)

1. **Promise not delivered** — the promised answer is simply not in the video, or is blurred
   or substituted. This is not about how loud the title is, but about whether the substance
   was delivered.
2. **Retention instead of substance** — "more on that later", "watch to the end", padding,
   one claim repeated five times. This is about time spent, not about tone.
3. **No sustained reasoning** — nothing but fragments and topic switches, not a single line
   of thought carried through.
4. **Outrage instead of analysis** — conflict around people, where the product is the
   viewer's emotion, and nothing checkable is presented.
5. **Retelling without added value** — reads out an article, a release or someone else's
   video, adding neither experience, nor verification, nor an objection.
6. **Render instead of result** — claims it works, is better or faster, but shows a concept,
   an animation, a slide deck or plans; does not measure and does not state the conditions.
7. **Selling** — the conclusion is determined by a sponsor, a course, an affiliate link or
   the author's own product.

---

### Instructions

1. For each strength write 1-2 sentences of justification and a score:
- 10/10 -> Exemplary, this is what people are looking for
- 8-9/10 -> Excellent
- 6-7/10 -> Above average
- 5/10 -> Average, or not visible from the transcript
- 3-4/10 -> Below average
- 1-2/10 -> Failed

2. For each weakness write 1-2 sentences of justification and a score — how pronounced it is:
- 0/10 -> Not noticed
- 1-2/10 -> Present but not a problem
- 3-4/10 -> Noticeable
- 5-6/10 -> Spoils the impression
- 7-8/10 -> Devalues the video
- 9-10/10 -> The video consists of this

3. Do NOT compute the sums.
4. At the end add a "### Verdict" section — two sentences: what the viewer takes away from
   this and how many minutes they actually need for it.

Metadata:
<meta>
{META}
</meta>

Material to review:
<text>
{TEXT}
</text>'''

USER_PROMPT_CALCULATE = '''Below is the text of your review of a video.
Extract the numeric scores from it and output them strictly in XML format.

Strengths (7 criteria, higher is better):

<strengths>
  <score name="Firsthand">3</score>
  <score name="Checkable specifics">5</score>
  <score name="Honesty and self-criticism">7</score>
  <score name="Density">8</score>
  <score name="Depth of command">10</score>
  <score name="Rarity">2</score>
  <score name="Durability">4</score>
</strengths>

Weaknesses (7 criteria, higher is worse):

<weaknesses>
  <score name="Promise not delivered">0</score>
  <score name="Retention instead of substance">0</score>
  <score name="No sustained reasoning">0</score>
  <score name="Outrage instead of analysis">0</score>
  <score name="Retelling without added value">0</score>
  <score name="Render instead of result">0</score>
  <score name="Selling">0</score>
</weaknesses>

Nothing except the <strengths>...</strengths> and <weaknesses>...</weaknesses> blocks
needs to be output.

Review text:
<analysis>
{SYNTHESIS}
</analysis>'''


TERMINAL_COLORS = {
    'gray': '\033[90m',
    'red': '\033[91m',
    'green': '\033[92m',
    'yellow': '\033[93m',
    'blue': '\033[94m',
    'magenta': '\033[95m',
    'cyan': '\033[96m',
    'white': '\033[97m',
    'reset': '\033[0m'
}

def print_colored(text, color='white', **kwargs):
    code = TERMINAL_COLORS.get(color, TERMINAL_COLORS['white'])
    print(f"{code}{text}{TERMINAL_COLORS['reset']}", **kwargs)

class LoopGuard:
    """A stream that has repeated the same block three times over is not going to stop on its own.
    The period is unknown, so it is scanned: a fixed window would only catch loops whose length
    divides it. Short periods need more repetitions — "very very very" is speech, not a loop."""

    MAX_PERIOD = 128
    WINDOW = MAX_PERIOD * 3
    MAX_WORD = 16

    def __init__(self):
        self.words = []
        self.word = []

    def feed(self, text):
        for char in text:
            space = char.isspace()
            if not space:
                self.word.append(char)
            # A stream without a single space — a run of "<br>" is the one seen — would grow
            # one endless word and never be looked at.
            if not self.word or (not space and len(self.word) < self.MAX_WORD):
                continue
            self.words.append(''.join(self.word))
            self.word.clear()
            del self.words[:-self.WINDOW]

        for period in range(1, self.MAX_PERIOD + 1):
            repeats = 3 if period >= 5 else 15 // period
            if len(self.words) >= period * repeats and self._repeated(period, repeats):
                return True
        return False

    def _repeated(self, period, repeats):
        for offset in range(1, period + 1):
            word = self.words[-offset]
            for repeat in range(1, repeats):
                if word != self.words[-offset - repeat * period]:
                    return False
        return True


class LLM:
    """Both models are addressed the same way: a block of config.json is the whole difference
    between the critic on localhost and the frontier behind a key."""

    def __init__(self, url, key_file, model, max_tokens, extra):
        self.client = OpenAI(base_url=url, api_key=db.key(key_file))
        self.model, self.max_tokens, self.extra = model, max_tokens, extra

    def call(self, prompt, system="You are a helpful assistant.", history=()):
        for attempt in range(5):
            extra = dict(self.extra)
            if "repeat_penalty" in extra:
                extra["repeat_penalty"] += 0.1 * attempt
            try:
                stream = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system},
                        *history,
                        {"role": "user", "content": prompt}
                    ],
                    max_tokens=self.max_tokens,
                    stream=True,
                    extra_body=extra,
                )

                guard = LoopGuard()
                looped = False
                content = ""
                for chunk in stream:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    if hasattr(delta, 'reasoning_content') and delta.reasoning_content:
                        print_colored(delta.reasoning_content, 'gray', end="", flush=True)
                    if delta.content:
                        print(delta.content, end="", flush=True)
                        content += delta.content
                        looped = guard.feed(delta.content)
                        if looped:
                            break

                if looped:
                    stream.close()
                    print_colored("\n  -> Looped, regenerating with a heavier penalty.", 'yellow')
                    continue

                if content.strip():
                    return content
                print_colored("  -> Warning: Empty response, retrying...", 'yellow')
            except Exception as e:
                print_colored(f"  -> Error (attempt {attempt+1}): {e}", 'red')

            time.sleep(5 * (2 ** attempt))
        return "[Error: empty response]"

def parse_scores_xml(text, tags=('strengths', 'weaknesses')):
    """Extract score blocks from LLM output."""
    def parse_block(tag):
        match = re.search(f'<{tag}>(.*?)</{tag}>', text, re.DOTALL)
        if not match:
            print_colored(f"  -> Error: <{tag}> block not found", 'red')
            return None
        xml_block = f"<{tag}>{match.group(1)}</{tag}>"
        try:
            root = ET.fromstring(xml_block)
            scores = []
            for s in root.findall('score'):
                value = (s.text or '').strip()
                if value.upper() != 'N/A':
                    scores.append((s.get('name', '?'), float(value)))
            return scores
        except ET.ParseError as e:
            print_colored(f"  -> Error: Malformed XML in <{tag}> — {e}", 'red')
            return None
        except Exception as e:
            print_colored(f"  -> Error parsing <{tag}>: {e}", 'red')
            return None

    return tuple(parse_block(tag) for tag in tags)

def _split_text(text, desired, max_limit):
    """Split text into chunks respecting newline boundaries. Same as book.py."""
    cuts = []
    for match in re.finditer(r'\n{2,}', text):
        weight = 2 if match.end() - match.start() >= 3 else 1
        cuts.append((match.end(), weight))
    cuts.sort()
    result, current_position = [], 0
    while current_position < len(text):
        if len(text) - current_position <= max_limit:
            chunk = text[current_position:].strip()
            if chunk:
                result.append(chunk)
            break
        valid = [(pos, weight) for pos, weight in cuts if current_position < pos <= current_position + max_limit]
        preferred = [(pos, weight) for pos, weight in valid if pos >= current_position + desired]

        if preferred:
            best = max(preferred, key=lambda x: x[1])
        elif valid:
            best = max(valid, key=lambda x: x[1])
        else:
            best = (current_position + max_limit, 0)
        chunk = text[current_position:best[0]].strip()
        if chunk:
            result.append(chunk)
        current_position = best[0]
    return result


class Transcript:
    """Video transcript plus metadata. Eats .vtt/.srt (including YouTube auto-captions),
    .txt and yt-dlp .info.json."""

    TIME_RE = re.compile(r'(?:(\d+):)?(\d{2}):(\d{2})[.,]\d{3}\s*-->')
    TAG_RE = re.compile(r'<[^>]+>')

    def __init__(self, path, meta_path=None):
        self.path = path
        self.meta = ""
        self.text = ""
        self.title = ""
        self._meta_path = meta_path

    def parse(self):
        path = self.path
        if path.endswith('.info.json') and not self._meta_path:
            self._meta_path = path
            path = self._find_sibling_transcript(path)
            if not path:
                raise FileNotFoundError(f"No transcript (.vtt/.srt/.txt) found next to {self._meta_path}")
            self.path = path

        if self._meta_path is None:
            guess = re.sub(r'\.(vtt|srt|txt)$', '', path)
            guess = re.sub(r'\.[a-z]{2}(-[A-Za-z]+)?$', '', guess) + '.info.json'
            if os.path.exists(guess):
                self._meta_path = guess

        if self._meta_path and os.path.exists(self._meta_path):
            self._parse_meta(self._meta_path)

        with open(path, encoding='utf-8', errors='replace') as f:
            raw = f.read()

        if path.endswith(('.vtt', '.srt')):
            self.text = self._render(self._parse_cues(raw))
        else:
            self.text = raw.strip()

    @staticmethod
    def _find_sibling_transcript(meta_path):
        base = meta_path[:-len('.info.json')]
        directory = os.path.dirname(meta_path) or '.'
        prefix = os.path.basename(base)
        for name in sorted(os.listdir(directory)):
            if name.startswith(prefix) and name.endswith(('.vtt', '.srt', '.txt')):
                return os.path.join(directory, name)
        return None

    def _parse_meta(self, meta_path):
        with open(meta_path, encoding='utf-8', errors='replace') as f:
            info = json.load(f)
        self.title = info.get('title', '')
        duration = info.get('duration') or 0
        description = (info.get('description') or '').strip()
        if len(description) > 2000:
            description = description[:2000] + ' […]'
        # Views, likes and subscribers are deliberately left out here — see the file header.
        pairs = [
            ("Title", self.title),
            ("Channel", info.get('uploader') or info.get('channel', '')),
            ("Duration", f"{duration // 60}:{duration % 60:02d}" if duration else ""),
            ("Date", info.get('upload_date', '')),
            ("Description", description),
        ]
        self.meta = '\n'.join(f"{k}: {v}" for k, v in pairs if v)

    @classmethod
    def _parse_cues(cls, raw):
        """Cue parsing with deduplication — YouTube auto-captions repeat lines in a sliding window."""
        segments = []
        start = 0
        for line in raw.splitlines():
            stripped = line.strip()
            match = cls.TIME_RE.match(stripped)
            if match:
                hours, minutes, seconds = match.group(1) or 0, match.group(2), match.group(3)
                start = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
                continue
            text = cls.TAG_RE.sub('', stripped).strip()
            if not text or text.isdigit() or text.startswith(('WEBVTT', 'Kind:', 'Language:', 'NOTE')):
                continue
            if segments:
                previous = segments[-1][1]
                if text == previous:
                    continue
                if text.startswith(previous):  # the sliding window filled in the tail
                    segments[-1] = (segments[-1][0], text)
                    continue
                if previous.endswith(text):
                    continue
            segments.append((start, text))
        return segments

    @staticmethod
    def _render(segments, stamp_every=120):
        """Glue into text, keeping the timestamps — padding and choppiness are visible through them."""
        parts, next_stamp = [], 0
        for start, text in segments:
            if start >= next_stamp:
                parts.append(f"\n\n[{start // 60:02d}:{start % 60:02d}] ")
                next_stamp = (start // stamp_every + 1) * stamp_every
            parts.append(text + ' ')
        return ''.join(parts).strip()


def critique_video(path, meta_path=None):
    """Full review. A short video is one pass, a long one goes through digests and synthesis."""
    transcript = Transcript(path, meta_path)
    transcript.parse()

    model = LLM(**db.CONFIG[db.CRITIC])
    if transcript.meta:
        print_colored(f"[META]\n{transcript.meta}", 'blue')

    material = transcript.text
    if len(material) > CHUNK_FOR_LLM:
        parts = _split_text(material, desired=CHUNK_FOR_LLM, max_limit=int(CHUNK_FOR_LLM * 1.5))
        digests = []
        for i, part in enumerate(parts):
            print_colored(f"\n\nDIGEST {i + 1}/{len(parts)} ({len(part)} chars)", 'magenta')
            digests.append(model.call(USER_PROMPT_DIGEST.replace("{TEXT}", part),
                                      system=SYSTEM_PROMPT_DIGEST))
        material = "\n\n---\n\n".join(digests)
        print_colored(f"\n\nReview from digests ({len(parts)} fragments)", 'yellow')

    prompt = USER_PROMPT_CRITIC.replace("{RULES}", RULES)
    prompt = prompt.replace("{CATEGORIES}", CATEGORY_BLOCK)
    prompt = prompt.replace("{META}", transcript.meta or "(none)")
    prompt = prompt.replace("{TEXT}", material)

    print_colored("\n\nREVIEWING...", 'magenta')
    synthesis = model.call(prompt, system=SYSTEM_PROMPT_CRITIC)

    match = re.search(r'<category>(.*?)</category>', synthesis, re.DOTALL)
    category = match.group(1).strip().lower() if match else 'other'
    if category not in CATEGORY_GUIDANCE:
        category = 'other'

    match = re.search(r'<summary>(.*?)</summary>', synthesis, re.DOTALL)
    summary = ' '.join(match.group(1).split()) if match else ''

    print_colored("\n\nCALCULATING SCORE...", 'magenta')
    scoring_prompt = USER_PROMPT_CALCULATE.replace("{SYNTHESIS}", synthesis)
    scoring_response = model.call(scoring_prompt, system=SYSTEM_PROMPT_CRITIC)
    strengths, weaknesses = parse_scores_xml(scoring_response)

    if not strengths or weaknesses is None:
        print_colored("\nFailed to extract the scores.", 'red')
        return None

    average_strengths = sum(score for _, score in strengths) / len(strengths)
    print(f"\n  STRENGTHS (avg: {average_strengths:.2f})")
    for name, score in strengths:
        print(f"    {name}: {score}")

    average_weaknesses = sum(score for _, score in weaknesses) / len(weaknesses) if weaknesses else 0.0
    print(f"\n  WEAKNESSES (avg: {average_weaknesses:.2f})")
    for name, score in weaknesses:
        print(f"    {name}: {score}")

    print_colored(f'{"=" * 40}')
    print_colored(f'CATEGORY: {category}', 'cyan')
    print_colored(f'OVERALL: +{average_strengths:.2f}/-{average_weaknesses:.2f}', 'magenta')
    return {'category': category, 'summary': summary, 'strengths': dict(strengths),
            'weaknesses': dict(weaknesses), 'chars': len(transcript.text), 'verdict': synthesis}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith('--')]

    if not args:
        print("Usage: python critic.py <transcript.vtt|.srt|.txt|.info.json> [meta.info.json]")
        sys.exit(1)

    critique_video(args[0], args[1] if len(args) > 1 else None)
