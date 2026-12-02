# -*- coding: utf-8 -*-
"""OBS に繋がずに、wx のウィジェットを実際に作って動かす煙試験。

★run_tests.py には入れていない（wx.App を作るので重く、環境に依存する）。
手で走らせる:

    python -X utf8 tests/smoke_ui.py

ここが見ているのは**純ロジックのテストが届かない層**——一覧を作り直した
ときに選択がどこへ行くか、リネームで索引が付いてくるか、並べ替えの保存が
何を返すか。2026-09-02 のレビューで見つかった不具合は、ほぼ全部この層に
あった（テストは 1200 件すべて通っていたのに）。
"""
import io
import os
import sys
import time

os.environ["OBSNAVI_SILENT"] = "1"
os.environ["OBSNAVI_LANG"] = "ja"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wx  # noqa: E402

import speech  # noqa: E402
import ui.main_frame as mf  # noqa: E402
from core import props  # noqa: E402
from core.config import Config  # noqa: E402
from core.connection import ObsConnectError  # noqa: E402
from core.state import AudioInput, Snapshot  # noqa: E402
from ui.prop_dialog import OrderDialog  # noqa: E402

fails = []


def _refuse_connect(self, callbacks=None):
    raise ObsConnectError("煙試験では OBS に接続しない")


# ★本物の OBS には絶対に繋がない。フレームは作った 0.6 秒後に接続を
#   始める（wx.CallLater）ので、窓を出してイベントを回す試験があると、
#   利用者の OBS へ実際に接続してしまう。接続そのものを断っておく
mf.ObsConnection.connect = _refuse_connect


def check(name, cond, detail=""):
    print(("[OK] " if cond else "[NG] ") + name + ("" if cond else f" -> {detail}"))
    if not cond:
        fails.append(name)


def snap(scenes, current, inputs):
    s = Snapshot(connected=True)
    s.scenes = list(scenes)
    s.current_scene = current
    s.audio_inputs = [AudioInput(name=n, muted=False, volume_db=0.0)
                      for n in inputs]
    return s


def _sandbox_config() -> Config:
    """設定ファイルへ絶対に書かない Config を作る。

    ★これを忘れると、この煙試験が**利用者の実際の設定を既定値で
    上書きする**（フレームの中では設定変更のたびに save が走る）。
    2026-09-03 に実際にやってしまい、git から戻した。
    Config は読み込みに失敗したときのために「保存しない」状態を
    持っているので、それをそのまま使う。
    """
    cfg = Config()
    cfg._save_blocked = True
    return cfg


CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "obs_navi_config.json")
_before = (io.open(CONFIG_PATH, "rb").read()
           if os.path.exists(CONFIG_PATH) else None)

app = wx.App()
frame = mf.MainFrame(_sandbox_config())

# --- 1. シーンの選択が配信中のシーンへ飛ばない ---
frame.apply_snapshot(snap(["配信", "休憩"], "配信", ["マイク", "BGM"]))
check("最初は現在のシーンを選ぶ",
      frame.scene_list.GetStringSelection() == "配信",
      frame.scene_list.GetStringSelection())
frame.scene_list.SetStringSelection("休憩")
frame.apply_snapshot(snap(["配信", "休憩"], "配信", ["マイク", "BGM"]))
check("作り直しても選んでいたシーンのまま",
      frame.scene_list.GetStringSelection() == "休憩",
      frame.scene_list.GetStringSelection())

# --- 2. 音声入力の選択が名前で残る ---
frame.input_list.SetSelection(1)
check("BGM を選んでいる", frame._selected_input_name() == "BGM",
      frame._selected_input_name())
frame.apply_snapshot(snap(["配信", "休憩"], "配信", ["デスクトップ", "マイク", "BGM"]))
check("上に増えても同じ入力のまま", frame._selected_input_name() == "BGM",
      frame._selected_input_name())
frame.apply_snapshot(snap(["配信", "休憩"], "配信", ["マイク", "BGM"]))
check("上が消えても同じ入力のまま", frame._selected_input_name() == "BGM",
      frame._selected_input_name())
frame.apply_snapshot(snap(["配信", "休憩"], "配信", ["マイク"]))
check("消えたら先頭へ", frame._selected_input_name() == "マイク",
      frame._selected_input_name())

# --- 3. シーンのリネームで選択が残る ---
frame.apply_snapshot(snap(["配信", "休憩"], "配信", ["マイク"]))
frame.scene_list.SetStringSelection("休憩")
frame.config.list_order["scenes"] = ["休憩", "配信"]
frame._apply_scene_rename("休憩", "待機")
frame.apply_snapshot(snap(["配信", "待機"], "配信", ["マイク"]))
check("リネームしても選択が残る",
      frame.scene_list.GetStringSelection() == "待機",
      frame.scene_list.GetStringSelection())
check("並び順の設定も追従",
      frame.config.list_order["scenes"] == ["待機", "配信"],
      str(frame.config.list_order))

# --- 4. 入力のリネームで SR の索引が付いてくる ---
before = sorted(frame._sr_by_name)
frame._apply_input_rename("NVDA音声", "読み上げ音声")
check("SR索引が新しい名前になる",
      "読み上げ音声" in frame._sr_by_name and "NVDA音声" not in frame._sr_by_name,
      str(sorted(frame._sr_by_name)) + " / was " + str(before))
check("メニューを作り直しても壊れない",
      frame.GetMenuBar() is not None and frame.GetMenuBar().GetMenuCount() > 0)

# --- 5. 接続していないときの「今あるもの」 ---
check("未接続なら見えている分だけ", frame._all_item_names() == set(),
      str(frame._all_item_names()))

# --- 6. リストのメニューが4種類とも組める ---
for lst, label in ((frame.scene_list, "シーン"), (frame.item_list, "ソース"),
                   (frame.input_list, "音声入力"), (frame.filter_list, "フィルター")):
    menu = frame.build_list_menu(lst)
    check(f"{label}一覧のメニューが組める", menu.GetMenuItemCount() > 0)
    menu.Destroy()

# --- 7. 並べ替えダイアログの保存判断 ---
dlg = OrderDialog(frame, "ソース一覧の並び順", ["ゲーム", "マイク"], ["ゲーム"],
                  present={"ゲーム", "マイク", "テロップ"})
check("開いてそのままなら設定が変わらない",
      dlg.result_order() == ["ゲーム"], str(dlg.result_order()))
dlg._reset_order()
check("戻すと既定＋他シーンのぶん", dlg.rows == ["ゲーム", "マイク"], str(dlg.rows))
check("戻して既定なら空を保存", dlg.result_order() == [], str(dlg.result_order()))
dlg.Destroy()

dlg = OrderDialog(frame, "ソース一覧の並び順", ["ゲーム", "マイク"],
                  ["テロップ", "ゲーム"],
                  present={"ゲーム", "マイク", "テロップ"})
check("他シーンのソースは「今はありません」にしない",
      OrderDialog.MISSING_MARK not in dlg._row_label(0), dlg._row_label(0))
check("開いてそのままなら設定が変わらない（他シーン込み）",
      dlg.result_order() == ["テロップ", "ゲーム"], str(dlg.result_order()))
dlg._reset_order()
check("戻しても他シーンのぶんは残す",
      dlg.rows == ["ゲーム", "マイク", "テロップ"], str(dlg.rows))
check("残りがあるので明示的に保存する",
      dlg.result_order() == ["ゲーム", "マイク", "テロップ"],
      str(dlg.result_order()))
dlg.Destroy()

dlg = OrderDialog(frame, "レベル読み上げの順番", ["マイク", "BGM"], [],
                  by_name=True)
check("設定が空なら空のまま", dlg.result_order() == [], str(dlg.result_order()))
dlg.order_list.SetSelection(0)
dlg._move(1)
check("動かしたら明示的に保存", dlg.result_order() == ["マイク", "BGM"]
      or dlg.result_order() == ["BGM", "マイク"], str(dlg.result_order()))
dlg.Destroy()

# --- 配信・録画のボタンとキー（0.18.0） ---
items = list(frame.output_list.GetItems())
check("配信・録画リストに4項目、キーつき",
      items == ["配信を開始 Ctrl+S", "配信を停止 Ctrl+Shift+S",
                "録画を開始 Ctrl+R", "録画を停止 Ctrl+Shift+R"], str(items))
check("最初から先頭が選ばれている", frame.output_list.GetSelection() == 0)
# Tab 順＝パネルの子の並び順。状態欄の直後に配信・録画リスト、次にシーン一覧
focusable = [w for w in frame.panel.GetChildren() if w.AcceptsFocus()]
check("Tab順: 状態欄→配信・録画→シーン一覧",
      focusable[:3] == [frame.status_text, frame.output_list,
                        frame.scene_list],
      str([w.GetName() for w in focusable[:3]]))
check("項目の並びと実行する処理が対応",
      frame._output_actions == [frame.start_stream, frame.stop_stream,
                                frame.start_record, frame.stop_record])
ctrl_shift = wx.MOD_CONTROL | wx.MOD_SHIFT
check("Ctrl+S が配信を開始へ",
      frame._window_dispatch.get((wx.MOD_CONTROL, ord("S")))
      == frame.start_stream)
check("Ctrl+Shift+S が配信を停止へ",
      frame._window_dispatch.get((ctrl_shift, ord("S"))) == frame.stop_stream)
check("Ctrl+R が録画を開始へ",
      frame._window_dispatch.get((wx.MOD_CONTROL, ord("R")))
      == frame.start_record)
check("Ctrl+Shift+R が録画を停止へ",
      frame._window_dispatch.get((ctrl_shift, ord("R"))) == frame.stop_record)
check("キー割り当ての問題が報告されていない",
      frame._key_problems == [], str(frame._key_problems))
labels = [frame.GetMenuBar().GetMenu(0).FindItemByPosition(i).GetItemLabel()
          for i in (0, 1, 3, 4)]
check("メニューにもキーが出る",
      labels == ["配信を開始	Ctrl+S", "配信を停止	Ctrl+Shift+S",
                 "録画を開始	Ctrl+R", "録画を停止	Ctrl+Shift+R"],
      str(labels))

# --- 0.18.3: 窓の中の欄が高さ 0 に潰れない（文字の大きさ4通り） ---
# ★0.18.1 で配信・録画の一覧を足したら、起動時の窓（640×640）に入り
#   きらず、フィルター一覧が 9 ポイントでも高さ 0 になっていた。潰れた
#   欄は Tab で止まり名前も読まれるが、選んでいる項目が読まれない。
#   文字の大きさで潰れ始めが動くので
#   複数通りで見る


def _walk(w):
    yield w
    for c in w.GetChildren():
        yield from _walk(c)


def _quiet_frame():
    """グローバルキーを登録しない（動いている OBSナビとぶつけない）窓。"""
    cfg = _sandbox_config()
    cfg.global_hotkeys_enabled = False
    return mf.MainFrame(cfg)


# ★文字は画面を作る前に決める（子は作るときに親の文字を継ぐ）。作った
#   あとで欄ごとに文字を変えて FitInside や Layout を試験の側から呼ぶと、
#   素の wx.Panel でも仮想の大きさで並び直されて潰れが隠れ、直す前の
#   実装でも通ってしまった（試験が効くかを確かめたときに判明）
_font_pt = [9]
_orig_build_ui = mf.MainFrame._build_ui


def _build_ui_at_size(self):
    self.SetFont(wx.Font(_font_pt[0], wx.FONTFAMILY_DEFAULT,
                         wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
    _orig_build_ui(self)


mf.MainFrame._build_ui = _build_ui_at_size
for pt in (9, 11, 14, 18):
    _font_pt[0] = pt
    lf = _quiet_frame()
    lf.Show()
    wx.Yield()
    check(f"{pt}ポイントの文字で作れた",
          lf.filter_list.GetFont().GetPointSize() == pt,
          str(lf.filter_list.GetFont().GetPointSize()))
    flat = [f"{w.GetName()}={w.GetSize().height}"
            for w in _walk(lf.panel)
            if w is not lf.panel and w.AcceptsFocus()
            and w.GetSize().height <= 1]
    check(f"{pt}ポイントで高さ0に潰れた欄が無い", not flat, "、".join(flat))
    lf.Destroy()
    wx.Yield()
mf.MainFrame._build_ui = _orig_build_ui

# --- 0.18.3: 配信・録画のキー（2回押し・押しっぱなし・案内） ---
sent, said = [], []
_saved = {n: getattr(mf.commands, n)
          for n in ("start_stream", "stop_stream", "start_record",
                    "stop_record")}
for _n in _saved:
    setattr(mf.commands, _n, (lambda name: lambda _c: sent.append(name))(_n))
_saved_speak = speech.speak
speech.speak = lambda text, *a, **k: said.append(text)

kf = _quiet_frame()
kf._require_connection = lambda: True
kf.snapshot.streaming = True
kf.snapshot.recording = False
acts = kf._hotkey_actions()


def press(aid):
    """グローバルキーが届いたときと同じ呼び方をする。"""
    kf._run_hotkey_action(acts[aid], aid)


press("stream_stop")
check("1回目では配信を止めない", sent == [], str(sent))
check("1回目の案内は短い（キー名も秒数も言わない）",
      said[-1:] == ["もう一度押すと配信を停止します"], str(said))
press("stream_stop")
check("2回目で配信を止める", sent == ["stop_stream"], str(sent))
check("決まったらすぐ言う", "配信を停止します" in said, str(said))

sent.clear()
kf._repeat_confirm.reset()
press("stream_stop")
press("record_start")
press("stream_stop")
check("別のキー（録画の開始）を挟んだら取り消す",
      "stop_stream" not in sent, str(sent))

sent.clear()
kf._repeat_confirm.reset()
press("stream_stop")
press("stream_start")          # すでに配信中なので早めに終わる
press("stream_stop")
check("もう一方の配信キーを挟んでも取り消す",
      "stop_stream" not in sent, str(sent))

sent.clear()
kf._repeat_confirm.reset()
press("stream_stop")
kf._modal_depth = 1
press("record_start")          # 別の画面を開いているので断られる
kf._modal_depth = 0
press("stream_stop")
check("断られたキーを挟んでも取り消す", "stop_stream" not in sent, str(sent))


class FakeKey:
    """on_char_hook に渡す、キー入力の代わり。"""

    def __init__(self, code, mods=wx.MOD_NONE, repeat=False):
        self._code, self._mods, self._repeat = code, mods, repeat
        self.skipped = False

    def GetKeyCode(self):
        return self._code

    def GetModifiers(self):
        return self._mods

    def IsAutoRepeat(self):
        return self._repeat

    def Skip(self, skip=True):
        self.skipped = skip

    def DoAllowNextEvent(self):
        pass


sent.clear()
kf.on_char_hook(FakeKey(ord("R"), wx.MOD_CONTROL))
check("Ctrl+R で録画の開始を1回送る", sent == ["start_record"], str(sent))
sent.clear()
kf.on_char_hook(FakeKey(ord("R"), wx.MOD_CONTROL, repeat=True))
check("押しっぱなしのリピートでは送らない", sent == [], str(sent))

# ★スクリーンリーダー音声のキーも押しっぱなしでは動かさない。長めに押すと
#   ミュートが何度も切り替わり、声が配信に乗っているか分からなくなる
_sr_code = next(iter(kf._sr_key_codes), None)
if _sr_code is None:
    check("スクリーンリーダー音声のキーがある", False, "sr_sources が空")
else:
    _sr_hits = []
    _saved_toggle_sr = kf.toggle_sr_source
    kf.toggle_sr_source = lambda source: _sr_hits.append(source.get("name"))
    kf.on_char_hook(FakeKey(_sr_code))
    check("スクリーンリーダー音声のキーで1回切り替える",
          len(_sr_hits) == 1, str(_sr_hits))
    _ev = FakeKey(_sr_code, repeat=True)
    kf.on_char_hook(_ev)
    check("スクリーンリーダー音声のキーも押しっぱなしでは切り替えない",
          len(_sr_hits) == 1 and not _ev.skipped, str(_sr_hits))
    kf.toggle_sr_source = _saved_toggle_sr

kf.Show()
kf.Raise()
kf.output_list.SetFocus()
wx.Yield()
if wx.Window.FindFocus() is kf.output_list:
    kf.output_list.SetSelection(2)      # 録画を開始
    sent.clear()
    kf.on_char_hook(FakeKey(wx.WXK_RETURN))
    check("一覧の Enter で録画の開始を送る", sent == ["start_record"],
          str(sent))
    sent.clear()
    kf.on_char_hook(FakeKey(wx.WXK_RETURN, repeat=True))
    check("一覧の Enter も押しっぱなしでは送らない", sent == [], str(sent))
    said.clear()
    kf.on_char_hook(FakeKey(wx.WXK_WINDOWS_MENU))
    check("一覧でアプリケーションキーを押したら案内を読む",
          any("上下矢印" in t for t in said), str(said))
else:
    check("配信・録画の一覧にフォーカスを置けた", False,
          str(wx.Window.FindFocus()))

# --- 0.18.4: 「OBSナビについて」がライセンスの告知まで読む ---
# ★GPL-3.0 の「適切な法的告知」。文言は speech_format の試験が見るので、
#   ここはメニューの処理から実際に読まれること（配線）だけを見る
said.clear()
kf.on_about(None)
check("OBSナビについて でライセンスの告知を読む",
      bool(said) and "GPL 第3版" in said[-1] and "LICENSE.txt" in said[-1],
      str(said))
check("OBSナビについて で AI を使って作ったことを読む",
      bool(said) and "AI" in said[-1] and "作りました" in said[-1],
      str(said))

for _n, _fn in _saved.items():
    setattr(mf.commands, _n, _fn)
speech.speak = _saved_speak
kf.Destroy()

# --- 録画の音声トラック割り当て（0.19.0） ---
import ui.prop_dialog as pd  # noqa: E402

said2 = []
_saved_speak2 = speech.speak
speech.speak = lambda text, *a, **k: said2.append(text)
_saved_warn = speech.warn
speech.warn = lambda text, *a, **k: said2.append("[警告] " + text)
_fake = {"tracks": {"Logic": [True, True, False, False, False, False]},
         "rec": [True, True, True, True, False, False],
         "writes": []}
_saved_cmd = {n: getattr(mf.commands, n) for n in (
    "fetch_input_audio_tracks", "set_input_audio_track",
    "fetch_record_tracks", "apply_record_tracks")}
mf.commands.fetch_input_audio_tracks = (
    lambda _c, name: tuple(_fake["tracks"][name])
    if name in _fake["tracks"] else None)


def _set_track(_c, name, number, on):
    _fake["tracks"][name][number - 1] = on


def _apply_rec(_c, section, states):
    _fake["writes"].append((section, tuple(states)))
    _fake["rec"] = list(states)


mf.commands.set_input_audio_track = _set_track
mf.commands.fetch_record_tracks = lambda _c: {
    "section": "AdvOut", "tracks": tuple(_fake["rec"]), "quality": ""}
mf.commands.apply_record_tracks = _apply_rec
frame._require_connection = lambda: True

# ソースのトラックを入り切りする（トラック5は録画されていない）
said2.clear()
got = frame.apply_input_track("Logic", 5, True)
check("ソースのトラックを足して読み直す", got is not None and got[4] is True,
      str(got))
check("足したことと今の全体を言う",
      any("トラック5に出しました" in t and "今はトラック1、2、5" in t
          for t in said2), str(said2))
check("録画されないトラックなら、そのことも言う",
      any("今は録画されていません" in t for t in said2), str(said2))

# 録画するトラック: 録画中は断る
frame.snapshot.recording = True
said2.clear()
info = mf.commands.fetch_record_tracks(None)
check("録画中は録画のトラックを変えない",
      frame.apply_record_track(info, 5, True) is None
      and _fake["writes"] == [], str(said2))
check("録画中だと言う", any("録画中は" in t for t in said2), str(said2))
frame.snapshot.recording = False
said2.clear()
got = frame.apply_record_track(info, 5, True)
check("録画しないときは書いて読み直す",
      got == (True, True, True, True, True, False), str(got))
check("次の録画から効くと言う",
      any("次の録画から" in t for t in said2), str(said2))

# ★書く直前に読み直す。画面を開いたときの並び（info）を土台にすると、
#   その間に OBS 本体で変えられた分を巻き戻す
_stale = {"section": "AdvOut", "tracks": tuple(_fake["rec"]), "quality": ""}
_fake["rec"][5] = True             # OBS 本体でトラック6を足した
_fake["writes"].clear()
got = frame.apply_record_track(_stale, 5, False)
check("OBS本体で変えた分を巻き戻さない",
      got == (True, True, True, True, False, True), str(got))

# ★読めなかったら書かない。「全部オフ」とみなして1本だけ立てると、
#   もとの設定を消してしまう
_real_fetch_rec = mf.commands.fetch_record_tracks
mf.commands.fetch_record_tracks = lambda _c: {
    "section": "SimpleOutput", "tracks": None, "quality": ""}
_fake["writes"].clear()
said2.clear()
check("読めなかったら録画のトラックを書かない",
      frame.apply_record_track(_stale, 3, True) is None
      and _fake["writes"] == [], str(_fake["writes"]))
check("読めなかったと言う",
      any("読めなかった" in t for t in said2), str(said2))
pd.commands.fetch_record_tracks = mf.commands.fetch_record_tracks
_lost = pd.RecordTracksDialog(frame)
check("読めていない行をオフと読まない",
      "読めませんでした" in _lost.prop_list.GetString(0)
      and "オフ" not in _lost.prop_list.GetString(0),
      _lost.prop_list.GetString(0))
_lost.prop_list.SetSelection(2)
_lost.activate_selected()
check("読めていない行は入り切りしない", _fake["writes"] == [],
      str(_fake["writes"]))
_lost.Destroy()
mf.commands.fetch_record_tracks = _real_fetch_rec
_fake["rec"] = [True, True, True, True, True, False]   # 後ろの確かめ用に戻す
_fake["writes"].clear()

# 録画のトラック設定の画面（リスト1本。1行1トラック）
pd.commands.fetch_record_tracks = mf.commands.fetch_record_tracks
rdlg = pd.RecordTracksDialog(frame)
items = list(rdlg.prop_list.GetItems())
check("録画のトラック設定に6本と2つの行",
      len(items) == 8 and items[0] == "トラック1を録画する、オン"
      and items[5] == "トラック6を録画する、オフ", str(items))
check("一覧に名前", rdlg.prop_list.GetName() == "録画するトラック")
rdlg.prop_list.SetSelection(5)
rdlg.activate_selected()
check("Enter でトラック6を録画する",
      rdlg.prop_list.GetString(5) == "トラック6を録画する、オン",
      rdlg.prop_list.GetString(5))
rdlg.Destroy()

# まとめて読む
said2.clear()
frame.snapshot.audio_inputs = [AudioInput(name="Logic", muted=False,
                                          volume_db=0.0),
                               AudioInput(name="マイク", muted=False,
                                          volume_db=0.0)]
_fake["tracks"]["マイク"] = [False] * 6
frame.announce_tracks_overview()
check("割り当てをまとめて読む",
      any("Logic はトラック1、2、5" in t for t in said2), str(said2))
check("録画に入らないソースを言い当てる",
      any("次のソースは録画に入りません。マイク" in t for t in said2),
      str(said2))
# ★メニューは変数で持っておく（一時の wx.Menu のまま項目を引くと、
#   先に消えて空に見える）
_menu = frame.build_list_menu(frame.input_list)
labels = [it.GetItemLabelText() for it in _menu.GetMenuItems()
          if not it.IsSeparator()]
_menu.Destroy()
check("音声入力一覧の操作メニューにも入口",
      "録画のトラック割り当てを読む" in labels, str(labels))

for _n, _fn in _saved_cmd.items():
    setattr(mf.commands, _n, _fn)
pd.commands.fetch_record_tracks = _saved_cmd["fetch_record_tracks"]

# --- OBS 33 のモニタリング（オン・オフだけ。自分だけ聞く＝オン＋ミュート） ---
_saved_mon = {n: getattr(mf.commands, n) for n in (
    "apply_monitor_choice", "set_monitor_type", "fetch_monitor_type",
    "fetch_mute", "fetch_obs_version")}
_mon_sent = []


def _fake_apply(_c, name, chosen, done=None):
    _mon_sent.append(("apply", name, chosen))
    if done is not None:
        done.extend(["mute", "monitor"])
    return props.MONITOR_AND_OUTPUT, True, True


mf.commands.apply_monitor_choice = _fake_apply
mf.commands.set_monitor_type = (
    lambda _c, name, mon: _mon_sent.append(("set", name, mon)))
mf.commands.fetch_monitor_type = lambda _c, name: props.MONITOR_AND_OUTPUT
mf.commands.fetch_mute = lambda _c, name: True
frame.conn.req = object()

frame.snapshot.obs_version = "32.2.2"
said2.clear()
frame.apply_monitor_change("BGM", props.MONITOR_ONLY)
check("OBS 32 は値を送るだけ（読み上げは知らせ側）",
      _mon_sent == [("set", "BGM", props.MONITOR_ONLY)] and said2 == [],
      f"{_mon_sent} {said2}")
check("OBS 32 は読み出しをそのまま使う",
      frame.read_monitor_type("BGM") == props.MONITOR_AND_OUTPUT)

frame.snapshot.obs_version = "33.0.3"
_mon_sent.clear()
said2.clear()
frame.apply_monitor_change("BGM", props.MONITOR_ONLY)
check("OBS 33 はミュートと合わせて送る",
      _mon_sent == [("apply", "BGM", props.MONITOR_ONLY)], str(_mon_sent))
check("OBS 33 は結果を1回読む",
      len(said2) == 1 and "自分だけ聞く" in said2[0]
      and "ミュートしました" in said2[0], str(said2))
check("OBS 33 はミュートと合わせた行き先を読む",
      frame.read_monitor_type("BGM") == props.MONITOR_ONLY)
# 返ってくる知らせ（ミュートとモニタリング）は読まない
said2.clear()
frame._apply_mute_changed("BGM", True)
frame._apply_monitor_changed("BGM", props.MONITOR_AND_OUTPUT)
check("自分で変えた分の知らせは読まない", said2 == [], str(said2))
check("ミュートの状態は覚える", frame._muted.get("BGM") is True)
# 2回目からは本物の知らせ（OBS 本体のボタンなど）なので読む
frame._apply_monitor_changed("BGM", props.MONITOR_AND_OUTPUT)
check("OBS 本体で変えた知らせは、ミュートと合わせて読む",
      len(said2) == 1 and "自分だけ聞く" in said2[0], str(said2))
said2.clear()
frame._apply_mute_changed("BGM", False)
check("本物のミュートの知らせは読む",
      any("ミュートを解除しました" in t for t in said2), str(said2))
# 期限を過ぎた分は黙らせない
frame._expect_monitor_echo("BGM", ["monitor"])
frame._monitor_echo[("BGM", "monitor")] = time.monotonic() - 1
said2.clear()
frame._apply_monitor_changed("BGM", props.MONITOR_NONE)
check("期限切れの抑えは効かない", len(said2) == 1, str(said2))

# 版は接続ごとに覚え、状態の読み直しで版だけ読めなくても空にしない
frame._obs_version = ""
_snap = Snapshot(connected=True)
_snap.obs_version = "33.0.3"
frame.apply_snapshot(_snap)
_snap2 = Snapshot(connected=True)  # 版だけ読めなかった読み直し
frame.apply_snapshot(_snap2)
check("版だけ読めなくても覚えている版を使う",
      frame.monitor_on_off() and frame.snapshot.obs_version == "33.0.3",
      frame.snapshot.obs_version)

# 版が分からないまま変えない（前の送り方だと OBS 33 で配信に乗る）
frame._obs_version = ""
frame.snapshot.obs_version = ""
mf.commands.fetch_obs_version = lambda _c: ""
_mon_sent.clear()
said2.clear()
_errors = []
_saved_error = speech.error
speech.error = lambda text, *a, **k: _errors.append(text)
ok = frame.apply_monitor_change("BGM", props.MONITOR_ONLY)
check("版が分からなければ断る",
      ok is False and _mon_sent == [] and any("版が分からない" in e for e in _errors),
      f"{ok} {_mon_sent} {_errors}")
# 聞き直して分かれば、その版で送る
mf.commands.fetch_obs_version = lambda _c: "33.0.3"
_errors.clear()
ok = frame.apply_monitor_change("BGM", props.MONITOR_ONLY)
check("版を聞き直して分かれば送る",
      ok is True and _mon_sent == [("apply", "BGM", props.MONITOR_ONLY)],
      f"{ok} {_mon_sent} {_errors}")
speech.error = _saved_error

# ミュートを読めなければ、行き先を推さずに「読めませんでした」
mf.commands.fetch_mute = lambda _c, name: None
check("ミュートを読めなければ分からないと出す",
      frame.read_monitor_type("BGM") == props.MONITOR_UNREADABLE)
mf.commands.fetch_mute = lambda _c, name: True

# 設定画面: 選ぶ前と比べる前に読み直す（画面を開いている間にミュートが
# 変わっても「変更はありません」と断らない）
_state = {"mon": props.MONITOR_ONLY}
_saved_read = frame.read_monitor_type
_saved_apply_change = frame.apply_monitor_change
_applied = []
frame.read_monitor_type = lambda name: _state["mon"]


def _fake_change(name, chosen):
    _applied.append((name, chosen))
    _state["mon"] = chosen
    return True


frame.apply_monitor_change = _fake_change
_saved_pd_cmds = {n: getattr(pd.commands, n) for n in (
    "fetch_merged_settings", "fetch_property_items",
    "fetch_input_audio_tracks", "fetch_media_status")}
pd.commands.fetch_merged_settings = lambda c, n, k: {}
pd.commands.fetch_property_items = lambda c, n, k: []
pd.commands.fetch_input_audio_tracks = lambda c, n: None
pd.commands.fetch_media_status = lambda c, n: ("", None, None)
_dlg = pd.SourcePropDialog(frame, "BGM", "ffmpeg_source")
check("開いたときの行き先", _dlg.monitor_type == props.MONITOR_ONLY,
      _dlg.monitor_type)


class _FakeChoice:
    pick = 0

    def __init__(self, *a, **k):
        pass

    def SetSelection(self, i):
        pass

    def ShowModal(self):
        return wx.ID_OK

    def GetSelection(self):
        return _FakeChoice.pick

    def Destroy(self):
        pass


_saved_choice = pd.wx.SingleChoiceDialog
pd.wx.SingleChoiceDialog = _FakeChoice
# 開いている間に OBS 本体でミュートが外れた（実際は配信に乗っている）
_state["mon"] = props.MONITOR_AND_OUTPUT
_FakeChoice.pick = props.MONITOR_CHOICES.index(props.MONITOR_ONLY)
said2.clear()
_dlg._choose_monitor()
check("古い値と比べて断らず、自分だけ聞くを送る",
      _applied == [("BGM", props.MONITOR_ONLY)], f"{_applied} {said2}")
check("送ったあとの行き先を出す", _dlg.monitor_type == props.MONITOR_ONLY,
      _dlg.monitor_type)
# 失敗しても読み直す（OBS 33 では片方だけ変わっていることがある）
_applied.clear()
frame.apply_monitor_change = lambda name, chosen: (
    _state.update(mon=props.MONITOR_ONLY) or False)
_state["mon"] = props.MONITOR_NONE
_dlg.monitor_type = props.MONITOR_NONE
_FakeChoice.pick = props.MONITOR_CHOICES.index(props.MONITOR_AND_OUTPUT)
_dlg._choose_monitor()
check("失敗しても読み直して実際の行き先を出す",
      _dlg.monitor_type == props.MONITOR_ONLY, _dlg.monitor_type)
pd.wx.SingleChoiceDialog = _saved_choice
_dlg.Destroy()
for _n, _fn in _saved_pd_cmds.items():
    setattr(pd.commands, _n, _fn)
frame.read_monitor_type = _saved_read
frame.apply_monitor_change = _saved_apply_change

for _n, _fn in _saved_mon.items():
    setattr(mf.commands, _n, _fn)
frame.snapshot.obs_version = ""

# --- 配信の開始の知らせが来ないとき（YouTube の連携で配信枠が無い） ---
# ★OBS は開始の依頼に成功を返すのに、配信枠が無いと始めず、知らせも
#   来ない。黙ったままにせず、待ちの保険（_settle_stream_start）で言う
_saved_stream = {n: getattr(mf.commands, n) for n in (
    "start_stream", "fetch_stream_auth_type", "uses_multitrack_video")}
_stream_sent = []
_auth = {"type": "YouTube - RTMPS", "multitrack": False}
mf.commands.start_stream = lambda _c: _stream_sent.append("start")
mf.commands.fetch_stream_auth_type = lambda _c: _auth["type"]
mf.commands.uses_multitrack_video = lambda _c: _auth["multitrack"]
_saved_confirm = frame._confirm
frame._confirm = lambda message: True
frame.conn.req = object()
frame.snapshot.streaming = False
frame._stream_start_waiting = False

said2.clear()
frame.start_stream()
check("開始を頼んだら知らせを待つ",
      _stream_sent == ["start"] and frame._stream_start_waiting, str(_stream_sent))
check("頼んだ時点では何も言わない", said2 == [], str(said2))

# 待っている間にもう一度開始を選んでも、重ねて頼まない（OBS の確認が重なる）
said2.clear()
frame.start_stream()
check("待っている間の開始は OBS に頼まない", _stream_sent == ["start"],
      str(_stream_sent))
check("待っている間の開始はそのことを言う",
      len(said2) == 1 and "頼んでいるところ" in said2[0], str(said2))
frame.start_stream(from_global=True)
frame.start_stream(from_global=True)
check("ゲーム中のキーでも重ねて頼まない", _stream_sent == ["start"],
      str(_stream_sent))

said2.clear()
frame._settle_stream_start(frame._stream_start_seq)
check("知らせが来なければ YouTube の理由と次の操作を言う",
      len(said2) == 1 and said2[0].startswith("[警告] 配信がまだ始まりません")
      and "配信の管理" in said2[0], str(said2))
check("言ったら待ちを解く", not frame._stream_start_waiting)

said2.clear()
frame.start_stream()
frame._apply_output_state("stream", mf.STARTING, False)
frame._settle_stream_start(frame._stream_start_seq)
check("開始中の知らせが来ていれば保険は黙る",
      not any("まだ始まりません" in s for s in said2), str(said2))

# 止めた直後に開始すると、前の配信の「停止」が遅れて届く。それで待ちを
# 解いてはいけない（YouTube で配信枠が終わった直後に起きる）
said2.clear()
frame._stream_start_waiting = False
frame.start_stream()
frame._apply_output_state("stream", "OBS_WEBSOCKET_OUTPUT_STOPPING", False)
frame._apply_output_state("stream", mf.STOPPED, False)
check("前の配信の停止の知らせでは待ちを解かない", frame._stream_start_waiting)
said2.clear()
frame._settle_stream_start(frame._stream_start_seq)
check("停止の知らせのあとでも、始まらなければ言う",
      len(said2) == 1 and "まだ始まりません" in said2[0], str(said2))

# 古い待ちの保険は、新しい待ちを解かない（開始中で解けたあと、止めて
# すぐ開始し直したとき。古いタイマーがまだ残っている）
said2.clear()
frame.start_stream()
_old_seq = frame._stream_start_seq
frame._apply_output_state("stream", mf.STARTING, False)
frame.start_stream()
frame._settle_stream_start(_old_seq)
check("古い待ちの保険は、新しい待ちを解かない",
      frame._stream_start_waiting and not any("まだ" in s for s in said2),
      str(said2))
said2.clear()
frame._settle_stream_start(frame._stream_start_seq)
check("新しい待ちの保険は言う", len(said2) == 1, str(said2))

said2.clear()
_auth["type"] = ""
frame.start_stream()
frame._settle_stream_start(frame._stream_start_seq)
check("連携なし（ツイッチなど）は OBS の画面を見るよう言う",
      len(said2) == 1 and "確認やエラー" in said2[0]
      and "YouTube" not in said2[0], str(said2))

# マルチトラックビデオは「開始中」の前に設定を取りに行くので、待ちを延ばす
said2.clear()
_auth["multitrack"] = True
frame.start_stream()
frame._settle_stream_start(frame._stream_start_seq)
check("マルチトラックビデオなら最初の保険では言わずに待つ",
      said2 == [] and frame._stream_start_waiting, str(said2))
frame._settle_stream_start(frame._stream_start_seq, True)
check("延ばした分も過ぎたら言う",
      len(said2) == 1 and "まだ始まりません" in said2[0]
      and not frame._stream_start_waiting, str(said2))
_auth["multitrack"] = False

# OBSナビの設定や確認の画面を開いている間は溜めて、閉じてから読む
said2.clear()
frame._pending_warnings.clear()
frame.start_stream()
frame._modal_depth = 1
frame._settle_stream_start(frame._stream_start_seq)
check("画面を開いている間は読まずに溜める",
      said2 == [] and len(frame._pending_warnings) == 1
      and "まだ始まりません" in frame._pending_warnings[0],
      f"{said2} {frame._pending_warnings}")
frame._modal_depth = 0
frame._pending_warnings.clear()

said2.clear()
frame.start_stream()
frame.snapshot.streaming = True
frame._settle_stream_start(frame._stream_start_seq)
check("配信中なら保険は黙る", said2 == [] and not frame._stream_start_waiting,
      str(said2))
frame.snapshot.streaming = False


def _refuse_start(_c):
    raise RuntimeError("拒否された")


_errors2 = []
_saved_error2 = speech.error
speech.error = lambda text, *a, **k: _errors2.append(text)
mf.commands.start_stream = _refuse_start
frame._stream_start_waiting = False
frame.start_stream()
check("開始に失敗したら待たない（失敗だけ言う）",
      not frame._stream_start_waiting and len(_errors2) == 1, str(_errors2))

mf.commands.start_stream = lambda _c: _stream_sent.append("start")
said2.clear()
frame.start_stream()
frame._handle_disconnect("切れました")
frame._settle_stream_start(frame._stream_start_seq)
check("切断したら待ちを解き、保険は黙る",
      not frame._stream_start_waiting and said2 == [], str(said2))

# 手で再接続したときも、古い依頼の待ちを解く（つないだあとで古い警告を読まない）
frame.conn.req = object()
frame.start_stream()
frame.conn.req = None
frame.do_connect(False)
check("再接続したら待ちを解く", not frame._stream_start_waiting)
speech.error = _saved_error2
frame._confirm = _saved_confirm
for _n, _fn in _saved_stream.items():
    setattr(mf.commands, _n, _fn)

# --- プロファイルの切り替え（0.22.0） ---
# ★WebSocket からは配信中でも切り替わり、音声の設定が違うと OBS が返事を
#   止めて通信がずれる。どちらも OBS に頼む前に断ることを見る
_saved_prof = {n: getattr(mf.commands, n) for n in (
    "fetch_active_outputs", "fetch_profiles", "switch_profile",
    "fetch_profile_audio", "fetch_stream_auth_type")}
_saved_read_audio = mf.profiles.read_profile_audio
_pst = {"active": [], "current": "YouTube", "auth": "", "switched": [],
        "dialogs": [], "rows": None, "busy_during_dialog": None}
_paudio = {"YouTube": {"SampleRate": "48000", "ChannelSetup": "Stereo"},
           "ツイッチ": {"SampleRate": "48000", "ChannelSetup": "Stereo"},
           "ツイキャスゲーム": {"SampleRate": "44100", "ChannelSetup": "Stereo"}}
_pnames = ["YouTube", "ツイッチ", "ツイキャスゲーム"]
mf.commands.fetch_active_outputs = lambda _c: list(_pst["active"])
mf.commands.fetch_profiles = lambda _c: (list(_pnames), _pst["current"])
mf.commands.switch_profile = lambda _c, name: _pst["switched"].append(name)
mf.commands.fetch_profile_audio = lambda _c: dict(_paudio["YouTube"])
mf.commands.fetch_stream_auth_type = lambda _c: _pst["auth"]
mf.profiles.read_profile_audio = lambda name, base=None: _paudio.get(name)


class _ProfileChoice:
    pick = 0

    def __init__(self, _parent, _msg, _title, rows):
        _pst["dialogs"].append(1)
        _pst["rows"] = list(rows)

    def SetSelection(self, i):
        pass

    def ShowModal(self):
        if _pst["busy_during_dialog"] is not None:
            _pst["active"] = list(_pst["busy_during_dialog"])
        return wx.ID_OK

    def GetSelection(self):
        return _ProfileChoice.pick

    def Destroy(self):
        pass


_saved_mf_choice = mf.wx.SingleChoiceDialog
mf.wx.SingleChoiceDialog = _ProfileChoice
_saved_ready = frame._ready_for_dialog
frame._ready_for_dialog = lambda: True
_saved_refresh = frame.refresh_from_obs
_refreshed = []
frame.refresh_from_obs = lambda *a, **k: _refreshed.append(1)
_saved_resolve = frame.config.resolve_connection
frame.config.resolve_connection = lambda: ("localhost", 4455, "x")
frame.conn.req = object()
_errors3 = []
_saved_error3 = speech.error
speech.error = lambda text, *a, **k: _errors3.append(text)

# 配信中は、一覧を出さずに断る
said2.clear()
_pst["active"] = ["stream", "record"]
frame.on_profile_switch()
check("配信中・録画中はプロファイルを切り替えない",
      _pst["switched"] == [] and _pst["dialogs"] == []
      and len(said2) == 1 and said2[0].startswith("[警告] 配信と録画が動いている"),
      str(said2))
_pst["active"] = []

# 今のプロファイルを選んだら何もしない
said2.clear()
_ProfileChoice.pick = 0
frame.on_profile_switch()
check("一覧の行に今のプロファイルの印",
      _pst["rows"] == ["YouTube（今のプロファイル）", "ツイッチ", "ツイキャスゲーム"],
      str(_pst["rows"]))
check("今のプロファイルを選んだら頼まない",
      _pst["switched"] == [] and len(said2) == 1 and "変更はありません" in said2[0],
      str(said2))

# ツイッチを選ぶ
said2.clear()
_ProfileChoice.pick = 1
frame.on_profile_switch()
check("選んだプロファイルへの切り替えを頼む",
      _pst["switched"] == ["ツイッチ"] and frame._profile_pending == "ツイッチ",
      str(_pst["switched"]))
check("頼んだ時点では何も言わない（知らせで読む）", said2 == [], str(said2))
_seq = frame._profile_seq
_pst["current"] = "ツイッチ"
frame._apply_profile_changed("ツイッチ")
check("切り替わりの知らせで読む",
      said2 == ["プロファイル ツイッチ に切り替わりました"], str(said2))
check("知らせで状態を取り直す",
      frame.snapshot.profile == "ツイッチ" and _refreshed and not frame._profile_pending)
said2.clear()
frame._settle_profile_switch("ツイッチ", _seq)
check("知らせが来ていれば保険は黙る", said2 == [], str(said2))

# 知らせを取り逃したが、切り替わってはいた
said2.clear()
_pst["switched"].clear()
_pst["current"] = "YouTube"
_ProfileChoice.pick = 1
frame.on_profile_switch()
_pst["current"] = "ツイッチ"
frame._settle_profile_switch("ツイッチ", frame._profile_seq)
check("知らせを取り逃しても、切り替わっていれば読む",
      said2 == ["プロファイル ツイッチ に切り替わりました"], str(said2))

# 切り替わらなかった
said2.clear()
_pst["current"] = "YouTube"
frame.on_profile_switch()
frame._settle_profile_switch("ツイッチ", frame._profile_seq)
check("切り替わらなければ OBS の画面を見るよう言う",
      len(said2) == 1 and said2[0].startswith("[警告] プロファイル ツイッチ に切り替わった"),
      str(said2))

# 音声の設定が違う（OBS が再起動を求める）プロファイルは頼まない
said2.clear()
_pst["switched"].clear()
_ProfileChoice.pick = 2
frame.on_profile_switch()
check("音声の設定が違うプロファイルへは頼まない",
      _pst["switched"] == [] and len(said2) == 1
      and "サンプルレート" in said2[0] and "「プロファイル」メニュー" in said2[0],
      str(said2))

# OBS が別の PC なら相手の設定は読めない。比べずに頼む
said2.clear()
frame.config.resolve_connection = lambda: ("192.168.1.20", 4455, "x")
frame.on_profile_switch()
check("別の PC の OBS なら比べずに頼む", _pst["switched"] == ["ツイキャスゲーム"],
      str(_pst["switched"]))
frame.config.resolve_connection = lambda: ("localhost", 4455, "x")
_pst["switched"].clear()
frame._profile_pending = ""

# 選んでいる間に録画が始まった
said2.clear()
_ProfileChoice.pick = 1
_pst["busy_during_dialog"] = ["record"]
frame.on_profile_switch()
check("選んでいる間に録画が始まったら頼まない",
      _pst["switched"] == [] and len(said2) == 1 and "録画が動いている" in said2[0],
      str(said2))
_pst["busy_during_dialog"] = None
_pst["active"] = []

# YouTube の連携のプロファイルなら配信枠のことも言う（OBS 本体で替えたときも）
said2.clear()
_pst["auth"] = "YouTube - RTMPS"
frame._apply_profile_changed("YouTube")
check("YouTube の連携なら配信枠のことも言う",
      len(said2) == 1 and "配信の管理" in said2[0], str(said2))
_pst["auth"] = ""

# 切断したら待ちを解く
frame.on_profile_switch()
frame._handle_disconnect("切れました")
check("切断したらプロファイルの待ちを解く", not frame._profile_pending)
frame.conn.req = object()

# --- 0.22.0 のレビューで見つかった場面 ---
from obsws_python.error import OBSSDKTimeoutError  # noqa: E402

# 切り替えの返事が時間切れ（OBS が再起動の確認で返事を止めた）→ つなぎ直す
_reconnects = []
_saved_do_connect = frame.do_connect


def _fake_reconnect(announce=False, force=False):
    _reconnects.append(force)
    frame.conn.req = object() if _pst.get("reconnect_ok", True) else None


def _timeout_switch(_c, name):
    raise OBSSDKTimeoutError("Timeout while trying to send the request")


frame.do_connect = _fake_reconnect
mf.commands.switch_profile = _timeout_switch
frame.config.resolve_connection = lambda: ("192.168.1.20", 4455, "x")
said2.clear()
_ProfileChoice.pick = 1
frame.on_profile_switch()
check("時間切れなら OBS に接続し直す（返事のずれを消す）", _reconnects == [True],
      str(_reconnects))
check("時間切れのことと、接続し直したことを言う",
      len(said2) == 1 and "返事が来ません" in said2[0]
      and "接続し直しました" in said2[0] and not frame._profile_pending,
      str(said2))
said2.clear()
_pst["reconnect_ok"] = False
frame.on_profile_switch()
check("接続し直せなければ「OBSに再接続」を案内する",
      len(said2) == 1 and "「OBSに再接続」" in said2[0], str(said2))
_pst["reconnect_ok"] = True
frame.conn.req = object()
frame.do_connect = _saved_do_connect
mf.commands.switch_profile = lambda _c, name: _pst["switched"].append(name)
frame.config.resolve_connection = lambda: ("localhost", 4455, "x")
_pst["switched"].clear()
frame._profile_pending = ""

# 配信の開始を頼んで知らせを待っている間は、切り替えない
said2.clear()
_pst["dialogs"].clear()
frame._stream_start_waiting = True
frame.on_profile_switch()
check("配信の開始を待っている間はプロファイルを切り替えない",
      _pst["switched"] == [] and _pst["dialogs"] == []
      and len(said2) == 1 and "頼んでいるところ" in said2[0], str(said2))
frame._stream_start_waiting = False

# OBSナビの画面を開いている間に OBS 本体で替えた → 閉じてから読む
said2.clear()
_refreshed.clear()
frame._modal_depth = 1
frame._apply_profile_changed("ツイッチ")
check("画面を開いている間は読まず、取り直しもしない",
      said2 == [] and not _refreshed and frame._profile_changed_deferred == "ツイッチ",
      f"{said2} {_refreshed}")
frame._modal_depth = 0
_saved_call_after = mf.wx.CallAfter
mf.wx.CallAfter = lambda fn, *a, **k: fn(*a, **k)
try:
    frame._flush_profile_change()
finally:
    mf.wx.CallAfter = _saved_call_after
check("閉じたら読んで取り直す",
      said2 == ["プロファイル ツイッチ に切り替わりました"] and _refreshed
      and not frame._profile_changed_deferred, f"{said2} {_refreshed}")

# プロファイルの一覧だけ読めなかったときは、覚えている名前を使う
frame.snapshot.profile = "YouTube"
frame.apply_snapshot(Snapshot(connected=True))
check("一覧が1回読めなくても F5 からプロファイルの名前が消えない",
      frame.snapshot.profile == "YouTube", frame.snapshot.profile)
frame.apply_snapshot(Snapshot(connected=True, profile="ツイッチ"))
check("読めたら新しい名前にする", frame.snapshot.profile == "ツイッチ")

speech.error = _saved_error3
frame.config.resolve_connection = _saved_resolve
frame.refresh_from_obs = _saved_refresh
frame._ready_for_dialog = _saved_ready
mf.wx.SingleChoiceDialog = _saved_mf_choice
mf.profiles.read_profile_audio = _saved_read_audio
for _n, _fn in _saved_prof.items():
    setattr(mf.commands, _n, _fn)
speech.speak = _saved_speak2
speech.warn = _saved_warn

frame.Destroy()
app.Destroy()

# ★最後に必ず確かめる。設定ファイルに触っていたら、それ自体が不具合
after = (io.open(CONFIG_PATH, "rb").read()
         if os.path.exists(CONFIG_PATH) else None)
check("設定ファイルに書き込んでいない", after == _before,
      "obs_navi_config.json が書き換わった")

print("FAILS:", fails)
sys.exit(1 if fails else 0)
