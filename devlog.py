"""動作ログ（デバッグ用）。標準ライブラリだけで動く 1 ファイルの部品。

二通りの使い方がある。

1. 開発中の自動記録（usercustomize から auto() を呼ぶ）
   作業フォルダの中のスクリプトを Python で動かすと、
   <ログの置き場>/<プロジェクト名>/<スクリプト名>.log に書く。

2. アプリに同梱する（exe にして配るとき）
   入口で窓を作る前に 1 回だけ呼ぶ。

       import devlog
       devlog.setup("AppName")
       devlog.info("start %s", VERSION)

   Windows: %LOCALAPPDATA%/AppName/logs/AppName.log
   macOS:   ~/Library/Logs/AppName.log

書くもの: 起動と終了（引数、終了コード、かかった時間）、捕まえられなかった例外
（メインとスレッド）、強制終了（faulthandler）、logging の記録、標準エラー出力、
wxPython のボタン・メニューなどの操作（部品の名前だけ）、メッセージボックスの文、
accessible_output2 で読み上げた文。
キーで打ち込んだ文字は書かない。書けなくてもアプリは止めない。

固定の文は英語にする（英語対応の試験が日本語の文を検出することがあるため）。
"""
from __future__ import annotations

import atexit
import os
import sys
import threading
import time

# re・traceback・logging は先に読み込まない（traceback だけで起動が 20 ミリ秒
# 遅くなる。作業フォルダの中のスクリプトは毎回これを払う）。使うときに読み込む

__all__ = ["setup", "auto", "info", "warning", "error", "exception", "debug",
           "wrap", "trace_wx", "log_path", "log_dir"]

MAX_BYTES = 2_000_000      # 起動時にこれを超えていたら
KEEP_BYTES = 1_000_000     # 後ろのこれだけを残す
_MAX_TEXT = 500            # 1 件の文（読み上げなど）の長さの上限

_lock = threading.RLock()
_file = None               # 開いたログファイル（テキスト、UTF-8）
_path = None
_started = 0.0
_exit_code = None
_configured = False
_hooks_installed = False
_wx_traced = False
_level = 20                # INFO


# ---------------------------------------------------------------- 置き場所

def _is_windows() -> bool:
    return os.name == "nt"


def log_dir() -> str:
    """開発中の自動記録の置き場。環境変数 DEVLOG_DIR で変えられる。

    Windows では、この devlog.py と同じフォルダの logs。AppData の下は、
    パッケージ化されたアプリの中から動かした Python だと別の場所へ振り替えられ、
    外から動かしたものと別々のファイルになることがあるため使わない。
    """
    env = os.environ.get("DEVLOG_DIR")
    if env:
        return env
    if _is_windows():
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Logs", "devlog")
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "devlog")


def _safe_name(text: str, spaces: bool = False) -> str:
    """ファイル名に使えない文字を _ にする。"""
    bad = '<>:"/\\|?*'
    return "".join("_" if c in bad or (spaces and c.isspace()) else c
                   for c in text)


def app_log_path(app_name: str) -> str:
    """アプリに同梱したときの置き場。"""
    safe = _safe_name(app_name) or "app"
    if _is_windows():
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, safe, "logs", f"{safe}.log")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Logs",
                            f"{safe}.log")
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, safe, f"{safe}.log")


def log_path() -> str | None:
    """いま書いているログファイル。まだ無ければ None。"""
    return _path


# ---------------------------------------------------------------- 書く

def _now() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) + \
        f".{int(t * 1000) % 1000:03d}"


_LEVEL_NAMES = {10: "DEBUG", 20: "INFO", 30: "WARNING", 40: "ERROR",
                50: "CRITICAL"}


_delegate = None           # 自動記録が先に始まっていたら、そちらへ回す


def _write(level: int, text: str, thread: str | None = None) -> None:
    if _delegate is not None:
        return _delegate._write(level, text, thread)
    if _file is None or level < _level:
        return
    name = _LEVEL_NAMES.get(level, str(level))
    if thread is None:
        thread = threading.current_thread().name
    head = f"{_now()} {name} [{os.getpid()}:{thread}] "
    lines = str(text).rstrip("\n").split("\n")
    out = head + lines[0] + "\n" + "".join("    " + x + "\n" for x in lines[1:])
    try:
        with _lock:
            _file.write(out)
            _file.flush()
    except Exception:
        pass


def _fmt(message, args) -> str:
    if not args:
        return str(message)
    try:
        return str(message) % args
    except Exception:
        return " ".join([str(message)] + [repr(a) for a in args])


def debug(message, *args) -> None:
    _write(10, _fmt(message, args))


def info(message, *args) -> None:
    _write(20, _fmt(message, args))


def warning(message, *args) -> None:
    _write(30, _fmt(message, args))


def error(message, *args) -> None:
    _write(40, _fmt(message, args))


def exception(message, *args) -> None:
    """except の中で呼ぶ。いまの例外のトレースを付けて書く。"""
    import traceback
    _write(40, _fmt(message, args) + "\n" + traceback.format_exc())


# ---------------------------------------------------------------- 準備

def _trim(path: str) -> None:
    try:
        if os.path.getsize(path) <= MAX_BYTES:
            return
        with open(path, "rb") as f:
            f.seek(-KEEP_BYTES, os.SEEK_END)
            data = f.read()
        cut = data.find(b"\n")
        with open(path, "wb") as f:
            f.write(data[cut + 1:] if cut >= 0 else data)
    except OSError:
        pass


def _open(path: str) -> bool:
    global _file, _path
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _trim(path)
        _file = open(path, "a", encoding="utf-8", errors="backslashreplace",
                     newline="\n")
        _path = path
        return True
    except OSError:
        _file = None
        return False


# 値を伏せるフラグ（-- や - を除き、_ を - にそろえた形）
_SECRET_FLAGS = {"api-key", "apikey", "key", "token", "secret", "password",
                 "passwd", "pass", "auth", "cookie"}
# 鍵らしい文字の始まりと、続く部分の最短の長さ（re を使わずに探す）
_SECRET_PREFIXES = (("sk-", 8), ("ghp_", 8), ("gho_", 8), ("ghu_", 8),
                    ("ghs_", 8), ("ghr_", 8), ("xoxa-", 8), ("xoxb-", 8),
                    ("xoxp-", 8), ("xoxr-", 8), ("AIza", 20))
_KEY_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                       "0123456789_-")


def _hide_keys(text: str) -> str:
    for prefix, least in _SECRET_PREFIXES:
        start = text.find(prefix)
        while start >= 0:
            end = start + len(prefix)
            while end < len(text) and text[end] in _KEY_CHARS:
                end += 1
            if end - start - len(prefix) >= least:
                text = text[:start] + "***" + text[end:]
                end = start + 3
            start = text.find(prefix, end)
    return text


def mask_args(args) -> list:
    """引数のうち鍵や合言葉らしいものを伏せる。"""
    out, hide_next = [], False
    for a in args:
        a = str(a)
        if hide_next:
            out.append("***")
            hide_next = False
            continue
        if a.startswith("-"):
            flag, eq, _ = a.lstrip("-").partition("=")
            if flag.lower().replace("_", "-") in _SECRET_FLAGS:
                if eq:
                    out.append(a.split("=", 1)[0] + "=***")
                else:
                    out.append(a)
                    hide_next = True
                continue
        out.append(_hide_keys(a))
    return out


def setup(app_name: str | None = None, path: str | None = None,
          level: str | int | None = None) -> str | None:
    """ログを使えるようにする。何度呼んでもよい（2 回目からは何もしない）。

    app_name を渡すと、そのアプリの置き場（app_log_path）に書く。
    返り値はログファイルのパス（開けなかったら None）。
    """
    global _configured, _started, _level, _delegate
    with _lock:
        if _configured:
            return _delegate._path if _delegate is not None else _path
        _configured = True
        # 開発中は usercustomize が別名（_devlog）で先に始めている。
        # アプリに同梱した写しからはそちらへ書き、二重にフックしない
        other = sys.modules.get("_devlog")
        if other is not None and other is not sys.modules.get(__name__) \
                and getattr(other, "_configured", False) \
                and getattr(other, "_file", None) is not None:
            _delegate = other
            return other._path
        if os.environ.get("DEVLOG", "1") == "0":
            return None
        lv = level if level is not None else os.environ.get("DEVLOG_LEVEL")
        if isinstance(lv, str):
            lv = {"DEBUG": 10, "INFO": 20, "WARNING": 30,
                  "ERROR": 40}.get(lv.upper(), 20)
        if isinstance(lv, int):
            _level = lv
        target = path or app_log_path(app_name or "app")
        if not _open(target):
            return None
        _started = time.time()
    _write(20, "=== start pid=%d python=%s frozen=%s" % (
        os.getpid(), sys.version.split()[0], bool(getattr(sys, "frozen", False))))
    _write(20, "argv: %s" % " ".join(mask_args(getattr(sys, "orig_argv", sys.argv))))
    _write(20, "cwd: %s" % os.getcwd())
    _install_hooks()
    return _path


# ---------------------------------------------------------------- 自動記録

# 記録しない -m のモジュール（道具であって作ったソフトではない）
_SKIP_MODULES = {"pip", "venv", "ensurepip", "pytest", "PyInstaller", "pydoc",
                 "idlelib", "http.server", "json.tool", "unittest", "site",
                 "compileall", "py_compile", "timeit", "cProfile", "pdb",
                 "trace", "calendar", "zipfile", "tarfile", "webbrowser"}


def _target_of(orig_argv) -> tuple[str, str] | None:
    """('script', パス) か ('module', 名前) を返す。-c や対話は None。"""
    args = list(orig_argv[1:])
    i = 0
    with_value = {"-X", "-W", "--check-hash-based-pycs"}
    while i < len(args):
        a = args[i]
        if a == "-c" or a.startswith("-c"):
            return None
        if a == "-m":
            return ("module", args[i + 1]) if i + 1 < len(args) else None
        if a.startswith("-m") and len(a) > 2:
            return ("module", a[2:])
        if a in with_value:
            i += 2
            continue
        if a == "-" or a == "--":
            return None
        if a.startswith("-"):
            i += 1
            continue
        return ("script", a)
    return None


def _project_of(path: str, roots) -> tuple[str, str] | None:
    """作業フォルダの下なら (プロジェクト名, フォルダより下の部分) を返す。"""
    full = os.path.normcase(os.path.abspath(path))
    for root in roots:
        r = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
        if full == r or not full.startswith(r + os.sep):
            continue
        rest = os.path.abspath(path)[len(r) + 1:]
        parts = [p for p in rest.replace("\\", "/").split("/") if p]
        if not parts:
            return None
        project = parts[0]
        # mac/ の下はもう 1 段がプロジェクト
        if project.lower() == "mac" and len(parts) > 1:
            project = parts[0] + "_" + parts[1]
        return project, rest
    return None


def auto(roots, orig_argv=None) -> str | None:
    """usercustomize から呼ぶ。作業フォルダの中のスクリプトだけ記録する。"""
    if os.environ.get("DEVLOG", "1") == "0" or _configured:
        return None
    if getattr(sys, "frozen", False):
        return None
    orig_argv = orig_argv or getattr(sys, "orig_argv", None) or sys.argv
    target = _target_of(orig_argv)
    if target is None:
        return None
    kind, value = target
    if kind == "module":
        top = value.split(".")[0]
        if value in _SKIP_MODULES or top in _SKIP_MODULES:
            return None
        where = _project_of(os.getcwd(), roots)
        name = value
    else:
        where = _project_of(value, roots)
        name = os.path.splitext(os.path.basename(value))[0]
        if name.startswith("test_") or name in ("conftest", "setup"):
            return None
    if where is None:
        return None
    project = _safe_name(where[0], spaces=True)
    name = _safe_name(name, spaces=True) or "main"
    return setup(path=os.path.join(log_dir(), project, f"{name}.log"))


# ---------------------------------------------------------------- 例外・終了

def _install_hooks() -> None:
    global _hooks_installed
    if _hooks_installed:
        return
    _hooks_installed = True
    _hook_exceptions()
    _hook_exit()
    _hook_faults()
    _hook_stderr()
    # logging はアプリが読み込んだときに包む（使わないスクリプトでは読み込まない）
    _after_import("logging", lambda module: _hook_logging())
    _hook_imports()


def _format_exception(kind, value, tb) -> str:
    import traceback
    return "".join(traceback.format_exception(kind, value, tb))


def _hook_exceptions() -> None:
    previous = sys.excepthook

    def on_exception(kind, value, tb):
        global _crashed
        try:
            # wx のイベント処理の中の例外もここへ来るが、そのときアプリは続く。
            # 一番外が __main__ の本体（か runpy）のときだけ、これで終わる
            if tb is not None:
                frame = tb.tb_frame
                outer = frame.f_code.co_name
                if (outer == "<module>" and frame.f_globals.get("__name__")
                        == "__main__") or outer in ("_run_module_as_main",
                                                    "_run_code"):
                    _crashed = True
            if issubclass(kind, KeyboardInterrupt):
                _write(30, "interrupted (KeyboardInterrupt)")
            else:
                text = _format_exception(kind, value, tb)
                _write(40, "uncaught exception:\n" + text)
        except Exception:
            pass
        with _muted():                 # 同じトレースを stderr 経由で二重に書かない
            previous(kind, value, tb)

    sys.excepthook = on_exception

    previous_thread = threading.excepthook

    def on_thread_exception(args):
        try:
            if args.exc_type is not SystemExit:
                name = args.thread.name if args.thread else "?"
                text = _format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback)
                _write(40, "thread exception (%s):\n%s" % (name, text))
        except Exception:
            pass
        with _muted():
            previous_thread(args)

    threading.excepthook = on_thread_exception

    previous_unraisable = sys.unraisablehook

    def on_unraisable(u):
        try:
            text = _format_exception(u.exc_type, u.exc_value, u.exc_traceback)
            _write(30, "unraisable (%s): %s\n%s" % (
                u.err_msg or "", repr(u.object)[:200], text))
        except Exception:
            pass
        with _muted():
            previous_unraisable(u)

    sys.unraisablehook = on_unraisable


def _hook_exit() -> None:
    original_exit = sys.exit

    def exit_and_note(code=None):
        global _exit_code
        _exit_code = code
        return original_exit(code)

    sys.exit = exit_and_note
    _watch_system_exit()

    def at_end():
        code = _exit_code
        if code is None:
            if _crashed:
                code = 1
            elif _watching_exit:
                code = 0
            else:                      # 3.11 以前は SystemExit を見張れない
                code = "unknown"
        elapsed = time.time() - _started
        _write(20, "=== end code=%s elapsed=%.2fs" % (code, elapsed))

    atexit.register(at_end)


_crashed = False
_watching_exit = False


def _watch_system_exit() -> None:
    """raise SystemExit(main()) の終了コードも拾う（Python 3.12 以降）。

    sys.exit を包むだけでは、SystemExit を直接投げる書き方を拾えない。
    sys.monitoring の RAISE で SystemExit を見張る。デバッガーや coverage と
    ぶつからないよう、空いている番号だけを使う。
    """
    monitoring = getattr(sys, "monitoring", None)
    if monitoring is None:
        return
    try:
        for tool in (5, 4, 3):
            if monitoring.get_tool(tool) is None:
                break
        else:
            return
        monitoring.use_tool_id(tool, "devlog")

        def on_raise(code, offset, exc):
            global _exit_code
            if isinstance(exc, SystemExit):
                _exit_code = exc.code

        monitoring.register_callback(tool, monitoring.events.RAISE, on_raise)
        monitoring.set_events(tool, monitoring.events.RAISE)
        global _watching_exit
        _watching_exit = True
    except Exception:
        pass


def _hook_faults() -> None:
    """落ちたとき（アクセス違反など）の Python の位置を書く。"""
    try:
        import faulthandler
        if _file is not None and not faulthandler.is_enabled():
            faulthandler.enable(file=_file, all_threads=True)
    except Exception:
        pass


_local = threading.local()


class _muted:
    """この中で stderr に出たものはログに写さない。"""

    def __enter__(self):
        _local.muted = getattr(_local, "muted", 0) + 1

    def __exit__(self, *exc):
        _local.muted -= 1
        return False


class _Tee:
    """標準エラー出力をそのまま出しつつ、ログにも書く。"""

    def __init__(self, stream):
        self._stream = stream
        self._buffer = ""

    def write(self, text):
        n = 0
        if self._stream is not None:
            n = self._stream.write(text)
        if getattr(_local, "muted", 0):
            return n if n is not None else len(text)
        try:
            self._buffer += text
            if "\n" in self._buffer:
                lines, self._buffer = self._buffer.rsplit("\n", 1)
                if lines.strip():
                    _write(30, "stderr: " + lines[:20000])
        except Exception:
            pass
        return n if n is not None else len(text)

    def flush(self):
        if self._stream is not None:
            self._stream.flush()

    def isatty(self):
        return self._stream.isatty() if self._stream is not None else False

    def __getattr__(self, name):
        if self._stream is None:
            raise AttributeError(name)
        return getattr(self._stream, name)


def _hook_stderr() -> None:
    # pythonw や窓だけの exe では None。None のままにして振る舞いを変えない
    # （捕まえられなかった例外は excepthook で拾える）
    if sys.stderr is None or isinstance(sys.stderr, _Tee):
        return
    sys.stderr = _Tee(sys.stderr)


def _hook_logging() -> None:
    """logging の記録も同じファイルに写す。

    ルートにハンドラーを足すと basicConfig が効かなくなるので、
    Logger.callHandlers を包んで横から写す。
    """
    import logging

    if getattr(logging.Logger.callHandlers, "_devlog", False):
        return
    original = logging.Logger.callHandlers
    formatter = logging.Formatter("%(message)s")

    def call_handlers(self, record):
        try:
            if record.levelno >= _level:
                text = "%s: %s" % (record.name, formatter.format(record))
                _write(min(max(record.levelno, 10), 50) // 10 * 10, text,
                       record.threadName)
        except Exception:
            pass
        return original(self, record)

    call_handlers._devlog = True
    logging.Logger.callHandlers = call_handlers


# ---------------------------------------------------------------- 読み込まれたら包む

def _after_import(name: str, callback) -> None:
    """モジュール name が読み込まれたら callback(module) を呼ぶ。"""
    if name in sys.modules:
        try:
            callback(sys.modules[name])
        except Exception:
            pass
        return
    _pending.setdefault(name, []).append(callback)
    _install_finder()


_pending: dict = {}
_finder_installed = False


class _NotifyingLoader:
    """本来の読み込み手に任せ、読み込み終わったら _pending の callback を呼ぶ。"""

    def __init__(self, loader, fullname):
        self._loader = loader
        self._fullname = fullname

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module):
        self._loader.exec_module(module)
        for cb in _pending.pop(self._fullname, []):
            try:
                cb(module)
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self._loader, name)


def _install_finder() -> None:
    global _finder_installed
    if _finder_installed:
        return
    _finder_installed = True

    # importlib.abc.MetaPathFinder は継がない（find_spec があれば足り、
    # importlib.abc の読み込みが起動を遅くする）
    class Finder:
        def find_spec(self, fullname, path=None, target=None):
            if fullname not in _pending:
                return None
            # 自分より後ろの探し手に、本来の探し方で見つけてもらう
            spec = None
            for finder in list(sys.meta_path):
                if finder is self or not hasattr(finder, "find_spec"):
                    continue
                spec = finder.find_spec(fullname, path, target)
                if spec is not None:
                    break
            if spec is None or spec.loader is None:
                return spec
            loader = spec.loader
            if not hasattr(loader, "exec_module"):
                return spec
            spec.loader = _NotifyingLoader(loader, fullname)
            return spec

    sys.meta_path.insert(0, Finder())


def _hook_imports() -> None:
    if os.environ.get("DEVLOG_TRACE", "1") == "0":
        return
    _after_import("wx", lambda m: trace_wx())
    _after_import("accessible_output2.outputs.auto", _wrap_ao2)


def wrap(module, name: str, label: str = "speech") -> None:
    """module.name（関数）の第 1 引数（読み上げる文など）を書いてから呼ぶ。

    呼ぶ側が from ... import name で取り込む前に呼ぶこと。
    """
    original = getattr(module, name, None)
    if not callable(original) or getattr(original, "_devlog", False):
        return

    def wrapped(*args, **kwargs):
        try:
            first = args[0] if args else kwargs.get("text", "")
            info("%s: %s", label, str(first)[:_MAX_TEXT])
        except Exception:
            pass
        return original(*args, **kwargs)

    try:
        wrapped.__name__ = getattr(original, "__name__", name)
        wrapped.__doc__ = getattr(original, "__doc__", None)
        wrapped.__wrapped__ = original
    except Exception:
        pass
    wrapped._devlog = True
    setattr(module, name, wrapped)


def _wrap_ao2(module) -> None:
    auto_cls = getattr(module, "Auto", None)
    if auto_cls is None:
        return
    for method in ("speak", "output"):
        original = getattr(auto_cls, method, None)
        if not callable(original) or getattr(original, "_devlog", False):
            continue

        def make(original, method):
            def wrapped(self, text="", *args, **kwargs):
                try:
                    info("speech(%s): %s", method, str(text)[:_MAX_TEXT])
                except Exception:
                    pass
                return original(self, text, *args, **kwargs)
            wrapped._devlog = True
            return wrapped

        setattr(auto_cls, method, make(original, method))


# ---------------------------------------------------------------- wxPython

def _describe(event) -> str:
    """操作された部品の名前。入力欄の中身は読まない。"""
    import wx

    source = event.GetEventObject()
    fallback = f"id {event.GetId()}"
    menu = None
    if isinstance(source, wx.Menu):
        menu = source
    elif isinstance(source, wx.Frame) and source.GetMenuBar():
        menu = source.GetMenuBar()
    if menu is not None:
        item = menu.FindItemById(event.GetId())
        return item.GetItemLabelText() if item else fallback
    if isinstance(source, wx.Window):
        # 文字を打ち込む欄の GetLabel は中身を返す（TextCtrl は作ったときの
        # 値を返し続ける。前回の入力などが書かれてしまう）ので名前だけにする
        if isinstance(source, (wx.TextCtrl, wx.ComboBox, wx.SearchCtrl,
                               wx.SpinCtrl, wx.SpinCtrlDouble)):
            return source.GetName() or fallback
        name = source.GetLabel() or source.GetName()
        if isinstance(source, (wx.Choice, wx.ListBox)):
            return f"{name} = {source.GetStringSelection()}"
        if isinstance(source, (wx.CheckBox, wx.RadioButton)):
            return f"{name} = {source.GetValue()}"
        return name or fallback
    return fallback


def trace_wx() -> None:
    """ボタン・メニュー・選択肢の操作と、メッセージボックスの文を書く。

    窓を作る前に 1 回呼ぶ（自動記録では wx の読み込み直後に呼ばれる）。
    """
    global _wx_traced
    if _wx_traced:
        return
    _wx_traced = True
    if _delegate is not None:
        return _delegate.trace_wx()
    import wx
    if getattr(wx.EvtHandler.Bind, "_devlog", False):
        return

    binders = {
        "button": "EVT_BUTTON", "menu": "EVT_MENU", "tool": "EVT_TOOL",
        "choice": "EVT_CHOICE", "checkbox": "EVT_CHECKBOX",
        "radio": "EVT_RADIOBUTTON", "list": "EVT_LISTBOX_DCLICK",
        "item": "EVT_LIST_ITEM_ACTIVATED", "tree": "EVT_TREE_ITEM_ACTIVATED",
        "enter": "EVT_TEXT_ENTER", "page": "EVT_NOTEBOOK_PAGE_CHANGED",
        "close": "EVT_CLOSE",
    }
    kinds = {}
    for kind, attr in binders.items():
        binder = getattr(wx, attr, None)
        if binder is not None:
            for type_id in getattr(binder, "evtType", []):
                kinds[type_id] = (kind, binder)
    watched = {b for _, b in kinds.values()}
    original_bind = wx.EvtHandler.Bind
    original_unbind = wx.EvtHandler.Unbind

    def wrapper_for(owner, handler):
        try:
            table = owner.__dict__.setdefault("_devlog_wrappers", {})
        except Exception:
            return None
        logged = table.get(handler)
        if logged is None:
            def logged(evt):
                try:
                    kind = kinds.get(evt.GetEventType(), ("event", None))[0]
                    if kind == "close":
                        title = ""
                        obj = evt.GetEventObject()
                        if isinstance(obj, wx.TopLevelWindow):
                            title = obj.GetTitle()
                        info("action: close %s", title)
                    else:
                        info("action: %s %s", kind, _describe(evt))
                except Exception:
                    pass
                return handler(evt)
            table[handler] = logged
        return logged

    def bind(self, event, handler, *args, **kwargs):
        if event in watched and callable(handler):
            logged = wrapper_for(self, handler)
            if logged is not None:
                handler = logged
        return original_bind(self, event, handler, *args, **kwargs)

    def unbind(self, event, *args, **kwargs):
        handler = kwargs.get("handler")
        if handler is None and len(args) >= 4:
            handler = args[3]
        if handler is not None:
            table = getattr(self, "__dict__", {}).get("_devlog_wrappers", {})
            if handler in table:
                if "handler" in kwargs:
                    kwargs["handler"] = table[handler]
                else:
                    args = args[:3] + (table[handler],) + args[4:]
        return original_unbind(self, event, *args, **kwargs)

    bind._devlog = True
    wx.EvtHandler.Bind = bind
    wx.EvtHandler.Unbind = unbind

    original_box = wx.MessageBox

    def message_box(message, caption=wx.MessageBoxCaptionStr, *args, **kwargs):
        info("message box: %s | %s", caption, str(message)[:_MAX_TEXT])
        result = original_box(message, caption, *args, **kwargs)
        info("message box result: %s", result)
        return result

    wx.MessageBox = message_box

    original_show_modal = wx.Dialog.ShowModal

    def show_modal(self):
        try:
            text = ""
            if isinstance(self, wx.MessageDialog):
                text = " | " + str(self.GetMessage())[:_MAX_TEXT]
            info("dialog open: %s%s", self.GetTitle(), text)
        except Exception:
            pass
        result = original_show_modal(self)
        try:
            info("dialog closed: %s result=%s", self.GetTitle(), result)
        except Exception:
            pass
        return result

    wx.Dialog.ShowModal = show_modal


# ---------------------------------------------------------------- コマンド

def _main(argv) -> int:
    """python devlog.py list / show <プロジェクト> [スクリプト] [行数] / path"""
    import glob

    base = log_dir()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print("usage: devlog.py list | show PROJECT [SCRIPT] [LINES] | path")
        return 0
    cmd = argv[0]
    if cmd == "path":
        print(base)
        return 0
    if cmd == "list":
        files = sorted(glob.glob(os.path.join(base, "*", "*.log")),
                       key=os.path.getmtime, reverse=True)
        print(f"{len(files)} log files in {base} (newest first)")
        for f in files:
            stamp = time.strftime("%Y-%m-%d %H:%M",
                                  time.localtime(os.path.getmtime(f)))
            rel = os.path.relpath(f, base)
            print(f"{stamp}  {os.path.getsize(f):>9,}  {rel}")
        return 0
    if cmd == "show" and len(argv) >= 2:
        project = argv[1]
        lines = 80
        script = None
        for a in argv[2:]:
            if a.isdigit():
                lines = int(a)
            else:
                script = a
        pattern = os.path.join(base, project, f"{script or '*'}.log")
        files = sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)
        if not files:
            print(f"no log: {pattern}")
            return 1
        f = files[0]
        with open(f, encoding="utf-8", errors="replace") as fh:
            tail = fh.readlines()[-lines:]
        print(f"{f} (last {len(tail)} lines)")
        sys.stdout.write("".join(tail))
        return 0
    print("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
