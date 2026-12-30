import argparse
import json
import logging
import os
import re
import textwrap
import time
from dataclasses import dataclass
from functools import partial
from datetime import datetime

os.environ["COLORTERM"] = "truecolor"

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widgets import Footer, Input, Markdown, ProgressBar, Tree

import autocomplete
import llm
import perspectives
from config import Config
from node import Node
from note_tree import NoteTree
from note_tree_widget import NoteTreeWidget
from search_state import SearchState
from sticky_notes import StickyNotesScreen, _parse_flashcard
from themes import THEMES
from timer import Timer
from utils import (apply_input_substitutions, compose_clock_notify_contents,
                   extract_path_references, three_way_merge)
from widgets.command_info_panel import CommandInfoPanel
from widgets.doodle_pane import DoodlePane
from widgets.info_sidebar import InfoSidebar
from widgets.note_editor import NoteEditor
from widgets.status_bar import StatusBar
from widgets.suggesters import CommandSuggester

# Load configuration from config.json
config = Config()

# Shift+<digit> arrives as the shifted symbol character. Textual's event.key
# uses named aliases for many of these; event.character is the raw symbol.
# Accept both forms so layouts/terminals that deliver either still work.
SHIFT_DIGIT_TO_SLOT = {
    "!": 1,
    "@": 2,
    "#": 3,
    "$": 4,
    "%": 5,
    "^": 6,
    "&": 7,
    "*": 8,
    "(": 9,
    ")": 0,
    "exclamation_mark": 1,
    "at": 2,
    "number_sign": 3,
    "dollar_sign": 4,
    "percent_sign": 5,
    "circumflex_accent": 6,
    "ampersand": 7,
    "asterisk": 8,
    "left_parenthesis": 9,
    "right_parenthesis": 0,
}


def setup_logging(tree_filepath):
    """Configure per-instance logging based on the tree file being opened."""
    log_dir = os.path.join(os.path.dirname(__file__), "..", "logs")
    os.makedirs(log_dir, exist_ok=True)
    tree_name = os.path.splitext(os.path.basename(tree_filepath))[0]
    log_file = os.path.join(log_dir, f"{tree_name}.log")
    log_level = getattr(logging, config.log_level.upper(), logging.INFO)
    logging.basicConfig(
        filename=log_file,
        level=log_level,
        format="%(asctime)s - %(levelname)s - %(message)s",
        filemode="w",
        force=True,
    )
    logging.info("Application started for %s", tree_filepath)


@dataclass(frozen=True)
class Command:
    """A `:`-mode command. Matches when cmd_str equals one of `names`,
    or (if takes_args) starts with `<name> `."""

    names: tuple
    handler_attr: str
    takes_args: bool = False
    # Shown under the command bar once the typed command matches (optional).
    hint: str = ""

    def match(self, cmd_str: str):
        """Return the matched name (str) if cmd_str matches, else None."""
        for n in self.names:
            if cmd_str == n:
                return n
            if self.takes_args and cmd_str.startswith(n + " "):
                return n
        return None


class ForestApp(App):
    # CSS_PATH = "forest.tcss"
    CSS = """
    Screen {
        layers: base panes overlay;
    }
    #input-box {
        display: none;
        layer: overlay;
        offset: 0 1;
        width: 1fr;
        background: $background;
        border: $HLF 75%;
    }
    ScrollView {
        scrollbar-size: 0 0;
    }
    Tree {
        &:focus {
            background-tint: $foreground 0%;
        }
        & > .tree--cursor {
            color: blue;
        }
        & > .tree--highlight-line {
            background: $foreground 10%;
        }
        & > .tree--guides-selected {
            color: transparent;
        }
    }
    """

    BINDINGS = [
        Binding("backspace", "edit_note()", "Edit note", show=True),
        Binding(":", "command_mode()", "Command mode", show=True),
        Binding("grave_accent", "cycle_side_panel()", "Cycle side panel", show=True),
        # App-level so they also work while a side panel has focus.
        Binding("alt+left", "history_back()", "History back", show=False),
        Binding("alt+right", "history_forward()", "History forward", show=False),
    ]

    _MIN_TREE_WIDTH = 50
    _DEFAULT_SIDEBAR_WIDTH = 40

    _DOODLE_WIDTH = 30

    def __init__(self, file_path: str):
        super().__init__()
        self.file_path = file_path
        self.config = config  # Reference to global config

        # Register themes early so they're available before first render
        for theme in THEMES.values():
            self.register_theme(theme)
        theme_name = self.config.default_theme
        if theme_name not in THEMES:
            logging.warning(f"Unknown default_theme {theme_name!r}, using 'forest'")
            theme_name = "forest"
        self.theme = theme_name
        # Textual's built-in themes lack Forest's variables ($HLF etc.), so
        # selecting one would crash; offer only Forest's own.
        for name in set(self.available_themes) - set(THEMES):
            self.unregister_theme(name)

        self.note_tree = NoteTree(
            self.file_path,
            undo_depth=self.config.undo_depth,
        )
        # Side panes that cover the tree because their margin didn't fit.
        self._overlapping_panes = []
        self._search = SearchState()

        self.timer = Timer(self)
        self._sticky_note_state = None

        self._command_history: list[str] = []
        self._history_index: int = -1
        self._history_draft: str = ""

        self.logging = logging

    def record_command(self, cmd_str: str) -> None:
        if cmd_str and (
            not self._command_history or self._command_history[-1] != cmd_str
        ):
            self._command_history.append(cmd_str)
        self._history_index = -1

    def history_up(self) -> bool:
        if not self._command_history:
            return False
        if self._history_index == -1:
            self._history_draft = self.input_widget.value
        if self._history_index < len(self._command_history) - 1:
            self._history_index += 1
        self.input_widget.value = self._command_history[-(self._history_index + 1)]
        return True

    def history_down(self) -> bool:
        if self._history_index > -1:
            self._history_index -= 1
        if self._history_index == -1:
            self.input_widget.value = self._history_draft
        else:
            self.input_widget.value = self._command_history[-(self._history_index + 1)]
        return True

    def reset_history_index(self) -> None:
        self._history_index = -1

    def on_mount(self):
        if self.config.auto_save and self.config.auto_save_interval > 0:
            self.set_interval(self.config.auto_save_interval, self._auto_save)

        if self.config.external_reload_interval > 0:
            self.set_interval(
                self.config.external_reload_interval, self._check_external_change
            )

        self._apply_layout()
        self.theme_changed_signal.subscribe(self, self._on_theme_changed)

        next_id, canvases = self.note_tree.load_doodles_sidecar()
        self._doodle_next_id = next_id
        self.doodle_pane.load_from_sidecar(canvases)
        self.note_tree.register_doodle_payload_provider(
            lambda: (self._doodle_next_id, self.doodle_pane.to_sidecar_payload())
        )
        self.doodle_pane.set_context(self.note_tree.context_node)

        # Seed context history with the loaded position so the first navigation
        # has a valid "back" target.
        self.note_tree_widget.context_history.seed(
            self.note_tree.context_node, self.note_tree_widget.cursor_node
        )

    def _on_theme_changed(self, _theme) -> None:
        """Repaint what bakes in theme colors rather than taking them from CSS."""
        self.note_tree_widget.render()
        self.info_sidebar.refresh_theme()
        self.doodle_pane.refresh_theme()

    def _allocate_doodle_id(self) -> int:
        i = self._doodle_next_id
        self._doodle_next_id += 1
        return i

    def _apply_layout(self):
        # Fixed sides: info sidebar on the right, doodle pane on the left. Both
        # margins are reserved permanently (the panes toggle visibility within
        # the reserved strip); a margin is only dropped when it would shrink the
        # tree below its minimum width.
        width = self.config.margin_width
        screen_width = self.size.width
        doodle_w = self._DOODLE_WIDTH

        if width <= 0 or screen_width - width < self._MIN_TREE_WIDTH:
            sidebar_margin = 0
            sidebar_width = self._DEFAULT_SIDEBAR_WIDTH
        else:
            sidebar_margin = width
            sidebar_width = width

        remaining = screen_width - sidebar_margin - doodle_w
        doodle_margin = doodle_w if remaining >= self._MIN_TREE_WIDTH else 0

        # Keep a 1-col gap so the tree text doesn't butt against the sidebar's
        # divider (only when the sidebar actually reserves space).
        tree_sidebar_margin = sidebar_margin + 1 if sidebar_margin else 0

        self.note_tree_widget.styles.margin = (0, tree_sidebar_margin, 0, doodle_margin)

        self._overlapping_panes = []
        if not sidebar_margin:
            self._overlapping_panes.append(self.info_sidebar)
        if not doodle_margin:
            self._overlapping_panes.append(self.doodle_pane)

        self.info_sidebar.apply_layout("right", sidebar_width)
        self.doodle_pane.apply_layout("left", doodle_w)
        self._sync_panes()
        self.sync_command_bar_insets()
        # The tree can move without changing size, which sends it no resize.
        self.call_after_refresh(self.note_tree_widget.place_editor)

    def sync_command_bar_insets(self):
        # The side panes live on their own layer, so their docks don't squeeze
        # the command bar. Inset the bar only for panes that are actually
        # visible, so it spans the full width when they're hidden.
        bar = getattr(self, "input_widget", None)
        if bar is None:
            return
        sidebar, doodle = self.info_sidebar, self.doodle_pane
        def pane_width(pane):
            w = pane.styles.width
            return int(w.value) if w is not None and w.is_cells else 0

        left = pane_width(doodle) if doodle.pane_visible else 0
        right = pane_width(sidebar) if sidebar.is_open else 0
        for w in (bar, self.command_info_panel):
            w.styles.margin = (0, right, 0, left)

    def on_resize(self, event):
        self.call_after_refresh(self._apply_layout)

    def _auto_save(self):
        if self.note_tree.has_unsaved_operations:
            self.note_tree.save()
            self.status_bar.needs_saving = False

    def _check_external_change(self):
        """Poll the tree file's mtime; if it changed under us, reconcile the
        external edits into the running app. Cheap no-op (one stat) when the
        file is unchanged, which is the common case."""
        nt = self.note_tree
        try:
            mtime = nt._current_mtime()
        except OSError:
            return
        if mtime == nt.disk_mtime:
            return
        self._reconcile_disk(mtime)

    def _reconcile_disk(self, mtime=None):
        """Pull the current on-disk file into the app, merging with any unsaved
        local edits when the two changed disjoint regions. Also the handler for
        the `:reload` command (force pull). Safe to call any time — it defers
        while the user is mid-edit or searching."""
        nt = self.note_tree

        # Don't yank the tree out from under an in-progress edit/search; retry on
        # a later tick (baseline untouched, so the change stays pending).
        if (
            self.note_tree_widget.editing_node is not None
            or self.in_search_mode()
            or self.info_sidebar.showing_candidates()
        ):
            return

        try:
            disk_lines = nt.read_disk_lines()
            if mtime is None:
                mtime = nt._current_mtime()
        except OSError:
            # File mid-write or momentarily gone; retry next tick.
            return

        t0 = time.perf_counter()

        # Remember cursor/context so we can restore after the reparse swaps every
        # node identity out. Best-effort: index paths into the (possibly changed)
        # tree; _resolve_index_path falls back to root if a path no longer fits.
        ctx_path = nt._get_index_path(nt.context_node)
        cursor_node = self.note_tree_widget.cursor_node
        cursor_path = nt._get_index_path(cursor_node) if cursor_node else None

        if not nt.has_unsaved_operations:
            nt.apply_external(disk_lines, recover=False)
            nt.has_unsaved_operations = False
            nt.mark_synced(disk_lines, mtime)
            logging.info(
                "external sync: reloaded %d nodes in %.1f ms",
                len(disk_lines),
                (time.perf_counter() - t0) * 1000.0,
            )
            message = "↻ Reloaded (external change)"
        else:
            local = nt.serialize_lines()
            if local == disk_lines:
                # Logically identical to what we hold (e.g. a bare touch); just
                # rebaseline so we stop flagging it.
                nt.mark_synced(disk_lines, mtime)
                return
            t_merge = time.perf_counter()
            merged, ok = three_way_merge(nt.base_lines, local, disk_lines)
            merge_ms = (time.perf_counter() - t_merge) * 1000.0
            if ok:
                # Disjoint edits: keep both, then write the merge back so disk and
                # memory reconverge and the baseline is set atomically (save()).
                nt.apply_external(merged, recover=True)
                nt.save()
                self.status_bar.needs_saving = False
                message = "↻ Merged external changes"
            else:
                # Overlapping edits: disk wins, but the pre-reload local tree is
                # one undo away (recover=True seeds it as an undo snapshot).
                nt.apply_external(disk_lines, recover=True)
                nt.has_unsaved_operations = False
                nt.mark_synced(disk_lines, mtime)
                message = "↻ External change loaded — undo to restore your edits"
            logging.info(
                "external sync: 3-way merge over %d nodes took %.1f ms "
                "(merge=%.1f ms, ok=%s)",
                len(merged),
                (time.perf_counter() - t0) * 1000.0,
                merge_ms,
                ok,
            )

        # Rebuild the display and restore cursor/context as best we can.
        context = nt._resolve_index_path(ctx_path)
        cursor = (
            nt._resolve_index_path(cursor_path) if cursor_path is not None else None
        )
        self.note_tree_widget.update_location(context, cursor, record=False)
        self.status_bar.needs_saving = nt.has_unsaved_operations
        self.info_sidebar.update_data()
        self.notify(message)

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""

        logging.info(f"COMPOSING APP. SIZE: {self.size}")

        self.status_bar = StatusBar(id="status-bar")
        yield self.status_bar

        self.command_suggester = CommandSuggester()
        self.input_widget = Input(id="input-box", suggester=self.command_suggester)
        yield self.input_widget

        self.command_info_panel = CommandInfoPanel(id="command-info")
        yield self.command_info_panel

        self.note_editor = NoteEditor(id="note-editor")
        yield self.note_editor

        self.note_tree_widget = NoteTreeWidget(note_tree=self.note_tree, id="note-tree")
        self.note_tree_widget.focus()
        self.info_sidebar = InfoSidebar(id="info-sidebar")
        self.doodle_pane = DoodlePane(id="doodle-pane")

        # Pre-apply the (constant) margins so the tree's initial render wraps at
        # the final width, avoiding a visible reflow when on_mount later calls
        # _apply_layout(). Both panes start hidden; their margins are reserved
        # regardless. Info sidebar right, doodle pane left.
        sidebar_margin = self.config.margin_width if self.config.margin_width > 0 else 0
        tree_sidebar_margin = sidebar_margin + 1 if sidebar_margin else 0
        doodle_margin = self._DOODLE_WIDTH
        self.note_tree_widget.styles.margin = (0, tree_sidebar_margin, 0, doodle_margin)

        yield self.note_tree_widget
        yield self.info_sidebar
        yield self.doodle_pane

    def get_theme_variable_defaults(self):
        # Return the variables for the current theme
        theme = THEMES.get(self.theme)
        if theme:
            return theme.variables
        return {}

    def jump_to_node(self, node):
        """Move the tree cursor to `node` and hand focus back to the tree.
        Shared by the sidebar's Enter-to-jump handler across all panels."""
        if node is None:
            return
        self.note_tree_widget.update_location(context_node=node.parent, line_node=node)
        self.note_tree_widget.focus()

    def accept_search(self, node):
        """Enter on a search result: commit to it and leave search mode."""
        self.status_bar.search_mode = False
        origin = self._search.pre_search_position
        self._search.clear()
        self.info_sidebar.hide_search_results()
        if node is not None:
            self.note_tree_widget.update_location(
                context_node=node.parent,
                line_node=node,
                leaving=origin if origin[0] is not None else None,
            )
        self.note_tree_widget.focus()

    def cancel_search(self):
        """Escape in search mode: restore the pre-search position. Nothing was
        recorded in the context history, so there is nothing to record here."""
        self.status_bar.search_mode = False
        pos = self._search.pre_search_position
        self._search.clear()
        self.info_sidebar.hide_search_results()
        if pos and pos[0] is not None:
            self.note_tree_widget.update_location(
                context_node=pos[0], line_node=pos[1], record=False
            )
        self.note_tree_widget.focus()

    def _can_step_history(self) -> bool:
        return (
            self.note_tree_widget.editing_node is None
            and not self.input_widget.display
        )

    def action_history_back(self):
        if not self._can_step_history():
            return
        if self.in_search_mode():
            # Previews aren't in the history: back from one is the origin.
            self.cancel_search()
        else:
            self.note_tree_widget.action_history_back()

    def action_history_forward(self):
        if self._can_step_history() and not self.in_search_mode():
            self.note_tree_widget.action_history_forward()

    def hide_sidebar_focus_tree(self):
        """Escape in a non-search panel: hide the sidebar and doodle pane,
        refocus the tree."""
        self.info_sidebar.mode_index = 0
        self.info_sidebar.update_data()
        self.doodle_pane.set_visible(False)
        self.note_tree_widget.focus()

    # ------------------------------------------------------- inline editing

    def action_edit_note(self, select_all: bool = False):
        """Open the inline editor on the cursor note. `select_all` makes the
        first keystroke replace the text (a new note's placeholder)."""
        tree = self.note_tree_widget
        if self.input_widget.display or tree.editing_node is not None:
            return
        node = tree.cursor_node
        if not node:
            return
        tree.editing_node = node
        self.note_editor.begin(str(node.text), select_all=select_all)
        self._sync_panes()
        tree.render()
        tree._fix_cursor_position(node)

    def commit_edit(self):
        """Enter: save the inline editor's text to its note and close it. Blank
        text leaves the note as it was."""
        node = self.note_tree_widget.editing_node
        if node is None:
            return
        new_text = self.note_editor.text.strip()
        if new_text:
            self.note_tree.push_undo(node.parent)
            node.text = apply_input_substitutions(new_text)
            node.post_text_update()
            self.note_tree.has_unsaved_operations = True
        self._close_editor()
        # Editing may add/remove/change a #T- timer.
        if new_text and self.info_sidebar.is_showing_bookmarks():
            self.info_sidebar.update_data()

    def cancel_edit(self):
        """Escape: close the inline editor, leaving the note's text alone."""
        if self.note_tree_widget.editing_node is not None:
            self._close_editor()

    def _close_editor(self):
        tree = self.note_tree_widget
        node = tree.editing_node
        tree.editing_node = None
        self.note_editor.display = False
        self._sync_panes()
        tree.render()
        tree._fix_cursor_position(node)
        tree.focus()

    def indent_edit(self):
        tree = self.note_tree_widget
        node = tree.editing_node
        tree.action_indent()
        if id(node) not in tree.node_first_row and node.parent.is_collapsed:
            # Moved under a collapsed note: open it so the edit stays in view.
            node.parent.is_collapsed = False
            tree.render()
            tree._fix_cursor_position(node)
        if id(node) not in tree.node_first_row:
            self.commit_edit()

    def deindent_edit(self):
        tree = self.note_tree_widget
        # A top-level note would leave the visible branch mid-edit.
        if tree.editing_node.parent is not self.note_tree.context_node:
            tree.action_deindent()

    def on_text_area_changed(self, event):
        if event.text_area is self.note_editor:
            self.note_tree_widget.editor_text_changed()

    def pane_suppressed(self, pane) -> bool:
        """Whether an open side pane must stay hidden for now: on terminals too
        narrow to reserve its margin it covers the tree, and so the editor."""
        tree = getattr(self, "note_tree_widget", None)
        return (
            tree is not None
            and tree.editing_node is not None
            and pane in self._overlapping_panes
        )

    def _sync_panes(self):
        self.info_sidebar._sync_visibility()
        self.doodle_pane._sync_visibility()

    def action_cycle_side_panel(self):
        logging.info("action_cycle_side_panel called")
        if self.in_search_mode():
            # The results are about to be replaced; stay on the previewed note.
            self.accept_search(self.note_tree_widget.cursor_node)
        sidebar = self.info_sidebar
        if sidebar.is_open and self.focused is not sidebar:
            # Visible but the cursor is elsewhere: `` ` `` first hands focus back
            # to the panel without advancing the mode.
            sidebar.focus()
            return
        # Hidden -> reveal first mode; already focused -> rotate to the next
        # mode (which may hide the panel and return focus to the tree). The
        # doodle pane is revealed/hidden together with the sidebar.
        sidebar.cycle_mode()
        self.doodle_pane.set_visible(sidebar.is_open)
        if sidebar.is_open:
            sidebar.focus()
        else:
            self.note_tree_widget.focus()

    def _copied_refresh_sidebar(self) -> None:
        sidebar = getattr(self, "info_sidebar", None)
        if (
            sidebar is None
            or not sidebar.is_open
            or sidebar._search_results
            or sidebar.showing_candidates()
        ):
            return
        sidebar.update_data()

    def resolve_paste_source(self):
        """The note v/l act on: the last quick-link entry the user focused in
        the bookmarks panel, if it's still copied, else the top of the copied
        stack. Returns None when nothing is available to paste."""
        nt = self.note_tree
        src = getattr(self, "_paste_source_node", None)
        if src is not None and src in nt.copied_nodes:
            return src
        return nt.copied_nodes[-1] if nt.copied_nodes else None

    def copied_toggle(self, node) -> None:
        nodes = self.note_tree.copied_nodes
        if node in nodes:
            nodes.remove(node)
            self.note_tree.remove_bookmark_for(node)
            if getattr(self, "_paste_source_node", None) is node:
                self._paste_source_node = None
        else:
            nodes.append(node)
            # A freshly copied note becomes the paste/link target (as if focused).
            self._paste_source_node = node
        self.note_tree.has_unsaved_operations = True
        self.status_bar.needs_saving = True
        self._copied_refresh_sidebar()

    def copied_move(self, node, up: bool) -> None:
        # Reorder a copied note within the non-bookmarked tail. The sidebar
        # renders copied_nodes reversed, so moving "up" (toward the paste-target
        # top) means a higher list index. Bookmarked copies stay slot-ordered
        # at the start of the list and aren't manually movable.
        nodes = self.note_tree.copied_nodes
        if node not in nodes:
            return
        k = self.note_tree.bookmark_split_index()
        i = nodes.index(node)
        if i < k:
            return
        j = i + 1 if up else i - 1
        if j < k or j >= len(nodes):
            return
        nodes[i], nodes[j] = nodes[j], nodes[i]
        self.note_tree.has_unsaved_operations = True
        self.status_bar.needs_saving = True
        self._copied_refresh_sidebar()

    def _toggle_archive_tag(self, node, add: bool) -> bool:
        has_tag = "#ARCHIVE" in node.text
        if add == has_tag:
            return False
        self.note_tree.push_undo(node.parent or node)
        if add:
            words = node.text.split()
            words.append("#ARCHIVE")
        else:
            words = [w for w in node.text.split() if w != "#ARCHIVE"]
        node.text = " ".join(words)
        node.post_text_update()
        self.note_tree.has_unsaved_operations = True
        self.note_tree.update_visible_node_list()
        self.note_tree_widget.render()
        return True

    @staticmethod
    def _filter_flashcard_answers(nodes):
        """Drop the first-child answer node of any child-answer flashcard."""
        answer_ids = set()
        for n in nodes:
            fc = _parse_flashcard(n)
            if fc and fc[2] and n.children:  # fc[2] = is_child_answer
                answer_ids.add(id(n.children[0]))
        return [n for n in nodes if id(n) not in answer_ids]

    def _open_sticky_screen(
        self,
        nodes,
        title,
        cursor_index=0,
        refresh_state_nodes_on_dismiss=False,
    ):
        self._sticky_note_state = {
            "nodes": nodes,
            "title": title,
            "cursor_index": cursor_index,
        }
        self.status_bar.has_sticky_recovery = True
        hl_colors = {
            0: self.theme_variables.get("HL1", "#039ad7"),
            1: self.theme_variables.get("HL2", "#dca708"),
            2: self.theme_variables.get("HL3", "#c44f1f"),
            3: self.theme_variables.get("HLF", "#039ad7"),
        }
        screen = StickyNotesScreen(nodes, title_text=title, hl_colors=hl_colors)
        screen._cursor_index = min(cursor_index, max(0, len(nodes) - 1))

        def on_dismiss(node):
            self._sticky_note_state["cursor_index"] = screen._cursor_index
            if refresh_state_nodes_on_dismiss:
                self._sticky_note_state["nodes"] = nodes
            if node is not None:
                self.note_tree_widget.update_location(
                    context_node=node.parent if node.parent else node,
                    line_node=node,
                )

        self.push_screen(screen, callback=on_dismiss)

    def _cmd_journal(self, cmd_str, args_str):
        if not args_str:
            self.notify("Usage: j+ <text>")
            return
        self.note_tree.push_undo(self.note_tree.root)
        self.note_tree_widget.add_journal_entry(args_str)

    def _cmd_search(self, cmd_str, args_str):
        global_scope = cmd_str.startswith("?*") or cmd_str.startswith("??")
        query = cmd_str[2:].strip() if global_scope else cmd_str[1:].strip()
        query = query.replace(" › ", ">").replace(" > ", ">")

        if not query:
            cursor_node = self.note_tree_widget.cursor_node
            if not cursor_node:
                self.notify("No note selected.")
                return
            results = self.note_tree.find_by_similarity(cursor_node)
            results = [r for r in results if r[1] >= 0.10]
            if not global_scope:
                results = [r for r in results if r[3]]
            matching_nodes = [r[0] for r in results]
            display_query = ""
        else:
            matching_nodes = self.note_tree.find_by_query(
                query,
                global_scope=global_scope,
                match_path=">" in query,
                threshold=0.1,
            )[:20]
            display_query = query

        if not matching_nodes:
            self.notify("No search results found.")
            return

        # A search started from within another keeps the first one's origin: the
        # current position is only a preview.
        if not self._search.active:
            self._search.pre_search_position = (
                self.note_tree.context_node,
                self.note_tree_widget.cursor_node,
            )
        self._search.query = query
        self._search.context_node = self.note_tree.context_node
        self._search.is_local = not global_scope
        self._search.matches = matching_nodes
        self.status_bar.search_mode = True
        self.info_sidebar.show_search_results(matching_nodes, display_query)
        self._pending_sidebar_focus = True

    def _cmd_help(self, cmd_str, args_str):
        self.info_sidebar.show_help()
        self._pending_sidebar_focus = True

    def _cmd_doodle(self, cmd_str, args_str):
        sub = args_str.strip()
        if sub == "clear":
            self.doodle_pane.clear_current()
        else:
            self.notify("Usage: doodle clear")

    def _cmd_run(self, cmd_str, args_str):
        index = 0
        if args_str:
            try:
                index = int(args_str)
            except ValueError:
                self.notify("Usage: :run or :run <index>")
                return
        if not self.note_tree_widget.cursor_node:
            self.notify("No note selected")
            return
        node = self.note_tree_widget.cursor_node
        if node.text.startswith("!"):
            try:
                logging.info("Running command")
                node.run_command()
            except Exception as e:
                logging.error(f"Could not run command: {e}")
            return
        paths = extract_path_references(node.text)
        if not paths:
            self.notify("No ! command or [[path]] reference found")
            return
        if index >= len(paths):
            self.notify(f"Index {index} out of range (found {len(paths)} path(s))")
            return
        path_query = paths[index].replace(" › ", ">").replace(" > ", ">")
        matching_nodes = self.note_tree.find_by_path_beam(path_query)
        if not matching_nodes:
            self.notify(f"No path match for: {path_query}")
            return
        target = matching_nodes[0]
        self.note_tree_widget.update_location(
            context_node=target.parent if target.parent else target,
            line_node=target,
        )

    def _cmd_collapse(self, cmd_str, args_str):
        ctx = self.note_tree.context_node
        descendants = ctx.get_node_list(
            only_visible=False,
            hide_done=False,
            hide_archive=self.note_tree.hide_archive,
        )[1:]
        if not any(n.children for n in descendants):
            return
        self.note_tree.push_undo(ctx)
        for n in descendants:
            if n.children:
                n.is_collapsed = True
        self.note_tree.update_visible_node_list()
        self.note_tree.has_unsaved_operations = True
        self.note_tree_widget.render()

    def _cmd_insert(self, cmd_str, args_str):
        if not args_str:
            self.notify("Usage: insert <subtree name>")
            return
        self.note_tree_widget.add_subtree(args_str)

    def _cmd_random(self, cmd_str, args_str):
        self.note_tree_widget.jump_to_random(global_scope=cmd_str == "random*")

    def _cmd_timer_cancel(self, cmd_str, args_str):
        self.timer.cancel()

    def _cmd_timer(self, cmd_str, args_str):
        self.timer.start(args_str)

    def _cmd_sticky(self, cmd_str, args_str):
        global_scope = cmd_str.startswith("sn*")
        filter_arg = args_str
        scope_root = (
            self.note_tree.root if global_scope else self.note_tree.context_node
        )
        all_nodes = scope_root.get_node_list(
            only_visible=False,
            hide_done=True,
            hide_archive=self.note_tree.hide_archive,
        )
        all_nodes = [
            n
            for n in all_nodes
            if n.parent is not None and n is not self.note_tree.context_node
        ]

        if not filter_arg:
            matched = [n for n in all_nodes if n.highlight_index is not None]
            title = "#HL"
        elif filter_arg in ("#HL1", "#HL2", "#HL3", "#HLF"):
            hl_idx = ("#HL1", "#HL2", "#HL3", "#HLF").index(filter_arg)
            matched = [n for n in all_nodes if n.highlight_index == hl_idx]
            title = filter_arg
        else:
            try:
                pat = re.compile(filter_arg, re.IGNORECASE)
            except re.error:
                pat = re.compile(re.escape(filter_arg), re.IGNORECASE)
            matched = [n for n in all_nodes if pat.search(n.text)]
            title = f"/{filter_arg}/"

        matched = self._filter_flashcard_answers(matched)

        if not matched:
            self.notify("No matching notes found.")
            return

        self._open_sticky_screen(matched, title)

    def _cmd_snr(self, cmd_str, args_str):
        state = self._sticky_note_state
        if not state:
            self.notify("No sticky note board to recover.")
            return
        all_tree_ids = {
            id(n)
            for n in self.note_tree.root.get_node_list(
                only_visible=False,
                hide_done=False,
                hide_archive=self.note_tree.hide_archive,
            )
        }
        valid_nodes = [
            n for n in state["nodes"] if id(n) in all_tree_ids and not n.is_done()
        ]
        valid_nodes = self._filter_flashcard_answers(valid_nodes)
        if not valid_nodes:
            self.notify("All notes from that board have been removed.")
            self._sticky_note_state = None
            self.status_bar.has_sticky_recovery = False
            return
        self._open_sticky_screen(
            valid_nodes,
            state["title"],
            cursor_index=state["cursor_index"],
            refresh_state_nodes_on_dismiss=True,
        )

    def _cmd_reload(self, cmd_str, args_str):
        # Force a reconcile with the on-disk file (same path the mtime poll uses).
        self._reconcile_disk()

    def _cmd_archive(self, cmd_str, args_str):
        sub = args_str.strip()
        if sub == "set":
            node = self.note_tree_widget.cursor_node
            if self._toggle_archive_tag(node, add=True) and self.note_tree.hide_archive:
                self.note_tree_widget.move_cursor_to_line(0)
        elif sub == "unset":
            self._toggle_archive_tag(self.note_tree_widget.cursor_node, add=False)
        elif sub == "show":
            self.note_tree.hide_archive = False
            self.status_bar.hide_archive = False
            self.note_tree.update_visible_node_list()
            self.note_tree_widget.render()
        elif sub == "hide":
            self.note_tree.hide_archive = True
            self.status_bar.hide_archive = True
            cursor_node = self.note_tree_widget.cursor_node
            self.note_tree.update_visible_node_list()
            self.note_tree_widget.render()
            if cursor_node and cursor_node.is_archived():
                self.note_tree_widget.move_cursor_to_line(0)
            elif cursor_node:
                self.note_tree_widget._fix_cursor_position(cursor_node)
        else:
            self.notify("Usage: archive set|unset|show|hide")
            return
        self.info_sidebar.update_data()

    _AUTOCOMPLETE_INITIAL = 3  # options requested when the picker opens
    _AUTOCOMPLETE_RETRIES = 3  # consecutive duplicate/empty results before giving up on one
    _ac_session = 0  # bumped per run and on close; stale results are dropped

    def _cmd_autocomplete(self, cmd_str, args_str):
        """Open the autocomplete picker for the cursor note: a few options stream
        into the side panel; Enter adds one, Space asks for another, Escape closes."""
        node = self.note_tree_widget.cursor_node
        if not node:
            self.notify("No note selected")
            return
        prompt = autocomplete.build_prompt(
            node,
            budget=int(self.config.llm_context_chars),
            context=self.note_tree.context_node,
        )
        self._open_picker(node, prompt, "Autocomplete", autocomplete.sanitize, lambda t: t, {})

    def _cmd_perspective(self, cmd_str, args_str):
        """`perspective <who> [question]`: the persona's reaction to the notes
        in view, in the same picker as autocomplete (Enter adds the
        quote as a child, Space asks for another, Escape closes)."""
        who, _, question = args_str.strip().partition(" ")
        stem = perspectives.resolve(who) if who else None
        if stem is None:
            available = ", ".join(perspectives.names()) or f"none in {perspectives.DIR}"
            self.notify(f"Usage: perspective <who> [question] — {available}")
            return
        node = self.note_tree_widget.cursor_node
        if not node:
            self.notify("No note selected")
            return
        persona = perspectives.load(stem)
        prompt = perspectives.build_prompt(
            self.note_tree.visible_node_list,  # only what's in view
            node,
            persona,
            question.strip() or None,
            budget=int(self.config.llm_context_chars),
        )
        self._open_picker(
            node,
            prompt,
            persona.speaker,
            partial(perspectives.clean, quotes=persona.own_lines()),
            partial(perspectives.to_note, persona.speaker),
            perspectives.COMPLETE_KWARGS,
            score=partial(perspectives.judge_score, persona, config=self.config),
            seed=perspectives.seeds(persona) if persona.reply_pattern else None,
            temperature=persona.temperature,
        )

    def _open_picker(
        self, node, prompt, title, clean, to_note, complete_kwargs, score=None, seed=None,
        temperature=None,
    ):
        """Start a picker run: options for `node` are generated from `prompt`,
        reduced to one line by `clean`, shown under `title`, and inserted as a
        child note via `to_note`. With `score(text)` (0..1, or None if
        unscored), options are kept sorted best first, unscored ones last in
        arrival order. With `seed` (an iterator of strings), each request's
        prompt ends with the next one, which also opens its result (e.g. a
        drawn field). With `temperature`, every option uses it; without, the
        autocomplete schedule (later options warm up). Shared by :autocomplete and :perspective."""
        # A new run supersedes any previous one (its late results are ignored).
        self._ac_session += 1
        self._ac_node = node
        self._ac_prompt = prompt
        self._ac_title = title
        self._ac_clean = clean
        self._ac_to_note = to_note
        self._ac_complete_kwargs = complete_kwargs
        self._ac_score = score
        self._ac_seed = seed
        self._ac_temperature = temperature
        tail = "\n".join(prompt.split("\n")[-5:])
        logging.info(f"PICKER ({title}) prompt: {len(prompt)} chars, ending:\n{tail}")
        self._ac_options = []  # options still on offer, best score first
        self._ac_scores = {}  # option text -> score (None if unscored)
        self._ac_seen = set()  # casefolded texts ever offered (incl. inserted)
        self._ac_inserted = 0
        self._ac_wanted = self._AUTOCOMPLETE_INITIAL  # options asked for so far
        self._ac_resolved = 0  # of those, produced (or given up on)
        self._ac_misses = 0  # consecutive duplicate/empty results
        self._ac_in_flight = False
        self._autocomplete_request_next()
        self._autocomplete_refresh()
        self._pending_sidebar_focus = True

    def autocomplete_more(self):
        """Space in the picker: ask for one more option."""
        self._ac_wanted += 1
        self._autocomplete_request_next()
        self._autocomplete_refresh()

    def _autocomplete_generating(self):
        return self._ac_in_flight or self._ac_resolved < self._ac_wanted

    def _autocomplete_request_next(self):
        """Start one request if more options are wanted and none is in flight.
        One at a time: the server serves requests serially anyway, and each
        reuses the cached prompt prefix. All bookkeeping stays on the UI thread."""
        if self._ac_in_flight or self._ac_resolved >= self._ac_wanted:
            return
        self._ac_in_flight = True
        session, prompt = self._ac_session, self._ac_prompt
        temperature = self._autocomplete_temperature()
        config = self.config
        kwargs = self._ac_complete_kwargs
        clean, score_fn = self._ac_clean, self._ac_score
        prefix = next(self._ac_seed) if self._ac_seed is not None else ""

        def work():
            # Cleaning is pure and scoring blocks, so both run here.
            raw = text = score = error = None
            try:
                raw = prefix + llm.complete(prompt + prefix, config, temperature, **kwargs)
                text = clean(raw)
                if text and score_fn is not None:
                    try:
                        score = score_fn(text)
                    except Exception as e:  # e.g. no logprobs: keep it unscored
                        logging.warning(f"PICKER scoring failed: {e}")
            except Exception as e:
                error = e
            try:
                self.call_from_thread(self._autocomplete_result, session, raw, text, score, error)
            except RuntimeError:
                pass  # app has exited

        self.run_worker(work, thread=True, group="autocomplete")

    def _autocomplete_temperature(self):
        # A fixed temperature (perspectives), else keyed on the option being
        # generated: past the first few, each new option runs a little hotter.
        if self._ac_temperature is not None:
            return self._ac_temperature
        return autocomplete.temperature_for(self._ac_resolved, self._AUTOCOMPLETE_INITIAL)

    def _autocomplete_result(self, session, raw, text, score, error):
        if session != self._ac_session:
            return
        self._ac_in_flight = False
        if not self.info_sidebar.showing_candidates():
            # The panel was switched away from the picker: abandon the run.
            self._ac_session += 1
            return
        if error is not None:
            logging.error(f"{self._ac_title} failed: {error}")
            self.notify(f"{self._ac_title} failed: {error}", severity="error")
            self._ac_wanted = self._ac_resolved  # stop; Space retries
        else:
            scored = f" score={score:.3f}" if score is not None else ""
            logging.info(f"PICKER ({self._ac_title}) raw response: {raw!r}{scored}")
            if text and text.casefold() not in self._ac_seen:
                self._ac_seen.add(text.casefold())
                self._ac_add_option(text, score)
                self._ac_resolved += 1
                self._ac_misses = 0
            else:
                self._ac_misses += 1
                if self._ac_misses >= self._AUTOCOMPLETE_RETRIES:
                    self._ac_resolved += 1  # give up on this one
                    self._ac_misses = 0
        self._autocomplete_request_next()
        if not self._ac_options and not self._autocomplete_generating():
            if error is None and not self._ac_inserted:
                self.notify(f"{self._ac_title} returned nothing usable")
            self.cancel_autocomplete()
            return
        self._autocomplete_refresh()

    def _ac_add_option(self, text, score):
        """Insert `text` before the first option scoring lower (or unscored),
        so the list stays best first and ties keep arrival order."""
        self._ac_scores[text] = score
        at = len(self._ac_options)
        if score is not None:
            at = next(
                (i for i, o in enumerate(self._ac_options)
                 if self._ac_scores[o] is None or self._ac_scores[o] < score),
                at,
            )
        self._ac_options.insert(at, text)

    def _autocomplete_refresh(self):
        temp = self._autocomplete_temperature()
        if self._autocomplete_generating():
            status = f"generating… (temp {temp:g})"
        else:
            status = f"space: one more (temp {temp:g})"
        self.info_sidebar.show_candidates(self._ac_options, status, title=self._ac_title)

    def accept_autocomplete(self, text):
        """Enter/click on an option: insert it and drop it from the list. The
        picker stays open for more picks until Escape, or until it runs out of
        options with nothing left generating."""
        if not self._insert_autocomplete(text):
            self.cancel_autocomplete()
            return
        self._ac_inserted += 1
        self._ac_options = [o for o in self._ac_options if o is not text]
        if not self._ac_options and not self._autocomplete_generating():
            self.cancel_autocomplete()
            return
        self._autocomplete_refresh()

    def cancel_autocomplete(self):
        """Escape in the picker (also stops any remaining requests)."""
        self._ac_session += 1
        self.info_sidebar.hide_candidates()
        self.note_tree_widget.focus()

    def _live_ac_node(self):
        """The note being autocompleted, followed across undo/redo (which swap
        in copies carrying the same uid, e.g. after undoing a pick or a delete).
        None once it is genuinely gone from the tree."""
        node, nt = self._ac_node, self.note_tree
        if nt._is_attached(node):
            return node
        for n in nt.root.get_node_list(only_visible=False):
            if n.uid == node.uid:
                self._ac_node = n
                return n
        return None

    def _insert_autocomplete(self, text):
        """Append `text` as the last child of the autocompleted note (one undo
        step). Returns False if the note is gone."""
        node = self._live_ac_node()
        if node is None:
            self.notify("The note being autocompleted was removed; discarded")
            return False
        cursor = self.note_tree_widget.cursor_node
        self.note_tree.push_undo(node)
        node.add_child(self._ac_to_note(text))
        node.is_collapsed = False
        self.note_tree.has_unsaved_operations = True
        self.note_tree_widget.render()
        self.note_tree_widget._fix_cursor_position(cursor)
        if not any(n is node for n in self.note_tree.visible_node_list):
            # You've navigated elsewhere: say where the pick went.
            self.notify(f"Added under: {node.get_text()[:60]}")
        return True

    # Order matters: more specific prefixes before shorter ones (e.g. "timer cancel" before "timer").
    _COMMAND_REGISTRY = (
        Command(("help",), "_cmd_help"),
        Command(("j+",), "_cmd_journal", takes_args=True),
        Command(("doodle",), "_cmd_doodle", takes_args=True),
        Command(("run",), "_cmd_run", takes_args=True),
        Command(("collapse",), "_cmd_collapse"),
        Command(("insert",), "_cmd_insert", takes_args=True),
        Command(("random", "random*"), "_cmd_random"),
        Command(("timer cancel",), "_cmd_timer_cancel"),
        Command(("timer",), "_cmd_timer", takes_args=True),
        Command(("sn", "sn*"), "_cmd_sticky", takes_args=True),
        Command(("snr",), "_cmd_snr"),
        Command(("archive",), "_cmd_archive", takes_args=True),
        Command(("reload",), "_cmd_reload"),
        Command(("autocomplete",), "_cmd_autocomplete"),
        Command(
            ("perspective",), "_cmd_perspective", takes_args=True,
            hint="Point to a specific note by focusing on it with H and keeping the cursor there.",
        ),
    )

    def _dispatch_command(self, cmd_str):
        # "?" is a marker prefix (no space before query) — it doesn't fit the
        # word-command shape, so handle it up front.
        if cmd_str.startswith("?"):
            self._cmd_search(cmd_str, "")
            return
        for cmd in self._COMMAND_REGISTRY:
            name = cmd.match(cmd_str)
            if name is not None:
                args_str = cmd_str[len(name) :].lstrip()
                getattr(self, cmd.handler_attr)(cmd_str, args_str)
                return

    def on_input_changed(self, event):
        """In command mode, show the typed command's hint (if it has one) in
        the info line under the bar, in place of the usual branch info."""
        if (event.input is not self.input_widget
                or not self.input_widget.display or self._search.active):
            return
        cmd_str = event.value.strip()
        hint = next((c.hint for c in self._COMMAND_REGISTRY if c.match(cmd_str) and c.hint), "")
        self.command_info_panel.display = self.command_info_panel.refresh_content(hint)

    def on_input_submitted(self, event):
        logging.info(f"INPUT SUBMITTED: {event}")
        cmd_str = event.value.strip()
        self.record_command(cmd_str)
        if self.in_search_mode() and not cmd_str.startswith("?"):
            # Other commands act on the previewed note, so settle there first.
            self.accept_search(self.note_tree_widget.cursor_node)
        self._dispatch_command(cmd_str)

        self.input_widget.value = ""
        self.input_widget.display = False
        self.command_info_panel.display = False
        # A search/help command opens the sidebar and wants keyboard focus so
        # arrows navigate its entries; everything else keeps focus on the tree.
        if getattr(self, "_pending_sidebar_focus", False) and self.info_sidebar.is_open:
            self.info_sidebar.focus()
            self._pending_sidebar_focus = False
        else:
            self._pending_sidebar_focus = False
            self.note_tree_widget.focus()

    def action_command_mode(self):
        # if the input widget already in use, stop
        if self.input_widget.display or self.note_tree_widget.editing_node is not None:
            return

        self.input_widget.offset = (0, 1)

        self.input_widget.suggester = self.command_suggester
        self.input_widget.display = True
        self.input_widget.value = ""
        self.input_widget.placeholder = self.command_suggester.placeholder
        self.input_widget.focus()
        self.input_widget.border_title = None  # "Command mode"
        self.input_widget.border_subtitle = f" {compose_clock_notify_contents()[0]} "

        # Expiring / archived-in-context reference, shown only in command mode.
        if self.command_info_panel.refresh_content():
            self.command_info_panel.display = True
        else:
            self.command_info_panel.display = False

    def in_search_mode(self) -> bool:
        return self._search.active

    def on_key(self, event):
        # logging.info(f"KEY: {event.key}")

        if event.key == "enter" or event.key in "0123456789":
            logging.info(
                f"key={event.key} focused={self.focused!r} "
                f"input.display={self.input_widget.display} "
                f"editing={self.note_tree_widget.editing_node is not None} "
                f"search_matches={len(self._search.matches)}"
            )

        if self.note_tree_widget.editing_node is not None:
            return  # keys the inline editor didn't use aren't tree shortcuts

        if event.key == "escape" and self.input_widget.display:
            self.reset_history_index()
            self.input_widget.value = ""
            self.input_widget.display = False
            self.command_info_panel.display = False
            self.note_tree_widget.focus()
        elif (
            self.input_widget.display
            and not self._search.active
        ):
            if event.key == "up":
                event.prevent_default()
                event.stop()
                self.history_up()
            elif event.key == "down":
                event.prevent_default()
                event.stop()
                self.history_down()
        elif event.key == "enter" and not self.input_widget.display:
            self.note_tree_widget.action_add_note()
        elif event.key in "0123456789":
            bookmark_node = self.note_tree.bookmarks.get(int(event.key))
            if bookmark_node and self.in_search_mode():
                self.cancel_search()  # leave from the origin, not a preview
            self.note_tree_widget.visit_bookmark(int(event.key))
            if bookmark_node:
                self.info_sidebar.update_data()
        else:
            slot = SHIFT_DIGIT_TO_SLOT.get(event.key)
            if slot is None:
                slot = SHIFT_DIGIT_TO_SLOT.get(getattr(event, "character", None))
            if slot is not None:
                logging.info(
                    f"shift-digit: key={event.key!r} char={getattr(event, 'character', None)!r} -> slot {slot}"
                )
                self.note_tree_widget.assign_bookmark(slot)


if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Run Note Interface")
    parser.add_argument("notes", help="a notes file (.txt)")
    args = parser.parse_args()
    notes_filename = args.notes

    setup_logging(notes_filename)

    app = ForestApp(notes_filename)
    app.run()
