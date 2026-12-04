#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""变异测试 —— 验证守卫测试真的能抓住回归。

用法： python3 scripts/mutation_check.py

原理：故意把代码改坏（变异），跑对应的守卫测试，
如果测试**没有**失败，说明这条守卫是摆设。

每个变异都会自动还原，中途出错也不会污染工作区。

为什么必须做这一步：
  「测试全绿」有两种可能 —— 1) 代码是对的；2) 守卫根本没在看。
  上一轮做齿轮守卫时就出过这个问题：只写了「齿轮不能太小」的下限断言，
  有人把齿轮改大 30%，测试照样全绿 —— 直到后来补了上限断言才发现。
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "health_float.py")
ICON = os.path.join(ROOT, "assets", "app-icon.png")
TEST = "tests.test_brand_refresh"
TEST_GUILT = "tests.test_guilt_gate"
TEST_AUTOSTART = "tests.test_autostart"


def run_tests(target=TEST):
    r = subprocess.run(
        [sys.executable, "-m", "unittest", target],
        cwd=ROOT, capture_output=True, text=True)
    return r.returncode == 0, r.stdout + r.stderr


def patch(path, old, new, count=1):
    with open(path, "r", encoding="utf-8") as fh:
        src = fh.read()
    if old not in src:
        raise SystemExit(f"变异锚点没找到：{old[:60]!r}")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src.replace(old, new, count))


# —— 变异清单：(说明, 恢复动作, 测试目标) ——
# 旧名拆成两段拼出来：本文件也在守卫的扫描范围内，
# 完整写出旧名字面量会让基线自己就变红（守卫会抓到「变异脚本自己」）。
OLD_CN = "大水大睡大" + "健康"

MUTANTS = [
    ("时间行目标字号改回 12",
     lambda: patch(SRC, "BUBBLE_TIME_SIZE = 13", "BUBBLE_TIME_SIZE = 12")),
    ("名称行目标字号改回 10",
     lambda: patch(SRC, "BUBBLE_NAME_SIZE = 11", "BUBBLE_NAME_SIZE = 10")),
    ("字号涨回用户说偏大的那一档",
     lambda: patch(SRC, "BUBBLE_TIME_SIZE = 13", "BUBBLE_TIME_SIZE = 14")),
    ("字号放到失控的 24",
     lambda: patch(SRC, "BUBBLE_TIME_SIZE = 13", "BUBBLE_TIME_SIZE = 24")),
    ("绕过自适应：直接写死字号",
     lambda: patch(SRC,
                   "        ts = self._fit_size(time_text, BUBBLE_TIME_SIZE, BUBBLE_TIME_MIN,\n"
                   "                            BUBBLE_TIME_MAX_W, bold=True)",
                   "        ts = BUBBLE_TIME_SIZE")),
    ("自适应下限被撤掉（可以缩到 1pt）",
     lambda: patch(SRC, "BUBBLE_NAME_MIN = 10", "BUBBLE_NAME_MIN = 1")),
    ("时间行不再避让齿轮",
     lambda: patch(SRC, "BUBBLE_TIME_MAX_W = 84",
                   "BUBBLE_TIME_MAX_W = 140")),
    ("左右留白归零",
     lambda: patch(SRC, "BUBBLE_TEXT_PAD = 6", "BUBBLE_TEXT_PAD = 0")),
    ("倒计时绕过自适应入口",
     lambda: patch(SRC,
                   "            self._set_bubble_text(short, name)",
                   "            self.cv.itemconfig(self.time_id, text=short)\n"
                   "            self.cv.itemconfig(self.name_id, text=name)")),
    ("会议模式又塞回重复的 🔇",
     lambda: patch(SRC,
                   "        name = ALERT_META[key][0]",
                   "        if self.cfg.get(\"meeting_mode\"):\n"
                   "            short = f\"🔇 {short}\"\n"
                   "        name = ALERT_META[key][0]")),
    ("设置面板标题改回旧名",
     lambda: patch(SRC, 'text="🌿 大水大睡大眺望"', f'text="🌿 {OLD_CN}"')),
    ("窗口标题改回旧名",
     lambda: patch(SRC, 'root.title("大水大睡大眺望")',
                   'root.title("Health Float")')),
    ("bundle 目录名改成中文",
     lambda: patch(os.path.join(ROOT, "build_macos_app.sh"),
                   'APP_NAME="Health Float"', 'APP_NAME="大水大睡大眺望"')),
    ("去掉 CFBundleDisplayName",
     lambda: patch(os.path.join(ROOT, "build_macos_app.sh"),
                   'DISPLAY_NAME="大水大睡大眺望"',
                   'DISPLAY_NAME="Health Float"')),
    ("Release 标题改回旧名",
     lambda: patch(os.path.join(ROOT, ".github", "workflows", "release.yml"),
                   "🌿 大水大睡大眺望", f"🌿 {OLD_CN}")),
    ("Linux 桌面项改回旧名",
     lambda: patch(os.path.join(ROOT, "linux-installer.sh"),
                   "Name[zh_CN]=大水大睡大眺望", f"Name[zh_CN]={OLD_CN}")),
    ("CI 的 DMG 卷名忘了改",
     lambda: patch(os.path.join(ROOT, ".github", "workflows", "release.yml"),
                   '-volname "大水大睡大眺望"', '-volname "Health Float"')),
    ("图标去掉 alpha（变回白色方块）",
     lambda: _flatten_icon()),
    ("图标把白云也一起抠掉",
     lambda: _strip_white_everywhere()),
    ("套无边框改回依赖 Tk 返回值的老写法",
     lambda: patch(SRC,
                   '        root.tk.call("wm", "overrideredirect", root._w, 1)',
                   "        root.overrideredirect(True)")),
    ("PhotoImage 不再绑定自己的 root",
     lambda: patch(SRC,
                   "tk.PhotoImage(master=self.root, file=path)",
                   "tk.PhotoImage(file=path)",
                   count=2)),
    ("设置项的 hint 又被逐项渲染",
     lambda: patch(SRC,
                   "            # 2026-11-18 用户截图反馈：每一项后面的 hint 小字",
                   "            tk.Label(row, text=hint, font=ui_font(8),"
                   " bg=\"#ffffff\",\n"
                   "                     fg=C_DIM).pack(side=\"left\","
                   " padx=(10, 0))\n"
                   "            # 2026-11-18 用户截图反馈：每一项后面的 hint 小字")),
    ("顶部 intro 丢了「0 = 关」规则",
     lambda: patch(SRC,
                   'intro="间隔 0 = 关 · 时间留空 = 不提醒 · 右键舷窗回这里"',
                   'intro="双击浮窗随时能回到这里修改"',
                   count=2)),
]

# —— 第二组：洗澡 / 睡觉黑屏的内疚确认（守卫在 tests/test_guilt_gate.py）——
# 2026-11-24 用户反馈「鼠标一直在动，黑屏还是没了」之后加的那一整套。
_CK = ("        if (self._bo_last_click is not None\n"
       "                and now - self._bo_last_click < GUILT_GAP):")
_CF = ("        if (self._bo_last_fire is not None\n"
       "                and now - self._bo_last_fire < 0.2):")
MUTANTS_GUILT = [
    ("用户拍板的 5 遍被改成 3 遍",
     lambda: patch(SRC, "GUILT_ROUNDS = 5", "GUILT_ROUNDS = 3")),
    ("连点也算数（点击间隔失效）",
     lambda: patch(SRC, _CK, _CK.replace("< GUILT_GAP)", "< 0.0)"))),
    ("同一次点击被投递两次算成两下",
     lambda: patch(SRC, _CF, _CF.replace("< 0.2)", "< 0.0)"))),
    ("15 分钟后再来一轮被改成半小时",
     lambda: patch(SRC, "RENAG_MINUTES = 15", "RENAG_MINUTES = 30")),
    ("真实时长上限从 5 分钟缩回 1 分钟",
     lambda: patch(SRC, "BLACKOUT_MAX_SECONDS = 300",
                   "BLACKOUT_MAX_SECONDS = 60")),
    ("时长上限整个撤掉（黑屏永远不结束）",
     lambda: patch(SRC,
                   "        if now - self._bo_started + secs > BLACKOUT_MAX_SECONDS:",
                   "        if False:")),
    ("顶到上限不记账（结束时就不追了）",
     lambda: patch(SRC, "            self._bo_capped = True",
                   "            self._bo_capped = False")),
    ("小卡片消失又顺手关掉黑屏",
     lambda: patch(SRC,
                   "        if not getattr(self, \"_bo_persist\", False):\n"
                   "            self._close_blackout()",
                   "        self._close_blackout()")),
    ("点过一下之后停手又能蒙混过去",
     lambda: patch(SRC, "        if self._bo_persist and self._bo_clicks > 0:",
                   "        if False:")),
    ("放行之后不再记 15 分钟的账",
     lambda: patch(SRC, "self._close_blackout(released=True)",
                   "self._close_blackout()")),
    ("停手结束也被当成放行（不歇也得追）",
     lambda: patch(SRC, "released=self._bo_capped", "released=True")),
    ("顶到上限结束不追",
     lambda: patch(SRC, "released=self._bo_capped", "released=False")),
    ("屏幕正黑着时欠的那一轮被划掉",
     lambda: patch(SRC,
                   "                if self.blackout is not None:\n"
                   "                    continue    # 屏幕正黑着：这一轮欠着，账不能划掉\n",
                   "")),
    ("勾掉了还追（触发处和队列两道防线一起拆）",
     lambda: (patch(SRC,
                    "                if not self._is_done(key):\n"
                    "                    self.queue.append(key)",
                    "                if True:\n"
                    "                    self.queue.append(key)"),
              _drop_queue_filter())),
    ("已勾掉的提醒照样弹（两道防线一起拆）",
     lambda: (patch(SRC,
                    "                if self._is_done(key):\n"
                    "                    continue",
                    "                if False:\n"
                    "                    continue"),
              _drop_queue_filter())),
    ("已勾掉的提醒还挂在倒计时里",
     lambda: patch(SRC,
                   "                 if not self._is_done(k)}",
                   "                 if True}")),
    ("每秒调度里不再查重提",
     lambda: patch(SRC, "        self._fire_renag(now)\n", "")),
    ("洗澡的内疚文案少了一句",
     lambda: patch(SRC,
                   "        \"好吧，去忙吧。十五分钟后我还会来。\",\n"
                   "    ],\n"
                   "    \"sleep\": [",
                   "    ],\n"
                   "    \"sleep\": [")),
    ("第 5 下按下去立刻放行（最后一句来不及读）",
     lambda: patch(SRC, "self._bo_release_at = now + GUILT_LINGER",
                   "self._bo_release_at = now")),
    ("右键菜单里的勾选项被删掉",
     lambda: patch(SRC, "        for key in todo:", "        for key in []:")),
    ("勾一下连默认配置一起改了",
     lambda: patch(SRC,
                   "        days = dict(self.cfg.get(\"done_days\") or {})",
                   "        days = self.cfg.setdefault(\"done_days\", {})")),
]

# —— 第三组：开机启动（守卫在 tests/test_autostart.py）——
_MU = ("            ok, why = _mac_autostart(\"register\")\n"
       "            if not ok:\n"
       "                return False, why")
MUTANTS_AUTOSTART = [
    ("装上就默认开机启动",
     lambda: patch(SRC, "    \"autostart\": False,", "    \"autostart\": True,")),
    ("设置面板里没有这个开关",
     lambda: patch(SRC,
                   "    (\"autostart\", \"开机启动 🚀 \", \"登录后自动打开\", \"bool\"),\n",
                   "")),
    ("现代面板的分组里漏了它",
     lambda: patch(SRC, "[\"meeting_mode\", \"sound\", \"autostart\"]",
                   "[\"meeting_mode\", \"sound\"]")),
    ("状态码编号错位（当天踩过的坑）",
     lambda: patch(SRC,
                   "SM_NOT_REGISTERED, SM_ENABLED, SM_REQUIRES_APPROVAL, SM_NOT_FOUND = range(4)",
                   "SM_UNKNOWN, SM_NOT_REGISTERED, SM_ENABLED, SM_REQUIRES_APPROVAL, "
                   "SM_NOT_FOUND = range(5)")),
    ("照苹果文档写成 Swift 方法名（会崩）",
     lambda: patch(SRC, "send(cls, \"mainAppService\")", "send(cls, \"mainApp\")")),
    ("不先加载系统框架",
     lambda: patch(SRC,
                   "            \"/System/Library/Frameworks/ServiceManagement.framework/\"\n"
                   "            \"ServiceManagement\")",
                   "            \"\")")),
    ("保存设置时不去登记",
     lambda: patch(SRC,
                   "        ok, why = apply_autostart(self.cfg)\n"
                   "        if not ok:\n"
                   "            _report_autostart(self.root, why)",
                   "")),
    ("第一次设置里打开也不登记",
     lambda: patch(SRC,
                   "        ok, why = apply_autostart(cfg)\n"
                   "        if not ok:\n"
                   "            _report_autostart(root, why)",
                   "")),
    ("启动时不和系统对账",
     lambda: patch(SRC, "    reconcile_autostart(cfg)\n", "")),
    ("没设上，开关仍停在「开」",
     lambda: patch(SRC,
                   "        cfg[\"autostart\"] = False\n"
                   "        save_config(cfg)\n"
                   "    return ok, why",
                   "    return ok, why")),
    ("从安装镜像里直接打开也放行",
     lambda: patch(SRC,
                   "        if exe.startswith(\"/Volumes/\"):\n"
                   "            return False, \"请先把应用拖进「应用程序」文件夹，再打开开机启动\"",
                   "        if False:\n"
                   "            return \"\"")),
    ("Windows 启动项路径不加引号",
     lambda: patch(SRC, "f'\"{exe}\"'", "exe")),
    ("Linux 自启动项不带路径",
     lambda: patch(SRC, "f\"Exec={_desktop_exec_arg(exe)}\\n\"", "\"Exec=\\n\"")),
    ("源码运行时假装能开机启动",
     lambda: patch(SRC,
                   "        if not enabled:\n"
                   "            return True, \"\"\n"
                   "        return False, \"开机启动只在安装版里可用（.app / .exe）\"",
                   "        return True, \"\"")),
    ("用户在系统设置里关过也报成功",
     lambda: patch(SRC,
                   "            if state == SM_REQUIRES_APPROVAL:\n"
                   "                return False, (",
                   "            if False:\n"
                   "                return False, (")),
    ("对账时把翻译写反",
     lambda: patch(SRC,
                   "{SM_NOT_REGISTERED: False, SM_ENABLED: True}.get(state)",
                   "{SM_NOT_REGISTERED: True, SM_ENABLED: False}.get(state)")),
    ("Linux 指向临时挂载目录",
     lambda: patch(SRC,
                   "exe = os.environ.get(\"APPIMAGE\") or sys.executable",
                   "exe = sys.executable")),
    ("登记失败也报成功",
     lambda: patch(SRC, _MU, _MU.replace(
                       "                return False, why", "                return True, \"\""))),
]


def _drop_queue_filter():
    """拆掉第二道防线：队列里已勾掉的提醒不再被过滤。"""
    return patch(SRC,
                 "        self.queue = [k for k in self.queue if not self._is_done(k)]\n",
                 "")


def _flatten_icon():
    from PIL import Image
    im = Image.open(ICON).convert("RGBA")
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    Image.alpha_composite(bg, im).convert("RGB").save(ICON, "PNG")


def _strip_white_everywhere():
    """把图里所有近白像素（含云）抠成透明 —— 模拟「全局按白度抠图」。"""
    from PIL import Image
    im = Image.open(ICON).convert("RGBA")
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if r >= 240 and g >= 240 and b >= 240:
                px[x, y] = (r, g, b, 0)
    im.save(ICON, "PNG")


def main():
    print("=" * 68)
    print("变异测试：故意改坏 → 守卫必须失败")
    print("=" * 68)

    groups = [(TEST, MUTANTS), (TEST_GUILT, MUTANTS_GUILT),
              (TEST_AUTOSTART, MUTANTS_AUTOSTART)]
    for target, _ in groups:
        ok, _ = run_tests(target)
        if not ok:
            print(f"\n✗ 变异前的基线就是红的（{target}），先修好再测")
            return 1
    print(f"\n基线：未变异的代码 —— 三组测试都通过 ✓\n")

    backups = {}
    tmp = tempfile.mkdtemp(prefix="hf_mut_")
    # (相对仓库根的路径, 备份文件名)
    tracked = [
        ("health_float.py", "health_float.py"),
        ("build_macos_app.sh", "build_macos_app.sh"),
        ("linux-installer.sh", "linux-installer.sh"),
        (os.path.join(".github", "workflows", "release.yml"), "release.yml"),
    ]
    for rel, bname in tracked:
        backups[rel] = os.path.join(tmp, bname)
        shutil.copy2(os.path.join(ROOT, rel), backups[rel])
    icon_backup = os.path.join(tmp, "app-icon.png")
    shutil.copy2(ICON, icon_backup)

    caught, missed = [], []
    try:
        for target, group in groups:
            for desc, mutate in group:
                mutate()
                passed, out = run_tests(target)
                if passed:
                    missed.append(desc)
                    print(f"  ✗ 未抓住：{desc}")
                else:
                    caught.append(desc)
                    print(f"  ✓ 抓住了：{desc}")
                # 还原
                for rel, _ in tracked:
                    shutil.copy2(backups[rel], os.path.join(ROOT, rel))
                shutil.copy2(icon_backup, ICON)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 68)
    total = sum(len(g) for _, g in groups)
    print(f"抓住 {len(caught)}/{total} 个变异")
    if missed:
        print("\n以下变异没被抓住（守卫有漏洞）：")
        for m in missed:
            print(f"  - {m}")
        return 1
    print("全部变异都被抓住 —— 守卫是真的在盯着。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
