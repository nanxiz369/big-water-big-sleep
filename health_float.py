#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
✈️ 大水大睡大眺望 — Health Float
桌面常驻的「飞机舷窗」小浮窗：
- 固定尺寸，不缩放不变形；文字精排在舷窗下方灰区
- 首次启动自动弹出引导，闹钟式上下拨动设置洗澡/睡觉时间
- 双击浮窗随时打开设置面板（同样的拨轮）
- 洗澡/睡觉提醒前可全屏黑屏 10 秒（blackout_seconds）
- 所有时间读本机系统时钟，换电脑无需配置

用法： python3 health_float.py   （Windows 用 pythonw）
"""

import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import font as tkfont

# CustomTkinter（13.6k★，tkinter 生态 star 最高的现代 UI 库）：
# 用它把设置面板重做成卡片式圆角界面。
# 但它是可选依赖 —— 源码直接跑时若没装，自动降级回原生 tk 面板，
# 保证「下载源码就能跑」这条底线不被破坏。
try:
    import customtkinter as ctk
    HAVE_CTK = True
except ImportError:      # pragma: no cover - 环境没装 CTK 时的降级路径
    ctk = None
    HAVE_CTK = False

def _needs_borderless_fix(state):
    """判断窗口是否需要重新套上无边框。

    `root.overrideredirect()` 的返回值有三个可能：
      True  = 正常（无边框）
      None  = **被 macOS 重置了**（注意不是 False！）
      False = 明确设为有边框

    实测 macOS 把无边框窗口重置回标准窗口后，返回的是 None。
    所以判断必须写成「不是 True」，不能用 `== False`。
    抽成纯函数是为了能脱离 GUI 直接测这几条分支。
    """
    return state is not True


def _set_borderless(root):
    """给窗口套上无边框，且**不依赖 Tk 的返回值**。

    为什么不能直接写 `root.overrideredirect(True)`：

    tkinter 的 `wm_overrideredirect` 会把 Tk 的返回值交给 `_getboolean()`
    转换，而 `wm overrideredirect` 在某些环境（多 Tk interpreter、
    某些 Tk 版本）下返回的是**空字符串** —— `_getboolean("")` 直接抛
    `TclError: expected boolean value but got ""`，
    表现是「应用刚启动就崩」，而且只在特定环境触发，极难排查。

    这个坑是 CI 抓出来的：macOS 上跑测试时，第三个 Tk root 建起来后
    一调 overrideredirect 就炸，顺带把后面所有测试的图像资源带崩。

    所以这里直接用 tk.call 发命令，绕开 tkinter 的返回值转换。
    """
    try:
        root.tk.call("wm", "overrideredirect", root._w, 1)
        return True
    except tk.TclError:
        return False


def _base_dir():
    """程序根目录。

    源码运行时 = 脚本所在目录；
    PyInstaller 打包后 = sys._MEIPASS（解包后的资源目录），
    否则素材（舷窗图）会找不到，浮窗会开成白板。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return meipass
    return os.path.dirname(os.path.abspath(__file__))


BASE_DIR = _base_dir()
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
SOUND = "/System/Library/Sounds/Ping.aiff"

VERSION = "1.2.7"


def _log(msg):
    """安全地打印一条日志。

    直接 print 中文会在 Windows 的默认 cp1252 控制台上抛
    UnicodeEncodeError —— 而这些 print 几乎都在 except 分支里，
    本意是「优雅降级」，结果打印本身又炸掉，把降级变成了崩溃
    （CI 上 Windows 的两个配置测试就是这么挂的）。
    所以：编码不支持就替换字符，绝不让日志影响主流程。
    """
    try:
        print(msg)
    except UnicodeEncodeError:
        try:
            enc = sys.stdout.encoding or "ascii"
            print(msg.encode(enc, errors="replace").decode(enc, errors="replace"))
        except Exception:
            pass
    except Exception:
        pass


# 两次 tick 间隔超过这个秒数，判定为「电脑睡过了」，醒来的过期提醒静默重排
MAX_RESUME_GAP = 300


def user_config_dir():
    """用户配置目录（各平台标准位置），跟程序安装目录分离。

    配置放这里的原因：程序目录可能被覆盖升级（打包 .app / git pull /
    重装），用户设置不能跟着一起没。
    """
    if sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library",
                            "Application Support", "HealthFloat")
    elif os.name == "nt":
        base = os.path.join(os.environ.get("APPDATA",
                     os.path.expanduser("~")), "HealthFloat")
    else:
        base = os.path.join(os.environ.get("XDG_CONFIG_HOME",
                     os.path.expanduser("~/.config")), "health-float")
    try:
        os.makedirs(base, exist_ok=True)
    except OSError:
        base = BASE_DIR
    return base


USER_DIR = user_config_dir()
CONFIG_PATH = os.path.join(USER_DIR, "config.json")
LEGACY_CONFIG_PATH = os.path.join(BASE_DIR, "config.json")   # 老版本位置（程序目录）


def migrate_legacy_config():
    """老版本把配置存在程序目录：迁移到用户目录，只迁一次。"""
    if os.path.abspath(LEGACY_CONFIG_PATH) == os.path.abspath(CONFIG_PATH):
        return
    if os.path.exists(CONFIG_PATH) or not os.path.exists(LEGACY_CONFIG_PATH):
        return
    try:
        with open(LEGACY_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        _log(f"[health-float] 已把旧配置迁移到 {CONFIG_PATH}")
    except (OSError, json.JSONDecodeError) as e:
        _log(f"[health-float] 旧配置迁移失败（忽略）: {e}")

DEFAULT_CONFIG = {
    "eye_minutes": 20,          # 每 N 分钟：看远方（0 = 关闭）
    "move_minutes": 60,         # 每 N 分钟：站起来动一动（0 = 关闭）
    "water_minutes": 120,       # 每 N 分钟：喝杯水（0 = 关闭）
    "shower_time": "21:30",     # 每天提醒洗澡（"" = 关闭）
    "sleep_time": "22:30",      # 每天提醒睡觉（"" = 关闭）
    "prewarn_seconds": 120,     # 提前多少秒开始呼吸提示（0 = 关闭）
    "blackout_seconds": 10,     # 洗澡/睡觉提醒先黑屏 N 秒（0 = 关闭）
    "blackout_brief_seconds": 2,  # 眺望/站立提醒先黑屏 N 秒（0 = 关闭）
    "meeting_mode": False,      # 会议模式：开启后提醒永不黑屏
    "sound": True,              # 提醒时是否播放提示音（仅 macOS）
    "opacity": 0.96,            # 舷窗透明度 0~1
    "done_days": {},            # 当天已勾掉的每日提醒，如 {"shower": "2026-11-24"}
    "autostart": False,         # 登录后自动打开
}

# 设置面板字段：(config key, 标题, 说明, 类型)
# label 里的 emoji 前后都留空格：Tk 对 emoji 的宽度计算不准，
# 不留空隙时 emoji 会紧贴文字（截图里「看远方🪟」那样）。
SETT_ITEMS = [
    ("eye_minutes", "看远方 🪟 ", "每几分钟一次（0=关）", "int"),
    ("move_minutes", "起来动一动 🧘 ", "每几分钟一次（0=关）", "int"),
    ("water_minutes", "喝水 💧 ", "每几分钟一次（0=关）", "int"),
    ("shower_time", "洗澡提醒 🛁 ", "每天几点提醒", "time"),
    ("sleep_time", "睡觉提醒 🌙 ", "每天几点提醒", "time"),
    ("prewarn_seconds", "提前预告 ⏰ ", "提前几秒开始提示（0=关）", "int"),
    ("blackout_seconds", "洗澡/睡觉黑屏 🖥 ", "先黑屏几秒（0=关）", "int"),
    ("blackout_brief_seconds", "眺望/站立黑屏 🌑 ", "先黑屏几秒（0=关）", "int"),
    ("meeting_mode", "会议模式 🎙 ", "开启后提醒永不黑屏", "bool"),
    ("sound", "提示音 🔔 ", "关掉就是静音模式", "bool"),
    ("autostart", "开机启动 🚀 ", "登录后自动打开", "bool"),
]


# ---------------- 工具函数 ----------------
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    migrate_legacy_config()
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            cfg.update({k: v for k, v in user_cfg.items() if k in DEFAULT_CONFIG})
        except (json.JSONDecodeError, OSError) as e:
            _log(f"[health-float] 配置读取失败，使用默认配置: {e}")
    return cfg


def save_config(cfg):
    """保存配置：先写临时文件再原子替换，避免写一半断电损坏配置。"""
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
        return True
    except OSError as e:
        _log(f"[health-float] 配置保存失败: {e}")
        return False


# ---------------- 开机启动（登录后自动打开） ----------------
# 三个平台各走各的系统机制：
#   macOS   SMAppService 登记登录项（系统设置 → 通用 → 登录项 里看得到）
#   Windows 当前用户的 Run 注册表项（任务管理器 → 启动应用 里看得到）
#   Linux   ~/.config/autostart/*.desktop
# 不用 launchd 的 LaunchAgent：那条路上 Tk 拿不到正常的窗口授权，
# 浮窗会变成怪样子（2026-11-18 桌面乱蹦浮窗就是它干的）。
AUTOSTART_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_REG_NAME = "HealthFloat"
AUTOSTART_DESKTOP = "health-float.desktop"

# SMAppService.status 的取值。编号照系统头文件抄，不能凭印象写
# （第一版凭印象多编了一个「未知 = 0」，后面全部错位）：
#   0 未登记  1 已启用  2 已登记但用户没批准  3 找不到这个服务
SM_NOT_REGISTERED, SM_ENABLED, SM_REQUIRES_APPROVAL, SM_NOT_FOUND = range(4)


def _mac_autostart(action):
    """macOS：通过系统的 SMAppService 登记 / 撤销登录项。

    action 是 "status" / "register" / "unregister"。
    status 返回 (状态码, "")，其余返回 (成功?, 失败说明)。

    不为这一个调用打包 PyObjC，直接用 ctypes 调 Objective-C 运行时。
    这里传的全是指针参数，ctypes 的变参调用是安全的。
    """
    import ctypes

    try:
        # SMAppService 这个类在 ServiceManagement 框架里。
        # 框架没被加载进进程时，运行时查不到这个类，
        # 表现和「系统版本太旧」一模一样 —— 必须先把它拉进来。
        ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ServiceManagement.framework/"
            "ServiceManagement")
        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
    except OSError as e:
        return False, f"系统组件加载失败：{e}"
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]

    def send(recv, name, result=ctypes.c_void_p, args=(), argtypes=()):
        objc.objc_msgSend.restype = result
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      *argtypes]
        return objc.objc_msgSend(recv, objc.sel_registerName(name.encode()),
                                 *args)

    cls = objc.objc_getClass(b"SMAppService")
    if not cls:
        return False, "这个 macOS 版本不支持（需要 macOS 13 或更新）"
    # 注意方法名：苹果文档里写的是 Swift 名字 mainApp，
    # 底层的 Objective-C 方法其实叫 mainAppService。照文档写会直接崩。
    svc = send(cls, "mainAppService")
    if not svc:
        return False, "系统不认为当前程序是一个应用"
    if action == "status":
        return int(send(svc, "status", ctypes.c_long)), ""

    err = ctypes.c_void_p()
    name = ("registerAndReturnError:" if action == "register"
            else "unregisterAndReturnError:")
    ok = send(svc, name, ctypes.c_bool, (ctypes.byref(err),),
              (ctypes.POINTER(ctypes.c_void_p),))
    if ok:
        return True, ""
    why = send(err.value, "localizedDescription") if err.value else None
    text = send(why, "UTF8String", ctypes.c_char_p) if why else None
    return False, (text.decode("utf-8", "replace") if text
                   else "系统没有给出原因")


def sync_autostart(enabled):
    """让系统和设置保持一致。返回 (成功?, 失败说明)。

    本来就一致、什么都不用做的情况也算成功。
    """
    frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        if not enabled:
            return True, ""
        return False, "开机启动只在安装版里可用（.app / .exe）"

    # AppImage 运行时 sys.executable 指向临时挂载目录，重启就没了
    exe = os.environ.get("APPIMAGE") or sys.executable

    if sys.platform == "darwin":
        if exe.startswith("/Volumes/"):
            return False, "请先把应用拖进「应用程序」文件夹，再打开开机启动"
        state, why = _mac_autostart("status")
        if not enabled:
            if state in (SM_NOT_REGISTERED, SM_NOT_FOUND):
                return True, ""          # 本来就没登记，撤无可撤
            return _mac_autostart("unregister")
        if state != SM_ENABLED:
            ok, why = _mac_autostart("register")
            if not ok:
                return False, why
            # 登记成功不等于能启动：用户在系统设置里关过的话仍是「未批准」
            state, _ = _mac_autostart("status")
            if state == SM_REQUIRES_APPROVAL:
                return False, ("你之前在系统设置里关过它。请到"
                               "「系统设置 → 通用 → 登录项」里把"
                               "「大水大睡大眺望」重新打开。")
        return True, ""

    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_KEY,
                                0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    # 路径里有空格（Health Float.exe），必须加引号
                    winreg.SetValueEx(key, AUTOSTART_REG_NAME, 0,
                                      winreg.REG_SZ, f'"{exe}"')
                else:
                    try:
                        winreg.DeleteValue(key, AUTOSTART_REG_NAME)
                    except FileNotFoundError:
                        pass
            return True, ""

        base = (os.environ.get("XDG_CONFIG_HOME")
                or os.path.join(os.path.expanduser("~"), ".config"))
        path = os.path.join(base, "autostart", AUTOSTART_DESKTOP)
        if enabled:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("[Desktop Entry]\n"
                        "Type=Application\n"
                        "Name=Health Float\n"
                        f"Exec={_desktop_exec_arg(exe)}\n")
        elif os.path.exists(path):
            os.remove(path)
        return True, ""
    except OSError as e:
        return False, str(e)


def _desktop_exec_arg(path):
    """自启动文件 Exec= 一行的引号规则：用双引号，转义反斜杠、双引号、反引号、美元符。

    和 shell 的规则不一样（shell 习惯用单引号），不能直接套。
    """
    escape = '\\"`$'
    for ch in escape:
        path = path.replace(ch, "\\" + ch)
    return '"' + path + '"'


def apply_autostart(cfg):
    """把设置里的 autostart 落到系统。没设上就把设置改回去。

    返回 (成功?, 失败说明)。
    """
    want = bool(cfg.get("autostart"))
    ok, why = sync_autostart(want)
    if not ok and want:
        cfg["autostart"] = False
        save_config(cfg)
    return ok, why


def autostart_want(state):
    """把系统的登录项状态翻译成设置该是多少。判断不了返回 None。

    「已登记但用户没批准」和「找不到」都不动设置：
    前者要用户自己去系统设置里处理，后者说明系统暂时给不出答案。
    """
    return {SM_NOT_REGISTERED: False, SM_ENABLED: True}.get(state)


def reconcile_autostart(cfg):
    """启动时对一下账：用户可能直接在系统设置里改过。"""
    if not (getattr(sys, "frozen", False) and sys.platform == "darwin"):
        return
    state, _ = _mac_autostart("status")
    want = autostart_want(state)
    if want is not None and bool(cfg.get("autostart")) != want:
        cfg["autostart"] = want
        save_config(cfg)


def _report_autostart(parent, why):
    try:
        from tkinter import messagebox
        messagebox.showerror("开机启动没设上", why, parent=parent)
    except Exception as e:
        _log(f"[health-float] 开机启动没设上：{why}（弹窗也失败了：{e}）")


def parse_hhmm(s):
    try:
        h, m = s.strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except (ValueError, AttributeError):
        pass
    return None


def next_daily(h, m):
    """下一个每日定时点（本机时区，今天已过则算明天）"""
    now = datetime.now()
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return t


def ui_font(size, bold=False):
    if sys.platform == "darwin":
        fam = "PingFang SC"
    elif os.name == "nt":
        fam = "Microsoft YaHei"
    else:
        fam = "Noto Sans CJK SC"
    return (fam, size, "bold" if bold else "normal")


def round_rect(cv, x1, y1, x2, y2, r, **kw):
    """圆角矩形。

    不用 smooth=True 的样条多边形 —— 样条会在直边上「鼓包」，
    按钮顶边会变成一串小台阶（用户截图里看得一清二楚）。
    改成用真实圆弧采样出的点集 + smooth=False：边缘是干净的直线，
    圆角是真圆弧。
    """
    return cv.create_polygon(round_rect_pts(x1, y1, x2, y2, r),
                             smooth=False, **kw)


# 每个圆角用几个点采样。12 段是实测值：
# 6 段时圆角看着像倒角，12 段起已经是干净的圆弧，
# 再往上加也看不出区别（见 scripts/preview_rounding.py）。
# 点数固定（4*12=48），这样 cv.coords() 换尺寸时不会因点数变化而错乱。
ARC_STEPS = 12


def round_rect_pts(x1, y1, x2, y2, r):
    """圆角矩形的点集（顺时针，四角各一段圆弧）。

    半径会被钳到短边的一半 —— 否则按钮先以 10x10 的尺寸创建
    （r=8 > 5），圆弧会自交，画出一坨怪东西。
    点数恒定，与 r 无关。
    """
    w, h = x2 - x1, y2 - y1
    r = max(0.0, min(float(r), w / 2.0, h / 2.0))
    pts = []
    corners = [
        (x2 - r, y1 + r, -90.0, 0.0),      # 右上
        (x2 - r, y2 - r, 0.0, 90.0),       # 右下
        (x1 + r, y2 - r, 90.0, 180.0),     # 左下
        (x1 + r, y1 + r, 180.0, 270.0),    # 左上
    ]
    for cx, cy, a0, a1 in corners:
        for i in range(ARC_STEPS + 1):
            a = math.radians(a0 + (a1 - a0) * i / ARC_STEPS)
            pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# key -> (标题, 副文案, icon, 自动关闭秒数, 黑屏时长类别)
# 副文案的换行是手工排的：按语义断句，不靠 width= 自动折行
# （自动折行会把「明天还有满格的自己」切成「明天还有满格 / 的自己」，
# 语义被拦腰截断）。每行控制在 6 个汉字以内最耐看。
#
# 标题也受宽度约束：文字栏内容宽 86pt，而
# 「emoji(21) + 间隔(6) + 4 个汉字(52)」= 79pt 会顶到右边缘。
# 所以标题一律控制在 4 个汉字，最宽组合 = 79pt，安全。
ALERT_META = {
    "eye":    ("看看远方", "望向 6 米外\n让眼睛歇一歇", "👀", 20, "brief"),
    "move":   ("起来动动", "站起来伸展\n久坐伤身体", "🧘", 90, "brief"),
    "water":  ("喝杯水吧", "水是身体的\n第一供应商", "💧", 60, None),
    "shower": ("去洗澡啦", "早点洗澡\n晚上睡更香", "🛁", 120, "long"),
    "sleep":  ("该睡觉啦", "放下屏幕\n明天满格自己", "🌙", 120, "long"),
}

# —— 洗澡 / 睡觉黑屏的内疚确认 ——
# 黑屏上点一下不再直接放行：每点一下换一句，点满 GUILT_ROUNDS 遍才回去。
# 相邻两次点击至少隔 GUILT_GAP 秒，连点五下等于没点。
GUILT_ROUNDS = 5
GUILT_GAP = 2.0
GUILT_LINGER = 3.0             # 最后一句读完再放行，停几秒
RENAG_MINUTES = 15            # 放行之后几分钟再来一轮
# 黑屏的真实时长上限。以前按「每次延长记 N 秒」记账，
# 而每次延长实际只换来一两秒，30 次额度一分钟就烧光。
BLACKOUT_MAX_SECONDS = 300

GUILT_LINES = {
    "shower": [
        "真的确定吗？澡不会自己洗完。",
        "又要拖到十二点才洗，然后湿着头发熬夜？",
        "再拖下去，人会困得直接躺下，又是没洗的一个晚上。",
        "现在去，十五分钟就回来了。拖到明天，还得顶着油头赶时间。",
        "好吧，去忙吧。十五分钟后我还会来。",
    ],
    "sleep": [
        "真的确定吗？又要在熬夜的时候后悔。",
        "明天起床累累的时候，又会后悔前一晚没早点睡。",
        "现在困着做的事，明天多半还得重做一遍。",
        "明天还要早起。现在多醒一小时，早上就少睡一小时。",
        "好吧，去忙吧。十五分钟后我还会来。",
    ],
}

# 右键菜单里的勾选项：当天有效，过零点自动失效
DONE_LABELS = {"shower": "今晚已经洗过", "sleep": "今晚准备睡了"}

# —— 配色 / 尺寸（固定，不缩放）——
# 设计 token：一套低饱和莫兰迪灰蓝，跨浮窗/提醒卡/设置面板统一。
# 参照项目「tayu-design-system」的降饱和思路：不用高饱和强调色。
C_CABIN = "#b8bdc4"       # 舷窗外框灰（与素材图四角一致）
C_TEXT = "#33465c"        # 主文字：深灰蓝
C_DIM = "#5c6b7a"         # 次文字：中灰蓝
C_BTN_FG = "#f2f6fa"      # 深色按钮上的文字
C_ACCENT = "#5b7086"      # 主强调色：比主文字略亮一档，但不做成纯深色块
C_ACCENT_HOVER = "#3d5266"
C_SOFT = "#e6ebf1"        # 浅色底板：比卡片稍深，用于次级按钮
C_LINE = "#dbe2ea"        # 描边：更淡，不再是突兀的深框
C_HOVER_TINT = "#c9d0d8"  # 齿轮底板 hover 色
C_GEAR = "#8792a0"        # 齿轮本体：比次文字还淡一档，
#                         实心深色块在小卡片上太抢眼（像个太阳）
BUBBLE = (140, 241)          # 常驻泡泡 = 素材图 140x193 + 下方文字条 48
BUBBLE_IMG = (140, 193)      # 素材图尺寸
STRIP_H = 48                 # 图下文字条高度（画布灰底，与图四角同色）

# —— 泡泡文字的字号：目标值 + 自适应上限 ——
# 2026-11-18 用户发截图：「我希望这个字体可以大一点点」。
#
# 但放大不是无条件的。泡泡只有 140pt 宽，实测（PingFang SC）：
#   「看看远方 · 准备一下」12pt → 144pt  ← 冲出画布
#   「看看远方」                12pt →  63pt  ← 很宽裕
# 也就是说放大必须配套「按实际宽度降级」，否则最长的那句直接破版。
#
# 所以这里的常量是**目标字号**，实际用多少由 _fit_size 按实测宽度往下退，
# 退到底就是放大前的样子（时间 12 / 名称 10），保证最坏情况不更难看。
#
# 字号取值：用户说「大一点点」，我先放到 14/12，她看了预览说
# 「稍微有点大了，就在这个和上一版的中间」——
# 上一版是 12/10，所以中间值就是 **13 / 11**。
#
# 13/11 这个取值还有个附带好处：常态下时间行「15 分40秒」在 13pt
# 下宽 78pt，右缘离齿轮本体（118.3）还有 **9.3pt** 间隙 ——
# 14pt 时只剩 4.8pt，视觉上「秒」字几乎是贴着齿轮的。
BUBBLE_TIME_SIZE = 13        # 时间行目标字号（「15 分40秒」）
BUBBLE_NAME_SIZE = 11        # 名称行目标字号（「看看远方」）
BUBBLE_TIME_MIN = 10         # 时间行下限：低于 12 就跟没放大一样，不如不改
BUBBLE_NAME_MIN = 10
BUBBLE_TEXT_PAD = 6          # 文字左右留白
# 名称行在齿轮**下一行**，横向不打架，可以用到接近画布边缘。
BUBBLE_NAME_MAX_W = BUBBLE[0] - 2 * BUBBLE_TEXT_PAD          # 128
# 时间行的字底会和齿轮顶擦到（齿轮本体 x 118.3~127.7、y 212.3~221.7，
# 时间行字底在 y=214），所以必须留出横向避让带。
#
# 推导（别写魔法数字）：
#   文字居中 → 右缘 = 画布宽/2 + 文字宽/2 = 70 + 宽/2
#   要留 6pt 间隙到齿轮本体左缘（齿轮中心 123 - 半径 4.7 = 118.3）
#   → 右缘 ≤ 112.3 → 宽 ≤ 2 × (112.3 - 70) = 84.6 → 取 84
#
# （第一版这里写的 94 是拍脑袋的，实际只能保证 1.3pt 间隙 ——
#   比 14pt 那版还挤。是「时间行到齿轮的间隙」这条守卫抓出来的。）
BUBBLE_TIME_MAX_W = 84

# —— 提醒卡：一个框 ——
# 2026-11-13 用户第三次发截图：「这个白色框很丑 … 不单独两个框」。
#
# 之前的结构是「灰底上的白板」：左边舷窗融在画布灰里（因为素材就画在
# 这个灰上），右边压着一块近白色 (#f4f6f9) 的圆角板子。
# 一块又亮又硬的板子挤在柔和的舷窗旁边 —— 这就是「两个框」。
#
# 现在整张卡片只有一个颜色、一个圆角矩形：
#   画布灰 (#b8bdc4) → 衬边（外沿）
#   卡片色           → 图和字都在这张卡里
# 卡片色不用冷白，用「暖做旧纸」—— 和冷灰蓝的舷窗形成冷暖对比，
# 也对上「哑光做旧复古水彩」的调子。
#
# 素材要跟着换色：舷窗是画在灰底上的，直接放到暖色卡上会露出
# 一块灰色矩形（又变回两个框）。换色脚本见 assets/recolor_assets.py：
# 按「与底色的距离」平滑混合，近底色像素（含投影）换成新底色，
# 离底色远的金属圈、云、叶片保持原样。
ALERT_TONE = "cool"                 # 卡片色调：cool=冷调柔灰 / warm=暖做旧纸
ALERT_CARD_BG = "#dde2e7"           # 卡片底色（= assets/card_cool_*.png 的底色）
ALERT = (272, 208)                  # 提醒卡窗口：比之前的 302x236 更小
ALERT_CARD = (10, 10, 262, 198)     # 卡片矩形（整张卡唯一的框）
ALERT_CARD_R = 14                   # 卡片圆角
ALERT_IMG = (106, 146)              # 卡片内舷窗尺寸（素材 card_<tone>_106x146.png）
ALERT_IMG_XY = (20, 31)             # 舷窗在卡片内的位置（垂直居中）
ALERT_TEXT = (134, 252)             # 文字栏左右边界
ALERT_CX = 193                      # 文字栏水平中心
# —— 文字栏内部垂直节奏（中心线，单位 pt）——
# 字号比上一版小一档（标题 15→13、副标题 11→10），
# 标题不再用粗体 —— 「柔和」主要来自去掉 bold 和降低对比，
# 而不是单纯缩小。
#
# 横向预算（实测 PingFang SC）：
#   emoji(14pt) = 23，4 个汉字(13pt) = 68，间隔 6 → 标题组 97
#   文字栏内容宽 = 252-134-16 = 102 → 标题组还剩 5pt 余量
ALERT_TITLE_Y = 47           # 标题中心
ALERT_SUB_Y = 79             # 副标题第一行中心
ALERT_SUB_LINE = 19          # 副标题行距
ALERT_BTN_Y = 140            # 按钮中心
ALERT_HINT_Y = 170           # 底部提示基线
ALERT_BTN = (62, 23)         # 按钮尺寸

# 齿轮半径（齿顶到中心）。4.7 → 外圈 9.4pt 直径、含齿整体 18pt。
#
# 为什么是 4.7：上一版 5.2 是外圈 10pt / 含齿整体 20pt，
# 渲染出来是一个实心深色块，比「知道了」按钮还重 —— 像主按钮。
# 用户连着说了两次「齿轮还要再小一些」「整体都缩小一些」。
#
# 但也不能一味往下缩：实测 r=4.2 渲染出来只剩一个小点，
# 完全看不出是齿轮，「设置入口」就等于消失了。
# 4.7 是这两者之间：明显轻了一档，还认得出是个齿轮。
GEAR_R = 4.7

# 齿轮的逻辑热区半径（pt）—— 不画任何东西，只用于点击/hover 判定。
#
# 为什么必须有它：视觉齿轮只有 9.4pt 直径，鼠标点不中。
# 而 Tk 里 fill="" 的图元收不到点击（实测：点上去只触发
# canvas 级绑定，tag 绑定完全不响），所以「画一个透明大圆
# 垫在下面」这条常见做法在 Tk 里根本不成立。
# 只能自己算距离。
#
# 11pt → 22pt 直径的判定圈，比可见齿轮大一圈半，
# 鼠标停在齿轮附近的空白处也算命中 —— 小图标才点得中。
GEAR_HIT_R = 11.0

# hover 底板半径（pt）：略小于热区、明显大于可见齿轮。
# 底板是「这里能点」的视觉提示，比热区小一圈，
# 免得鼠标还没碰到齿轮就先亮起一个大灰圈。
GEAR_BG_R = 10.0

# 提醒卡里齿轮的位置（相对卡片左上角的绝对坐标）。
# 放右上角：那是标题行的空白，跟标题同属信息区，
# 不跟底部的倒计时文字抢位置。
#
# 坐标是算出来的，不是随手填的 —— 三个硬约束：
#   1. 齿轮本体（含齿半高约 8pt）离卡片右边 / 上边各留 4pt 以上，
#      不能贴着卡片边；
#   2. 热区（半径 11）不能碰到标题文字。
#      标题 bbox 右边缘在 x=243、下边缘在 y=35，
#      齿轮在 (248,22) 时热区圆到标题的最短距离是 13.9pt ——
#      比热区半径大 2.9pt，点标题边缘不会误开设置面板。
#   3. 往上挪也不能太狠：y=20 时齿轮齿顶离卡片上边只剩 2pt，
#      会显得顶在卡片边上。
#
# 之前的位置 (246,26) 热区到标题只有 9.5pt —— 压在标题最后一个字
# 「啦」的右上角上，点标题边缘就弹设置面板，用户完全不知道发生了什么。
ALERT_GEAR_POS = (248, 22)


# ---------------- 闹钟式拨轮控件 ----------------
class TimeDial(tk.Frame):
    """HH : MM 两个可上下拨动的 Spinbox，像设闹钟一样"""

    def __init__(self, master, hhmm="21:30", changed=None):
        super().__init__(master)
        hm = parse_hhmm(hhmm) or (21, 30)
        self.var_h = tk.StringVar(value=f"{hm[0]:02d}")
        self.var_m = tk.StringVar(value=f"{hm[1]:02d}")
        self.changed = changed
        sb_kw = dict(width=3, font=ui_font(15, True), justify="center",
                     wrap=True, buttonbackground="#dfe5ec", relief="flat",
                     readonlybackground="#ffffff", bg="#ffffff",
                     fg=C_TEXT, insertbackground=C_TEXT)
        self.sp_h = tk.Spinbox(self, from_=0, to=23, textvariable=self.var_h,
                               command=self._on_change, **sb_kw)
        self.sp_m = tk.Spinbox(self, from_=0, to=55, increment=5,
                               textvariable=self.var_m, command=self._on_change,
                               **sb_kw)
        colon = tk.Label(self, text=":", font=ui_font(15, True), bg=master["bg"])
        self.sp_h.pack(side="left")
        colon.pack(side="left", padx=2)
        self.sp_m.pack(side="left")
        for sp in (self.sp_h, self.sp_m):
            sp.bind("<KeyRelease>", lambda e: self._on_change())

    def _on_change(self, *_):
        if self.changed:
            try:
                self.changed(self.get())
            except ValueError:
                pass

    def get(self):
        h = max(0, min(23, int(float(self.var_h.get() or 0))))
        m = max(0, min(59, int(float(self.var_m.get() or 0))))
        return f"{h:02d}:{m:02d}"


class NumDial(tk.Frame):
    """数字拨轮（上下箭头增减）"""

    def __init__(self, master, value=60, lo=0, hi=1440, step=5, unit="分钟",
                 width=5, changed=None):
        super().__init__(master)
        self.lo, self.hi = lo, hi
        self.var = tk.StringVar(value=str(int(value)))
        self.changed = changed
        self.sp = tk.Spinbox(self, from_=lo, to=hi, increment=step,
                             textvariable=self.var, width=width,
                             font=ui_font(12), justify="center", wrap=False,
                             buttonbackground="#dfe5ec", relief="flat",
                             bg="#ffffff", fg=C_TEXT, command=self._on_change)
        self.sp.pack(side="left")
        if unit:
            tk.Label(self, text=unit, font=ui_font(9), bg=master["bg"],
                     fg=C_DIM).pack(side="left", padx=(4, 0))
        self.sp.bind("<KeyRelease>", lambda e: self._on_change())

    def _on_change(self, *_):
        if self.changed:
            try:
                self.changed(self.get())
            except ValueError:
                pass

    def get(self):
        try:
            v = int(float(self.var.get() or 0))
        except ValueError:
            v = self.lo
        return max(self.lo, min(self.hi, v))


# ---------------- CustomTkinter 控件层 ----------------
# 13.6k★ 的 CustomTkinter 提供现代圆角控件（CTkButton / CTkSwitch /
# CTkEntry），用来把设置面板从「tk.Label 拼出来的按钮」升级成
# 真正的现代卡片式界面。
#
# 兼容性：CTK 控件可安全挂在原生 tk 父级下（已验证），因此
# 浮窗本体仍用原生 tk.Canvas —— 那是画布渲染，CTK 管不到，
# 硬套反而会破坏舷窗的自定义绘制。
if HAVE_CTK:
    ctk.set_appearance_mode("light")

    class _CTKStepper(ctk.CTkFrame):
        """CTK 版数字拨轮：上下箭头 + 可输入的数字框。

        保留原 NumDial 的外部接口（.var / .get()），
        所以设置面板的 collect/reset 逻辑两边通用。
        """

        def __init__(self, master, value=60, lo=0, hi=1440, step=5,
                     unit="分钟", width=4, changed=None):
            super().__init__(master, fg_color="transparent")
            self.lo, self.hi = lo, hi
            self.step = step
            self.unit = unit
            self.changed = changed
            self.var = tk.StringVar(value=str(int(value)))
            # 注意：绝不能设 self.var_m = None。
            # 面板的 _reset 用 hasattr(w, "var_m") 区分「时间拨轮」和
            # 「数字拨轮」；哪怕赋 None，hasattr 也会返回 True，
            # 数字拨轮会被误当成时间拨轮去取 var_h 而崩。

            # CTkEntry 的 width 单位是像素，不是字符数。
            # 按字符数换算会导致「120」被截成「12C」（末位被切掉）。
            self.entry = ctk.CTkEntry(
                self, textvariable=self.var, width=56,
                font=ui_font(14, True), justify="center",
                corner_radius=8, border_width=1, border_color=C_LINE,
                fg_color="#ffffff", text_color=C_TEXT)
            self.entry.pack(side="left")

            arrow_col = ctk.CTkFrame(self, fg_color="transparent")
            arrow_col.pack(side="left", padx=(3, 0))
            up = ctk.CTkButton(arrow_col, text="▲", width=18, height=13,
                                corner_radius=4, fg_color=C_SOFT,
                                hover_color="#d3dae3", text_color=C_DIM,
                                font=ui_font(8), command=self._up)
            up.pack()
            down = ctk.CTkButton(arrow_col, text="▼", width=18, height=13,
                                  corner_radius=4, fg_color=C_SOFT,
                                  hover_color="#d3dae3", text_color=C_DIM,
                                  font=ui_font(8), command=self._down)
            down.pack()

            if unit:
                ctk.CTkLabel(self, text=unit, font=ui_font(11),
                             text_color=C_DIM).pack(side="left", padx=(6, 0))

            self.entry.bind("<KeyRelease>", lambda e: self._on_change())
            self.entry.bind("<FocusOut>", lambda e: self._on_change())

        def _bump(self, delta):
            try:
                v = int(float(self.var.get() or 0))
            except (TypeError, ValueError):
                v = self.lo
            v = max(self.lo, min(self.hi, v + delta))
            self.var.set(str(v))
            self._on_change()

        def _up(self):
            self._bump(self.step)

        def _down(self):
            self._bump(-self.step)

        def _on_change(self, *_):
            if self.changed:
                try:
                    self.changed(self.get())
                except ValueError:
                    pass

        def get(self):
            try:
                v = int(float(self.var.get() or 0))
            except (TypeError, ValueError):
                v = self.lo
            return max(self.lo, min(self.hi, v))

    class _CTKTimeDial(ctk.CTkFrame):
        """CTK 版闹钟拨轮：HH : MM，保留 .var_h / .var_m / .get()。"""

        def __init__(self, master, hhmm="21:30", changed=None):
            super().__init__(master, fg_color="transparent")
            hm = parse_hhmm(hhmm) or (21, 30)
            self.var_h = tk.StringVar(value=f"{hm[0]:02d}")
            self.var_m = tk.StringVar(value=f"{hm[1]:02d}")
            self.changed = changed

            self.eh = ctk.CTkEntry(self, textvariable=self.var_h, width=52,
                                   font=ui_font(15, True), justify="center",
                                   corner_radius=8, border_width=1,
                                   border_color=C_LINE, fg_color="#ffffff",
                                   text_color=C_TEXT)
            self.eh.pack(side="left")
            ctk.CTkLabel(self, text=":", font=ui_font(15, True),
                         text_color=C_DIM, width=12).pack(side="left")
            self.em = ctk.CTkEntry(self, textvariable=self.var_m, width=52,
                                   font=ui_font(15, True), justify="center",
                                   corner_radius=8, border_width=1,
                                   border_color=C_LINE, fg_color="#ffffff",
                                   text_color=C_TEXT)
            self.em.pack(side="left")

            arrow_col = ctk.CTkFrame(self, fg_color="transparent")
            arrow_col.pack(side="left", padx=(4, 0))
            ctk.CTkButton(arrow_col, text="▲", width=18, height=13,
                          corner_radius=4, fg_color=C_SOFT,
                          hover_color="#d3dae3", text_color=C_DIM,
                          font=ui_font(8),
                          command=self._bump_h).pack()
            ctk.CTkButton(arrow_col, text="▼", width=18, height=13,
                          corner_radius=4, fg_color=C_SOFT,
                          hover_color="#d3dae3", text_color=C_DIM,
                          font=ui_font(8),
                          command=self._bump_m).pack()

            self.eh.bind("<KeyRelease>", lambda e: self._on_change())
            self.em.bind("<KeyRelease>", lambda e: self._on_change())

        def _bump_h(self):
            hm = parse_hhmm(self.get()) or (21, 30)
            self.var_h.set(f"{(hm[0] + 1) % 24:02d}")
            self._on_change()

        def _bump_m(self):
            hm = parse_hhmm(self.get()) or (21, 30)
            self.var_m.set(f"{(hm[1] + 5) % 60:02d}")
            self._on_change()

        def _on_change(self, *_):
            if self.changed:
                try:
                    self.changed(self.get())
                except ValueError:
                    pass

        def get(self):
            h = max(0, min(23, int(float(self.var_h.get() or 0))))
            m = max(0, min(59, int(float(self.var_m.get() or 0))))
            return f"{h:02d}:{m:02d}"


# ---------------- 设置窗口（双击浮窗打开 / 首次引导共用） ----------------
class LegacySettingsDialog(tk.Toplevel):
    """原生 tk 版设置面板 —— CustomTkinter 不可用时的降级路径。

    界面朴素，但功能与 CTK 版完全一致（同一套 SETT_ITEMS、
    同样的 collect/_reset 语义）。
    """

    def __init__(self, master, cfg, title="大水大睡大眺望 设置",
                 intro="间隔 0 = 关 · 时间留空 = 不提醒 · 右键舷窗回这里"):
        super().__init__(master)
        self.cfg = cfg
        self.on_saved = None
        self.title(title)
        self.configure(bg="#ffffff")
        self.resizable(False, False)
        self.transient(master)

        tk.Label(self, text="🌿 大水大睡大眺望", font=ui_font(15, True),
                 bg="#ffffff", fg=C_TEXT).pack(pady=(16, 2))
        tk.Label(self, text=intro, font=ui_font(9), bg="#ffffff",
                 fg=C_DIM).pack(pady=(0, 10))

        body = tk.Frame(self, bg="#ffffff", padx=22)
        body.pack()
        self.widgets = {}
        for i, (key, label, hint, kind) in enumerate(SETT_ITEMS):
            row = tk.Frame(body, bg="#ffffff")
            row.grid(row=i, column=0, sticky="w", pady=7)
            tk.Label(row, text=label, font=ui_font(11), bg="#ffffff",
                     fg=C_TEXT, width=12, anchor="w").pack(side="left")
            if kind == "int":
                w = NumDial(row, value=cfg.get(key, 0) or 0,
                            unit=("" if key == "sound" else
                                  "秒" if "seconds" in key else "分钟"))
                w.pack(side="left")
            elif kind == "time":
                w = TimeDial(row, hhmm=cfg.get(key) or "21:30")
                w.pack(side="left")
                tk.Label(row, text="(留 00:00 关)" if False else "",
                         bg="#ffffff").pack(side="left")
            else:  # bool
                var = tk.BooleanVar(value=bool(cfg.get(key)))
                w = tk.Checkbutton(row, variable=var, bg="#ffffff",
                                   activebackground="#ffffff")
                w.var = var
                w.pack(side="left")
            self.widgets[key] = w
            # 2026-11-18 用户截图反馈：每一项后面的 hint 小字
            # （「每几分钟一次（0=关）」这种）全部删掉 ——
            # 10 行重复的小字是视觉噪音，关键规则（0=关 / 留空=不提醒）
            # 已经合并进面板顶部 intro 一行里。
            # hint 数据仍保留在 SETT_ITEMS，只是不再逐项渲染。

        btns = tk.Frame(self, bg="#ffffff")
        btns.pack(pady=(14, 18))
        ok = tk.Label(btns, text="保存", font=ui_font(11, True),
                      bg=C_TEXT, fg=C_BTN_FG, cursor="hand2",
                      padx=18, pady=5)
        ok.pack(side="left", padx=6)
        ok.bind("<Button-1>", lambda e: self._save())
        reset = tk.Label(btns, text="恢复默认", font=ui_font(10),
                         bg="#e9edf2", fg=C_DIM, cursor="hand2",
                         padx=12, pady=5)
        reset.pack(side="left", padx=6)
        reset.bind("<Button-1>", lambda e: self._reset())

        self.bind("<Return>", lambda e: self._save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def collect(self):
        """读出表单 → dict；非法值返回 None"""
        out = {}
        for key, _, _, kind in SETT_ITEMS:
            w = self.widgets[key]
            if kind == "int":
                out[key] = w.get()
            elif kind == "time":
                out[key] = w.get()
            else:
                out[key] = bool(w.var.get())
        return out

    def _reset(self):
        for key, val in DEFAULT_CONFIG.items():
            if key not in self.widgets:
                continue
            w = self.widgets[key]
            if hasattr(w, "var_m"):          # TimeDial
                hm = parse_hhmm(str(val)) or (21, 30)
                w.var_h.set(f"{hm[0]:02d}")
                w.var_m.set(f"{hm[1]:02d}")
            elif hasattr(w, "var"):           # NumDial
                w.var.set(str(int(val)))
            else:                             # Checkbutton
                w.var.set(bool(val))

    def _save(self):
        out = self.collect()
        self.cfg.update(out)
        save_config(self.cfg)
        if self.on_saved:
            self.on_saved()
        self.destroy()


if HAVE_CTK:
    class SettingsDialog(ctk.CTkToplevel):
        """CustomTkinter 版设置面板（13.6k★ 库）。

        相比原生 tk 版：
        - 卡片分组（间隔 / 每日 / 黑屏 / 开关），信息层次清楚
        - 真圆角按钮 + hover 反馈，不再是「用 Label 假装按钮」
        - 开关用 CTkSwitch，视觉上比系统 Checkbutton 干净
        - 拨轮用 CTkEntry + 圆角箭头按钮
        """

        def __init__(self, master, cfg, title="大水大睡大眺望 设置",
                     intro="间隔 0 = 关 · 时间留空 = 不提醒 · 右键舷窗回这里"):
            super().__init__(master)
            self.cfg = cfg
            self.on_saved = None
            self.title(title)
            self.configure(fg_color="#ffffff")
            self.resizable(False, False)
            self.transient(master)

            # —— 标题区 ——
            ctk.CTkLabel(self, text="🌿 大水大睡大眺望", font=ui_font(17, True),
                         text_color=C_TEXT).pack(pady=(18, 2))
            ctk.CTkLabel(self, text=intro, font=ui_font(11),
                         text_color=C_DIM).pack(pady=(0, 12))

            # —— 卡片容器：按语义分组，不再是 10 行平铺 ——
            groups = [
                ("⏱  间隔提醒", ["eye_minutes", "move_minutes", "water_minutes"]),
                ("🌙  每日提醒", ["shower_time", "sleep_time"]),
                ("🖥  黑屏时长", ["prewarn_seconds", "blackout_seconds",
                                 "blackout_brief_seconds"]),
                ("🎙  模式开关", ["meeting_mode", "sound", "autostart"]),
            ]
            meta = {k: (lb, hint, kind) for k, lb, hint, kind in SETT_ITEMS}
            self.widgets = {}

            for gi, (gname, keys) in enumerate(groups):
                card = ctk.CTkFrame(self, fg_color="#f7f9fb",
                                    corner_radius=14,
                                    border_width=1, border_color="#e9eef4")
                card.pack(fill="x", padx=20, pady=(0, 9))
                ctk.CTkLabel(card, text=gname, font=ui_font(12, True),
                             text_color=C_ACCENT, anchor="w").pack(
                                 fill="x", padx=14, pady=(10, 2))

                for ri, key in enumerate(keys):
                    label, hint, kind = meta[key]
                    row = ctk.CTkFrame(card, fg_color="transparent")
                    row.pack(fill="x", padx=14, pady=4)

                    ctk.CTkLabel(row, text=label, font=ui_font(12),
                                 text_color=C_TEXT, width=15,
                                 anchor="w").pack(side="left")

                    if kind == "int":
                        w = _CTKStepper(
                            row, value=cfg.get(key, 0) or 0,
                            unit=("" if key == "sound" else
                                  "秒" if "seconds" in key else "分钟"))
                        w.pack(side="left")
                    elif kind == "time":
                        w = _CTKTimeDial(row, hhmm=cfg.get(key) or "21:30")
                        w.pack(side="left")
                    else:  # bool → 开关
                        var = tk.BooleanVar(value=bool(cfg.get(key)))
                        w = ctk.CTkSwitch(
                            row, text="", variable=var,
                            onvalue=True, offvalue=False, width=40,
                            progress_color=C_ACCENT, fg_color="#c3ccd6",
                            button_color="#ffffff",
                            button_hover_color="#eef2f7")
                        w.var = var
                        w.pack(side="left")
                    self.widgets[key] = w

            # 2026-11-18 用户截图反馈：每一项后面的 hint 小字全部删掉
            #（跟 Legacy 面板同一轮改动，两版必须保持一致）。
            # 关键规则集中在顶部 intro 一行，底部帮助卡片一并移除。

            # —— 底部按钮 ——
            btns = ctk.CTkFrame(self, fg_color="transparent")
            btns.pack(pady=(14, 18))
            reset = ctk.CTkButton(btns, text="恢复默认", width=96, height=34,
                                   corner_radius=10, fg_color=C_SOFT,
                                   hover_color="#d3dae3", text_color=C_DIM,
                                   font=ui_font(12), command=self._reset)
            reset.pack(side="left", padx=6)
            ok = ctk.CTkButton(btns, text="保存", width=104, height=34,
                                corner_radius=10, fg_color=C_ACCENT,
                                hover_color=C_ACCENT_HOVER, text_color=C_BTN_FG,
                                font=ui_font(12, True), command=self._save)
            ok.pack(side="left", padx=6)

            self.bind("<Return>", lambda e: self._save())
            self.bind("<Escape>", lambda e: self.destroy())
            self.protocol("WM_DELETE_WINDOW", self.destroy)

        def collect(self):
            """读出表单 → dict"""
            out = {}
            for key, _, _, kind in SETT_ITEMS:
                w = self.widgets[key]
                if kind in ("int", "time"):
                    out[key] = w.get()
                else:
                    out[key] = bool(w.var.get())
            return out

        def _reset(self):
            for key, val in DEFAULT_CONFIG.items():
                if key not in self.widgets:
                    continue
                w = self.widgets[key]
                if hasattr(w, "var_m"):          # 时间拨轮
                    hm = parse_hhmm(str(val)) or (21, 30)
                    w.var_h.set(f"{hm[0]:02d}")
                    w.var_m.set(f"{hm[1]:02d}")
                elif isinstance(w.var, tk.BooleanVar):   # 开关
                    w.var.set(bool(val))
                elif hasattr(w, "var"):           # 数字拨轮
                    w.var.set(str(int(val)))

        def _save(self):
            out = self.collect()
            self.cfg.update(out)
            save_config(self.cfg)
            if self.on_saved:
                self.on_saved()
            self.destroy()
else:
    # CustomTkinter 不可用 → 降级到原生 tk 面板
    SettingsDialog = LegacySettingsDialog


# ---------------- 主应用 ----------------
class FloatApp:
    def __init__(self, root, cfg):
        self.root = root
        self.cfg = cfg
        self.base_opacity = float(cfg.get("opacity", 0.96))
        self.queue = []
        self.current = None
        self.auto_left = 0
        self.hover = False
        self.prewarn = False
        self.phase = 0.0
        self.last_bob = 0.0
        self.blackout = None
        self.black_left = 0
        self.settings_win = None
        self._renag = {}         # {提醒: (几点再来一轮, 哪一天)}
        self._gear_hover_on = False     # 鼠标当前是否在齿轮热区里
        self._last_tick = None     # 上次 tick 时间（用于休眠唤醒检测）
        self.next_run = self._build_schedule()
        self.images = self._load_images()

        root.title("大水大睡大眺望")
        _set_borderless(root)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", self.base_opacity)
        except (tk.TclError, ValueError):
            pass
        root.configure(bg=C_CABIN)
        # macOS 有时会把无边框窗口重置回带红绿灯的标准窗口。
        # 三重保险：<Map> 事件（窗口重映射时立刻修）、启动后两次
        # 短延迟（覆盖启动竞态）、以及 2 秒一次的持续巡检
        # （覆盖运行中任何时刻的重置）。
        root.bind("<Map>", self._ensure_borderless, add="+")
        root.after(200, self._ensure_borderless)
        root.after(1200, self._ensure_borderless)
        root.after(2000, self._borderless_watch)

        self.w, self.h = BUBBLE
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        self.x, self.y = sw - 200, sh - 290
        root.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")
        # 关键：macOS Tk 上，窗口映射（显示）之前调 geometry()，
        # 其中的位置参数会被静默忽略 —— 窗口会停在 Tk 的默认层叠
        # 位置 (5,30) 而不是我们算好的右下角。
        # 实测：映射前设 → (5,30)；映射后再设一次 → (1240,610)。
        # 所以这里先设尺寸（等窗口显示），稍后再设一次位置。
        root.after(120, self._place_at_default)

        self.cv = tk.Canvas(root, width=self.w, height=self.h,
                            bg=C_CABIN, highlightthickness=0, takefocus=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Button-1>", self._on_canvas_click, add="+")
        self.cv.bind("<B1-Motion>", self._drag_move, add="+")
        self.cv.bind("<Motion>", self._on_canvas_motion, add="+")
        self.cv.bind("<Double-Button-1>",
                     lambda e: self._open_settings(), add="+")
        self.cv.bind("<Button-3>", self._show_menu, add="+")
        self.cv.bind("<Enter>", lambda e: self._set_hover(True), add="+")
        self.cv.bind("<Leave>", lambda e: self._on_canvas_leave(e), add="+")

        self._create_items()
        self._layout()

        root.after(50, self._animate)
        root.after(1000, self._tick)

    def _place_at_default(self):
        """把窗口放到屏幕右下角。

        必须在窗口已经显示之后调用 —— macOS Tk 会忽略映射前
        geometry() 里的位置参数（窗口会停在默认层叠位置 5,30）。
        """
        try:
            if self.root.winfo_viewable():
                self.root.geometry(f"+{self.x}+{self.y}")
        except tk.TclError:
            pass

    def _ensure_borderless(self, *_):
        """保证窗口永远没有标题栏 / 红绿灯。

        macOS 会时不时把 overrideredirect 窗口重置回标准窗口
        （表现就是浮窗变成可拖标题栏的普通窗口）。
        注意：重置后 `overrideredirect()` 返回的是 None 而不是 False，
        所以判断必须写成「不是 True」。

        兜底不能只是启动时跑一两次 —— 实测重置发生在启动之后，
        那之后没有任何机制会把它修回来，用户就看到一个带标题栏的
        浮窗。所以改成周期性巡检（_borderless_watch）。
        """
        try:
            # 读取也要防一手：wm overrideredirect 在某些环境下返回空字符串，
            # tkinter 的 _getboolean 会直接抛 TclError。
            # 读不到就当作「需要修复」，宁可多套一次无边框。
            try:
                state = self.root.overrideredirect()
            except tk.TclError:
                state = None
            if _needs_borderless_fix(state):
                _set_borderless(self.root)
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass

    def _borderless_watch(self):
        """周期性巡检无边框状态（每 2 秒一次）。

        为什么要持续巡检而不是「发现重置就修」：
        macOS 的重置是静默的，窗口样式已经变了，但 Tk 侧不一定
        收到任何事件。只靠 <Map> 绑定 + 启动时的一两次 after，
        覆盖不到运行中发生的重置。
        """
        self._ensure_borderless()
        try:
            self.root.after(2000, self._borderless_watch)
        except tk.TclError:
            pass

    # ---------- 素材 ----------
    def _load_images(self):
        imgs = {}
        for path in glob.glob(os.path.join(ASSETS_DIR, "sz_*.png")):
            m = re.search(r"sz_(\d+)x(\d+)\.png$", path)
            if m:
                imgs[(int(m.group(1)), int(m.group(2)))] = tk.PhotoImage(master=self.root, file=path)
        # 提醒卡专用素材：底色已经换成卡片色（见 assets/recolor_assets.py），
        # 所以舷窗能直接融进卡片，不会露出原来那块灰底。
        self.card_images = {}
        for path in glob.glob(os.path.join(ASSETS_DIR,
                                           "card_%s_*.png" % ALERT_TONE)):
            m = re.search(r"card_\w+_(\d+)x(\d+)\.png$", path)
            if m:
                self.card_images[(int(m.group(1)), int(m.group(2)))] = \
                    tk.PhotoImage(master=self.root, file=path)
        return imgs

    # ---------- 调度 ----------
    def _build_schedule(self):
        cfg, now = self.cfg, datetime.now()
        schedule, self.reschedule = {}, {}
        for key, cfg_key in (("eye", "eye_minutes"), ("move", "move_minutes"),
                             ("water", "water_minutes")):
            v = cfg.get(cfg_key, 0)
            try:
                v = int(v)
            except (TypeError, ValueError):
                v = 0
            if v > 0:
                schedule[key] = now + timedelta(minutes=v)
                self.reschedule[key] = ("interval", timedelta(minutes=v))
        for key, cfg_key in (("shower", "shower_time"), ("sleep", "sleep_time")):
            hm = parse_hhmm(cfg.get(cfg_key, "") or "")
            if hm and (hm[0], hm[1]) != (0, 0):
                schedule[key] = next_daily(*hm)
                self.reschedule[key] = ("daily", hm)
        return schedule

    def _next_event(self):
        # 当天已勾掉的提醒不再参与倒计时
        cands = {k: t for k, t in self.next_run.items()
                 if not self._is_done(k)}
        if not cands:
            return None, 0
        key = min(cands, key=lambda k: cands[k])
        return key, int((cands[key] - datetime.now()).total_seconds())

    def _is_done(self, key):
        """这条每日提醒今天是否已被勾掉"""
        days = self.cfg.get("done_days") or {}
        return days.get(key) == datetime.now().strftime("%Y-%m-%d")

    # ---------- 常驻元素（只创建一次） ----------
    def _create_items(self):
        cv = self.cv
        # 提醒卡的卡片底 —— 必须最先创建，好让舷窗和文字都压在它上面。
        # （之前那块近白色面板是后创建的，结果它盖在舷窗图之上，
        #   逼得布局必须把图和文字分开摆 —— 直接导致「两个框」。）
        self.card_id = round_rect(cv, *ALERT_CARD, ALERT_CARD_R,
                                  fill=ALERT_CARD_BG, outline="",
                                  state="hidden")
        self.img_id = cv.create_image(0, 0, anchor="nw")
        self.icon_id = cv.create_text(
            0, 0, text="🌿", font=ui_font(28), fill=C_TEXT, tags=("icon",))
        # 泡泡文字：素材灰区（GRAY_Y 之下）两行，行距舒展
        # 字号比原版放大一档（10/8 → 12/10）：悬窗远看小字吃力。
        # 泡泡文字：字号比上一版放大一档（12/10 → 14/12）。
        # 这里是目标值，实际字号由 _set_bubble_text 按实测宽度调整
        # （140pt 宽的泡泡放不下最长的那句，见 BUBBLE_*_MAX_W）。
        self.time_id = cv.create_text(0, 0, text="",
                                      font=ui_font(BUBBLE_TIME_SIZE, True),
                                      fill=C_TEXT)
        self.name_id = cv.create_text(0, 0, text="",
                                      font=ui_font(BUBBLE_NAME_SIZE),
                                      fill=C_DIM)
        # —— 可见入口：设置齿轮 + 会议模式指示 ——
        # 之前只有隐藏手势（双击/右键），用户根本不知道它们存在。
        # 现在把入口画出来，点了就开设置面板。
        # 齿轮底板改成「无描边淡色圆」，不再是一个突兀的白框：
        # 旧的白色圆角方块 + 深描边浮在灰条上，像贴错了的控件。
        #
        # 齿轮本体不用字符「⚙」而是 Canvas 图元绘制 —— 这个字符
        # (U+2699) 在 macOS Tk 里没有可用字形，会静默渲染成空白，
        # 结果就是「设置入口完全看不见」。用图元则跨平台 100% 可靠。
        self.gear_id = self._draw_gear(cv, BUBBLE[0] - 16, BUBBLE_IMG[1] + 24)
        self.gear_bg = cv.create_oval(
            BUBBLE[0] - 29, BUBBLE_IMG[1] + 12,
            BUBBLE[0] - 3, BUBBLE_IMG[1] + 38,
            fill=C_HOVER_TINT, outline="", tags=("gear",))
        # 底板必须压在齿轮图标下面：后创建的画布元素层级更高，
        # 不降序的话白底板会把 ⚙ 完全盖住（只剩一个白色方块）。
        cv.tag_lower(self.gear_bg, self.gear_id)
        # 平时隐藏底板，只留图标；鼠标靠近时才淡入，避免灰条上挂个框。
        cv.itemconfigure(self.gear_bg, state="hidden")
        self.mute_id = cv.create_text(
            0, 0, text="🔇", font=ui_font(11), fill="#c8802f",
            tags=("mute",), state="hidden")
        # 静音指示：🔕 表示「提醒照弹，但不出声」
        self.silent_id = cv.create_text(
            0, 0, text="🔕", font=ui_font(11), fill=C_DIM,
            tags=("silent",), state="hidden")
        # 标题里的 emoji 单独成元素：emoji 与汉字混在同一个 text item 里
        # 会共用一个基线，emoji 字形比汉字高出一截，把整行顶得歪歪扭扭
        # （截图里「🌙 该睡觉啦」就是这个问题）。
        # 拆开后 emoji 独立居中、汉字独立排版，互不干扰。
        #
        # 字号比上一版小一档、标题去掉粗体：
        # 「柔和」主要来自去掉 bold（PingFang 的 bold 很重，
        # 15pt 加粗的中文在小卡片上像标题栏），而不是单纯缩小。
        self.a_icon_id = cv.create_text(0, 0, text="", font=ui_font(14),
                                        fill=C_TEXT)
        self.a_title_id = cv.create_text(0, 0, text="", font=ui_font(13),
                                         fill=C_TEXT)
        self.a_sub_id = cv.create_text(0, 0, text="", font=ui_font(10),
                                       fill=C_DIM, justify="center")
        self.a_count_id = cv.create_text(0, 0, text="",
                                         font=ui_font(13), fill=C_TEXT)
        # 按钮：底板和文字必须成对出现。
        # 之前 a_btn_txt 的坐标从未设置过，文字永远停在 (0,0)，
        # 所以截图里那个按钮只剩一个空的小灰方块。
        self.a_btn_id = round_rect(cv, 0, 0, 10, 10, 8, fill=C_ACCENT,
                                   outline="", tags=("btn",))
        # 按钮文案不要带 ✓。
        #
        # U+2713 不在 PingFang SC 里，macOS 会回退到别的字体来渲染它 ——
        # 实测回退出来的是**衬线斜体**的勾，和旁边黑体的「知道了」
        # 完全是两套字体，看起来像贴上去的一个外来物。
        # 而且按钮只有 62pt 宽，「知道了 ✓」已经 52pt，勾几乎顶到右边缘。
        # 用户截图里就是这个样子：勾既突兀又挤。
        # 干脆不要 —— 按钮本身就是「知道了」，不需要再打一个勾。
        self.a_btn_txt = cv.create_text(0, 0, text="知道了",
                                        font=ui_font(10, True), fill=C_BTN_FG)
        self.a_hint_id = cv.create_text(0, 0, text="", font=ui_font(9),
                                        fill=C_DIM)
        cv.tag_bind("btn", "<Button-1>", lambda e: self._dismiss())
        cv.tag_bind("a_btn_txt", "<Button-1>", lambda e: self._dismiss())
        # 齿轮的点击和 hover 都不走 Tk 的 tag 绑定，统一用距离判定
        # （见 _gear_hit / _on_canvas_click / _on_canvas_motion）。
        #
        # 两个原因：
        #  1. Tk 里只有「有填充的图元」收得到点击，透明热区画不出来；
        #  2. 齿轮是外圈 + 8 齿 + 中心孔共 10 个图元，同一 tag 的图元
        #     之间移动会反复触发 Leave/Enter，底板会一闪一闪的。
        #     距离判定没有这个问题 —— 只有一个真值。

    def _gear_hover(self, on):
        """齿轮 hover：底板淡入 / 淡出，图标同步提亮。

        on 的真值同时记进 _gear_hover_on，
        这样距离判定（_on_canvas_motion）才知道状态有没有变，
        不会每帧都重复设置 itemconfig。
        """
        self._gear_hover_on = bool(on)
        if not (self.gear_id and self.gear_bg):
            return
        try:
            self.cv.itemconfig(self.gear_bg, state="normal" if on else "hidden")
            self.cv.itemconfig(self.gear_id, fill=C_TEXT if on else C_GEAR)
            for iid in getattr(self, "gear_extra", ()):
                # 中心孔是「挖空」，颜色必须跟所在底色一致，
                # 不能跟着齿轮变灰 —— 否则孔就看不见了。
                if iid == getattr(self, "gear_hole_id", None):
                    continue
                self.cv.itemconfig(iid, fill=C_TEXT if on else C_GEAR)
            self._set_gear_hole(getattr(self, "gear_bg_color", C_CABIN))
        except tk.TclError:
            pass

    def _draw_gear(self, cv, cx, cy):
        """用 Canvas 图元画一个齿轮，返回外圈元素的 id。

        为什么不用字符「⚙」：
        U+2699 在 macOS Tk 里没有可用字形，会静默渲染成空白 ——
        表现就是「设置入口完全看不见」，而且不报任何错。
        用图元（圆 + 齿）则跨平台 100% 可靠，且能精确控制大小。

        齿轮 = 一个深色外圈圆 + 8 个小方齿 + 一个浅色中心孔。
        中心孔用所在底色画，等效于「挖空」，比用 outline 描边更干净。
        提醒卡里它落在卡片上、常驻泡泡里落在画布灰上，
        所以孔的颜色要跟着场景变（见 _set_gear_hole）。

        尺寸经过实测校准：半径 6.8 的齿轮在旧卡片里过于抢眼
        （像个主按钮），5.2 那版齿块又突出来占了一半整体，
        用户连着两次说「还要再小一些」。现在是 4.2 ——
        外圈 8pt、含齿 16pt，是个不抢戏的入口图标。

        代价是「看得见」不等于「点得中」：8pt 的目标鼠标很难瞄准。
        所以真正的点击判定不走 Tk 的 tag 命中（透明图元收不到点击），
        而是在 _on_canvas_click 里用 GEAR_HIT_R 做距离判定。
        """
        r = GEAR_R                    # 齿顶半径
        ring = cv.create_oval(
            cx - r, cy - r, cx + r, cy + r,
            fill=C_GEAR, outline="", tags=("gear",))
        teeth = []
        for i in range(8):
            a = math.radians(i * 45)
            # 齿块尺寸按外圈半径等比推导，这样改 GEAR_R 时
            # 整个齿轮是缩放而不是「外圈变了、齿还是老尺寸」。
            tr = r * 1.33              # 齿块外半径
            tw = r * 0.37              # 齿块半宽
            tx, ty = cx + tr * math.cos(a), cy + tr * math.sin(a)
            # 每个齿是一个小方块，用旋转矩阵对齐到径向
            c, s = math.cos(a), math.sin(a)
            pts = []
            for dx, dy in ((-tw, -tw), (tw, -tw), (tw, tw), (-tw, tw)):
                px, py = dx * c - dy * s, dx * s + dy * c
                pts.extend((tx + px, ty + py))
            t = cv.create_polygon(pts, fill=C_GEAR, outline="", tags=("gear",))
            teeth.append(t)
        # 中心孔：用所在底色覆盖，画出「挖空」的观感
        hole = cv.create_oval(
            cx - r * 0.37, cy - r * 0.37, cx + r * 0.37, cy + r * 0.37,
            fill=C_CABIN, outline="", tags=("gear",))
        self.gear_extra = tuple(teeth) + (hole,)
        self.gear_hole_id = hole
        self.gear_center = (cx, cy)
        # 齿和外圈在中心孔之上，所以孔要 tag_raise 到最上层
        cv.tag_raise(hole)
        return ring

    def _set_gear_hole(self, bg):
        """把齿轮中心孔改成当前所在底色（挖空效果要跟背景一致）。"""
        self.gear_bg_color = bg
        if getattr(self, "gear_hole_id", None):
            try:
                self.cv.itemconfig(self.gear_hole_id, fill=bg)
            except tk.TclError:
                pass

    def _hide(self, *ids):
        for i in ids:
            self.cv.itemconfig(i, state="hidden")

    def _show(self, *ids):
        for i in ids:
            self.cv.itemconfig(i, state="normal")

    def _move_gear(self, cx, cy):
        """把整组齿轮图元移动到 (cx, cy)。

        齿轮由多个图元组成（外圈 + 8 齿 + 中心孔），
        必须整体平移，否则会散架。
        """
        cv = self.cv
        dx, dy = cx - self.gear_center[0], cy - self.gear_center[1]
        for iid in (self.gear_id,) + tuple(getattr(self, "gear_extra", ())):
            cv.move(iid, dx, dy)
        self.gear_center = (cx, cy)
        cv.coords(self.gear_bg, cx - GEAR_BG_R, cy - GEAR_BG_R,
                  cx + GEAR_BG_R, cy + GEAR_BG_R)

    def _gear_hit(self, x, y):
        """点 (x, y) 是否落在齿轮的逻辑热区里。

        为什么不用 Tk 的命中检测：
        Tk 画布只有「有填充的图元」才收得到点击，
        fill="" 的透明 oval 是死的（实测点它只触发 canvas 级绑定）。
        所以齿轮缩小到 8pt 之后，必须自己算距离。

        热区比可见齿轮大一圈半（12pt vs 8pt 外圈），
        小图标才点得中 —— 8pt 的目标鼠标根本瞄不准。
        """
        cx, cy = self.gear_center
        return (x - cx) ** 2 + (y - cy) ** 2 <= GEAR_HIT_R ** 2

    # ---------- 布局（固定尺寸） ----------
    def _layout(self):
        if self.current:
            self._layout_alert()
        else:
            self._layout_bubble()

    def _layout_bubble(self):
        cv = self.cv
        w, h = self.w, self.h
        self._hide(self.a_icon_id, self.a_title_id, self.a_sub_id,
                   self.a_count_id, self.a_btn_id, self.a_btn_txt,
                   self.a_hint_id, self.card_id)
        self._show(self.icon_id, self.time_id, self.name_id)
        img = self.images.get(BUBBLE_IMG)
        if img:
            cv.itemconfig(self.img_id, image=img)
        cv.coords(self.img_id, 0, 0)
        cv.coords(self.icon_id, BUBBLE_IMG[0] * 0.535, BUBBLE_IMG[1] * 0.46)
        # 文字条在图片下方（y >= 193），与图物理隔离，行距舒展
        # 字号放大后重新分配两行的基线：主行上移一点、副行下移一点，
        # 保持整体在 48px 文字条内居中，不顶边也不压边。
        cv.coords(self.time_id, w / 2, BUBBLE_IMG[1] + 14)
        cv.coords(self.name_id, w / 2, BUBBLE_IMG[1] + 35)
        # —— 可见入口：齿轮在文字条右下角（不压图），会议模式指示在左上 ——
        self._show(self.gear_id)
        for iid in getattr(self, "gear_extra", ()):
            self._show(iid)
        # 圆角多边形的 coords 要给完整点集（move 是相对位移，
        # 反复 layout 会累积漂移）；用绝对坐标一次性定位
        gx, gy = w - 17, BUBBLE_IMG[1] + 24
        self._move_gear(gx, gy)
        # 泡泡模式里齿轮落在画布灰上，中心孔要跟着变回灰
        self._set_gear_hole(C_CABIN)
        if self.cfg.get("meeting_mode"):
            self._show(self.mute_id)
            cv.coords(self.mute_id, 14, BUBBLE_IMG[1] + 12)
        else:
            self._hide(self.mute_id)
        # 静音指示（🔕）：提醒照弹，只是不出声
        if not self.cfg.get("sound", True):
            self._show(self.silent_id)
            cv.coords(self.silent_id,
                      14 if not self.cfg.get("meeting_mode") else 32,
                      BUBBLE_IMG[1] + 12)
        else:
            self._hide(self.silent_id)
        self._update_countdown()

    def _layout_alert(self):
        cv = self.cv
        key = self.current
        title, sub, icon, _, _ = ALERT_META[key]
        ix, iy = ALERT_IMG_XY
        # 整张卡只有一个框：卡片底 + 里面的舷窗和文字。
        self._show(self.card_id)
        self._hide(self.time_id, self.name_id)
        # 提醒卡状态下齿轮挪到卡片右上角，始终可点。
        #
        # 为什么挪到右上：右下角那版（v1.2.3）齿轮和底部提示文字
        # 「93 秒后自动消失」挤在同一行，看着像两个不相干的东西
        # 硬塞在一起。右上角是「标题行」那一侧的空白，
        # 齿轮是设置入口，跟标题同属「信息区」，位置关系更自然。
        #
        # 还要把齿轮提到 z-order 最顶层 —— 卡片底是先创建的（压在最下），
        # 但标题文字的 bbox 会伸到齿轮附近，齿轮必须压在所有文字之上。
        self._show(self.gear_id)
        for iid in getattr(self, "gear_extra", ()):
            self._show(iid)
        self._move_gear(*ALERT_GEAR_POS)
        for iid in (self.gear_id,) + tuple(getattr(self, "gear_extra", ())):
            cv.tag_raise(iid)
        # 齿轮落在卡片上，中心孔要挖成卡片色
        self._set_gear_hole(ALERT_CARD_BG)
        self._show(self.icon_id)
        cv.itemconfig(self.icon_id, font=ui_font(24))
        cv.coords(self.icon_id,
                  ix + ALERT_IMG[0] * 0.535, iy + ALERT_IMG[1] * 0.46)
        # 用换过底色的卡片素材：舷窗直接融进卡片，不会露出原来那块灰底
        img = (getattr(self, "card_images", {}) or {}).get(ALERT_IMG) \
            or self.images.get(ALERT_IMG)
        if img:
            cv.itemconfig(self.img_id, image=img)
        cv.coords(self.img_id, ix, iy)

        # —— 标题：emoji 单独一列，文字单独一列 ——
        # 混排时 emoji 字形比汉字高，把整行基线顶歪；拆开后各自居中。
        self._show(self.a_icon_id, self.a_title_id, self.a_sub_id,
                   self.a_hint_id)
        cv.itemconfig(self.a_icon_id, text=icon)
        cv.itemconfig(self.a_title_id, text=title)
        # 标题整体（含 emoji）水平居中：先量文字宽度，再倒推 emoji 位置
        title_w = self._text_width(title, ui_font(13))
        icon_w = self._text_width(icon, ui_font(14))
        gap = 6
        group_w = icon_w + gap + title_w
        group_left = ALERT_CX - group_w / 2
        cv.coords(self.a_icon_id, group_left + icon_w / 2, ALERT_TITLE_Y)
        cv.coords(self.a_title_id, group_left + icon_w + gap + title_w / 2,
                  ALERT_TITLE_Y)

        # —— 副标题：逐行排版，不再靠 width= 自动折行 ——
        # 之前 width=100 让「明天还有满格的自己」被断成
        # 「明天还有满格 / 的自己」，语义被切碎了。
        # 现在文案自带 \n，按行精确摆放，行距统一。
        self._show(self.a_sub_id)
        lines = sub.split("\n")
        cv.itemconfig(self.a_sub_id, text="\n".join(lines))
        for i, line in enumerate(lines):
            cv.coords(self.a_sub_id, ALERT_CX,
                      ALERT_SUB_Y + i * ALERT_SUB_LINE)

        if key == "eye":
            # 「看远方」只有 20 秒，不给按钮，直接显示倒数
            self._hide(self.a_btn_id, self.a_btn_txt)
            self._show(self.a_count_id)
            cv.coords(self.a_count_id, ALERT_CX, ALERT_BTN_Y)
        else:
            self._hide(self.a_count_id)
            self._show(self.a_btn_id, self.a_btn_txt)
            bw, bh = ALERT_BTN
            bx1, by1 = ALERT_CX - bw / 2, ALERT_BTN_Y - bh / 2
            bx2, by2 = bx1 + bw, by1 + bh
            # 必须用 coords 给完整点集：move 是相对位移，
            # 反复 layout 会累积漂移（且不会改变尺寸）。
            cv.coords(self.a_btn_id, *round_rect_pts(bx1, by1, bx2, by2, 8))
            cv.coords(self.a_btn_txt, ALERT_CX, ALERT_BTN_Y)
        # 提示文字在文字栏里居中；齿轮在更靠下的位置，两者不打架
        cv.coords(self.a_hint_id, ALERT_CX, ALERT_HINT_Y)

    def _text_width(self, text, font):
        """量一段文字的像素宽度（用于水平居中）。"""
        try:
            f = tkfont.Font(root=self.root, font=font)
            return f.measure(text)
        except (tk.TclError, Exception):
            return len(text) * 10

    def _resize_to(self, w, h):
        self.x += self.w - w
        self.y += self.h - h
        self.w, self.h = w, h
        self.root.geometry(f"{w}x{h}+{self.x}+{self.y}")
        self.cv.config(width=w, height=h)
        self._ensure_borderless()

    # ---------- 动画（icon 漂浮 + 呼吸） ----------
    def _animate(self):
        try:
            self._animate_step()
        except Exception as e:
            _log(f"[health-float] 动画帧异常（已跳过）: {e}")
        finally:
            self.root.after(50, self._animate)

    def _animate_step(self):
        cv = self.cv
        self.phase += 0.06
        amp = 3.2 if self.prewarn else 2.2
        bob = math.sin(self.phase) * amp
        cv.move("icon", 0, bob - self.last_bob)
        self.last_bob = bob
        try:
            if self.prewarn and not self.current:
                glow = (math.sin(self.phase * 2) + 1) / 2
                self.root.attributes(
                    "-alpha", self.base_opacity - 0.08 + 0.08 * glow)
            elif self.hover:
                self.root.attributes("-alpha", min(1.0, self.base_opacity + 0.04))
            else:
                self.root.attributes("-alpha", self.base_opacity)
        except tk.TclError:
            pass

    # ---------- 每秒逻辑 ----------
    def _tick(self):
        try:
            self._tick_step()
        except Exception as e:
            _log(f"[health-float] 秒帧异常（已跳过）: {e}")
        finally:
            self.root.after(1000, self._tick)

    def _tick_step(self):
        now = datetime.now()
        # —— 休眠/唤醒检测 ——
        # 电脑合盖睡几小时后，所有提醒都过期了。若不处理，醒来会被
        # 5 条过期提醒连环轰炸（还各带一次黑屏），等于惩罚用户去睡觉。
        # 规则：距上次 tick 超过 MAX_GAP 秒 → 判定为休眠，期间错过的
        # 提醒直接重排到未来，不弹窗。
        resumed = False
        if self._last_tick is not None:
            gap = (now - self._last_tick).total_seconds()
            if gap > MAX_RESUME_GAP:
                resumed = True
        self._last_tick = now

        for key, t in list(self.next_run.items()):
            if now >= t:
                kind, param = self.reschedule[key]
                if kind == "daily":
                    self.next_run[key] = next_daily(*param)
                else:
                    self.next_run[key] = now + param
                # 休眠唤醒后的过期提醒：静默重排，不惊扰
                if resumed:
                    continue
                # 单个提醒超时太久：静默跳过
                #   间隔型：超过自身间隔的 2 倍
                #   每日型：超过 2 小时（错过了就等明天，不补弹）
                if kind == "daily":
                    if (now - t).total_seconds() > 7200:
                        continue
                elif (now - t).total_seconds() > param.total_seconds() * 2:
                    continue
                if self._is_done(key):
                    continue
                self.queue.append(key)

        self._fire_renag(now)
        # 排在队列里的时候被勾掉的提醒，不该再弹出来
        self.queue = [k for k in self.queue if not self._is_done(k)]
        if self.current is None and self.queue:
            self.current = self.queue.pop(0)
            self.auto_left = ALERT_META[self.current][3]
            secs = self._blackout_for(self.current)
            # 提示音的唯一决策点：
            #   静音模式 → 永远不响
            #   有黑屏   → 黑屏本身就是提示，不叠加"叮"（更安静）
            #   无黑屏   → 用提示音把人叫醒
            if secs <= 0 and self.cfg.get("sound", True):
                self._play_sound()
            if secs > 0:
                self._show_blackout(self.current, secs)
            self._resize_to(*ALERT)
            self._layout()
            # 提醒弹出的这一刻才真正抢层级（此时用户本就该看到它）
            try:
                self.root.lift()
                self.root.attributes("-topmost", True)
            except tk.TclError:
                pass

        if self.current is not None:
            if self.auto_left > 0:
                self.auto_left -= 1
            if self.auto_left == 0:
                self._dismiss()
            else:
                self._update_auto_hint()
        else:
            key, left = self._next_event()
            pre = int(self.cfg.get("prewarn_seconds", 120) or 0)
            new_prewarn = bool(key and pre > 0 and 0 < left <= pre)
            self.prewarn = new_prewarn
            self._update_countdown()

        # 置顶维护：不要每秒 lift()（会打断全屏演示/视频播放）。
        # 改为低频重申 -topmost 属性，必要时才真正提层。
        self._topmost_ticks = getattr(self, "_topmost_ticks", 0) + 1
        if self._topmost_ticks % 30 == 0:
            try:
                self.root.attributes("-topmost", True)
            except tk.TclError:
                pass

    def _blackout_for(self, key):
        """该提醒的黑屏秒数（会议模式下恒为 0）"""
        if self.cfg.get("meeting_mode"):
            return 0
        kind = ALERT_META[key][4]
        if kind is None:
            return 0
        cfg_key = ("blackout_seconds" if kind == "long"
                   else "blackout_brief_seconds")
        try:
            return int(self.cfg.get(cfg_key, 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _fit_size(self, text, base, min_size, max_width, bold=False):
        """从 base 往下退，挑第一个能塞进 max_width 的字号。

        为什么不用固定字号：泡泡只有 140pt 宽，
        「看看远方 · 准备一下」在 12pt 下要 144pt，会直接冲出画布。
        固定字号就等于「要么永远 12pt 破版，要么永远 10pt 没放大」。

        实测宽度用的是 tkfont 的 measure —— 必须真的量，
        因为「数字 + 空格 + 汉字 + 数字」的宽度不能靠字数估。
        """
        for size in range(base, min_size - 1, -1):
            if self._text_width(text, ui_font(size, bold)) <= max_width:
                return size
        return min_size

    def _set_bubble_text(self, time_text, name_text):
        """设置泡泡的两行文字，字号按实测宽度自适应。

        时间行和名称行的可用宽度不一样：
        名称行在齿轮**下一行**，横向不打架，可以用满；
        时间行的字底会擦到齿轮顶，得留出避让带。
        """
        ts = self._fit_size(time_text, BUBBLE_TIME_SIZE, BUBBLE_TIME_MIN,
                            BUBBLE_TIME_MAX_W, bold=True)
        ns = self._fit_size(name_text, BUBBLE_NAME_SIZE, BUBBLE_NAME_MIN,
                            BUBBLE_NAME_MAX_W)
        self.cv.itemconfig(self.time_id, text=time_text,
                           font=ui_font(ts, True))
        self.cv.itemconfig(self.name_id, text=name_text,
                           font=ui_font(ns))

    def _update_countdown(self):
        if self.current:
            return
        key, left = self._next_event()
        if not key:
            self._set_bubble_text("🌿", "双击可设置提醒")
            return
        m, s = left // 60, left % 60
        short = f"{m} 分{s:02d}秒" if m else f"{s} 秒"
        # 会议模式**不再**往时间文本里塞 🔇 ——
        # 泡泡左上角已经有一个橙色静音指示图元了（mute_id，见 _layout_bubble），
        # 两个 🔇 同时出现是重复，而且 emoji 偏宽会把时间行挤到齿轮上。
        name = ALERT_META[key][0]
        if self.prewarn:
            self._set_bubble_text(f"{short}后", f"{name} · 准备一下")
        else:
            self._set_bubble_text(short, name)

    def _update_auto_hint(self):
        if self.current == "eye":
            self.cv.itemconfig(self.a_count_id,
                               text=f"{max(self.auto_left, 0)} 秒")
        else:
            self.cv.itemconfig(self.a_hint_id,
                               text=f"{self.auto_left} 秒后自动消失"
                               if self.auto_left > 0 else "")

    # ---------- 黑屏遮罩 ----------
    def _show_blackout(self, key, secs):
        if self.blackout and self.blackout.winfo_exists():
            return
        title, sub, icon, _, kind = ALERT_META[key]
        self.black_left = secs
        self._bo_key = key                   # 黑屏属于哪条提醒（current 会被小卡片清掉）
        self._bo_started = time.monotonic()  # 真实计时起点
        self._bo_exts = 0                      # 鼠标活动延长次数
        self._bo_persist = (kind == "long")    # 洗澡/睡觉：鼠标还在动就继续黑
        # 注意：这两个时间戳的初值必须是 None，不能用 0.0。
        # time.monotonic() 的起点在不同 Python / 平台上并不一致
        # （macOS 上 3.9 返回进程运行时长，3.13 返回系统运行时长），
        # 用 0.0 当「从未延长过」的哨兵，会让 now - 0.0 落在节流窗口内，
        # 结果是第一次延长被直接吞掉 —— 也就是用户反馈的
        # 「动鼠标不继续黑屏」。None 才能表达「没有上次记录」。
        self._bo_last_extend = None           # 上次延长的时刻（时间节流）
        self._bo_capped = False               # 是否已经顶到真实时长上限
        self._bo_msg_until = None             # 「还在工作」提示显示到何时
        # 内疚确认的状态
        self._bo_clicks = 0                   # 已经点了几下
        self._bo_last_click = None            # 上一次算数的点击
        self._bo_last_fire = None             # 上次收到点击事件（去重用）
        self._bo_release_at = None            # 点满后几点放行
        self._bo_flash_until = None           # 「点太快了」显示到何时

        bw = tk.Toplevel(self.root)
        self.blackout = bw
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        _set_borderless(bw)
        bw.attributes("-topmost", True)
        try:
            bw.attributes("-alpha", 0.97)
        except tk.TclError:
            pass
        bw.configure(bg="#000000")
        bw.geometry(f"{sw}x{sh}+0+0")
        tk.Label(bw, text=icon, font=ui_font(64), bg="#000000",
                 fg="#ffffff").pack(pady=(sh // 4 - 130, 8))
        tk.Label(bw, text=title, font=ui_font(26, True), bg="#000000",
                 fg="#ffffff").pack()
        tk.Label(bw, text=sub.replace("\n", "  ·  "), font=ui_font(13),
                 bg="#000000", fg="#9aa3b0").pack(pady=(6, 18))
        self.bo_count = tk.Label(bw, text="", font=ui_font(16, True),
                                 bg="#000000", fg="#5c6b7a")
        self.bo_count.pack()
        self.bo_guilt = tk.Label(bw, text="", font=ui_font(17, True),
                                 bg="#000000", fg="#e6b39a",
                                 wraplength=sw - 200)
        self.bo_guilt.pack(pady=(18, 0))
        self.bo_foot = tk.Label(bw, text="", font=ui_font(10), bg="#000000",
                                fg="#3a414d")
        self.bo_foot.pack(side="bottom", pady=28)
        # 点击和移动都同时绑在遮罩和它的子控件上。
        # Tk 会把子控件上的事件再投递一次给顶层，所以处理函数里要去重。
        bw.bind("<Button-1>", lambda e: self._on_bo_click())
        if self._bo_persist:
            # 遮罩盖满全屏：鼠标一动（还在工作）就重置黑屏倒计时
            bw.bind("<Motion>", self._on_bo_motion, add="+")
        for w in bw.winfo_children():
            w.bind("<Button-1>", lambda e: self._on_bo_click())
            if self._bo_persist:
                w.bind("<Motion>", self._on_bo_motion, add="+")
        self._bo_render(time.monotonic())
        self._bo_last_pos = self._pointer_pos()
        self.root.after(1000, self._bo_tick)
        bw.lift()
        # 刻意不调用 focus_force()：那会把键盘焦点从用户正在输入的
        # 窗口抢走，导致正在打的字丢失。遮罩只做视觉+鼠标层面的强制。

    def _pointer_pos(self):
        """当前鼠标在屏幕上的坐标（用于检测「还在动鼠标」）"""
        try:
            return self.blackout.winfo_pointerxy()
        except Exception:
            return (0, 0)

    def _extend_blackout(self):
        """重置黑屏倒计时（鼠标还在动 = 人还在工作）。返回是否真的延长了。"""
        if not (self.blackout and self.blackout.winfo_exists()):
            return False
        if not self._bo_persist:
            return False
        now = time.monotonic()
        # 节流：距上次延长至少 1.5 秒才算一次，避免高频事件刷屏
        # （_bo_last_extend 为 None = 从未延长过，不受时钟基准影响）
        if (self._bo_last_extend is not None
                and now - self._bo_last_extend < 1.5):
            return False
        secs = self._blackout_for(self._bo_key)
        # 真实时长上限：黑屏满 5 分钟就不再延长，绝不把人锁死。
        # 算的是真实经过的时间，不是延长次数。
        if now - self._bo_started + secs > BLACKOUT_MAX_SECONDS:
            self._bo_capped = True
            return False
        self._bo_last_extend = now
        self._bo_exts += 1
        self.black_left = secs
        self._bo_msg_until = now + 3      # 提示文字保持 3 秒
        return True

    def _on_bo_motion(self, e):
        """鼠标在遮罩上移动 = 人还在工作 → 重置黑屏倒计时。

        关键：不能用「事件次数」当安全阀。
        Tk 的 <Motion> 在鼠标移动时每秒能触发几十次，用次数计数的话
        不到 1 秒就把额度烧完，之后怎么动鼠标都不再延长（用户实测反馈）。
        改为「时间节流 + 累计黑屏总时长上限」。
        """
        self._extend_blackout()

    def _bo_alive(self):
        return bool(self.blackout and self.blackout.winfo_exists())

    def _on_bo_click(self):
        """黑屏上的一次点击。

        眺望 / 站立（只黑两秒）：点一下就跳过。
        洗澡 / 睡觉：进内疚确认，每点一下换一句，点满 GUILT_ROUNDS 遍才放行。
        点第一下就等于说了「我要继续」，所以从此鼠标停下也不再自动结束。
        """
        if not self._bo_alive():
            return
        if not self._bo_persist:
            self._close_blackout()
            return
        now = time.monotonic()
        # 同一次点击会从子控件和顶层各投递一次：0.2 秒内的算同一次
        if (self._bo_last_fire is not None
                and now - self._bo_last_fire < 0.2):
            return
        self._bo_last_fire = now
        if self._bo_release_at is not None:
            return
        if (self._bo_last_click is not None
                and now - self._bo_last_click < GUILT_GAP):
            self._bo_flash_until = now + 1.2
            self._bo_render(now)
            return
        self._bo_last_click = now
        self._bo_clicks += 1
        self._bo_msg_until = None
        self._bo_flash_until = None
        self.bo_guilt.config(text=GUILT_LINES[self._bo_key][self._bo_clicks - 1])
        if self._bo_clicks >= GUILT_ROUNDS:
            self._bo_release_at = now + GUILT_LINGER
        self._bo_render(now)

    def _bo_render(self, now):
        """把倒计时那行和底部提示刷成当前状态。"""
        if self._bo_release_at is not None:
            self.bo_count.config(text="")
            self.bo_foot.config(text=(
                f"做完之后右键舷窗勾「{DONE_LABELS[self._bo_key]}」，"
                "今晚就不再提"))
            return
        if self._bo_clicks > 0:
            self.bo_count.config(text=f"{self._bo_clicks} / {GUILT_ROUNDS}")
            if self._bo_flash_until is not None and now < self._bo_flash_until:
                foot = "点太快了，隔两秒再点"
            else:
                left = GUILT_ROUNDS - self._bo_clicks
                foot = f"还要点 {left} 次 · 每次至少隔 {int(GUILT_GAP)} 秒"
            self.bo_foot.config(text=foot)
            return
        # 还没点过：显示倒计时或「还在工作」
        if (self._bo_msg_until is not None
                and now < self._bo_msg_until):
            self.bo_count.config(text="检测到你还在工作 · 继续黑屏休息")
        elif self._bo_capped:
            self.bo_count.config(text=f"已经黑了 {BLACKOUT_MAX_SECONDS // 60} 分钟 · 马上结束")
        else:
            self.bo_count.config(text=f"{max(self.black_left, 0)} 秒后回来")
        self.bo_foot.config(text=(
            "还在动鼠标就继续黑 · 非要继续就点一下"
            if self._bo_persist else "点任意处跳过"))

    def _bo_tick(self):
        if not self._bo_alive():
            return
        now = time.monotonic()
        if self._bo_persist and self._bo_clicks > 0:
            # 内疚确认中：只剩「点满」和「真实 5 分钟上限」两条出口。
            if ((self._bo_release_at is not None
                 and now >= self._bo_release_at)
                    or now - self._bo_started >= BLACKOUT_MAX_SECONDS):
                self._close_blackout(released=True)
                return
            self._bo_render(now)
            self.root.after(1000, self._bo_tick)
            return
        # 鼠标位置轮询：比 <Motion> 事件更可靠
        # （无边框顶层窗口在某些情况下收不到 Motion，但坐标一定变）
        extended = False
        if self._bo_persist:
            pos = self._pointer_pos()
            if pos != self._bo_last_pos:
                self._bo_last_pos = pos
                extended = self._extend_blackout()
        # 延长成功时这一拍不再递减（否则刚重置就被吃掉 1 秒）
        if not extended:
            if self.black_left > 0:
                self.black_left -= 1
        if self.black_left <= 0:
            # 顶到上限才结束 = 人一直在工作，得再来一轮；
            # 停手 10 秒自然结束 = 已经歇了，不追。
            self._close_blackout(released=self._bo_capped)
            return
        self._bo_render(now)
        self.root.after(1000, self._bo_tick)

    def _close_blackout(self, released=False):
        """关掉黑屏。

        released=True 表示是点满内疚确认、或顶到时长上限才放行的：
        澡还没洗、觉还没睡，RENAG_MINUTES 分钟后再来一轮。
        """
        key = getattr(self, "_bo_key", None)
        persist = getattr(self, "_bo_persist", False)
        if self.blackout and self.blackout.winfo_exists():
            self.blackout.destroy()
        self.blackout = None
        if released and persist and key and not self._is_done(key):
            now = datetime.now()
            self._renag[key] = (now + timedelta(minutes=RENAG_MINUTES),
                                now.strftime("%Y-%m-%d"))

    def _fire_renag(self, now):
        """放行后的重提：到点就把同一条提醒重新排进队列。

        只在当天有效；勾掉之后不再重提；屏幕正黑着时先不插队。
        """
        today = now.strftime("%Y-%m-%d")
        for key, (due, day) in list(self._renag.items()):
            if day != today:
                del self._renag[key]           # 过了零点，昨天的事不再追
            elif now >= due:
                if self.blackout is not None:
                    continue    # 屏幕正黑着：这一轮欠着，账不能划掉
                del self._renag[key]
                if not self._is_done(key):
                    self.queue.append(key)

    # ---------- 设置面板 ----------
    def _open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            self.settings_win.focus_force()
            return self.settings_win
        dlg = SettingsDialog(self.root, self.cfg,
                             intro="设好时间就开始 · 间隔 0 = 关 · 留空 = 不提醒")
        dlg.on_saved = self._apply_settings
        self.settings_win = dlg
        return dlg

    def _build_menu(self):
        """构建右键菜单（与弹出分离，便于测试直接检查菜单项）。

        tk_popup() 会进入 Tk 的事件循环等待用户点击，在无人值守的
        环境（CI / 单元测试）里会阻塞到超时 —— 所以菜单内容必须
        能在不弹出的情况下被检查。
        """
        menu = tk.Menu(self.root, tearoff=0,
                       font=ui_font(10), bg="#ffffff", fg=C_TEXT,
                       activebackground="#e9edf2", relief="flat")
        menu.add_command(label="⚙  打开设置…",
                         command=self._open_settings)
        meeting = "🔇  会议模式：开（不黑屏）" if self.cfg.get("meeting_mode") \
            else "🎙  会议模式：关"
        menu.add_command(label=meeting, command=self._toggle_meeting)
        silent = "🔕  静音模式：开（只弹窗不出声）" \
            if not self.cfg.get("sound", True) else "🔔  静音模式：关（有提示音）"
        menu.add_command(label=silent, command=self._toggle_silent)
        # 洗澡 / 睡觉提醒设了时间才有「今晚已经做过」这一项
        todo = [k for k in ("shower", "sleep")
                if parse_hhmm(self.cfg.get(k + "_time", "") or "")]
        if todo:
            menu.add_separator()
        for key in todo:
            mark = "☑" if self._is_done(key) else "☐"
            menu.add_command(label=f"{mark}  {DONE_LABELS[key]}",
                             command=lambda k=key: self._toggle_done(k))
        menu.add_separator()
        menu.add_command(label="✕  退出", command=self._quit)
        return menu

    def _toggle_done(self, key):
        """勾掉 / 取消勾掉「今晚已经做过」。当天有效，过零点自动失效。"""
        # 复制一份再改：cfg 是 DEFAULT_CONFIG 的浅拷贝，
        # 直接往里写会连默认配置一起改掉。
        days = dict(self.cfg.get("done_days") or {})
        today = datetime.now().strftime("%Y-%m-%d")
        if days.get(key) == today:
            days.pop(key, None)
        else:
            days[key] = today
            self._renag.pop(key, None)        # 做完了，欠的那一轮不用还了
        self.cfg["done_days"] = days
        save_config(self.cfg)
        self._update_countdown()

    def _show_menu(self, e):
        """右键菜单：把所有能力显式列出来，不再依赖隐藏手势"""
        menu = self._build_menu()
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    def _quit(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _apply_settings(self):
        self.next_run = self._build_schedule()
        self.queue.clear()
        self.current = None
        self.prewarn = False
        self._resize_to(*BUBBLE)
        self._layout()
        # 开机启动是登记在系统里的，光存配置不算数
        ok, why = apply_autostart(self.cfg)
        if not ok:
            _report_autostart(self.root, why)

    # ---------- 交互 ----------
    def _toggle_meeting(self, e=None):
        self.cfg["meeting_mode"] = not bool(self.cfg.get("meeting_mode"))
        save_config(self.cfg)
        self._update_countdown()
        if not self.current:
            self._layout()          # 刷新 🔇 指示的显隐

    def _toggle_silent(self, e=None):
        """静音模式：提醒照弹，只是不出声（开会/图书馆/怕吵到别人）"""
        self.cfg["sound"] = not bool(self.cfg.get("sound", True))
        save_config(self.cfg)
        if not self.current:
            self._layout()          # 刷新 🔕 指示的显隐

    def _set_hover(self, on):
        self.hover = on

    # ---------- 齿轮命中（距离判定）----------
    def _on_canvas_click(self, e):
        """画布上的单击：先判齿轮，命中就开设置，否则走拖拽。

        为什么不挂在 gear 的 tag 上：
        Tk 画布只有「有填充的图元」才收得到点击，透明 oval 是死的。
        齿轮缩到 8pt 之后，Tk 自己的命中范围就是那 8 个像素，
        鼠标根本瞄不准 —— 所以命中判定改由几何距离来做，
        见 _gear_hit。

        返回 "break" 是为了不把这次点击继续当成拖拽起点：
        点齿轮开设置，不该顺手把浮窗也拖走。
        """
        if self._gear_hit(e.x, e.y):
            self._open_settings()
            return "break"
        self._drag_start(e)

    def _on_canvas_motion(self, e):
        """鼠标移动：判断是否在齿轮热区内，控制 hover 高亮。

        齿轮只有 8pt，用 Tk 的 <Enter>/<Leave> 几乎触发不到
        （鼠标要精确压在 8 个像素上），底板永远不会亮。
        所以 hover 判定也走同一个距离热区，
        让「能点到的范围」和「会亮起来的范围」保持一致。
        """
        over = self._gear_hit(e.x, e.y)
        if over != self._gear_hover_on:
            self._gear_hover_on = over
            self._gear_hover(over)

    def _on_canvas_leave(self, e):
        """鼠标移出浮窗：关掉齿轮 hover，否则底板会一直亮着。

        移出窗口后不会再有 <Motion> 事件，
        所以必须在这里显式收掉 —— 否则鼠标一走开，
        齿轮底板就永久停在「亮着」的状态。
        """
        self._set_hover(False)
        self._gear_hover_on = False
        self._gear_hover(False)

    def _drag_start(self, e):
        self.dx, self.dy = e.x, e.y

    def _drag_move(self, e):
        self.x = self.root.winfo_x() + e.x - self.dx
        self.y = self.root.winfo_y() + e.y - self.dy
        self.root.geometry(f"+{self.x}+{self.y}")

    def _dismiss(self):
        self.current = None
        self.prewarn = False
        # 洗澡 / 睡觉的黑屏自己管自己的命：停手 10 秒、点满内疚确认、
        # 或者顶到 5 分钟上限。以前小卡片 120 秒自动消失时会顺手把黑屏
        # 关掉，等于给黑屏硬开了个两分钟的口子。
        if not getattr(self, "_bo_persist", False):
            self._close_blackout()
        self._resize_to(*BUBBLE)
        self._layout()
        self._update_countdown()

    def _play_sound(self):
        """播放提示音。调用方已判断静音/黑屏，这里再兜一道底。"""
        if not self.cfg.get("sound", True):
            return
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["afplay", SOUND],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            elif os.name == "nt":
                # Windows：winsound 是标准库，Beep 一定可用
                import winsound
                winsound.Beep(880, 220)
                winsound.Beep(1320, 260)
            else:
                # Linux：优先 paplay / aplay，都没有就安静跳过
                for cmd in (["paplay", SOUND], ["aplay", "-q", SOUND]):
                    if shutil.which(cmd[0]):
                        subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
                        break
        except Exception:
            pass          # 声音失败绝不能影响提醒本身


# ---------------- 入口 ----------------
def main():
    # 先迁移旧配置，再判断是否首次运行
    migrate_legacy_config()
    first_run = not os.path.exists(CONFIG_PATH)
    cfg = load_config()
    reconcile_autostart(cfg)
    root = tk.Tk()
    if first_run:
        root.withdraw()
        dlg = SettingsDialog(
            root, cfg, title="欢迎 🌿 首次设置",
            intro="设好时间就开始 · 间隔 0 = 关 · 留空 = 不提醒")
        dlg.on_saved = lambda: None
        root.wait_window(dlg)
        save_config(cfg)          # 用户直接关窗也会存下默认值
        # 第一次设置里就把「开机启动」打开了的情况
        ok, why = apply_autostart(cfg)
        if not ok:
            _report_autostart(root, why)
        root.deiconify()
        # 尺寸先设好；位置要等 FloatApp 创建后由它统一处理
        # （macOS Tk 会忽略映射前的位置参数）。
        root.geometry(f"{BUBBLE[0]}x{BUBBLE[1]}")
    FloatApp(root, cfg)
    root.mainloop()


if __name__ == "__main__":
    main()
