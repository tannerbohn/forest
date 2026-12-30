# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Overview

Forest is a minimal tree-based note-taking TUI built with Textual. Users create, edit, and navigate hierarchical notes stored as tab-indented text files. The guiding intent is to be **minimally distracting**: features should stay out of the way.

## Design questions for any change

Before planning or making a change, ask:
- Can this be solved by **subtraction or generalization** of an existing feature/limitation, rather than adding something new?
- How has **nature** already solved this problem?
- Does the solution align with Forest's intent of being **minimally distracting**?

## Maintaining this file

Keep this a durable, high-level map — not a changelog. Update it when the **architecture, behavioral rules, or file layout** change meaningfully. Do **not** update it for routine edits already covered by a pointer (key bindings, command names, config keys); those live in the source, and this file only points at them. Prefer describing stable *behavior and intent* over churning *mechanism*.

## Setup and Development

Install: `python3 -m pip install -r requirements.txt`

Run: `python3 src/forest.py trees/intro.txt` (create a new tree by `touch`-ing a file first).

Configuration lives in `config.json` at the project root (copy from `config.json.example`); defaults are used if it's missing. `src/config.py` is the authoritative list of settings and defaults — theme, log level, undo depth, auto-save, scroll margin, and `margin_width` (the reserved right/left strip for the InfoSidebar and doodle pane). See that file rather than duplicating the key list here.

Logs go to `log.txt` in the project root (`logging.info()`, etc.).

## Architecture

### Core data model

- **Node (`node.py`)** — a single note: text, depth, collapse state, creation time, parent/children. Understands hashtags (`#DONE`, `#HL1-3`, `#T-…`) and `$variable=value` extraction for aggregation.
- **NoteTree (`note_tree.py`)** — the whole tree plus persistence, bookmarks, journal, and the **context node** (which branch is currently visible). Loads/saves tab-indented text with inline metadata.
- **NoteTreeWidget (`note_tree_widget.py`)** — virtualized display (Textual `ScrollView` + Line API). Derives a flat list of `VisualRow`s from `visible_node_list` (wrapping resolved up front, per-node results cached) and paints only viewport rows. Styling-only changes repaint in place rather than rebuilding.
- **Config (`config.py`)** — settings loaded from `config.json`, with defaults.

### Persistence format

Each line: `<tabs><prefix> <text> @{YYYY-MM-DD[,b#][,x]}`, where the `-`/`+` prefix is expanded/collapsed and the `@{…}` suffix stores creation date, optional bookmark slot (`b0`-`b9`), and optional context marker (`x`). Metadata is written by the app — don't hand-author `@{…}` suffixes.

### Application flow

Config → `ForestApp` loads a tree file → `NoteTree` parses it → `NoteTreeWidget` renders visible nodes → keyboard interaction → save back to text with inline metadata.

### Key concepts

- **Context node** — the focused branch. Zooming in/out changes it, changing what's visible.
- **Multiline rendering** — long notes wrap across screen rows; each wrap segment is its own `VisualRow` (first segment bears the arrow, later ones align under the text).
- **Inline editing** — adding or editing a note opens `NoteEditor`, a single reusable text area floating over the note. The command bar is only for commands. `NoteTreeWidget.editing_node` says which note is open; its rows are blank and as many as the editor is tall, so the notes below move as the text wraps. **Invariant:** `NoteTreeWidget.place_editor()` is the only place that sets the editor's geometry, and it must run after anything that moves those rows. Side panes that would cover the tree (terminal too narrow to reserve their margin) are hidden during an edit. `ForestApp.commit_edit` / `cancel_edit` end it; navigating away commits.
- **Node state** — persisted inline per line (see format above): collapse, bookmarks, context flag, creation date.

## Interaction

Key bindings and commands are defined in the source and change often, so they are **not enumerated here**. The authoritative lists are:
- App-level bindings: `ForestApp.BINDINGS` (`src/forest.py`)
- Tree bindings: `NoteTreeWidget.BINDINGS` (`src/note_tree_widget.py`)
- Command-mode commands: `_COMMAND_REGISTRY` (`src/forest.py`)

Categories of interaction: navigation/zoom (arrows), editing, highlight/done cycling, bookmarks (digit visits a slot, shift+digit assigns), copy/paste/link/yank, undo/redo, context-history back/forward, and **command mode** (`:`). Command mode also handles the `?`/`?*`/`??` search prefix (local/global/similarity). A command can carry a `hint` (on its `_COMMAND_REGISTRY` entry), which replaces the usual branch info in the line under the command bar once the typed text matches that command. The `` ` `` (backtick) key reveals and cycles the side panels (InfoSidebar and doodle pane).

## Special features

### Hashtags
- `#DONE` — marks complete, dims in UI.
- `#HL1`/`#HL2`/`#HL3` — color highlighting (cycled with `h`).
- `#HLF` — focus highlight (`H`): marks current focus point(s); setting it clears `#HLF` from the note's ancestors.
- `#T-<duration>` — expiring note (see below).
- `#sum`/`#max`/`#min`/`#avg` — aggregate child `$variable` values.

### Value system
- `$variable=value` sets a value; `$variable_inc=value` / `$variable_dec=value` auto-adjust on toggle-done. Aggregation hashtags compute over descendant values.

### Expiring notes
- Tag a note `#T-<duration>` (e.g. `#T-7d`, `#T-30m`, `#T-2mo`, `#T-1y`; parsed by `extended_parse` in `node.py`, which adds `mo`/`y`). On first parse the tag is rewritten to include the computed absolute expiry so it's stable across reloads; the `#T-…` token is hidden from displayed text.
- A timer note shows a color-coded **`T`** in the gutter and an inline readout (`⏳2d` counting down, `⌛3d ago` once expired). Expired notes are **not deleted** — the line is dimmed/reddened. Press `r` to renew (restart the countdown; undoable).
- `#T-*<duration>` **auto-renews**: on expiry it re-arms for another cycle (shows `↺`). Auto-renew is not pushed to the undo stack.
- If an expiring note is also a **command note** (text starts with `!`), the command runs automatically on expiry. With auto-renew this is cron-like (`!backup.sh #T-*1d` runs daily). Forest control tokens are stripped before the shell sees the command.
- Invariants: all timer notes live in the global `NoteTree.timer_nodes` registry. Expiry is checked on a frequent (~10s) tick over that small registry; the registry itself is rebuilt on a slower (~60s) cadence, so a new `#T-` note enters within ~60s. Notes already expired at load are pre-marked — **no backfill** of missed notifications or lapsed commands on open. Timer notes also appear in an **Expiring** section of the bookmarks side panel, soonest first.

### Context history
- Browser-style back/forward over context changes (`alt+left`/`alt+right`). In-memory only, not persisted. Owned by `NoteTreeWidget` as `context_history` (`context_history.py`).
- **Invariant:** `NoteTreeWidget.update_location(context_node, line_node=None, record=True, leaving=None)` is the single navigation primitive — the only method that changes the context — so all history logic lives there. Every navigation (zoom, bookmark jump, accepted search, `[[path]]` follow, random) routes through it. Search-result *cycling* previews with `record=False` and is not recorded; only a selected result is, with the pre-search position (`leaving`) recorded as the place left. Cancelling a search leaves the history untouched. A search must not outlive its results list: Escape, `alt+left` or visiting a bookmark cancels it; leaving any other way (clicking the tree, `` ` ``, running another command) accepts the previewed note. Stale entries (nodes removed by delete/undo) are skipped.

### Bookmarks
- Digit `0`-`9` visits a slot; `shift`+digit assigns a bookmark to the cursor note. Assigning to an occupied slot displaces its holder; repeating it on the same note releases the slot. Shown with 💠 in the left margin.

### Journal
- `:j+ <text>` adds a timestamped entry, auto-creating Journal → Year → Month hierarchy. Entries formatted `[YYYY-MM-DD HH:MM] text`.

### Search
- `:?<query>` (local), `:?*<query>` / `:??<query>` (global), `:?` (empty → notes similar to the cursor). Trigram similarity (`utils.py`), with query searches slightly favouring shallower notes; path matching with `>` (e.g. `?Parent>Child`). Arrows navigate results, Enter accepts, Escape cancels.

### Subtrees
- `:insert <name>` inserts a predefined template (defined in `subtrees.py`).

### Sticky notes
- `:sn` / `:sn*` (local/global) open a board of highlighted notes, optionally filtered by `#HL1`/`#HL2`/`#HL3` or regex; `:snr` reopens the last board.

### Autocomplete (experimental)
- `:autocomplete` asks a base LLM (any base model; the `llm_*` config keys pick server, model and prompt prefix, and `llm.py` speaks Ollama or OpenAI-style completions depending on `llm_url`) for candidate next lines under the cursor note, streamed into the side panel in full (3 to start; Space asks for one more, retrying duplicates; options past the first 3 use a stepped-up temperature for more unusual results — `temperature_for` in `autocomplete.py`). Enter appends the highlighted option as the note's last child (undoable) and removes it from the list, so several can be picked; the picker closes on Escape or once the list is empty with nothing generating. The prompt is a tab-indented outline (Forest's file shape) ending on an open bullet: the ancestor chain always, then preceding siblings of every node on that chain (and the note's own children), plus their descendants as all-or-nothing child blocks at any depth. Content inside the current context node (the zoomed branch) is added before anything outside it; within each, nearest-first by tree distance, until the `llm_context_chars` budget is used (`autocomplete.py`). Output is sanitized to one plain line: tags, hashtags/`$vars` and the other Forest control characters (`!`, `{}`) are stripped, but `[[A > B]]` links, URLs and file paths are kept (per-word character sets in `sanitize`). Requests run one at a time in a worker thread (the server reuses the cached prompt prefix), with all bookkeeping on the UI thread; the target note is followed across undo by uid, and picks are discarded if it is gone.

### Perspectives (experimental)
- `:perspective <who> [question]` asks the same local base model as autocomplete for a persona's big-picture reaction to the notes **in view**, optionally to a question. Personas are `perspectives/<name>.json`: the name, a short description, lines they're known for, and their replies to the shared worked examples (unrelated outlines, `EXAMPLE_NOTES`, so the voices stay comparable). The format is documented in `perspectives.py`. `<who>` may be a unique prefix.
- The prompt is an interview transcript the base model continues: a header framing the sessions as quick big-picture reactions, the persona's description and known lines, the worked examples as earlier exchanges (these set the voice and level of detail), then the visible outline and the speaker's label. The asker points at the cursor note only if it has the focus highlight (`#HLF`, set with `H`); otherwise the reaction is to the whole view (`pointed_text`). The reply is one line. If the view exceeds the `llm_context_chars` budget, it is cut to a window around the cursor row (keeping the cursor's on-screen ancestors). Replies that near-copy one of the persona's own lines are dropped and retried. Results use the autocomplete picker (`ForestApp._open_picker` is shared); Enter adds `Speaker: "…"` as a child of the note.
- **Reply seeds:** a persona's `reply_pattern` (e.g. `In <field>,`) opens every reply, each `<slot>` filled with a value drawn at random from `reply_seeds[slot]` (appended after the prompt per request; `perspectives.seeds`). A base model asked to pick a distant domain or viewpoint picks the most typical one, so the variation comes from outside and the judge and picker do the selection. `polymath` uses this for cross-domain connections; an empty pattern leaves the reply to the model.
- **Judge ranking:** the same model judges each reply in a separate short prompt with a Yes/No question, scored as P(Yes)/(P(Yes)+P(No)) from next-token logprobs (`perspectives.judge`). By default the question is "Would <speaker> actually say this?" and the judge sees only the speaker's name, not the profile, so it rewards what the model knows of the person rather than resemblance to the profile. Every persona file carries its `judge` (question plus few-shot examples, each optionally naming its own speaker), so any can be refined in place; the polymath asks "Is the first sentence factually correct?" with `judge_first_sentence_only` set, so the judge sees only the first sentence of the reply and of its examples (asking about one sentence doesn't focus the judge; hiding the rest does). Each file also sets the `temperature` used for every reply (constant, unlike autocomplete's warming schedule; the polymath runs cooler, since its variety comes from seeds). A judge from the same model catches gross errors but not subtle ones it doesn't know better than the generator. Nothing is dropped: the picker keeps options sorted best first as they stream in and get picked (the highlight follows its option). A failed scoring call leaves a reply unscored, and unscored replies go last.
- `experiments/perspective_ablation.py` writes many samples per persona under ablations (no profile, swapped profile, unrelated notes, no question) for reading side by side; `--score` adds judge calibration (mean scores, threshold pass rates, a cross-persona matrix). Rerun it after changing the prompt frame, the judge or the personas.

### Input substitutions
- `{NOW}` → current timestamp `[YYYY-MM-DD HH:MM]`.

### Sound effects
- Audio feedback for timer events.

### External file sync
- While a tree is open, Forest polls the file's mtime (config
  `external_reload_interval` seconds; `0` disables) and pulls in edits made by
  other programs. Reload never happens mid-edit or mid-search (deferred to a
  later tick).
- Reconciliation is **content-aware**, not last-writer-wins: with no unsaved
  in-app edits it reloads; with unsaved edits it does a line-level **3-way merge**
  (base / local / disk, `three_way_merge` in `utils.py`) so disjoint external and
  local changes are both kept. Only a genuine overlapping conflict drops the local
  side — and even then the pre-reload tree is seeded as a single **undo** step, so
  `undo` restores it. `:reload` forces the same reconcile on demand.
- Mechanism lives in `ForestApp._check_external_change` / `_reconcile_disk`
  (`forest.py`) over `NoteTree.apply_lines` / `apply_external` / `serialize_lines`
  and the `_base_lines`/`_disk_mtime` baseline (`note_tree.py`). The baseline is
  refreshed on every load and save so Forest's own writes aren't seen as external.

## File organization

```
src/
  forest.py            - ForestApp: main app, keybindings, command dispatch (_COMMAND_REGISTRY)
  note_tree.py         - NoteTree: data model and persistence
  node.py              - Node: single-note logic
  note_tree_widget.py  - NoteTreeWidget: virtualized rendering, navigation, context history
  search_state.py      - SearchState dataclass
  timer.py             - Timer: countdown with repeats
  config.py            - Config: settings
  sticky_notes.py      - StickyNotesScreen: board view for filtered notes
  utils.py             - helpers (trigram search, substitutions, sound)
  subtrees.py          - predefined note templates
  themes.py            - color theme definitions
  context_history.py   - ContextHistory: back/forward helper
  autocomplete.py      - outline prompt building, output sanitizing
  llm.py               - model-server call (Ollama / OpenAI-style completions)
  perspectives.py      - persona loading and prompt frame for :perspective
  clipboard.py         - OSC 52 system-clipboard write
  notifications.py     - desktop notification helpers
  forest.tcss, text_overflow.tcss - Textual stylesheets
  widgets/
    status_bar.py         - StatusBar (context path, save indicator, timer)
    info_sidebar.py       - InfoSidebar (bookmarks, copied, expiring, journal, search, help)
    doodle_pane.py        - DoodlePane (per-tree doodle canvas)
    command_info_panel.py - CommandInfoPanel (command-mode help)
    note_editor.py        - NoteEditor (inline note editing)
    suggesters.py         - CommandSuggester (command completion), edit_hint

trees/                 - note files (intro.txt is the example)
perspectives/          - persona profiles for :perspective (one .json per person)
config.json            - user configuration (optional; defaults if missing)
config.json.example    - template
```

## Theme

All themes live in `themes.py` (`THEMES`); the default, `forest`, is a warm brown palette. Every theme must define the same `variables` (highlights HL1-3/HLF, age gradient, sticky-note colors), because the CSS and widgets rely on them; Textual's built-in themes lack them and are unregistered at startup.
