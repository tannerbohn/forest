"""
Theme definitions for Forest note-taking app.

To switch themes, set default_theme in config.json
"""

from textual.theme import Theme

# ============================================================================
# FOREST (Default) - warm cozy forest with unique electric blue highlight
# ============================================================================
forest_bkg = "#110d08"  # rich dark soil
forest = Theme(
    name="forest",
    primary="#2b2418",  # warm brown for selected line in info table
    secondary="#18aee9",  # same as HLF
    foreground="#d0c6a8",  # aged parchment by firelight
    background=forest_bkg,  # background margins color
    surface=forest_bkg,  # main background
    panel="#2a2215",  # warm bark-brown header/footer
    variables={
        "block-cursor-text-style": "none",
        "block-cursor-blurred-text-style": "none",
        "footer-key-foreground": "white",
        "input-selection-background": "white 15%",
        "dim-text": "#4a4232",  # fallen leaves - completed notes
        "HL1": "#8aad6e",  # same as age-color-0 - primary highlight
        "HLF": "#18aee9",  # focus highlight (H)
        "HL2": "#deb650",  # dappled sunlight - ideas
        "HL3": "#d16835",  # glowing embers - high importance
        "cursor-arrow": "white",  # current-line indicator
        "default-arrow": "#6b5d45",  # warm brown line marker
        "age-color-0": "#8aad6e",  # new growth - fresh notes
        "age-color-1": "#6b5d45",  # aging bark
        "age-color-2": "#1a1610",  # fading into dark earth
        "age-column-bg": forest_bkg,  # age strip background
        "find-text-bg": "#4d4130",  # warm amber background for :f matches
        "SNBG0": "#d8c8a0",  # birch bark parchment
        "SNBG1": "#9cc88c",  # moss / fern frond
        "SNBG2": "#e8c060",  # honey lamplight
        "SNBG3": "#d89878",  # autumn terracotta
        "SNBG4": "#c4d4a8",  # sage lichen
        "SNBG5": "#88b8c0",  # misty creek
        "SNBGR": "#2a2215",  # warm bark (matches panel)
    },
)


# ============================================================================
# FOREST LIGHT - warm cozy forest, light mode analog
# ============================================================================
forest_light_bkg = "#d4c7ae"  # sunlit parchment
forest_light = Theme(
    name="forest_light",
    primary="#c4b898",  # warm tan for selected line in info table
    secondary="#0878b8",  # same as HLF
    foreground="#2a2215",  # dark bark text
    background=forest_light_bkg,  # sunlit parchment
    surface=forest_light_bkg,  # main background
    panel="#bfb49a",  # warm bark/linen header/footer
    variables={
        "block-cursor-text-style": "none",
        "block-cursor-blurred-text-style": "none",
        "footer-key-foreground": "#2a2215",
        "input-selection-background": "#2a2215 15%",
        "dim-text": "#a89878",  # faded parchment - completed notes
        "HL1": "#5a8a3e",  # same as age-color-0 - primary highlight
        "HLF": "#0878b8",  # focus highlight (H)
        "HL2": "#a68520",  # deeper gold - ideas
        "HL3": "#b84f20",  # deeper ember - high importance
        "cursor-arrow": "#2a2215",  # dark bark indicator
        "default-arrow": "#b8a882",  # lighter warm brown line marker
        "age-color-0": "#5a8a3e",  # deeper green - fresh notes
        "age-color-1": "#a89870",  # lighter bark
        "age-color-2": "#c8c0a8",  # fading into background
        "age-column-bg": forest_light_bkg,  # age strip background
        "find-text-bg": "#c8b878",  # warm amber background for :f matches
        "SNBG0": "#d8c8a0",  # birch bark parchment
        "SNBG1": "#9cc88c",  # moss / fern frond
        "SNBG2": "#e8c060",  # honey lamplight
        "SNBG3": "#d89878",  # autumn terracotta
        "SNBG4": "#c4d4a8",  # sage lichen
        "SNBG5": "#88b8c0",  # misty creek
        "SNBGR": "#bfb49a",  # warm bark (matches panel)
    },
)


# ============================================================================
# VERVE - Cool purple/neon palette with creative spark accents
# ============================================================================
verve = Theme(
    name="verve",
    primary="#4d2b5e",  # Rich plum; provides a deep but "living" foundation
    foreground="#e0def4",  # Soft lavender-white; reduces eye strain while maintaining the cool tone
    background="#191724",  # Desaturated midnight; provides high contrast for neon accents
    surface="#191724",  # Consistent deep backdrop
    panel="#26233a",  # Slightly lighter indigo for structural distinction
    variables={
        "block-cursor-text-style": "none",
        "block-cursor-blurred-text-style": "none",
        "footer-key-foreground": "#eb6f92",  # Punchy rose accent
        "input-selection-background": "white 20%",
        "dim-text": "#6e6a86",  # Muted slate for completed tasks
        "HL1": "#ebbcba",  # same as age-color-0 - primary highlight
        "HLF": "#9ccfd8",  # focus highlight (H)
        "HL2": "#f6c177",  # Saffron/Gold (Creative Spark 2)
        "HL3": "#eb6f92",  # Energetic Rose (Creative Spark 3)
        "cursor-arrow": "#c4a7e7",  # Bright lilac indicator
        "default-arrow": "#56526e",  # Low-profile bridge between primary and background
        "age-color-0": "#ebbcba",  # Soft coral for new notes
        "age-color-1": "#31748f",  # Deep pine for mid-age
        "age-color-2": "#191724",  # Matching background for oldest notes
        "age-column-bg": "#191724",
        "find-text-bg": "#3d3460",  # rich purple background for :f matches
        "SNBG0": "#9ccfd8",  # foam green
        "SNBG1": "#eb6f92",  # energetic rose
        "SNBG2": "#f6c177",  # saffron gold
        "SNBG3": "#c4a7e7",  # bright lilac
        "SNBG4": "#ebbcba",  # soft coral
        "SNBG5": "#3e8fb0",  # deep teal-blue
        "SNBGR": "#26233a",  # indigo panel (matches panel)
    },
)


# ============================================================================
# BLUE CRT - cyan phosphor monitor; highlights step up in brightness
# ============================================================================
blue_crt_bkg = "#0d171a"  # near-black glass with a faint phosphor glow
blue_crt = Theme(
    name="blue_crt",
    primary="#0d3a45",  # dim cyan wash for selected line in info table
    secondary="#08a7ee",  # the guiding color
    foreground="#08a7ee",  # lit phosphor - the guiding color itself
    background=blue_crt_bkg,  # background margins color
    surface=blue_crt_bkg,  # main background
    panel="#0e2a30",  # lifted glow for header/footer
    variables={
        "block-cursor-text-style": "none",
        "block-cursor-blurred-text-style": "none",
        "footer-key-foreground": "#14f7ff",
        "input-selection-background": "#08a7ee 20%",
        "dim-text": "#1a5566",  # burnt-in, barely lit - completed notes
        "HL1": "#14f7ff",  # same as age-color-0 - primary highlight
        "HLF": "#14f7ff",  # focus highlight (H)
        "HL2": "#7ffaff",  # brighter - ideas
        "HL3": "#e8fdff",  # white-hot beam bloom - high importance
        "cursor-arrow": "#e8fdff",  # current-line indicator
        "default-arrow": "#245f6e",  # low-profile line marker
        "age-color-0": "#14f7ff",  # bright phosphor - fresh notes
        "age-color-1": "#245f6e",  # aging
        "age-color-2": "#0d2126",  # faded into the glass
        "age-column-bg": blue_crt_bkg,  # age strip background
        "find-text-bg": "#153f49",  # cyan wash for :f matches
        "SNBG0": "#02c7e6",
        "SNBG1": "#7fe2f2",
        "SNBG2": "#4fb8cc",
        "SNBG3": "#a8ecf7",
        "SNBG4": "#2d8c9e",
        "SNBG5": "#d6f7fd",
        "SNBGR": "#0e2b30",  # lifted glow (matches panel)
    },
)


# ============================================================================
# Theme Registry
# ============================================================================
# All available themes - these will be registered with Textual
THEMES = {
    "forest": forest,
    "forest_light": forest_light,
    "verve": verve,
    "blue_crt": blue_crt,
}

# ============================================================================
# Regex-based Text Coloring
# ============================================================================
# List of (pattern, formatting) tuples for applying regex-based text formatting
# https://textual.textualize.io/guide/content/
#
# Examples:
# - (r"\?", "#ff4d00") - Color all question marks orange
# - (r"@\w+", "bold") - make @mentions bold
#
# Note: Patterns are applied in order
TEXT_COLOR_REGEX_LIST = [
    (r"^ (\!.*)", "#919191"),
    (r"\b\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?\b", "dim"),
    (r"\*.*\*", "bold"),
    (r"^ (>.*)", "dim"),
    (r"(\[\[.*?\]\])", "dim"),
    (r"::", "dim"),
    (r"^ (Option \d+)", "dim"),
    # (r"(\[\[.*?\]\])", "u"),
    # (r"TODO|FIXME", "#ff0000"),  # Color TODO/FIXME red
    # (r"(?i)\b(What|How|Why|If|Could|Is)\b", "bold"),
]
