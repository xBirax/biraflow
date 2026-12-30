import json
import time
from unittest.mock import Mock

import pytest

from biraflow import appcontext, destination, review
from biraflow.cancel import CancelToken, Cancelled
from biraflow.cleanup import CleanupError
from biraflow.config import Paths, Settings


def test_marker_matches_workspace_format():
    assert review.inserter.review_marker("Olá, Ana!\r\nR$ 50", "es") == (
        b"es:ba6ac889155ae659159014098d33a6323a77e813d207baa1ce5cc5cdceec5e34")


def test_workspace_unavailable_is_not_a_generic_window(monkeypatch):
    ctx = appcontext.AppContext("biraworkspace.exe", "BiraWorkspace")
    for data in (b"", b"{}", b"null", b"not json", b'{"key":"invalid"}'):
        monkeypatch.setattr(destination, "_read_pipe", lambda _: data)
        field = destination.capture(ctx, 0)
        assert field == destination.Destination() and not destination.matches(field, 0)
    assert destination.capture(appcontext.AppContext("notepad.exe"), 0) is None


def test_same_window_but_new_chat_or_translation_setting(monkeypatch):
    ctx = appcontext.AppContext("biraworkspace.exe")
    data = {"key":"a"*64, "category":"personal", "translation":"off"}
    monkeypatch.setattr(destination, "_read_pipe", lambda _: json.dumps(data).encode())
    monkeypatch.setattr(destination.win32, "foreground_root", lambda: 100)
    monkeypatch.setattr(appcontext, "foreground", lambda: ctx)
    field = destination.capture(ctx, 100)
    assert field.key and destination.matches(field, 100)
    data["translation"] = "en"
    assert not destination.matches(field, 100)
    data.update(translation="off", key="b"*64)
    assert not destination.matches(field, 100)


@pytest.mark.parametrize("mode", list(review.MODES))
def test_generate_sends_only_selected_text(mode):
    cleaner = Mock(active=True)
    cleaner.command.return_value = "Resultado"
    token = CancelToken()
    assert review.generate(cleaner, mode, "Fatura de R$ 120", token) == "Resultado"
    instruction, text, used_token = cleaner.command.call_args.args
    assert text == "Fatura de R$ 120" and used_token is token
    assert instruction.startswith(review.MODES[mode][1])


def test_review_needs_provider_and_respects_cancel():
    cleaner = Mock(active=False)
    token = CancelToken()
    with pytest.raises(CleanupError):
        review.generate(cleaner, "en", "texto", token)
    token.cancel()
    with pytest.raises(Cancelled):
        review.generate(cleaner, "es", "texto", token)
    cleaner.command.assert_not_called()


def test_review_window_requires_confirmation_and_preserves_original(tk_root, tmp_path, monkeypatch):
    from tkinter import ttk, Text
    paths = Paths(tmp_path, tmp_path)
    cleaner = Mock(active=True, provider="offline")
    cleaner.command.return_value = "English 50"
    copied = Mock()
    monkeypatch.setattr(review, "load_env", lambda _: {})
    monkeypatch.setattr(review, "Cleaner", lambda *_: cleaner)
    monkeypatch.setattr(review.inserter, "set_text", copied)
    dlg = review.open_review(tk_root, paths, Settings(), "Original 50", voice=True, background=True)
    try:
        box = dlg.winfo_children()[0]
        original,result = [w for w in box.winfo_children() if isinstance(w,Text)]
        buttons = {w.cget("text"):w for f in box.winfo_children() for w in f.winfo_children() if isinstance(w,ttk.Button)}
        assert buttons["Copiar versão"].instate(["disabled"])
        buttons["Gerar versão"].invoke()
        deadline = time.monotonic()+3
        while time.monotonic()<deadline and buttons["Copiar versão"].instate(["disabled"]):
            tk_root.update()
            time.sleep(.01)
        assert original.get("1.0","end-1c") == "Original 50"
        assert result.get("1.0","end-1c") == "English 50"
        copied.assert_not_called()
        result.insert("end","!")
        buttons["Copiar versão"].invoke()
        copied.assert_called_once_with("English 50!", keep_in_history=False, reviewed_language="en")
        choice = next(w for f in box.winfo_children() for w in f.winfo_children() if isinstance(w,ttk.Combobox))
        choice.current(1)
        choice.event_generate("<<ComboboxSelected>>")
        assert not result.get("1.0", "end-1c")
        assert buttons["Copiar versão"].instate(["disabled"])
        choice.current(0)
        choice.event_generate("<<ComboboxSelected>>")
        assert result.get("1.0", "end-1c") == "English 50!"
        for response in (RuntimeError("offline"), "  ", "Second draft"):
            cleaner.command.side_effect = [response]
            buttons["Gerar versão"].invoke()
            deadline = time.monotonic()+3
            while time.monotonic()<deadline and buttons["Gerar versão"].instate(["disabled"]):
                tk_root.update()
                time.sleep(.01)
            assert not buttons["Gerar versão"].instate(["disabled"])
            if response == "Second draft":
                assert result.get("1.0", "end-1c") == response
                result.edit_undo()
            assert result.get("1.0", "end-1c") == "English 50!"
        result.delete("1.0", "end")
        tk_root.update()
        assert buttons["Copiar versão"].instate(["disabled"])
        copied.assert_called_once()
    finally:
        dlg.destroy()
