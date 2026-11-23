"""Configuration management for Forest."""

import json
import logging
import os

DEFAULT_CONFIG = {
    "default_theme": "forest",
    "log_level": "INFO",
    "undo_depth": 50,
    "auto_save": True,
    "auto_save_interval": 5,
    "margin_width": 30,
    "scroll_margin": 5,
    "external_reload_interval": 2,
    # Experimental :autocomplete / :perspective — the (base) model to query.
    # A URL ending in /api/generate uses Ollama's API; any other is treated as
    # OpenAI-style /v1/completions (llama.cpp, vLLM, ...). See llm.py.
    "llm_url": "http://localhost:11434/api/generate",
    "llm_model": "gemma4-12b-base",
    # Put before every prompt: Gemma base models need <bos>; use "" for
    # models or servers that add their own start token.
    "llm_prompt_prefix": "<bos>",
    # Soft cap (characters) on surrounding context included in the prompt.
    "llm_context_chars": 6000,
}


class Config:
    """Manages application configuration from config.json."""

    def __init__(self, config_path=None):
        if config_path is None:
            # Default to config.json in project root
            config_path = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "config.json")
            )

        self.config_path = config_path
        self.data = self._load_config()

    def _load_config(self):
        """Load config from file, falling back to defaults."""
        if not os.path.exists(self.config_path):
            logging.info(f"No config file found at {self.config_path}, using defaults")
            return DEFAULT_CONFIG.copy()

        try:
            with open(self.config_path, "r") as f:
                user_config = json.load(f)

            # Merge with defaults (user config overrides defaults)
            config = DEFAULT_CONFIG.copy()
            config.update(user_config)

            logging.info(f"Loaded config from {self.config_path}")
            return config
        except Exception as e:
            logging.warning(f"Error loading config: {e}, using defaults")
            return DEFAULT_CONFIG.copy()

    def get(self, key, default=None):
        """Get a config value."""
        return self.data.get(key, default)

    def save(self):
        """Save current config to file."""
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w") as f:
                json.dump(self.data, f, indent=4)
            logging.info(f"Saved config to {self.config_path}")
        except Exception as e:
            logging.error(f"Error saving config: {e}")

    def __getattr__(self, name):
        if name in DEFAULT_CONFIG:
            return self.data.get(name, DEFAULT_CONFIG[name])
        raise AttributeError(name)

    @property
    def margin_width(self):
        return max(0, int(self.get("margin_width", 30)))

    @property
    def scroll_margin(self):
        return max(0, int(self.get("scroll_margin", 5)))

    @property
    def external_reload_interval(self):
        # Seconds between polls for external edits to the open tree file.
        # 0 disables the feature.
        return max(0, int(self.get("external_reload_interval", 2)))
