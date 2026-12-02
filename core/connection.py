# -*- coding: utf-8 -*-
"""OBS WebSocket への接続管理。

ReqClient（操作・取得）と EventClient（イベント購読）をまとめて扱う。
イベントは obsws-python 側のスレッドで届くため、UI層はコールバック内で
wx.CallAfter などを使って自分のスレッドへ載せ替えること。
"""
from __future__ import annotations

from typing import Callable

import obsws_python as obs
from obsws_python.error import OBSSDKError, OBSSDKTimeoutError
from obsws_python.subs import Subs

from .config import Config, obs_in_safe_mode
from .i18n import tr


class ObsConnectError(Exception):
    """OBSへ接続できなかったことを表す。message は日本語の説明文。"""


def safe_mode_message() -> str:
    """OBS がセーフモードで WebSocket を止めているときの案内文。"""
    return tr("OBSがセーフモードで動いているため、接続できません。"
              "OBS 33 からは、セーフモードではWebSocketサーバーが起動しません。"
              "OBSのヘルプメニューから「通常モードで再起動」を選び、"
              "「はい」を押してください",
              "Could not connect because OBS is running in Safe Mode. "
              "Since OBS 33, the WebSocket server does not start in Safe Mode. "
              "In the OBS Help menu, choose Restart in Normal Mode, "
              "then choose Yes")


def is_local_host(host: str) -> bool:
    """接続先がこの PC か（OBS の記録とプロセスを手元で調べてよいか）。"""
    h = str(host or "").strip().lower().strip("[]")
    return h in ("", "localhost", "::1") or h.startswith("127.")


def is_timeout_error(exc: BaseException) -> bool:
    """OBS の返事が時間内に来なかったか。

    ★obsws-python の ReqClient は返事を要求の番号で見分けず、送ったあと
    次に届いたものを受け取る。時間切れのあとに遅れて届いた返事は、次の
    要求が受け取ってしまい、以後の返事が1つずつずれる。時間切れになったら
    接続し直すこと。
    """
    return isinstance(exc, OBSSDKTimeoutError)


def _unreachable(default: str, host: str = "localhost") -> str:
    """つながらなかったときの文。セーフモードが原因ならそれを言う。

    目で OBS の題名（「セーフモード」と出る）を見られないので、
    「OBSが起動しているか確認してください」だけだと、動いているのに
    なぜつながらないのか分からない。手元で調べられるのは、この PC の
    OBS だけ。別の PC へつなぐ設定なら調べない。
    """
    if is_local_host(host) and obs_in_safe_mode():
        return safe_mode_message()
    return default


class ObsConnection:
    """ReqClient と EventClient の生成・破棄を一括管理する。"""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.req = None
        self.events = None

    @property
    def connected(self) -> bool:
        return self.req is not None

    def connect(self, callbacks: list[Callable] | None = None) -> None:
        """接続する。失敗時は ObsConnectError を送出する。"""
        host, port, password = self.config.resolve_connection()
        if not password:
            raise ObsConnectError(
                tr("WebSocketのパスワードが取得できません。OBSのツールメニューから"
                   "WebSocketサーバー設定を確認してください",
                   "Could not get the WebSocket password. Check the WebSocket Server Settings in the OBS Tools menu")
            )
        try:
            self.req = obs.ReqClient(
                host=host, port=port, password=password, timeout=5,
            )
            self.events = obs.EventClient(
                host=host,
                port=port,
                password=password,
                timeout=5,
                subs=(Subs.LOW_VOLUME | Subs.INPUTVOLUMEMETERS),
            )
        except ConnectionRefusedError as exc:
            self.close()
            raise ObsConnectError(_unreachable(
                tr("OBSに接続できません。OBSが起動しているか確認してください", "Could not connect to OBS. Check that OBS is running"),
                host)) from exc
        except OBSSDKError as exc:
            self.close()
            raise ObsConnectError(
                tr(f"OBSとの認証に失敗しました。パスワード設定を確認してください（{exc}）", f"Authentication with OBS failed. Check the password setting ({exc})")
            ) from exc
        except OSError as exc:
            self.close()
            raise ObsConnectError(_unreachable(tr(f"OBSに接続できません（{exc}）", f"Could not connect to OBS ({exc})"), host)) from exc
        except Exception as exc:  # noqa: BLE001
            # websocket-client の WebSocketTimeoutException 等は OSError の
            # 子ではないため、上の節では受からない。ここで受けないと UI 側へ
            # 素通りして「読み上げゼロで失敗」する。さらに ReqClient だけ
            # 成功して EventClient で失敗した場合に req が残ると、操作は
            # 効くのにイベント読み上げだけが全滅する片肺状態になるので、
            # どの失敗でも必ず close() してから ObsConnectError に変換する。
            self.close()
            raise ObsConnectError(_unreachable(tr(f"OBSに接続できません（{exc}）", f"Could not connect to OBS ({exc})"), host)) from exc
        if callbacks:
            self.events.callback.register(callbacks)

    def close(self) -> None:
        """接続を安全に閉じる（未接続でも安全に呼べる）。"""
        if self.events is not None:
            try:
                self.events.disconnect()
            except Exception:
                pass
            self.events = None
        if self.req is not None:
            try:
                closer = getattr(self.req, "disconnect", None)
                if closer is not None:
                    closer()
            except Exception:
                pass
            self.req = None
