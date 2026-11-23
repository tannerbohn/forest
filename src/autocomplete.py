"""Experimental: ask a base LLM (see llm.py) for the next child of a note.

The prompt is the note's neighbourhood rendered as a tab-indented outline in
Forest's own file shape (minus metadata), so a base model simply "continues the
file", ending on an open bullet where the new child goes.

Context is chosen like vision: the branch the user is zoomed into is the fovea,
the rest of the tree the periphery. The ancestor chain is always shown; beyond
it, preceding siblings of every node on the chain (and of the new line itself,
i.e. the note's existing children), and their descendants, compete for one
character budget. Everything inside the zoomed context is considered before
anything outside it; within each, nearest first. Each step up a level, or down
into a shown node's children, counts as one step further away. Children are
added as all-or-nothing blocks at any depth, so a list is never shown truncated,
and big families are the first to drop out. Only *preceding* context can appear,
since anything later in outline order would sit after the open bullet.
"""

import heapq
import html
import itertools
import re

# Characters kept besides letters/digits, decided per word. Ordinary words keep
# sentence punctuation, '[' ']' '>' for [[A > B > C]] path links (followed with
# :run), and '/' '_' '~' '@' for file paths and emails. URL words (containing
# "://" or starting "www.") keep the full URL set, including a mid-word '#'
# fragment and '%', '=', '&' query parts.
# Always excluded: '$' (values parse anywhere), '!' (command notes), '{' '}'
# (input substitutions, and '@{' is the line-metadata marker); words *starting*
# with '#' or '$' (hashtags / variables) are dropped whole.
_ALLOWED_PUNCT = frozenset(" .,;:?'-()[]>/_~@+")
_URL_PUNCT = frozenset("-._~:/?#[]@&'()*+,;=%")
_TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")  # real tags only, not "a < b > c"


def _outline_line(node, depth):
    return "\t" * depth + "- " + " ".join(node.get_text().split())


def build_prompt(node, budget=6000, context=None):
    """Compose the outline prompt for generating a new last child of `node`.

    `budget` is a soft cap in characters: the ancestor chain is always kept,
    other context is added nearest-first while it fits. `context` is the branch
    the user is zoomed into; everything inside it is considered before anything
    outside (None means the whole tree counts as context)."""
    chain = []  # top-level ancestor ... node (the root is just the filename)
    n = node
    while n.parent is not None:
        chain.append(n)
        n = n.parent
    chain.reverse()
    new_depth = len(chain)

    def outside(p):
        while p is not None:
            if p is context:
                return False
            p = p.parent
        return context is not None

    # One level per slot on the path, nearest first: (parent, slot index).
    # Level 0 is the not-yet-written line, whose preceding siblings are the
    # note's existing children.
    levels = [(node, len(node.children))]
    for s in reversed(chain):
        levels.append((s.parent, next(i for i, c in enumerate(s.parent.children) if c is s)))

    # Candidate units on a heap: (outside context, distance, gap from the path,
    # kind, seq, depth, node, level). kind 0 = a sibling's own line; kind 1 =
    # a shown node's children as one block. A block only becomes a candidate
    # once its parent line is shown, so distant subtrees are never walked.
    heap = []
    seq = itertools.count()
    for k, (parent, idx) in enumerate(levels):
        out = outside(parent)
        for gap, sib in enumerate(reversed(parent.children[:idx]), start=1):
            heapq.heappush(heap, (out, k, gap, 0, next(seq), new_depth - k, sib, k))

    keep = {id(s) for s in chain}  # nodes whose own line is shown
    used = sum(len(_outline_line(s, d)) + 1 for d, s in enumerate(chain))
    full = set()  # levels where a sibling didn't fit: keep their tails contiguous
    while heap:
        out, dist, gap, kind, _, d, n, k = heapq.heappop(heap)
        if kind == 0:
            if k in full:
                continue
            cost = len(_outline_line(n, d)) + 1
            if used + cost > budget:
                full.add(k)
                continue
            keep.add(id(n))
            shown, shown_depth = [n], d
        else:
            cost = sum(len(_outline_line(c, d + 1)) + 1 for c in n.children)
            if used + cost > budget:
                continue
            keep.update(id(c) for c in n.children)
            # Later children sit nearer the open bullet, so they go first.
            shown, shown_depth = reversed(n.children), d + 1
        used += cost
        for p in shown:
            if p.children:
                heapq.heappush(heap, (out, dist + 1, gap, 1, next(seq), shown_depth, p, None))

    lines = []

    def walk(parent, d):
        for c in parent.children:
            if id(c) in keep:
                lines.append(_outline_line(c, d))
                walk(c, d + 1)

    walk(chain[0].parent if chain else node, 0)
    # End on a bare "-": a trailing space splits the " word" token and base
    # models then mostly emit nothing or junk; the space comes back with the text.
    return "".join(line + "\n" for line in lines) + "\t" * new_depth + "-"


def sanitize(raw, extra_punct=""):
    """Reduce raw model output to a single plain line safe to store as a note.
    `extra_punct` widens the kept punctuation (e.g. '!"' for quoted speech,
    where the note starts with a speaker name so a '!' can't make it a command)."""
    text = raw.strip().split("\n", 1)[0]
    text = _TAG_RE.sub("", text)  # <strong>, </em>, <br/>, ...
    text = html.unescape(text)  # &amp; etc. -> chars (then filtered below)
    words = []
    for w in text.split():
        if w.startswith(("#", "$")):
            continue  # drop whole hashtag / $variable rather than leaving "DONE"
        is_url = "://" in w or w.lower().startswith("www.")
        allowed = (_URL_PUNCT if is_url else _ALLOWED_PUNCT) | set(extra_punct)
        w = "".join(ch for ch in w if ch.isalnum() or ch in allowed)
        if w:
            words.append(w)
    text = " ".join(words)
    return text.lstrip(" -").rstrip(" ,;")  # leftover bullet; keep e.g. a leading ":cmd"


BASE_TEMPERATURE = 1.0
TEMPERATURE_STEP = 0.1
MAX_TEMPERATURE = 2.0


def temperature_for(index, initial):
    """Temperature for the option at 0-based `index`: the first `initial` use
    the base; each one after warms up a step, for increasingly unusual results."""
    extra = max(0, index - initial + 1)
    return min(MAX_TEMPERATURE, round(BASE_TEMPERATURE + TEMPERATURE_STEP * extra, 2))
