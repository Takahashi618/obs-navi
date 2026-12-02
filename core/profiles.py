# -*- coding: utf-8 -*-
"""OBS のプロファイル（配信先・出力・音声の設定のまとまり）の切り替え。

wx に依存しない部分をここに置く。OBS との通信は core/commands.py。

★OBSナビから切り替えてよいかを決める決まりが2つある（OBS 33.0.3 の
  ソースで確認）:

1. 出力が動いている間は切り替えない。OBS の画面では、配信・録画・
   リプレイバッファ・仮想カメラのどれかが動いている間はプロファイルの
   メニューが選べなくなる（OBSBasic::OnActivate）。ところが WebSocket の
   SetCurrentProfile は、そのメニューの項目を直接動かす
   （obs_frontend_set_current_profile が QAction::trigger を呼ぶ）ので、
   止められずに切り替わってしまう。
2. 音声の設定（ChannelSetup・SampleRate）が今と違うプロファイルへは
   切り替えない。OBS は切り替えたあとで「再起動が必要です」と尋ね
   （OBSBasic::GetRestartRequirements）、答えるまで SetCurrentProfile の
   返事を止める。OBSナビの通信の部品（obsws-python）は返事を要求の番号で
   見分けず、届いた順に受け取るので、5 秒で時間切れになったあと、以後の
   返事が1つずつずれてしまう。
"""
from __future__ import annotations

import configparser
from pathlib import Path

# 動いている出力の種類（commands.fetch_active_outputs が返す）
OUTPUT_STREAM = "stream"
OUTPUT_RECORD = "record"
OUTPUT_REPLAY = "replay"
OUTPUT_VIRTUALCAM = "virtualcam"
OUTPUTS = (OUTPUT_STREAM, OUTPUT_RECORD, OUTPUT_REPLAY, OUTPUT_VIRTUALCAM)

# 再起動が要る理由（restart_requirements が返す）
NEEDS_CHANNELS = "channels"
NEEDS_SAMPLE_RATE = "sample_rate"

AUDIO_KEYS = ("ChannelSetup", "SampleRate")


def profiles_dir() -> Path:
    """プロファイルのフォルダが並んでいる場所。"""
    from .config import obs_config_dir  # 循環参照を避けるため関数内 import
    return obs_config_dir() / "basic" / "profiles"


def _read_ini(path: Path) -> configparser.RawConfigParser | None:
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str  # キーの大文字・小文字を保つ
    try:
        with open(path, encoding="utf-8-sig") as fh:
            cp.read_file(fh)
    except (OSError, UnicodeDecodeError, configparser.Error):
        return None
    return cp


def read_profile_audio(name: str, base: Path | None = None) -> dict | None:
    """プロファイルの音声の設定を、OBS の設定ファイルから読む。

    返すのは {"ChannelSetup": ..., "SampleRate": ...}（書かれていない
    キーは入れない）。プロファイルが見つからない・読めないときは None。

    ★フォルダの名前はプロファイルの名前と同じとは限らない（使えない
    文字は置き換えられる。名前を変えてもフォルダは古い名前のまま）。
    basic.ini の [General] Name で探す。Name の無い設定ファイルだけ、
    フォルダの名前で探す。
    """
    base = profiles_dir() if base is None else Path(base)
    try:
        dirs = [d for d in base.iterdir() if d.is_dir()]
    except OSError:
        return None
    by_dir = None
    for d in dirs:
        cp = _read_ini(d / "basic.ini")
        if cp is None:
            continue
        if cp.has_option("General", "Name"):
            if cp.get("General", "Name") == name:
                return _audio_of(cp)
        elif d.name == name:
            # ★フォルダの名前で拾うのは Name が無いときだけ。名前を変えた
            #   プロファイルはフォルダの名前が古いまま残るので、Name が
            #   別ならそれは別のプロファイル（レビューで判明）
            by_dir = cp
    return _audio_of(by_dir) if by_dir is not None else None


def _audio_of(cp: configparser.RawConfigParser) -> dict:
    out = {}
    for key in AUDIO_KEYS:
        if cp.has_option("Audio", key):
            out[key] = cp.get("Audio", key).strip()
    return out


def restart_requirements(current: dict, target: dict) -> list[str]:
    """切り替えると OBS が再起動を求めるか。求める理由の並びを返す。

    OBS の GetRestartRequirements と同じ決まり: スピーカーの設定は両方に
    値があって違えば、サンプルレートは両方が 0 以外で違えば、再起動が要る。
    """
    reasons: list[str] = []
    old_ch = str(current.get("ChannelSetup", "") or "")
    new_ch = str(target.get("ChannelSetup", "") or "")
    if old_ch and new_ch and old_ch != new_ch:
        reasons.append(NEEDS_CHANNELS)
    old_sr = _to_int(current.get("SampleRate"))
    new_sr = _to_int(target.get("SampleRate"))
    if old_sr and new_sr and old_sr != new_sr:
        reasons.append(NEEDS_SAMPLE_RATE)
    return reasons


def _to_int(value) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0
