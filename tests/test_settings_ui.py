"""The settings window, driven for real but invisible (background mode: off to the side,
transparent, click-through, never activated), so these tests never take the focus from
whatever the user is doing. The window is built with `layout=False` (see the `ui` fixture):
its widgets exist and can be read, but Tk never measures or paints them."""
import json
import tkinter as tk

import pytest

from biraflow import config
from biraflow.config import Paths, Settings
from biraflow.store import Dictionary, History
from biraflow.textproc import Replacement


class Stub:
    pass


@pytest.fixture
def root(tk_root):
    return tk_root


def _window(tmp_path, monkeypatch, root, layout: bool, **kw):
    """Build the settings window for a test. `layout` goes straight to SettingsWindow: the
    tests here read widget state (values, texts, which manager holds a widget), never
    pixels, so they skip the first layout and paint, which costs seconds per window on a
    busy PC."""
    from biraflow import settings_ui

    paths = Paths(tmp_path, tmp_path)
    paths.ensure()
    monkeypatch.setattr(settings_ui.setup_local, "has_nvidia_gpu", lambda: False)
    app = Stub()
    app.root, app.paths, app.enabled = root, paths, True
    app.controller = Stub()
    app.controller.settings, _ = config.load_settings(paths)
    app.controller.history = History(paths.history)
    app.settings_window = None
    app.engine_summary = lambda: "Transcrição: local · Limpeza: none"
    app.start_capture = app.stop_capture = app.open_settings_file = lambda *a: None
    app.open_data_folder = app.open_log = app.open_readme = lambda *a: None
    app.applied = []
    app.apply_settings = lambda *a: app.applied.append(a)
    app.reopened = 0
    app.show_settings = lambda *a: setattr(app, "reopened", app.reopened + 1)
    app.state = {}
    w = settings_ui.SettingsWindow(app, background=True, layout=layout, **kw)
    yield w, app, paths, root
    if w.top.winfo_exists():
        w.close()


@pytest.fixture
def ui(tmp_path, monkeypatch, root):
    """The window with its widget tree only: nothing measured, mapped or painted."""
    yield from _window(tmp_path, monkeypatch, root, layout=False)


@pytest.fixture
def ui_shown(tmp_path, monkeypatch, root):
    """The same window, laid out and mapped off-screen. Only for a test that looks at the
    window itself (its geometry, what Tk has mapped), not at its content."""
    yield from _window(tmp_path, monkeypatch, root, layout=True)


@pytest.fixture
def ui_lazy(tmp_path, monkeypatch, root):
    """Built the way the real window is: the start page first, the others later."""
    yield from _window(tmp_path, monkeypatch, root, layout=False, lazy=True)


def test_lazy_window_builds_pages_on_demand(ui_lazy):
    from biraflow.settings_ui import NAV_KEYS

    w, app, *_ = ui_lazy
    assert list(dict(w.pages)) == ["general"]           # only the start page before the window shows
    assert "history" in w.pages                          # the tray can still open any page
    w.show("history")
    built = list(dict(w.pages))
    assert built == list(NAV_KEYS[:NAV_KEYS.index("history") + 1])   # in order: later pages reach into earlier ones
    assert w.collect() == app.controller.settings       # Salvar before the rest was built
    assert list(dict(w.pages)) == list(NAV_KEYS)


def test_lazy_window_closes_before_every_page_exists(ui_lazy):
    w, *_ = ui_lazy
    assert not w.dirty()                                 # nothing changed yet: closing asks nothing
    w.close()                                            # no AttributeError from a page not built yet
    assert not w.top.winfo_exists()


def test_every_page_builds_and_collects_the_same_settings(ui):
    w, app, *_ = ui
    for key in w.pages:
        w.show(key)
    assert w.collect() == app.controller.settings
    assert not w.dirty()


def test_changes_are_detected_and_saved(ui):
    w, app, *_ = ui
    w.v_sounds.set(not w.v_sounds.get())
    assert w.dirty()
    w.save()
    settings = app.applied[0][0]
    assert settings.ui.sounds is not app.controller.settings.ui.sounds


def test_the_language_picker_reopens_the_window_in_the_new_language(ui):
    """Changing the language is the one setting that needs the window to be rebuilt."""
    from biraflow import i18n

    w, app, *_ = ui
    w.show("general")
    assert w.c_language.get() == "auto"
    w.c_language.var.set("English")      # what the user picks in the drop-down
    assert w.c_language.get() == "en"
    w.save()
    assert app.applied[0][0].ui.language == "en"
    assert app.reopened == 1
    assert i18n.language() == "en"
    i18n.set_language("pt-BR")     # the other tests expect the source language


def test_handsfree_shortcut_is_optional_and_validated(ui):
    from biraflow.hotkey import ChordCapture

    w, app, *_ = ui
    assert w.collect().hotkey.handsfree_keys == ""
    for spec in ("ctrl+win", "lalt", "shift+alt+z", "ctrl+win+f9", "esc"):
        w.f_handsfree.var.set(spec)
        with pytest.raises(ValueError, match="hotkey"):
            w.collect()
    capture = ChordCapture()
    app.start_capture = lambda: capture
    w.f_handsfree.start()
    capture.feed(0x78, True)
    capture.feed(0x78, False)
    w.f_handsfree._poll()
    assert w.howto["handsfree"].cget("text") == "F9"
    assert w.collect().hotkey.handsfree_keys == "f9"
    w.f_handsfree.var.set("")
    assert w.collect().hotkey.handsfree_keys == ""
    w.f_handsfree.var.set("ctrl+f9")
    w.save()
    assert app.applied[0][0].hotkey.handsfree_keys == "ctrl+f9"


def test_translation_shortcut_and_history_review(ui, monkeypatch):
    from biraflow import review
    w, app, *_ = ui
    w.f_translation.var.set("f9")
    w.f_handsfree.var.set("f9")
    with pytest.raises(ValueError, match="hotkey"):
        w.collect()
    w.f_translation.var.set("ctrl+f10")
    assert w.collect().hotkey.translation_keys == "ctrl+f10"
    h = app.controller.history
    item = h.add(raw="orig", text="Mensagem original", app="test", mode="hold", seconds=1)
    calls = []
    monkeypatch.setattr(review, "open_review", lambda *args: calls.append(args[-1]))
    w._history_refresh()
    w.tree_hist.selection_set(item["id"])
    w._history_rewrite()
    assert calls == ["Mensagem original"] and h.entries() == [item]


def test_hotkey_shows_keycaps(ui):
    w, *_ = ui
    caps = [c.cget("text") for c in w.f_hotkey.keycap.winfo_children()]
    assert caps == ["Ctrl", "+", "Win"]
    w.f_command.var.set("")
    assert [c.cget("text") for c in w.f_command.keycap.winfo_children()] == ["Desativado"]


def test_dictionary_rows_empty_state_and_keyboard(ui):
    w, *_ = ui
    w.show("dictionary")
    assert w.tree_rep.empty.winfo_manager() == "place"        # "Nenhuma correção ainda"
    w.v_heard.set("ese")
    w.v_write.set("esse")
    w._rep_add()
    assert w.tree_rep.get_children() == ("0",) and w.tree_rep.empty.winfo_manager() == ""
    w.tree_rep.selection_set("0")
    w._rep_remove()
    assert w.dictionary.replacements == []


def _apply_to_disk(app, paths):
    """Make the stub app.apply_settings behave like the real one for settings/dictionary."""
    def apply(settings, env_updates, enabled, autostart_on, dictionary=None):
        app.applied.append((settings, env_updates, enabled, autostart_on, dictionary))
        if dictionary is not None:
            dictionary.save(paths.dictionary)
        config.save_settings(paths, settings)
    app.apply_settings = apply


def test_dictionary_export_and_import(ui, tmp_path, monkeypatch):
    from tkinter import filedialog, messagebox

    w, app, paths, _ = ui
    _apply_to_disk(app, paths)
    paths.env.write_text("GROQ_API_KEY=segredo\n", encoding="utf-8")
    w.dictionary.add_replacements([Replacement("github", "GitHub")])
    out = tmp_path / "dic.json"
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: str(out))
    w._dict_export()
    text = out.read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["version"] == 1 and data["app_version"]
    assert data["replacements"] == [{"heard": "github", "write": "GitHub"}]
    assert data["settings"]["hotkey"]["keys"]
    assert "GROQ_API_KEY" not in text and "segredo" not in text   # API keys never go in the backup
    # an old export (no version/settings) still imports, merging by default
    data.pop("version")
    data.pop("settings")
    data["replacements"].append({"heard": "ese", "write": "esse"})
    data["snippets"] = [{"trigger": "assinatura", "text": "Bira"}]
    data["vocabulary"] = ["Kayth"]
    out.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(out))
    no = lambda *a, **k: False                  # merge; keep settings
    monkeypatch.setattr(messagebox, "askyesno", no)
    monkeypatch.setattr(messagebox, "askyesnocancel", no)
    w._dict_import()
    assert [(r.heard, r.write) for r in w.dictionary.replacements] == [("github", "GitHub"), ("ese", "esse")]
    assert w.dictionary.snippets[0].trigger == "assinatura"
    assert "Kayth" in w.t_vocab.get("1.0", "end")
    # saved now, without pressing Salvar
    assert [(r.heard, r.write) for r in Dictionary.load(paths.dictionary).replacements] == [
        ("github", "GitHub"), ("ese", "esse")]
    assert "Kayth" in config.load_settings(paths)[0].transcription.vocabulary


def test_import_merge_keeps_learning_done_while_window_was_open(ui, tmp_path, monkeypatch):
    from tkinter import filedialog, messagebox

    w, app, paths, _ = ui
    _apply_to_disk(app, paths)
    w._dictionary_at_open = {}
    Dictionary([Replacement("cloud", "Claude")], []).save(paths.dictionary)   # learned meanwhile
    out = tmp_path / "backup.json"
    out.write_text(json.dumps({"version": 1, "replacements": [{"heard": "ese", "write": "esse"}]}),
                   encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(out))
    no = lambda *a, **k: False
    monkeypatch.setattr(messagebox, "askyesno", no)
    monkeypatch.setattr(messagebox, "askyesnocancel", no)
    w._dict_import()
    assert {(r.heard, r.write) for r in w.dictionary.replacements} == {
        ("cloud", "Claude"), ("ese", "esse")}
    assert {(r.heard, r.write) for r in Dictionary.load(paths.dictionary).replacements} == {
        ("cloud", "Claude"), ("ese", "esse")}


def test_canceling_import_dialogs_changes_nothing(ui, tmp_path, monkeypatch):
    from tkinter import filedialog, messagebox

    w, app, paths, _ = ui
    _apply_to_disk(app, paths)
    w.dictionary.add_replacements([Replacement("antigo", "velho")])
    out = tmp_path / "backup.json"
    out.write_text(json.dumps({"version": 1, "replacements": [{"heard": "novo", "write": "novo"}]}),
                   encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(out))
    cancel = lambda *a, **k: None                # X / Esc on the dialog
    monkeypatch.setattr(messagebox, "askyesno", cancel)
    monkeypatch.setattr(messagebox, "askyesnocancel", cancel)
    w._dict_import()
    assert [(r.heard, r.write) for r in w.dictionary.replacements] == [("antigo", "velho")]
    assert not paths.dictionary.exists()


def test_backup_import_can_replace_dictionary_and_restore_settings(ui, tmp_path, monkeypatch):
    from tkinter import filedialog, messagebox

    w, app, paths, _ = ui
    _apply_to_disk(app, paths)
    w.dictionary.add_replacements([Replacement("antigo", "velho")])
    backup = Settings()
    backup.hotkey.keys = "lalt"
    backup.ui.sounds = not w.s.ui.sounds
    data = {"version": 1, "settings": __import__("dataclasses").asdict(backup),
            "vocabulary": ["Kayth"],
            "replacements": [{"heard": "kate", "write": "Kayth"}],
            "snippets": []}
    out = tmp_path / "backup.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(out))
    yes = lambda *a, **k: True                   # replace; restore settings
    monkeypatch.setattr(messagebox, "askyesno", yes)
    monkeypatch.setattr(messagebox, "askyesnocancel", yes)
    w._dict_import()
    assert [(r.heard, r.write) for r in w.dictionary.replacements] == [("kate", "Kayth")]
    assert w.dictionary.snippets == []
    assert not w.top.winfo_exists()                  # settings were applied; window closes
    settings, env, enabled, autostart, dictionary = app.applied[0]
    assert settings.hotkey.keys == "lalt" and settings.ui.sounds == backup.ui.sounds
    assert settings.transcription.vocabulary == ["Kayth"]
    assert env == {} and enabled is None and autostart is None
    assert [(r.heard, r.write) for r in Dictionary.load(paths.dictionary).replacements] == [("kate", "Kayth")]


def test_dictionary_restore_from_automatic_backup(ui, monkeypatch):
    from tkinter import messagebox

    from biraflow.store import backup_dictionary_path

    w, app, paths, _ = ui
    w.dictionary.add_replacements([Replacement("ese", "esse")])
    w.dictionary.save(paths.dictionary)
    w.dictionary.add_replacements([Replacement("github", "GitHub")])
    w.dictionary.save(paths.dictionary)
    assert backup_dictionary_path(paths.dictionary).is_file()
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    w._dict_restore()
    assert [(r.heard, r.write) for r in w.dictionary.replacements] == [("ese", "esse")]
    assert [(r.heard, r.write) for r in Dictionary.load(paths.dictionary).replacements] == [("ese", "esse")]
    assert w.tree_rep.get_children() == ("0",)
    assert "restaurado" in w.l_backup.cget("text")


@pytest.mark.parametrize("payload", [
    {"version": 1, "replacements": "nao-e-lista"},
    {"version": 1},                                          # nothing recognized: no wipe
    {"version": True, "replacements": []},                   # bool is not a version
    {"version": 1, "replacements": [{"heard": None, "write": "x"}]},
    [1, 2, 3],
])
def test_import_rejects_invalid_backup(ui, tmp_path, monkeypatch, payload):
    from tkinter import filedialog, messagebox

    w, *_ = ui
    out = tmp_path / "ruim.json"
    out.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(filedialog, "askopenfilename", lambda **k: str(out))
    no = lambda *a, **k: False
    monkeypatch.setattr(messagebox, "askyesno", no)
    monkeypatch.setattr(messagebox, "askyesnocancel", no)
    w._dict_import()
    assert "inv" in w.l_backup.cget("text").lower()
    assert w.dictionary.replacements == []


def test_saving_settings_keeps_learning_and_unlearning_done_while_window_was_open(ui):
    w, app, paths, _ = ui
    # at open: github -> GitHub and cloud -> Claude
    w.dictionary.replacements = [Replacement("github", "GitHub"), Replacement("cloud", "Claude")]
    w._dictionary_at_open = {"github": "GitHub", "cloud": "Claude"}
    # meanwhile the controller learned a new rule, corrected github and undid "cloud"
    Dictionary([Replacement("github", "GitHub.com"), Replacement("ese", "esse")], []).save(paths.dictionary)
    # and the user added a rule in the open window
    w.dictionary.add_replacements([Replacement("kate", "Kayth")])
    w.save()
    saved = app.applied[0][4]
    assert {(r.heard, r.write) for r in saved.replacements} == {
        ("github", "GitHub.com"), ("ese", "esse"), ("kate", "Kayth")}


def test_alt_hotkey_shows_a_conflict_warning(ui, monkeypatch):
    w, app, paths, _ = ui
    assert "Alt+Tab" not in w.f_command.status.cget("text")   # default command/paste fields stay quiet
    assert "Alt+Tab" not in w.f_paste.status.cget("text")
    w.f_hotkey.var.set("alt")
    assert "Alt" in " ".join(c.cget("text") for c in w.f_hotkey.keycap.winfo_children())
    assert "Alt+Tab" in w.f_hotkey.status.cget("text")
    w.f_hotkey.var.set("ralt")
    assert "AltGr" in w.f_hotkey.status.cget("text")
    w.f_hotkey.var.set("f9")
    assert "Alt+Tab" not in w.f_hotkey.status.cget("text")


def test_quick_keys_warn_and_clear_without_saving(ui):
    w, *_ = ui
    w.f_handsfree.var.set("f9")
    w.f_translation.var.set("ctrl+f9")
    assert "Mãos livres" in w.f_translation.status.cget("text")
    assert "Traduzir por voz" in w.f_handsfree.status.cget("text")
    w.f_translation.clear_button.invoke()
    assert w.f_translation.clear_button.instate(["disabled"])
    assert w.f_handsfree.status.cget("style") == "CardMuted.TLabel"


def test_capture_ends_on_page_change(ui):
    from biraflow.hotkey import ChordCapture
    w, app, *_ = ui
    w.show("hotkey")
    app.start_capture = ChordCapture
    w.f_translation.start()
    assert w.save_button.instate(["disabled"])
    w.save()
    assert not app.applied
    w.show("history")
    assert w.f_translation.capture is None and w.active_field is None
    assert not w.save_button.instate(["disabled"])


def test_history_clears_stale_text_and_recovers_from_copy_error(ui, monkeypatch):
    from biraflow import inserter
    from tkinter import messagebox
    w, app, *_ = ui
    app.controller.history.add(raw="fala", text="Texto de teste", app="app.exe", mode="hold", seconds=2)
    w.show("history")
    w._first_result()
    w._history_select()
    assert "Texto de teste" in w.t_hist_detail.get("1.0", "end")
    def busy(*args):
        raise inserter.ClipboardError("busy")
    monkeypatch.setattr(inserter, "set_text", busy)
    w._history_copy()
    assert "ocupada" in w.l_hist_detail.cget("text")
    w.v_search.set("ausente")
    assert not w.t_hist_detail.get("1.0", "end-1c")
    assert "0 de 1" in w.hist_count.cget("text")
    w.clear_search.invoke()
    w._first_result()
    monkeypatch.setattr(messagebox, "askyesno", lambda *args, **kw: False)
    w._history_delete()
    assert w.history.entries()
    monkeypatch.setattr(messagebox, "askyesno", lambda *args, **kw: True)
    w._history_delete()
    assert not w.history.entries()


def test_history_search_by_app_and_export(ui, tmp_path, monkeypatch):
    from tkinter import filedialog

    w, app, *_ = ui
    h = app.controller.history
    h.add(raw="oi", text="Oi, tudo bem?", app="WhatsApp.exe", mode="hold", seconds=1.0)
    h.add(raw="x", text="git status", app="WindowsTerminal.exe", mode="hold", seconds=1.0)
    w.show("history")
    assert len(w.tree_hist.get_children()) == 2
    w.v_search.set("whatsapp")
    rows = [w.tree_hist.item(i, "values") for i in w.tree_hist.get_children()]
    assert len(rows) == 1 and rows[0][1] == "WhatsApp"
    w.v_search.set("zzz")
    assert w.tree_hist.empty.winfo_manager() == "place"
    out = tmp_path / "h.csv"
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: str(out))
    w._history_export()
    text = out.read_text(encoding="utf-8-sig")
    assert "Oi, tudo bem?" in text and "Terminal" in text


def test_new_microphone_options_round_trip(ui):
    w, *_ = ui
    w.v_ready.set(True)
    w.v_hf_silence.set("120")
    s = w.collect()
    assert s.recording.keep_mic_ready == 30 and s.recording.handsfree_silence_stop == 120
    w.v_hf_silence.set("abc")
    with pytest.raises(ValueError):
        w.collect()


def test_restore_defaults_and_geometry_memory(ui_shown, monkeypatch):
    from tkinter import messagebox

    w, app, paths, _ = ui_shown
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    w.background = False            # behave like the real window for close()
    w._restore_defaults()
    assert app.applied and app.applied[0][0] == Settings()
    assert "settings_geometry" in config.load_state(paths)


def test_level_meter_colors(root):
    from biraflow.settings_ui import DARK, LevelMeter

    m = LevelMeter(root, DARK, lambda n: n)
    m.set(1.0)
    colors = [m.canvas.itemcget(i, "fill") for i in m.items]
    assert colors[0] == DARK.ok and colors[-1] == DARK.error
    m.set(0)
    assert all(m.canvas.itemcget(i, "fill") == DARK.border for i in m.items)
    m.canvas.destroy()


def test_app_label():
    from biraflow.settings_ui import app_label

    assert app_label("adr-workspace.exe") == "Adr Workspace"
    assert app_label("msedge.exe") == "Edge"
    assert app_label("") == "—"


def test_responsive_quick_actions(ui_shown):
    w, *_ = ui_shown

    def visible(widget):
        assert widget.winfo_ismapped()
        x, y = widget.winfo_rootx() - w.top.winfo_rootx(), widget.winfo_rooty() - w.top.winfo_rooty()
        assert 0 <= x <= w.top.winfo_width() - widget.winfo_width()
        assert 0 <= y <= w.top.winfo_height() - widget.winfo_height()

    for width, height in [(560, 400), (800, 520), (1020, 760), (1280, 860), (620, 460)]:
        w.top.geometry(f"{w.px(width)}x{w.px(height)}+0+0")
        w._nav_to("general")
        w.top.update()
        visible(w.save_button)
        if width < 900:
            visible(w.section)
        for button in w.quick.values():
            visible(button)
        for key, name in [("translation", "f_translation"), ("handsfree", "f_handsfree"),
                          ("rewrite", "e_search"), ("styles", None)]:
            w.quick[key].invoke()
            w.top.update()
            if key == "rewrite":
                assert w.current == "history"
                visible(w.e_search)
                for action in w.b_hist:
                    visible(action)
            elif name:
                assert w.current == "hotkey"
                visible(getattr(w, name).button)
                assert w.active_field is None
            else:
                assert w.current == "styles"
            w._nav_to("general")
            w.top.update()


def test_keyboard_moves_between_pages_and_buttons_need_a_selection(ui):
    w, *_ = ui
    w.show("general")
    w._nav_step(1)
    assert w.current == "hotkey"
    w._nav_step(-2)
    assert w.current == "about"           # wraps around
    w._find_in_history()
    assert w.current == "history"
    assert all(b.instate(["disabled"]) for b in w.b_hist)       # nothing selected yet
    assert w.b_rep_remove.instate(["disabled"])


def test_wake_phrase_hint_warns_about_short_phrases(ui):
    w, *_ = ui
    w.v_wake_phrase.set("Bira")
    assert "Uma palavra só" in w.l_wake_phrase.cget("text")
    w.v_wake_phrase.set("Ei")
    assert "4 letras" in w.l_wake_phrase.cget("text")
    w.v_wake_phrase.set("Ei Bira")
    assert "Duas palavras" in w.l_wake_phrase.cget("text")


def test_meeting_tab_collects_values(ui):                                   # T5.12 (docs/PLANO-REUNIOES.md)
    w, *_ = ui
    w.show("meeting")
    w.v_meet_system.set(False)
    w.v_meet_keep.set(False)
    w.v_meet_notes.set(False)
    w.v_meet_hours.set("6")
    m = w.collect().meeting
    assert (m.system_audio, m.keep_audio, m.auto_notes, m.max_hours) == (False, False, False, 6)
    w.v_meet_hours.set("9")
    with pytest.raises(ValueError) as e:
        w.collect()
    assert e.value.args[0] == "meeting" and "entre 1 e 8" in e.value.args[1]


def test_restore_defaults_after_a_preview_keeps_the_default_pill(ui, monkeypatch):
    from tkinter import messagebox

    w, app, *_ = ui
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    pill = Stub()
    pill.position, pill.size = "top", "large"
    app.ui = Stub()
    app.ui.pill = pill
    w._placement_saved = ("top", "large")      # "Ver como fica" moved the pill before
    app.apply_settings = lambda s, *a: setattr(pill, "position", s.ui.position)
    w._restore_defaults()
    assert pill.position == Settings().ui.position



def test_background_work_never_touches_a_closed_window():
    import threading

    from biraflow.settings_ui import SettingsWindow

    class Top:
        alive = True

        def winfo_exists(self):
            return self.alive

        def after(self, ms, fn):
            pending.append(fn)

    pending, calls = [], []
    w = Stub()
    w.top = Top()
    gate = threading.Event()
    thread = SettingsWindow._background(w, gate.wait, lambda: calls.append("done"), lambda: calls.append("tick"))
    assert calls == ["tick"] and len(pending) == 1          # still running: it polls again later
    gate.set()
    thread.join(2)
    pending.pop()()
    assert calls == ["tick", "tick", "done"] and not pending
    gate.clear()
    thread = SettingsWindow._background(w, gate.wait, lambda: calls.append("late"))
    w.top.alive = False                                      # the window closed meanwhile
    gate.set()
    thread.join(2)
    pending.pop()()
    assert "late" not in calls and not pending
