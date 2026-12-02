# -*- coding: utf-8 -*-
"""プロファイルの切り替えのテスト（core/profiles.py と、その要求・読み上げ）。

★守っていること:
- 音声の設定が違うプロファイルを見分けること。OBS は切り替えたあとで
  再起動を求め、答えるまで返事を止めるので、通信がずれる
- 出力が動いているかを読むこと。WebSocket からは配信中でも切り替わる
- プロファイルの名前とフォルダの名前が違っても、設定ファイルを探せること
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import commands, profiles, speech_format  # noqa: E402
from core.state import Snapshot  # noqa: E402

_results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    _results.append((name, bool(cond), detail))


def _write(base: Path, folder: str, text: str, bom: bool = True) -> None:
    d = base / folder
    d.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    (d / "basic.ini").write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)


def test_restart_requirements() -> None:
    same = {"ChannelSetup": "Stereo", "SampleRate": "48000"}
    check("同じ音声の設定なら再起動は要らない",
          profiles.restart_requirements(same, dict(same)) == [])
    got = profiles.restart_requirements(
        same, {"ChannelSetup": "Stereo", "SampleRate": "44100"})
    check("サンプルレートが違えば再起動が要る",
          got == [profiles.NEEDS_SAMPLE_RATE], str(got))
    got = profiles.restart_requirements(
        same, {"ChannelSetup": "5.1", "SampleRate": "48000"})
    check("チャンネルが違えば再起動が要る",
          got == [profiles.NEEDS_CHANNELS], str(got))
    got = profiles.restart_requirements(
        same, {"ChannelSetup": "Mono", "SampleRate": "44100"})
    check("両方違えば両方", got == [profiles.NEEDS_CHANNELS,
                                     profiles.NEEDS_SAMPLE_RATE], str(got))
    # OBS と同じく、片方に値が無ければ比べない
    check("相手に値が無ければ比べない",
          profiles.restart_requirements(same, {}) == [])
    check("サンプルレートが 0・読めないなら比べない",
          profiles.restart_requirements(
              same, {"SampleRate": "0"}) == []
          and profiles.restart_requirements(
              {"SampleRate": "abc"}, {"SampleRate": "44100"}) == [])


def test_read_profile_audio() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        _write(base, "YouTube",
               "[General]\nName=YouTube\n\n[Audio]\nSampleRate=48000\n"
               "ChannelSetup=Stereo\n")
        # フォルダの名前とプロファイルの名前が違う（使えない文字の置き換え）
        _write(base, "Game_Stream",
               "[General]\nName=Game/Stream\n\n[Audio]\nSampleRate=44100\n",
               bom=False)
        # [General] Name の無い古い形。フォルダの名前で探す
        _write(base, "ツイッチ", "[Audio]\nSampleRate=48000\n")
        got = profiles.read_profile_audio("YouTube", base)
        check("名前で探して音声の設定を読む",
              got == {"ChannelSetup": "Stereo", "SampleRate": "48000"}, str(got))
        got = profiles.read_profile_audio("Game/Stream", base)
        check("フォルダの名前が違っても Name で見つける",
              got == {"SampleRate": "44100"}, str(got))
        got = profiles.read_profile_audio("ツイッチ", base)
        check("Name が無ければフォルダの名前で見つける",
              got == {"SampleRate": "48000"}, str(got))
        check("無いプロファイルは None",
              profiles.read_profile_audio("無い", base) is None)
        # 名前を変えたプロファイル: フォルダは古い名前「配信」のまま、Name は「録画用」。
        # あとで作った新しい「配信」は別のフォルダ（配信_2）にある
        _write(base, "配信", "[General]\nName=録画用\n\n[Audio]\nSampleRate=44100\n")
        _write(base, "配信_2", "[General]\nName=配信\n\n[Audio]\nSampleRate=48000\n")
        got = profiles.read_profile_audio("配信", base)
        check("フォルダの名前が同じでも、Name が別なら使わない",
              got == {"SampleRate": "48000"}, str(got))
        _write(base, "練習", "[General]\nName=本番\n\n[Audio]\nSampleRate=44100\n")
        check("Name が別のフォルダしか無ければ見つからない",
              profiles.read_profile_audio("練習", base) is None)
        (base / "壊れた").mkdir()
        (base / "壊れた" / "basic.ini").write_bytes(b"\xff\xfe\x00broken")
        check("読めない設定ファイルがあっても止まらない",
              profiles.read_profile_audio("YouTube", base) is not None)
    check("フォルダが無ければ None",
          profiles.read_profile_audio("YouTube", Path(tmp) / "nothing") is None)


class FakeClient:
    def __init__(self, stream=False, record=False, replay=None, vcam=None,
                 profiles_list=None, current="", audio=None):
        self.stream, self.record = stream, record
        self.replay, self.vcam = replay, vcam
        self.profiles_list = profiles_list or []
        self.current = current
        self.audio = audio or {}
        self.switched: list[str] = []

    def get_stream_status(self):
        return SimpleNamespace(output_active=self.stream)

    def get_record_status(self):
        return SimpleNamespace(output_active=self.record)

    def get_replay_buffer_status(self):
        if self.replay is None:
            raise RuntimeError("604 Replay buffer is not available")
        return SimpleNamespace(output_active=self.replay)

    def get_virtual_cam_status(self):
        if self.vcam is None:
            raise RuntimeError("not available")
        return SimpleNamespace(output_active=self.vcam)

    def get_profile_list(self):
        return SimpleNamespace(profiles=self.profiles_list,
                               current_profile_name=self.current)

    def get_profile_parameter(self, category, name):
        value = self.audio.get(name) if category == "Audio" else None
        return SimpleNamespace(parameter_value=value,
                               default_parameter_value=None)

    def set_current_profile(self, name):
        self.switched.append(name)


def test_commands() -> None:
    c = FakeClient(profiles_list=["YouTube", "ツイッチ"], current="YouTube")
    check("プロファイルの一覧と今のプロファイル",
          commands.fetch_profiles(c) == (["YouTube", "ツイッチ"], "YouTube"))

    class Boom:
        def get_profile_list(self):
            raise RuntimeError("切断")

    check("読めなければ空", commands.fetch_profiles(Boom()) == ([], ""))

    check("何も動いていない", commands.fetch_active_outputs(FakeClient()) == [])
    got = commands.fetch_active_outputs(
        FakeClient(stream=True, record=True, replay=True, vcam=True))
    check("動いている出力を全部挙げる", got == list(profiles.OUTPUTS), str(got))
    check("リプレイバッファ・仮想カメラが使えない設定でも止まらない",
          commands.fetch_active_outputs(FakeClient(record=True))
          == [profiles.OUTPUT_RECORD])

    # 出力の一覧で見る（リプレイバッファが無効なら一覧に出ない）
    class WithList(FakeClient):
        def __init__(self, outputs, **kw):
            super().__init__(**kw)
            self.outputs = outputs
            self.status_calls = 0

        def get_output_list(self):
            return SimpleNamespace(outputs=self.outputs)

        def get_replay_buffer_status(self):
            self.status_calls += 1
            return super().get_replay_buffer_status()

    c = WithList([{"outputName": "adv_file_output", "outputKind": "ffmpeg_muxer",
                   "outputActive": False},
                  {"outputName": "virtualcam_output",
                   "outputKind": "virtualcam_output", "outputActive": True}])
    got = commands.fetch_active_outputs(c)
    check("出力の一覧で仮想カメラを見つける",
          got == [profiles.OUTPUT_VIRTUALCAM], str(got))
    check("一覧が読めればリプレイバッファの状態は聞かない（エラーの記録を残さない）",
          c.status_calls == 0)
    c = WithList([{"outputName": "Replay Buffer", "outputKind": "replay_buffer",
                   "outputActive": True}], stream=True)
    got = commands.fetch_active_outputs(c)
    check("出力の一覧でリプレイバッファを見つける",
          got == [profiles.OUTPUT_STREAM, profiles.OUTPUT_REPLAY], str(got))

    class NoStream(FakeClient):
        def get_stream_status(self):
            raise RuntimeError("切断")

    try:
        commands.fetch_active_outputs(NoStream())
        ok = False
    except RuntimeError:
        ok = True
    check("配信の状態が読めなければ例外（分からないまま切り替えない）", ok)

    c = FakeClient(audio={"SampleRate": "48000", "ChannelSetup": "Stereo"})
    check("今のプロファイルの音声の設定",
          commands.fetch_profile_audio(c)
          == {"ChannelSetup": "Stereo", "SampleRate": "48000"})
    commands.switch_profile(c, "ツイッチ")
    check("切り替えを頼む", c.switched == ["ツイッチ"])



def test_speech() -> None:
    check("一覧の行は今のプロファイルに印",
          speech_format.profile_row("YouTube", True) == "YouTube（今のプロファイル）"
          and speech_format.profile_row("ツイッチ", False) == "ツイッチ")
    s = speech_format.profile_busy_speech([profiles.OUTPUT_STREAM])
    check("配信中は断る文", s.startswith("配信が動いているため") and "止めてから" in s, s)
    s = speech_format.profile_busy_speech(
        [profiles.OUTPUT_STREAM, profiles.OUTPUT_RECORD, profiles.OUTPUT_VIRTUALCAM])
    check("いくつも動いていれば全部言う",
          s.startswith("配信、録画と仮想カメラが動いているため"), s)
    s = speech_format.profile_restart_speech("ツイキャス", [profiles.NEEDS_SAMPLE_RATE])
    check("再起動が要るときは理由と、OBS で切り替えることを言う",
          "サンプルレート" in s and "「プロファイル」メニュー" in s
          and "ツイキャス" in s, s)
    s = speech_format.profile_restart_speech("X", [])
    check("理由が分からないときも言葉が重ならない",
          "音声の設定が今と違う" in s and "音声の音声" not in s, s)
    from core.connection import is_timeout_error
    from obsws_python.error import OBSSDKTimeoutError
    check("時間切れを見分ける",
          is_timeout_error(OBSSDKTimeoutError("timeout"))
          and not is_timeout_error(RuntimeError("other")))
    s = speech_format.profile_changed_speech("YouTube", True)
    check("YouTube の連携なら配信枠のことも言う",
          s.startswith("プロファイル YouTube に切り替わりました")
          and "配信の管理" in s, s)
    s = speech_format.profile_changed_speech("ツイッチ", False)
    check("連携でなければ名前だけ",
          s == "プロファイル ツイッチ に切り替わりました", s)
    s = speech_format.profile_not_changed_speech("ツイッチ")
    check("確かめられないときは OBS の画面を見るよう言う",
          "ツイッチ" in s and "確認" in s, s)

    snap = Snapshot(connected=True, current_scene="シーン", profile="YouTube")
    s = speech_format.state_summary(snap)
    check("F5 の状態にプロファイルを読む",
          s.endswith("現在のシーン シーン、プロファイル YouTube"), s)
    snap.profile = ""
    check("プロファイルが分からなければ言わない",
          "プロファイル" not in speech_format.state_summary(snap))


TESTS = [
    test_restart_requirements,
    test_read_profile_audio,
    test_commands,
    test_speech,
]


def results() -> list[tuple[str, bool, str]]:
    return _results


def run() -> tuple[int, int]:
    _results.clear()
    for fn in TESTS:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(f"{fn.__name__} が例外", False, repr(exc))
    passed = sum(1 for _n, ok, _d in _results if ok)
    return passed, len(_results) - passed


if __name__ == "__main__":
    p, f = run()
    for name, ok, detail in _results:
        print(("[OK] " if ok else "[NG] ") + name + ("" if ok else f" -> {detail}"))
    print(f"{p} passed, {f} failed")
