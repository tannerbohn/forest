"""Experimental: a persona's big-picture reaction to the notes in view.

Personas are plain-text files in `perspectives/` at the project root:

    Steve Jobs                          <- first line: the speaker's name
    Co-founder of Apple. Thinks ...     <- free text: who they are
    "Real artists ship."                <- a line that is only a quoted
                                           string: something they're known for
    - Café opening plan                 <- worked examples: an outline
    \t- Menu: 40 drinks ...                (lines starting with "-"),
    Asked: Is this realistic?              an optional question,
    Reply: Forty drinks is a menu ...      and their reply, which ends it

The prompt is an interview transcript, a genre with a strong voice that a base
model readily continues: a header saying these sessions are quick big-picture
reactions, who the person is and lines they're known for, the worked examples
as earlier exchanges, then the notes currently in view and the speaker's label
for the reply. The examples (reactions to unrelated notes, so their content
doesn't leak) teach the voice and the level of detail far better than any
instruction. The reply ends at the end of its line.
"""

import os
import re
from typing import NamedTuple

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
_QUOTE_LINE_RE = re.compile(r'^\s*"(.+)"\s*$')

ASKER = "INTERVIEWER"


class Example(NamedTuple):
    notes: str  # outline text, one "- " line per note
    question: str | None
    reply: str


class Persona(NamedTuple):
    speaker: str
    about: str = ""
    quotes: tuple = ()
    examples: tuple = ()

    def own_lines(self):
        """Everything the profile puts in the speaker's mouth (parrot check)."""
        return list(self.quotes) + [e.reply for e in self.examples]


def names():
    """Persona file stems, sorted (e.g. ["lao_tzu", "steve_jobs"])."""
    try:
        files = os.listdir(DIR)
    except OSError:
        return []
    return sorted(f[:-4] for f in files if f.endswith(".txt"))


def resolve(token):
    """Persona stem for `token`: an exact name, else a unique prefix (case
    insensitive, so "steve" finds steve_jobs). None if missing or ambiguous."""
    token = token.lower()
    available = names()
    if token in available:
        return token
    matches = [n for n in available if n.startswith(token)]
    return matches[0] if len(matches) == 1 else None


def load(stem):
    """The Persona in perspectives/<stem>.txt (format in the module docstring)."""
    with open(os.path.join(DIR, stem + ".txt")) as f:
        text = f.read().translate(_STRAIGHTEN).strip()
    speaker, _, body = text.partition("\n")
    about, quotes, examples = [], [], []
    notes, question = [], None
    for line in body.splitlines():
        stripped = line.strip()
        m = _QUOTE_LINE_RE.match(line)
        if stripped.startswith("- "):
            notes.append(line.rstrip())
        elif stripped.startswith("Asked:"):
            question = stripped[len("Asked:"):].strip() or None
        elif stripped.startswith("Reply:"):
            examples.append(Example("\n".join(notes), question, stripped[len("Reply:"):].strip()))
            notes, question = [], None
        elif m:
            quotes.append(m.group(1).strip())
        else:
            about.append(line)
    return Persona(speaker.strip(), "\n".join(about).strip(), tuple(quotes), tuple(examples))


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


def build_prompt(nodes, cursor, persona, question=None, budget=6000):
    """The transcript a base model continues with `persona`'s reaction to the
    notes in view (`nodes`, see view_outline), optionally to `question`."""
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
    pointed = cursor.get_text() if cursor is not nodes[0] else None
    parts.append(_ask(view_outline(nodes, cursor, budget), question, pointed))
    # End on the bare label: a trailing space splits the " word" token (see
    # autocomplete.build_prompt); the space comes back with the reply.
    parts.append(f"\n{label}:")
    return "".join(parts)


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
        ends = [m.end() for m in re.finditer(r"[.?!](?= )", text)]
        if ends:
            text = text[: ends[-1]]
    text = text[:1].upper() + text[1:]
    for q in quotes:
        if trigram_similarity(text, q) >= PARROT_SIMILARITY:
            return ""
    return text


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
    for i in range(3):
        raw = llm.complete(prompt, cfg, 1.0, **COMPLETE_KWARGS)
        text = clean(raw, persona.own_lines())
        print(f"[{i}] raw={raw!r}\n    -> {to_note(persona.speaker, text) if text else '(dropped)'}")
