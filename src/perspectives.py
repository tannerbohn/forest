"""Experimental: a persona's big-picture reaction to the notes in view.

Personas are JSON files in `perspectives/` at the project root:

    {
      "speaker": "Steve Jobs",              the speaker's name
      "about": "Co-founder of Apple. ...",  who they are
      "quotes": ["Real artists ship."],     lines they're known for
      "replies": {"cafe": "Forty drinks is a menu ...", ...},
      "temperature": 1.0,                   for every reply
      "reply_pattern": "",                  optional, see below
      "reply_seeds": {},
      "judge": {...}                        optional, see below
    }

`replies` are the persona's reactions to the shared worked examples
(EXAMPLE_NOTES: an outline and an optional question each), in the order given.
All personas react to the same notes, so their voices can be compared.

The prompt is an interview transcript, a genre with a strong voice that a base
model readily continues: a header saying these sessions are quick big-picture
reactions, who the person is and lines they're known for, the worked examples
as earlier exchanges, then the notes currently in view and the speaker's label
for the reply. The examples (reactions to unrelated notes, so their content
doesn't leak) teach the voice and the level of detail far better than any
instruction. The reply ends at the end of its line.

A `reply_pattern` opens every reply, with each `<name>` in it filled by a
value drawn at random from `reply_seeds[name]` (`seeds`), for example:

    "reply_pattern": "As a <age> <gender> from <country>,",
    "reply_seeds": {"age": ["teenage", ...], "gender": [...], "country": [...]}

Each list is gone through in a shuffled order, without repeats until it is used
up. A base model asked to pick a distant domain (or viewpoint) picks the most
typical one; given it, the model only has to make the connection, which it does
well. Variation comes from outside, selection from the judge and picker. An
empty pattern ("") leaves the reply to the model.

Replies are ranked by the same model acting as a judge (`judge_score`): a
short separate prompt asks a Yes/No question about the reply, and the score is
P(Yes) / (P(Yes) + P(No)) of the first answer token. The picker lists replies
best score first (all are kept). By default the question is "Would <speaker>
actually say this?", with few-shot examples about people who are not personas;
the judge sees only the speaker's name, not the profile, so it rewards what the
model knows of the person rather than resemblance to the profile's own lines.
A persona's `judge` replaces both:

    "judge": {
      "question": "Is this factually correct?",   may use {speaker}
      "examples": [{"said": "...", "verdict": true}, ...],
      "judge_first_sentence_only": false
    }

An example is said by the persona's own speaker unless it gives its own
"speaker" (and optionally "about"), as the default in-character ones do. Give
some of each verdict; with no examples the judge asks zero-shot. With
`judge_first_sentence_only`, the judge sees only the first sentence of the reply
and of each example: asking it to look at one sentence doesn't work, but
hiding the rest does (a reply's advice otherwise drowns out a fact check).
"""

import json
import os
import re
from typing import NamedTuple

import math
import random

import autocomplete
import llm
from utils import trigram_similarity

DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "perspectives"))

# Passed to llm.complete: a reply is one line of the transcript; the
# token cap keeps it to a remark rather than a plan.
COMPLETE_KWARGS = {"stop": ["\n"], "max_tokens": 60}

# A reply this similar (trigram) to one of the persona's own lines (quotes or
# example replies) is the model parroting it; it is dropped (and so retried).
PARROT_SIMILARITY = 0.75
_STRAIGHTEN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})

ASKER = "INTERVIEWER"


class Example(NamedTuple):
    notes: str  # outline text, one "- " line per note
    question: str | None
    reply: str


class JudgeExample(NamedTuple):
    said: str
    verdict: bool
    speaker: str | None = None  # None: the persona's own speaker (and about)
    about: str = ""


class Judge(NamedTuple):
    question: str  # Yes/No question about a reply; may use {speaker}
    examples: tuple = ()  # JudgeExamples
    first_sentence_only: bool = False  # judge only each text's first sentence


class Persona(NamedTuple):
    speaker: str
    about: str = ""
    quotes: tuple = ()
    examples: tuple = ()
    temperature: float = autocomplete.BASE_TEMPERATURE
    reply_pattern: str = ""  # opens every reply; <name> slots filled from reply_seeds
    reply_seeds: dict = {}  # name -> tuple of values (never mutated)
    judge: Judge | None = None  # None: the default in-character judge

    def own_lines(self):
        """Everything the profile puts in the speaker's mouth (parrot check)."""
        return list(self.quotes) + [e.reply for e in self.examples]


def names():
    """Persona file stems, sorted (e.g. ["lao_tzu", "steve_jobs"])."""
    try:
        files = os.listdir(DIR)
    except OSError:
        return []
    return sorted(f[:-5] for f in files if f.endswith(".json"))


def resolve(token):
    """Persona stem for `token`: an exact name, else a unique prefix (case
    insensitive, so "steve" finds steve_jobs). None if missing or ambiguous."""
    token = token.lower()
    available = names()
    if token in available:
        return token
    matches = [n for n in available if n.startswith(token)]
    return matches[0] if len(matches) == 1 else None


# The worked examples every persona replies to (`replies` in its file):
# key -> (outline, question asked or None).
EXAMPLE_NOTES = {
    "cafe": (
        "- Café opening plan\n"
        "\t- Menu: 40 drinks, 15 pastries, brunch on weekends\n"
        "\t- Loyalty app with points and badges\n"
        "\t- Live music on Fridays\n"
        "\t- Name ideas: Bean There, The Daily Grind",
        None,
    ),
    "piano": (
        "- Learn piano this year\n"
        "\t- Buy a digital piano\n"
        "\t- Practice 2 hours every day\n"
        "\t- Learn music theory first, then songs\n"
        "\t- Goal: play a Chopin nocturne by December",
        "Is this realistic?",
    ),
    "garden": (
        "- Neighborhood garden\n"
        "\t- Committee of 8 to decide the layout\n"
        "\t- Grant application for $20k\n"
        "\t- Plots assigned by lottery\n"
        "\t- Rules document (12 pages so far)",
        None,
    ),
    "job": (
        "- Job offer in another city\n"
        "\t- 30% raise, bigger title\n"
        "\t- Would leave friends and climbing gym\n"
        "\t- Partner could work remotely, maybe\n"
        "\t- Have to decide by Friday",
        "Should I take it?",
    ),
}


def load(stem):
    """The Persona in perspectives/<stem>.json (format in the module docstring)."""
    with open(os.path.join(DIR, stem + ".json")) as f:
        d = json.load(f)

    def text(x):
        return x.translate(_STRAIGHTEN).strip()

    examples = []
    for key, reply in d.get("replies", {}).items():
        if key not in EXAMPLE_NOTES:
            raise ValueError(f"{stem}: unknown reply {key!r} (have {', '.join(EXAMPLE_NOTES)})")
        notes, question = EXAMPLE_NOTES[key]
        examples.append(Example(notes, question, text(reply)))
    pattern = d.get("reply_pattern", "").translate(_STRAIGHTEN).strip()
    reply_seeds = {k: tuple(text(v) for v in vs) for k, vs in d.get("reply_seeds", {}).items()}
    for name in _SLOT_RE.findall(pattern):
        if not reply_seeds.get(name):
            raise ValueError(f"{stem}: reply_pattern uses <{name}> but reply_seeds has no {name!r} values")
    judge = None
    if "judge" in d:
        j = d["judge"]
        judge = Judge(
            text(j["question"]),
            tuple(
                JudgeExample(
                    text(e["said"]),
                    bool(e["verdict"]),
                    text(e["speaker"]) if e.get("speaker") else None,
                    text(e.get("about", "")),
                )
                for e in j.get("examples", ())
            ),
            bool(j.get("judge_first_sentence_only", False)),
        )
    return Persona(
        text(d["speaker"]),
        text(d.get("about", "")),
        tuple(text(q) for q in d.get("quotes", ())),
        tuple(examples),
        float(d.get("temperature", autocomplete.BASE_TEMPERATURE)),
        pattern,
        reply_seeds,
        judge,
    )


_SLOT_RE = re.compile(r"<(\w+)>")


def seeds(persona, rng=random):
    """Reply prefixes, one per request: the persona's reply_pattern with each
    <name> filled from reply_seeds[name]. Each list is drawn from a shuffled
    copy, reshuffled when used up (so no repeats until then). The prompt ends
    on the bare label, so the prefix brings its space. With no pattern, ""
    forever."""
    queues = {}  # name -> values still to draw this round

    def draw(m):
        name = m.group(1)
        if not queues.get(name):
            queues[name] = list(persona.reply_seeds[name])
            rng.shuffle(queues[name])
        return queues[name].pop(0)

    while True:
        yield " " + _SLOT_RE.sub(draw, persona.reply_pattern) if persona.reply_pattern else ""


def _flat(s):
    return " ".join(s.split())


def view_outline(nodes, cursor, budget=6000):
    """The notes in view as tab-indented outline text. `nodes` is the view in
    display order with the context node first (NoteTree.visible_node_list);
    the context node heads the outline unless it is the file root. If it all
    doesn't fit in `budget` characters, the cursor's on-screen ancestors are
    kept and a window grows outward from the cursor row, nearest rows first."""
    context, rows = nodes[0], nodes[1:]
    if not rows:
        return ""
    top = 1 if context.parent is not None else 0  # depth of the first row level

    def depth(n):
        d, p = top, n.parent
        while p is not None and p is not context:
            d, p = d + 1, p.parent
        return d

    lines = [autocomplete._outline_line(n, depth(n)) for n in rows]
    cost = [len(line) + 1 for line in lines]
    header = autocomplete._outline_line(context, 0) + "\n" if top else ""

    def render(keep):
        return header + "".join(lines[i] + "\n" for i in sorted(keep))

    used = len(header) + sum(cost)
    if used <= budget:
        return render(range(len(rows)))

    i = next((k for k, n in enumerate(rows) if n is cursor), 0)
    keep = {i}
    index = {id(n): k for k, n in enumerate(rows)}
    p = rows[i].parent
    while p is not None and id(p) in index:  # on-screen ancestors: the structure
        keep.add(index[id(p)])
        p = p.parent
    used = len(header) + sum(cost[k] for k in keep)
    lo, hi = i - 1, i + 1  # next row above / below; a side stops once full
    while lo >= 0 or hi < len(rows):
        # Take the nearer side next (ties: below, the cursor's own subtree).
        below = hi < len(rows) and (lo < 0 or hi - i <= i - lo)
        k = hi if below else lo
        if k not in keep and used + cost[k] > budget:
            if below:
                hi = len(rows)
            else:
                lo = -1
            continue
        if k not in keep:
            keep.add(k)
            used += cost[k]
        if below:
            hi += 1
        else:
            lo -= 1
    return render(keep)


def _ask(notes, question=None, pointed=None):
    """The asker's turn: the notes, then what they point at and ask, if anything."""
    tail = []
    if pointed:
        tail.append(f'(pointing at "{_flat(pointed)}")')
    if question:
        tail.append(_flat(question))
    turn = f"{ASKER}: Here are my notes.\n\n{notes.rstrip()}\n"
    return turn + ("\n" + " ".join(tail) + "\n" if tail else "")


def pointed_text(nodes, cursor):
    """The note the asker points at: the cursor note, only if it carries the
    focus highlight (#HLF, set with H) and isn't the context node. Otherwise
    None, and the reaction is to the whole view."""
    if cursor is nodes[0] or not cursor.is_focus():
        return None
    return " ".join(w for w in cursor.get_text().split() if w not in cursor.HIGHLIGHT_HASHTAGS)


def build_prompt(nodes, cursor, persona, question=None, budget=6000):
    """The transcript a base model continues with `persona`'s reaction to the
    notes in view (`nodes`, see view_outline), optionally to `question`,
    pointing at the cursor note if it is focused (see pointed_text)."""
    who, label = persona.speaker, persona.speaker.upper()
    parts = [
        f"CONVERSATIONS WITH {label}\n"
        f"In these sessions, people bring their notes and plans to {who} for a quick, "
        "honest, big-picture reaction: a sentence or two, never a list of fixes.\n\n"
    ]
    if persona.about:
        parts.append(f"About {who}: {_flat(persona.about)}\n")
    if persona.quotes:
        parts.append(f"Known for lines like: " + " ".join(f'"{q}"' for q in persona.quotes) + "\n")
    parts.append("\n---\n\n")
    for e in persona.examples:
        parts.append(_ask(e.notes, e.question) + f"\n{label}: {e.reply}\n\n")
    parts.append(_ask(view_outline(nodes, cursor, budget), question, pointed_text(nodes, cursor)))
    # End on the bare label: a trailing space splits the " word" token (see
    # autocomplete.build_prompt); the space comes back with the reply.
    parts.append(f"\n{label}:")
    return "".join(parts)


_SENTENCE_END_RE = re.compile(r"[.?!](?= )")


def first_sentence(text):
    """`text` up to its first sentence end (followed by a space), or all of it."""
    m = _SENTENCE_END_RE.search(text)
    return text[: m.end()] if m else text


def _quotes_paired(text):
    """Whether quote marks alternate opening (before a word) and closing
    (after one), as in 'Say "no" more often'."""
    for k, m in enumerate(re.finditer('"', text)):
        i = m.start()
        before = text[i - 1] if i else " "
        if k % 2 == 0 and not before.isspace() and before not in "([":
            return False  # an opening mark glued to the previous word
        if k % 2 == 1 and before.isspace():
            return False  # a closing mark after a space
    return text.count('"') % 2 == 0


def clean(raw, quotes=()):
    """One plain line of speech (no surrounding quote marks; stage directions
    like "(smiles)" are kept), or "" if it is unusable, including a near-copy of one of the
    persona's own lines (`quotes`)."""
    raw = raw.translate(_STRAIGHTEN)  # sanitize would drop curly quotes ("Id")
    text = autocomplete.sanitize(raw, extra_punct='!"%').strip(' "')
    if not _quotes_paired(text):
        text = text.replace('"', "")  # e.g. a quote of the notes cut in half
    if text and text[-1] not in ".?!":
        # Ran out of tokens mid-sentence: keep the complete sentences, if any.
        ends = [m.end() for m in _SENTENCE_END_RE.finditer(text)]
        if ends:
            text = text[: ends[-1]]
    text = text[:1].upper() + text[1:]
    for q in quotes:
        if trigram_similarity(text, q) >= PARROT_SIMILARITY:
            return ""
    return text


# Default judge question and examples: (speaker, about, said, verdict). Not personas, so no
# persona's lines leak in; each speaker has an ordinary in-voice remark (so
# the judge doesn't reward only quotable, famous-sounding lines) and an
# out-of-character one (assistant-speak, or someone else's voice).
JUDGE_EXAMPLES = [
    ("Julia Child", "American chef and TV cook, warm and unfussy.",
     "Oh, don't fuss so much over the menu. Roast one good chicken and everyone will be happy.", True),
    ("Julia Child", "American chef and TV cook, warm and unfussy.",
     "To optimize your kitchen workflow, consider implementing a weekly meal-planning "
     "spreadsheet with clear milestones.", False),
    ("Mark Twain", "American humorist and novelist, dry and skeptical.",
     "Totally awesome plan, let's crush those goals and level up!", False),
    ("Mark Twain", "American humorist and novelist, dry and skeptical.",
     "It's a fine plan, and I expect it'll hold up right until Tuesday.", True),
    ("A grumpy old plumber", "Forty years fixing pipes; practical and short-tempered.",
     "Pipes don't care about your timeline. Buy the good fittings and do it once.", True),
    ("A grumpy old plumber", "Forty years fixing pipes; practical and short-tempered.",
     "What a beautiful journey of self-discovery this will be for you!", False),
]
JUDGE_QUESTION = "Would {speaker} actually say this?"
JUDGE_TOP_K = 20
# Below this P(Yes)+P(No), the judge didn't answer Yes/No: unscored.
JUDGE_MIN_COVERAGE = 0.5


def _judge_entry(speaker, about, said, question):
    head = f"Speaker: {speaker}\n" + (f"About: {_flat(about)}\n" if about else "")
    ask = question.format(speaker=speaker)
    return head + f"Said: {_flat(said)}\n{ask} Answer Yes or No.\nVerdict:"


def score_prompt(persona, text, about=False):
    """The judge prompt for `text` as said by `persona` (with the profile's
    description if `about`): the persona's own judge if it has one, else the
    default in-character one."""
    cut = first_sentence if persona.judge and persona.judge.first_sentence_only else (lambda t: t)
    if persona.judge:
        question = persona.judge.question
        shots = [
            (e.speaker, e.about, e.said, e.verdict) if e.speaker
            else (persona.speaker, persona.about, e.said, e.verdict)
            for e in persona.judge.examples
        ]
    else:
        question, shots = JUDGE_QUESTION, JUDGE_EXAMPLES
    prefix = "".join(
        _judge_entry(who, desc if about else "", cut(said), question) + (" Yes" if yes else " No") + "\n\n"
        for who, desc, said, yes in shots
    )
    return prefix + _judge_entry(persona.speaker, persona.about if about else "", cut(text), question)


def judge(persona, text, config, about=False):
    """(score, coverage): score = P(Yes) / (P(Yes) + P(No)) for the judge's
    question about `text` said by `persona`, coverage = P(Yes) + P(No)."""
    top = llm.next_token_logprobs(score_prompt(persona, text, about), config, JUDGE_TOP_K)
    py = pn = 0.0
    for token, logprob in top.items():
        word = token.strip().lower()
        if word == "yes":
            py += math.exp(logprob)
        elif word == "no":
            pn += math.exp(logprob)
    cov = py + pn
    return (py / cov if cov > 0 else float("nan")), cov


def judge_score(persona, text, config):
    """The judge's score for `text` (0..1), or None if it gave no Yes/No."""
    score, cov = judge(persona, text, config)
    return score if cov >= JUDGE_MIN_COVERAGE else None


def to_note(speaker, text):
    """The note text a picked quote is stored as."""
    return f'{speaker}: "{text}"'


def view_of(context):
    """[context, *visible rows] as the app would show them zoomed into
    `context` (for scripts; the app uses NoteTree.visible_node_list)."""
    was, context.is_collapsed = context.is_collapsed, False
    try:
        return context.get_node_list(only_visible=True, hide_archive=True)
    finally:
        context.is_collapsed = was


if __name__ == "__main__":
    # Prompt-tuning harness, no TUI (zoomed into the note's parent):
    #   python3 src/perspectives.py <tree> <node-substring> <persona> [question]
    import logging
    import sys

    from config import Config
    from note_tree import NoteTree

    logging.disable(logging.CRITICAL)
    if len(sys.argv) < 4:
        sys.exit(f"usage: {sys.argv[0]} <tree> <node-substring> <persona> [question]")
    tree_path, needle, who = sys.argv[1:4]
    question = " ".join(sys.argv[4:]) or None
    stem = resolve(who)
    if stem is None:
        sys.exit(f"unknown persona {who!r}; have: {', '.join(names())}")
    cfg = Config()
    tree = NoteTree(tree_path)
    node = next(
        (n for n in tree.root.get_node_list(only_visible=False)[1:] if needle in n.get_text()),
        None,
    )
    if node is None:
        sys.exit(f"no note contains {needle!r}")
    persona = load(stem)
    prompt = build_prompt(view_of(node.parent), node, persona, question, int(cfg.llm_context_chars))
    print(prompt + "▮\n")
    seed = seeds(persona)
    for i in range(3):
        prefix = next(seed)
        raw = prefix + llm.complete(prompt + prefix, cfg, persona.temperature, **COMPLETE_KWARGS)
        text = clean(raw, persona.own_lines())
        print(f"[{i}] raw={raw!r}\n    -> {to_note(persona.speaker, text) if text else '(dropped)'}")
