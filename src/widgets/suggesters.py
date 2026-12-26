from textual.suggester import Suggester

import perspectives
from subtrees import SUBTREES


def edit_hint(value: str) -> str:
    """Syntax hint to show after `value` while editing a note."""
    if value.endswith("#"):
        return "T- | #sum | #max | #min | #avg"
    if value.endswith("$"):
        return "variable=value | $variable_inc=value | $variable_dec=value"
    return ""


class CommandSuggester(Suggester):

    def __init__(self):
        super().__init__()
        self.placeholder = (
            "help | run | timer <duration> | insert <name> | "
            "j+ <text> | collapse | ?/?* <query> | random/random* | sn/sn* [filter] | snr | "
            "archive set|unset|show|hide | doodle clear | reload | autocomplete | "
            "perspective <who> [question]"
        )

    async def get_suggestion(self, value: None | str) -> None | str:

        if not value:
            # Show all available commands with syntax hints
            return self.placeholder

        # Smart auto-completion for partial commands
        value_lower = value.lower()

        if "help".startswith(value_lower):
            return "help"

        if "run".startswith(value_lower):
            return "run"

        if "reload".startswith(value_lower):
            return "reload"

        if "j+".startswith(value_lower):
            return "j+ <journal entry text>"

        if value == "?":
            return "? <local query regex> | ?*/?? <global query regex> | (use empty query to find similar notes)"
        if value in ["?*", "??"]:
            return (
                value
                + " <global query regex> | (use empty query to find similar notes)"
            )

        # Show example durations when user types "timer "
        if "timer ".startswith(value_lower):
            return "timer 5m | 25m | 1h | 5m 3x | cancel"

        if "timer cancel".startswith(value_lower):
            return "timer cancel"

        if value_lower == "snr":
            return "snr"
        if "collapse".startswith(value_lower):
            return "collapse"

        if "random".startswith(value_lower):
            return "random (context) | random* (global)"

        if "sn".startswith(value_lower):
            return "sn [filter] (context) | sn* [filter] (global) | snr (recover)"

        if "archive ".startswith(value_lower) or value_lower.startswith("archive"):
            # Filter optoins based on what's been typed
            partial = value[8:]  # Get text after "archive "
            matching = [
                name
                for name in ["set", "unset", "show", "hide"]
                if name.startswith(partial)
            ]
            if matching:
                return "archive " + " | ".join(sorted(matching))

        if "autocomplete".startswith(value_lower):
            return "autocomplete"

        if "perspective ".startswith(value_lower) or value_lower.startswith("perspective "):
            # Complete the persona name; once past it (typing the question), stay quiet.
            partial = value[len("perspective "):]
            if " " not in partial:
                matching = [n for n in perspectives.names() if n.startswith(partial.lower())]
                if len(matching) == 1:
                    return "perspective " + matching[0]
                if matching:
                    return "perspective " + " | ".join(matching)

        # Show and filter subtree options when user types "insert"
        if "insert ".startswith(value_lower) or value_lower.startswith("insert"):
            # Filter subtrees based on what's been typed
            partial = value[7:].upper()  # Get text after "insert "
            matching = [name for name in SUBTREES.keys() if name.startswith(partial)]
            if matching:
                return "insert " + " | ".join(sorted(matching))

        if "doodle ".startswith(value_lower) or value_lower.startswith("doodle"):
            # Filter optoins based on what's been typed
            partial = value[7:]  # Get text after "doodle "
            matching = [name for name in ["clear"] if name.startswith(partial)]
            if matching:
                return "doodle " + " | ".join(sorted(matching))

        return None
