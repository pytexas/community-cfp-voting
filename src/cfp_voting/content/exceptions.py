"""Errors raised while loading talks and config."""


class ContentError(Exception):
    """The talks file or the config file cannot be used.

    The message names the file, the entry, and what to fix. It never holds a
    field's value, because a rejected field may carry speaker details.
    """
