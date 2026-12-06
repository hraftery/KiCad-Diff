"""Small helpers for interactive command-line questions.

Kept free of wx and KiCad so the prompt handling can be tested without
starting the GUI stack.
"""

import sys


def ask_yes_no(question, default=False):
    """Ask a yes/no question, returning ``default`` for a blank answer.

    The prompt shows the default, so pressing Enter agrees with it. A
    non-interactive stdin (piped input, CI, an editor integration) cannot
    answer, so it returns ``default`` instead of blocking forever.
    """

    hint = " [Y/n] " if default else " [y/N] "

    try:
        interactive = sys.stdin.isatty()
    except (AttributeError, OSError):
        interactive = False

    if not interactive:
        return default

    try:
        answer = input(question + hint).strip().lower()
    except EOFError:
        return default

    if answer == "":
        return default

    return answer in ("y", "yes")
