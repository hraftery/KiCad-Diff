"""Unit tests for the interactive yes/no prompt helper.

The webserver prompt must default to "no", and it must not block when stdin
cannot answer (piped input, CI, editor integrations). These stay wx-free.
"""

import sys

import cli_prompt


class FakeStdin:
    def __init__(self, interactive):
        self.interactive = interactive

    def isatty(self):
        return self.interactive


def test_non_interactive_stdin_returns_the_default(monkeypatch):
    monkeypatch.setattr(sys, "stdin", FakeStdin(False))

    assert cli_prompt.ask_yes_no("Start?") is False
    assert cli_prompt.ask_yes_no("Start?", default=True) is True


def test_blank_answer_accepts_the_default(monkeypatch):
    monkeypatch.setattr(sys, "stdin", FakeStdin(True))
    monkeypatch.setattr("builtins.input", lambda _prompt: "")

    assert cli_prompt.ask_yes_no("Start?") is False
    assert cli_prompt.ask_yes_no("Start?", default=True) is True


def test_explicit_answers(monkeypatch):
    monkeypatch.setattr(sys, "stdin", FakeStdin(True))
    answers = iter(["y", "Yes", "n", "no", "what"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))

    assert cli_prompt.ask_yes_no("Start?") is True
    assert cli_prompt.ask_yes_no("Start?") is True
    assert cli_prompt.ask_yes_no("Start?") is False
    assert cli_prompt.ask_yes_no("Start?") is False
    assert cli_prompt.ask_yes_no("Start?") is False


def test_eof_returns_the_default(monkeypatch):
    monkeypatch.setattr(sys, "stdin", FakeStdin(True))

    def raise_eof(_prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)

    assert cli_prompt.ask_yes_no("Start?") is False
