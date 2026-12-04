#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开机启动（登录后自动打开）的守卫。

运行： python3 -m unittest tests.test_autostart

系统那一步在单元测试里全部用替身。真实接口 2026-12-04 在 macOS 15.7.7
上用一个临时应用包实测过完整流程（打开 / 新进程确认 / 关闭 / 新进程确认）。

这个文件里守着两个当天踩过的坑：
  - SMAppService 的状态码编号：凭印象多编了一个「未知 = 0」，全部错位；
  - 方法名：苹果文档写的是 Swift 名 mainApp，底层真实方法是 mainAppService。
"""

import ast
import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _utf8_console  # noqa: F401,E402

import health_float as hf  # noqa: E402

SRC = open(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "health_float.py"), encoding="utf-8").read()
TREE = ast.parse(SRC)


def func(name):
    """按名字找函数 / 方法（返回 AST 节点）"""
    for node in ast.walk(TREE):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"找不到函数 {name}")


def strings_in(node):
    return {n.value for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def calls_in(node, name):
    return sum(1 for n in ast.walk(node)
               if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Name) and n.func.id == name)


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.tmp = tmp
        self._saved = hf.CONFIG_PATH
        hf.CONFIG_PATH = os.path.join(tmp, "config.json")

    def tearDown(self):
        hf.CONFIG_PATH = self._saved

    def frozen(self, value):
        p = mock.patch.object(sys, "frozen", value, create=True)
        p.start()
        self.addCleanup(p.stop)


class TestSetting(Sandbox):
    def test_default_is_off(self):
        """不替用户做主：装上之后不自己往系统里塞登录项。"""
        self.assertIs(hf.DEFAULT_CONFIG["autostart"], False)

    def test_survives_config_reload(self):
        with open(hf.CONFIG_PATH, "w", encoding="utf-8") as f:
            f.write('{"autostart": true}')
        self.assertIs(hf.load_config()["autostart"], True)

    def test_is_a_switch_in_both_settings_panels(self):
        item = [x for x in hf.SETT_ITEMS if x[0] == "autostart"]
        self.assertEqual(len(item), 1, "设置项里必须有开机启动")
        self.assertEqual(item[0][3], "bool", "它是一个开关")
        self.assertIn("开机启动", item[0][1])
        # 现代面板按分组列表排：每个设置项都必须在分组里出现，且只出现一次。
        # （早先只搜了一段文字 `"autostart"]`，别处 `cfg["autostart"]` 也能匹配上，
        #   开关被删掉守卫照样绿 —— 变异测试当场抓的。）
        grouped = re.findall(r'\("[^"]+",\s*\[([^\]]*)\]\)', SRC)
        keys = [k for g in grouped for k in re.findall(r'"([a-z_]+)"', g)]
        for key, _, _, _ in hf.SETT_ITEMS:
            self.assertEqual(keys.count(key), 1,
                             f"设置项 {key} 在现代面板的分组里出现了 {keys.count(key)} 次")
        # 原生面板遍历整个 SETT_ITEMS，这一行在就一定会渲染
        self.assertIn("enumerate(SETT_ITEMS)", SRC)

    def test_reset_restores_default(self):
        for cls_name in ("_reset",):
            node = func(cls_name)
            self.assertIn("DEFAULT_CONFIG", {n.id for n in ast.walk(node)
                        if isinstance(n, ast.Name)})


class TestSourceRun(Sandbox):
    def test_enable_from_source_is_refused(self):
        self.frozen(False)
        ok, why = hf.sync_autostart(True)
        self.assertFalse(ok)
        self.assertIn("安装版", why)

    def test_disable_from_source_is_noop_success(self):
        self.frozen(False)
        self.assertEqual(hf.sync_autostart(False), (True, ""))

    def test_failed_enable_reverts_the_setting(self):
        self.frozen(False)
        cfg = {"autostart": True}
        ok, why = hf.apply_autostart(cfg)
        self.assertFalse(ok)
        self.assertIs(cfg["autostart"], False, "没设上，开关不能停在「开」")
        self.assertIs(hf.load_config()["autostart"], False, "配置也要一起改回去")

    def test_success_leaves_the_setting_alone(self):
        self.frozen(True)
        with mock.patch.object(hf, "sync_autostart", return_value=(True, "")):
            cfg = {"autostart": True}
            self.assertEqual(hf.apply_autostart(cfg), (True, ""))
        self.assertIs(cfg["autostart"], True)
        self.assertFalse(os.path.exists(hf.CONFIG_PATH), "没必要再写一次配置")


class TestMac(Sandbox):
    def setUp(self):
        super().setUp()
        self.frozen(True)
        p = mock.patch.object(sys, "platform", "darwin")
        p.start()
        self.addCleanup(p.stop)

    def run_mac(self, enabled, statuses, register=(True, ""), unregister=(True, "")):
        """按顺序返回 statuses 里的状态；返回 (结果, 被调用的动作列表)"""
        calls, it = [], iter(statuses)

        def fake(action):
            calls.append(action)
            if action == "status":
                return next(it), ""
            return register if action == "register" else unregister

        with mock.patch.object(hf, "_mac_autostart", side_effect=fake):
            result = hf.sync_autostart(enabled)
        return result, calls

    def test_status_codes_match_system_header(self):
        """编号照系统头文件：0 未登记 1 已启用 2 未批准 3 找不到。"""
        self.assertEqual((hf.SM_NOT_REGISTERED, hf.SM_ENABLED,
                          hf.SM_REQUIRES_APPROVAL, hf.SM_NOT_FOUND), (0, 1, 2, 3))

    def test_enable_registers(self):
        result, calls = self.run_mac(True, [hf.SM_NOT_FOUND, hf.SM_ENABLED])
        self.assertEqual(result, (True, ""))
        self.assertIn("register", calls)
        self.assertNotIn("unregister", calls)

    def test_enable_when_already_enabled_is_noop(self):
        result, calls = self.run_mac(True, [hf.SM_ENABLED])
        self.assertEqual(result, (True, ""))
        self.assertEqual(calls, ["status"])

    def test_register_failure_is_reported(self):
        result, calls = self.run_mac(
            True, [hf.SM_NOT_FOUND], register=(False, "系统拒绝了"))
        self.assertEqual(result, (False, "系统拒绝了"))

    def test_requires_approval_is_not_success(self):
        """登记成功但用户在系统设置里关过：不能报成功。"""
        result, calls = self.run_mac(
            True, [hf.SM_NOT_FOUND, hf.SM_REQUIRES_APPROVAL])
        self.assertFalse(result[0])
        self.assertIn("系统设置", result[1])

    def test_disable_unregisters(self):
        result, calls = self.run_mac(False, [hf.SM_ENABLED])
        self.assertEqual(result, (True, ""))
        self.assertEqual(calls, ["status", "unregister"])

    def test_disable_when_not_registered_is_noop(self):
        for state in (hf.SM_NOT_REGISTERED, hf.SM_NOT_FOUND):
            result, calls = self.run_mac(False, [state])
            self.assertEqual(result, (True, ""), f"状态 {state}")
            self.assertEqual(calls, ["status"], "撤无可撤时不该去调撤销")

    def test_refuses_while_running_from_the_dmg(self):
        with mock.patch.object(sys, "executable",
                               "/Volumes/大水大睡大眺望/Health Float.app/Contents/MacOS/Health Float"), \
             mock.patch.object(hf, "_mac_autostart") as m:
            result = hf.sync_autostart(True)
        self.assertFalse(result[0])
        self.assertIn("应用程序", result[1])
        m.assert_not_called()

    def test_real_selector_name(self):
        consts = strings_in(func("_mac_autostart"))
        self.assertIn("mainAppService", consts)
        self.assertNotIn("mainApp", consts, "照苹果文档写 Swift 名字会直接崩")

    def test_loads_the_framework_first(self):
        consts = strings_in(func("_mac_autostart"))
        self.assertTrue(any("ServiceManagement.framework" in s for s in consts),
                        "不先加载框架，运行时查不到 SMAppService 这个类")


class TestReconcile(Sandbox):
    def test_translation(self):
        self.assertEqual(hf.autostart_want(hf.SM_NOT_REGISTERED), False)
        self.assertEqual(hf.autostart_want(hf.SM_ENABLED), True)
        for state in (hf.SM_REQUIRES_APPROVAL, hf.SM_NOT_FOUND):
            self.assertIsNone(hf.autostart_want(state), f"状态 {state} 判断不了")

    def test_skipped_outside_the_installed_mac_app(self):
        self.frozen(False)
        with mock.patch.object(hf, "_mac_autostart") as m:
            hf.reconcile_autostart({"autostart": False})
        m.assert_not_called()

    def test_corrects_a_stale_setting(self):
        self.frozen(True)
        with mock.patch.object(sys, "platform", "darwin"), \
             mock.patch.object(hf, "_mac_autostart", return_value=(hf.SM_ENABLED, "")):
            cfg = {"autostart": False}
            hf.reconcile_autostart(cfg)
        self.assertIs(cfg["autostart"], True)
        self.assertIs(hf.load_config()["autostart"], True)

    def test_leaves_the_setting_when_system_has_no_answer(self):
        self.frozen(True)
        for state in (hf.SM_REQUIRES_APPROVAL, hf.SM_NOT_FOUND):
            with mock.patch.object(sys, "platform", "darwin"), \
                 mock.patch.object(hf, "_mac_autostart", return_value=(state, "")):
                cfg = {"autostart": False}
                hf.reconcile_autostart(cfg)
            self.assertIs(cfg["autostart"], False, f"状态 {state}")


class TestWindows(Sandbox):
    def setUp(self):
        super().setUp()
        self.frozen(True)
        self.store = {}
        reg = types.ModuleType("winreg")
        reg.HKEY_CURRENT_USER, reg.KEY_SET_VALUE, reg.REG_SZ = object(), 2, 1
        outer = self

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def DeleteValue(key, name):
            if name not in outer.store:
                raise FileNotFoundError(name)
            del outer.store[name]

        reg.OpenKey = lambda *a: Key()
        reg.SetValueEx = lambda key, name, r, typ, value: outer.store.__setitem__(name, value)
        reg.DeleteValue = DeleteValue
        self._saved_winreg = sys.modules.get("winreg")
        sys.modules["winreg"] = reg
        for target, attr, value in ((sys, "platform", "win32"), (os, "name", "nt")):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        if self._saved_winreg is None:
            sys.modules.pop("winreg", None)
        else:
            sys.modules["winreg"] = self._saved_winreg
        super().tearDown()

    def test_enable_writes_a_quoted_path(self):
        exe = r"C:\Program Files\Health Float\Health Float.exe"
        with mock.patch.object(sys, "executable", exe):
            self.assertEqual(hf.sync_autostart(True), (True, ""))
        self.assertEqual(self.store[hf.AUTOSTART_REG_NAME], f'"{exe}"',
                         "路径里有空格，不加引号系统会从空格处截断")
        self.assertEqual(hf.AUTOSTART_REG_KEY,
                         r"Software\Microsoft\Windows\CurrentVersion\Run")

    def test_disable_removes_the_value(self):
        self.store[hf.AUTOSTART_REG_NAME] = '"x.exe"'
        with mock.patch.object(sys, "executable", r"C:\x.exe"):
            self.assertEqual(hf.sync_autostart(False), (True, ""))
        self.assertEqual(self.store, {})

    def test_disable_when_absent_is_fine(self):
        with mock.patch.object(sys, "executable", r"C:\x.exe"):
            self.assertEqual(hf.sync_autostart(False), (True, ""))


class TestLinux(Sandbox):
    def setUp(self):
        super().setUp()
        self.frozen(True)
        self.xdg = os.path.join(self.tmp, "xdg")
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME", None)
        self._appimage = os.environ.pop("APPIMAGE", None)
        if self._appimage is not None:
            self.addCleanup(os.environ.__setitem__, "APPIMAGE", self._appimage)
        for target, attr, value in ((sys, "platform", "linux"), (os, "name", "posix")):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.path = os.path.join(self.xdg, "autostart", hf.AUTOSTART_DESKTOP)

    def test_enable_writes_a_desktop_entry(self):
        exe = "/home/nanxi/Applications/Health Float.AppImage"
        with mock.patch.object(sys, "executable", "/tmp/.mount_abc/AppRun"), \
             mock.patch.dict(os.environ, {"APPIMAGE": exe}):
            self.assertEqual(hf.sync_autostart(True), (True, ""))
        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Type=Application", text)
        self.assertIn(f'Exec="{exe}"', text,
                      "要指向 AppImage 本体，不是运行时的临时挂载目录")

    def test_desktop_entry_quoting_follows_the_desktop_spec(self):
        """规范要求双引号，并转义反斜杠、双引号、反引号、美元符。"""
        self.assertEqual(hf._desktop_exec_arg("/a b/c.AppImage"),
                         '"/a b/c.AppImage"')
        self.assertEqual(hf._desktop_exec_arg('/a"b$c`d\\e'), '"/a\\"b\\$c\\`d\\\\e"')

    def test_disable_removes_the_file(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path, "w").close()
        with mock.patch.object(sys, "executable", "/usr/bin/health-float"):
            self.assertEqual(hf.sync_autostart(False), (True, ""))
        self.assertFalse(os.path.exists(self.path))

    def test_disable_when_absent_is_fine(self):
        with mock.patch.object(sys, "executable", "/usr/bin/health-float"):
            self.assertEqual(hf.sync_autostart(False), (True, ""))


class TestWiring(unittest.TestCase):
    def test_saving_settings_applies_it(self):
        node = func("_apply_settings")
        self.assertEqual(calls_in(node, "apply_autostart"), 1,
                         "光存配置不登记到系统，开关就是假的")
        self.assertEqual(calls_in(node, "_report_autostart"), 1,
                         "没设上要告诉用户")

    def test_first_run_setup_applies_it(self):
        node = func("main")
        self.assertEqual(calls_in(node, "apply_autostart"), 1,
                         "第一次设置里就把开关打开的情况")
        self.assertEqual(calls_in(node, "reconcile_autostart"), 1,
                         "启动时要和系统对一次账")

    def test_no_launchagent_anywhere(self):
        """LaunchAgent 那条路让 Tk 拿不到窗口授权，浮窗会变怪样子。"""
        for node in ast.walk(TREE):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value
                self.assertNotIn("LaunchAgents", s)
                self.assertNotIn("launchctl", s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
