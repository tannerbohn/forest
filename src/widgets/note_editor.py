from textual.document._document import Document
from textual.document._wrapped_document import WrappedDocument
from textual.widgets import TextArea

from widgets.suggesters import edit_hint


class NoteEditor(TextArea):
    """The inline editor for one note.

    It floats over the rows NoteTreeWidget reserves for the edited note.
    NoteTreeWidget owns its geometry (place_editor); ForestApp owns the edit's
    lifecycle (action_edit_note / commit_edit / cancel_edit)."""

    DEFAULT_CSS = """
    NoteEditor, NoteEditor:focus {
        display: none;
        layer: overlay;
        position: absolute;
        border: none;
        padding: 0;
        background: $background;
        scrollbar-size: 0 0;
    }
    """

    def __init__(self, **kwargs):
        super().__init__(
            soft_wrap=True, compact=True, highlight_cursor_line=False, **kwargs
        )

    def begin(self, text: str, select_all: bool = False) -> None:
        self.load_text(self._one_line(text))
        if select_all:
            self.select_all()
        else:
            self.move_cursor(self.document.end)
        self.display = True
        self.focus()

    def height_for(self, width: int) -> int:
        """Rows the current text needs in an editor `width` cells wide. Computed
        from the text rather than read off the widget, whose own wrapping only
        catches up once a new width has been laid out."""
        # One cell is kept free for the cursor, as in TextArea.wrap_width.
        doc = WrappedDocument(Document(self.text), max(1, width - 1), self.indent_width)
        return max(1, doc.height)

    @staticmethod
    def _one_line(text: str) -> str:
        """Notes are single lines: line breaks become spaces."""
        lines = text.splitlines()
        if len(lines) <= 1:
            return "".join(lines)
        return " ".join(line.strip() for line in lines if line.strip())

    def update_suggestion(self) -> None:
        at_end = self.cursor_location == self.document.end
        self.suggestion = edit_hint(self.text) if at_end else ""

    async def _on_key(self, event) -> None:
        # prevent_default keeps TextArea's own handler from also running.
        handler = {
            "enter": self.app.commit_edit,
            "escape": self.app.cancel_edit,
            "tab": self.app.indent_edit,
            "shift+tab": self.app.deindent_edit,
        }.get(event.key)
        if handler is not None:
            event.stop()
            event.prevent_default()
            handler()

    async def _on_paste(self, event) -> None:
        event.stop()
        event.prevent_default()
        self.replace(self._one_line(event.text), *self.selection, maintain_selection_offset=False)

    def on_blur(self) -> None:
        # A stray click elsewhere shouldn't strand the edit. (When the terminal
        # itself loses focus, Textual restores ours on return.)
        if self.app.app_focus:
            self.call_after_refresh(self._reclaim_focus)

    def _reclaim_focus(self) -> None:
        if self.display and self.screen.is_active:
            self.focus()
