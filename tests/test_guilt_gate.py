#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""洗澡 / 睡觉黑屏的内疚确认 · 真实时长上限 · 15 分钟重提 · 今晚已做勾选。

运行： python3 -m unittest tests.test_guilt_gate

时钟是假的：几分钟的黑屏在一毫秒里跑完。
黑屏窗口透明度压到 0：不会在跑测试的人屏幕上闪黑屏。

起因（2026-11-24 用户反馈）：提醒洗澡时鼠标一直在动，黑屏还是没了。
查出三个口子：
  1. 时长上限按「每次延长记 10 秒」记账，实际每次只换来一两秒，
     一分钟额度就烧光（说明书写的是 5 分钟）；
  2. 黑屏上点一下就秒解锁；
  3. 提醒小卡片 120 秒自动消失时会顺手把黑屏关掉。
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _utf8_console  # noqa: F401,E402

import tkinter as tk  # noqa: E402

import health_float as hf  # noqa: E402

T0 = datetime(2026, 11, 24, 22, 0, 0)


class FakeTime:
    """替身 time 模块：只有 monotonic()，由测试拨动。"""

    def __init__(self, now=1000.0):
        self.now = now

    def monotonic(self):
        return self.now


class FakeDT(datetime):
    """替身 datetime：now() 由测试拨动。"""

    _now = T0

    @classmethod
    def now(cls):
        return cls._now


class _NoFlash:
    """黑屏窗口不可见：attributes("-alpha", x) 一律改成 0。"""

    real = tk.Toplevel.attributes

    @classmethod
    def install(cls):
        def attributes(self, *a, **k):
            if a and a[0] == "-alpha":
                a = ("-alpha", 0.0)
            return cls.real(self, *a, **k)
        tk.Toplevel.attributes = attributes

    @classmethod
    def restore(cls):
        tk.Toplevel.attributes = cls.real


class GuiltBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        _NoFlash.install()

    @classmethod
    def tearDownClass(cls):
        _NoFlash.restore()
        cls.root.destroy()

    def setUp(self):
        tmp = tempfile.mkdtemp()
        self._saved_path = hf.CONFIG_PATH
        self._saved_legacy = hf.LEGACY_CONFIG_PATH
        hf.CONFIG_PATH = os.path.join(tmp, "config.json")
        hf.LEGACY_CONFIG_PATH = os.path.join(tmp, "legacy.json")

        self.cfg = dict(hf.DEFAULT_CONFIG)
        self.cfg["blackout_seconds"] = 10
        self.app = hf.FloatApp(self.root, self.cfg)
        self.errors = []
        self.root.report_callback_exception = \
            lambda e, v, t: self.errors.append(f"{e.__name__}: {v}")

        # 鼠标位置由测试说了算（真鼠标在测试期间动了也不算）
        self.pos = (0, 0)
        self.app._pointer_pos = lambda: self.pos
        # 定时回调全部截断：tick 由测试手动驱动
        self.root.after = lambda *a, **k: None
        # 屏蔽常驻提醒（看远方 / 站起来 / 喝水）：时钟一跳几小时它们会插队
        self.app.next_run = {}

        self._saved_time, self._saved_dt = hf.time, hf.datetime
        self.ft = FakeTime()
        hf.time = self.ft
        hf.datetime = FakeDT
        FakeDT._now = T0

    def tearDown(self):
        try:
            self.app._close_blackout()
        finally:
            hf.time, hf.datetime = self._saved_time, self._saved_dt
            hf.CONFIG_PATH = self._saved_path
            hf.LEGACY_CONFIG_PATH = self._saved_legacy
            del self.root.after
            self.app.current = None
            self.app.queue.clear()
            self.assertEqual(self.errors, [], "Tk 回调里不该有异常")

    # ---- 工具 ----
    def show(self, key="shower", secs=10):
        self.app.current = key
        self.app.auto_left = hf.ALERT_META[key][3]      # 和真实触发时一样
        self.app._show_blackout(key, secs)

    def alive(self):
        return self.app._bo_alive()

    def advance(self, secs):
        self.ft.now += secs
        FakeDT._now = FakeDT._now + timedelta(seconds=secs)

    def click(self):
        self.app._on_bo_click()

    def spaced_clicks(self, n, gap=None):
        """点 n 下，每下之间隔 gap 秒（默认就是 GUILT_GAP）。"""
        gap = hf.GUILT_GAP if gap is None else gap
        for _ in range(n):
            self.click()
            self.advance(gap)

    def release_via_gate(self):
        """走完整套内疚确认：5 下 + 等最后一句读完。"""
        self.spaced_clicks(hf.GUILT_ROUNDS)
        for _ in range(int(hf.GUILT_LINGER) + 2):
            self.app._bo_tick()
            self.advance(1)
        self.assertFalse(self.alive(), "点满 5 下之后应该放行")

    def tick_at(self, when):
        FakeDT._now = when
        self.ft.now += 1
        self.app._tick_step()


class TestGuiltGate(GuiltBase):
    # ---------- 点一下不再秒解锁 ----------

    def test_one_click_does_not_release(self):
        self.show()
        self.click()
        self.assertTrue(self.alive(), "点一下就放行 = 内疚确认形同虚设")
        self.assertEqual(self.app._bo_clicks, 1)
        self.assertEqual(self.app.bo_guilt.cget("text"),
                         hf.GUILT_LINES["shower"][0])

    def test_each_click_shows_the_next_line(self):
        self.show("sleep")
        seen = []
        for _ in range(hf.GUILT_ROUNDS):
            self.click()
            seen.append(self.app.bo_guilt.cget("text"))
            self.advance(hf.GUILT_GAP)
        self.assertEqual(seen, hf.GUILT_LINES["sleep"])

    def test_five_spaced_clicks_release(self):
        self.show()
        self.spaced_clicks(4)
        self.click()                                   # 第 5 下
        at_click = self.ft.now
        self.assertEqual(self.app._bo_clicks, 5)
        # 第 5 下之后要留 GUILT_LINGER 秒读完最后一句，期间敲钟不能走
        self.ft.now = at_click + hf.GUILT_LINGER - 1
        self.app._bo_tick()
        self.assertTrue(self.alive(), "第 5 下刚按下去就放行，最后一句来不及读")
        self.ft.now = at_click + hf.GUILT_LINGER + 1
        self.app._bo_tick()
        self.assertFalse(self.alive(), "读完了应该放行")

    def test_four_clicks_are_not_enough(self):
        self.show()
        self.spaced_clicks(4)
        for _ in range(30):
            self.app._bo_tick()
            self.advance(1)
        self.assertTrue(self.alive(), "只点 4 下不能放行")

    def test_rapid_clicks_count_once(self):
        """连点不算：5 下必须每下隔够 GUILT_GAP 秒。"""
        self.show()
        for _ in range(30):
            self.click()
            self.advance(0.05)
        self.assertEqual(self.app._bo_clicks, 1, "一点五秒内连点 30 下只能算 1 下")
        self.assertTrue(self.alive())
        # 隔够 2 秒之后的那一下才算第二下
        self.advance(hf.GUILT_GAP)
        self.click()
        self.assertEqual(self.app._bo_clicks, 2)

    def test_too_fast_click_shows_hint(self):
        self.show()
        self.click()
        self.advance(0.5)
        self.click()
        self.assertEqual(self.app.bo_foot.cget("text"), "点太快了，隔两秒再点")

    def test_double_delivery_is_one_click(self):
        """Tk 会把同一次点击从子控件和顶层各投递一次，不能算成两下，
        也不能误报「点太快了」。"""
        self.show()
        self.click()
        self.click()                       # 同一瞬间的第二次投递
        self.assertEqual(self.app._bo_clicks, 1)
        self.assertEqual(self.app.bo_foot.cget("text"),
                         "还要点 4 次 · 每次至少隔 2 秒")

    def test_brief_blackout_still_click_to_skip(self):
        """看远方 / 站起来只黑 2 秒，不该被内疚确认拦住。"""
        self.show("eye", 2)
        self.click()
        self.assertFalse(self.alive())

    def test_counter_and_foot_text(self):
        self.show()
        self.assertEqual(self.app.bo_foot.cget("text"),
                         "还在动鼠标就继续黑 · 非要继续就点一下")
        self.spaced_clicks(3)
        self.assertEqual(self.app.bo_count.cget("text"), "3 / 5")
        self.assertEqual(self.app.bo_foot.cget("text"),
                         "还要点 2 次 · 每次至少隔 2 秒")

    def test_release_foot_teaches_the_menu_check(self):
        self.show()
        self.spaced_clicks(5)
        self.assertIn("今晚已经洗过", self.app.bo_foot.cget("text"))
        self.assertIn("右键舷窗", self.app.bo_foot.cget("text"))

    def test_lines_match_rounds_for_both(self):
        for key in ("shower", "sleep"):
            self.assertEqual(len(hf.GUILT_LINES[key]), hf.GUILT_ROUNDS,
                             f"{key} 的内疚文案必须正好 {hf.GUILT_ROUNDS} 句")
            for line in hf.GUILT_LINES[key]:
                self.assertEqual(line.count("\n"), 0, "一句一行")
                self.assertLessEqual(len(line), 30, "单句太长黑屏上读不完")

    def test_decided_constants(self):
        """2026-11-24 用户拍板：5 遍、15 分钟后再来一轮。"""
        self.assertEqual(hf.GUILT_ROUNDS, 5)
        self.assertEqual(hf.RENAG_MINUTES, 15)
        self.assertEqual(hf.BLACKOUT_MAX_SECONDS, 300)
        self.assertGreaterEqual(hf.GUILT_GAP, 2.0, "连点不算，间隔不能更短")


class TestRealTimeCap(GuiltBase):
    # ---------- 今晚的事故：鼠标一直动，黑屏一分钟就没了 ----------

    def test_motion_keeps_blackout_for_five_full_minutes(self):
        self.show()
        t, next_tick = 0.0, 1.0
        closed_at = None
        while closed_at is None and t < 400:
            self.advance(0.05)
            t += 0.05
            self.pos = (int(t * 40) % 900, 7)       # 鼠标一直在动
            self.app._on_bo_motion(None)
            if t >= next_tick:
                next_tick += 1.0
                self.app._bo_tick()
            if not self.alive():
                closed_at = t
        self.assertIsNotNone(closed_at, "真实 5 分钟到了必须结束，不能锁死")
        self.assertGreater(closed_at, 290,
                           f"鼠标一直在动，黑屏第 {closed_at:.0f} 秒就没了")
        self.assertLess(closed_at, 315, "超时太久也不行")
        # 顶到上限 = 人一直在工作，15 分钟后还得再来一轮
        self.assertIn("shower", self.app._renag)

    def test_still_extends_well_after_one_minute(self):
        """旧实现第 30 次延长（约一分钟）之后就不再延长了。"""
        self.show()
        for second in range(1, 241):
            self.pos = (second, second)
            self.advance(1)
            self.app._bo_tick()
        self.assertTrue(self.alive(), "第 4 分钟鼠标还在动，黑屏必须还在")
        self.assertGreater(self.app._bo_exts, 30, "延长次数不该再有 30 次的额度")

    def test_cap_counts_real_time_not_extend_count(self):
        self.show()
        self.app._bo_last_extend = None
        # 刚开始黑：还能延
        self.assertTrue(self.app._extend_blackout())
        # 拨到 296 秒前：再延 10 秒就越过 5 分钟
        self.app._bo_last_extend = None
        self.app._bo_started = self.ft.now - 296
        self.assertFalse(self.app._extend_blackout(), "再延就超过 5 分钟")
        self.assertTrue(self.app._bo_capped)

    def test_cap_end_schedules_renag(self):
        self.show()
        self.pos = (1, 1)
        self.app._bo_started = self.ft.now - hf.BLACKOUT_MAX_SECONDS
        self.app._on_bo_motion(None)
        self.app._bo_last_extend = None
        self.assertTrue(self.app._extend_blackout() is False)
        for _ in range(12):
            self.advance(1)
            self.app._bo_tick()
            if not self.alive():
                break
        self.assertFalse(self.alive())
        self.assertIn("shower", self.app._renag, "顶到上限结束要再来一轮")

    def test_guilt_mode_ends_at_cap(self):
        self.show()
        self.click()
        self.app._bo_started = self.ft.now - hf.BLACKOUT_MAX_SECONDS
        self.app._bo_tick()
        self.assertFalse(self.alive(), "内疚确认中也有真实 5 分钟的出口")
        self.assertIn("shower", self.app._renag)


class TestStillness(GuiltBase):
    """停手 10 秒自动结束：用户原话「直到你真的停下来」，保持不变。"""

    def test_stillness_closes_without_renag(self):
        self.show()
        for _ in range(10):
            self.advance(1)
            self.app._bo_tick()
        self.assertFalse(self.alive(), "鼠标停满 10 秒应该结束")
        self.assertEqual(self.app._renag, {}, "已经停手了 = 歇到了，不追")

    def test_stillness_does_not_close_after_first_click(self):
        """点了第一下就等于说了要继续：停手不再是一条出口。"""
        self.show()
        self.click()
        for _ in range(120):
            self.advance(1)
            self.app._bo_tick()
        self.assertTrue(self.alive(), "点过一下之后，停手 2 分钟不能蒙混过去")
        self.assertEqual(self.app._bo_clicks, 1)


class TestCardDismiss(GuiltBase):
    """提醒小卡片自动消失，不能顺手关掉洗澡 / 睡觉的黑屏。"""

    def test_card_dismiss_keeps_long_blackout(self):
        self.show()
        self.app._dismiss()
        self.assertTrue(self.alive(), "小卡片消失不该带走黑屏")
        # 小卡片走了之后 current 变成 None，延长照样要能用
        self.assertIsNone(self.app.current)
        self.assertTrue(self.app._extend_blackout(), "current 为空时延长不能报错")
        self.assertEqual(self.app.black_left, 10)

    def test_card_dismiss_closes_brief_blackout(self):
        self.show("eye", 2)
        self.app._dismiss()
        self.assertFalse(self.alive())


class TestRenag(GuiltBase):
    """放行之后 15 分钟再来一轮，直到勾掉或当天结束。"""

    def test_fires_at_fifteen_minutes(self):
        self.show()
        self.release_via_gate()
        released_at = FakeDT._now
        self.app.current = None
        due, day = self.app._renag["shower"]
        # 点 5 下花 10 秒，第 5 下之后停 3 秒才真正放行（第 11 秒）；
        # release_via_gate 收尾会多拨几秒，所以 here 的时刻比放行晚，
        # 只要求「放行时刻 + 15 分钟」落在 released_at 之前 10 秒以内。
        self.assertGreater(due, released_at + timedelta(minutes=15, seconds=-10))
        self.assertLessEqual(due, released_at + timedelta(minutes=15))
        self.assertEqual(day, "2026-11-24")

        self.tick_at(due - timedelta(seconds=1))
        self.assertIsNone(self.app.current, "还差一秒不该来")
        self.assertIn("shower", self.app._renag)

        self.tick_at(due)
        self.assertEqual(self.app.current, "shower", "到点再来一轮")
        self.assertTrue(self.alive(), "再来一轮还是带黑屏")

    def test_second_round_also_needs_full_gate(self):
        self.show()
        self.release_via_gate()
        self.app.current = None
        self.tick_at(FakeDT._now + timedelta(minutes=16))
        self.assertTrue(self.alive())
        for _ in range(4):
            self.click()
            self.advance(hf.GUILT_GAP)
        for _ in range(20):
            self.app._bo_tick()
            self.advance(1)
        self.assertTrue(self.alive(), "第二轮同样要点满 5 下")

    def test_repeats_after_second_release(self):
        self.show()
        self.release_via_gate()
        self.app.current = None
        self.tick_at(FakeDT._now + timedelta(minutes=16))
        self.assertTrue(self.alive(), "第一轮重提没来的话后面都不用测了")
        self.release_via_gate()
        self.assertIn("shower", self.app._renag, "没勾掉就一轮一轮追下去")

    def test_cancelled_by_done_check(self):
        self.show()
        self.release_via_gate()
        self.app.current = None
        self.app._toggle_done("shower")
        self.assertEqual(self.app._renag, {}, "勾掉之后欠的那一轮不用还")
        self.tick_at(datetime(2026, 11, 24, 22, 20, 0))
        self.assertIsNone(self.app.current)
        self.assertFalse(self.alive())

    def test_done_set_without_going_through_toggle_also_blocks(self):
        """勾选状态是重启后从配置读回来的，不一定经过 _toggle_done。"""
        self.show()
        self.release_via_gate()
        self.app.current = None
        self.app.cfg["done_days"] = {"shower": "2026-11-24"}
        due = self.app._renag["shower"][0]
        self.tick_at(due)
        self.assertIsNone(self.app.current, "已经洗过了就别再追")
        self.assertEqual(self.app._renag, {})

    def test_checked_while_waiting_in_queue(self):
        self.show()
        self.release_via_gate()
        self.app._renag["shower"] = (FakeDT._now, "2026-11-24")
        self.app.current = None
        self.tick_at(datetime(2026, 11, 24, 22, 15, 0))     # 进了队列
        self.assertEqual(self.app.current, "shower")
        self.app.current = None
        self.app.queue.append("shower")                     # 排队等着
        self.app._toggle_done("shower")
        self.app._tick_step()
        self.assertIsNone(self.app.current, "排队时被勾掉的提醒不该再弹")
        self.assertEqual(self.app.queue, [])

    def test_held_while_another_blackout_is_showing(self):
        self.show()
        self.release_via_gate()
        self.app.current = None
        self.app._renag["shower"] = (FakeDT._now, "2026-11-24")
        self.app._close_blackout()
        self.show("sleep")
        self.tick_at(datetime(2026, 11, 24, 22, 16, 0))
        self.assertEqual(self.app.current, "sleep", "屏幕正黑着，先不插队")
        self.assertIn("shower", self.app._renag, "欠的那一轮留着")
        self.app._close_blackout()
        self.app.current = None
        self.app._tick_step()
        self.assertEqual(self.app.current, "shower", "黑屏一让开就该补上")

    def test_expires_at_midnight(self):
        FakeDT._now = datetime(2026, 11, 24, 23, 50, 0)
        self.show()
        self.release_via_gate()
        self.app.current = None
        self.tick_at(datetime(2026, 11, 25, 0, 6, 0))
        self.assertIsNone(self.app.current, "过了零点，昨天的事不再追")
        self.assertEqual(self.app._renag, {})


class TestDoneCheck(GuiltBase):
    """右键菜单里的「今晚已经洗过 / 今晚准备睡了」。"""

    def setUp(self):
        super().setUp()
        self.app.next_run = {}          # 屏蔽别的提醒，只留测试排的那一条
        self.app.reschedule = {}

    def test_checked_today_skips_the_reminder(self):
        self.app.cfg["done_days"] = {"shower": "2026-11-24"}
        self.app.next_run = {"shower": T0 - timedelta(seconds=1)}
        self.app.reschedule = {"shower": ("daily", (22, 0))}
        self.app._tick_step()
        self.assertIsNone(self.app.current)
        self.assertEqual(self.app.queue, [])
        self.assertFalse(self.alive())

    def test_checked_yesterday_does_not_carry_over(self):
        self.app.cfg["done_days"] = {"shower": "2026-11-23"}
        self.app.next_run = {"shower": T0 - timedelta(seconds=1)}
        self.app.reschedule = {"shower": ("daily", (22, 0))}
        self.app._tick_step()
        self.assertEqual(self.app.current, "shower", "昨天的勾不算数")

    def test_checked_reminder_leaves_the_countdown(self):
        self.app.cfg["done_days"] = {"shower": "2026-11-24"}
        self.app.next_run = {"shower": T0 + timedelta(minutes=30)}
        self.assertEqual(self.app._next_event(), (None, 0))

    def test_unchecked_reminder_stays_in_the_countdown(self):
        self.app.next_run = {"shower": T0 + timedelta(minutes=30)}
        key, left = self.app._next_event()
        self.assertEqual(key, "shower")

    def test_toggle_roundtrip_and_persist(self):
        self.app._toggle_done("shower")
        self.assertTrue(self.app._is_done("shower"))
        self.assertFalse(self.app._is_done("sleep"), "勾洗澡不该连带勾睡觉")
        with open(hf.CONFIG_PATH, encoding="utf-8") as f:
            import json
            self.assertEqual(json.load(f)["done_days"],
                             {"shower": "2026-11-24"})
        self.app._toggle_done("shower")
        self.assertFalse(self.app._is_done("shower"), "再点一下是取消")

    def test_toggle_does_not_touch_default_config(self):
        """cfg 是 DEFAULT_CONFIG 的浅拷贝，勾一下不能连默认配置一起改了。"""
        before = dict(hf.DEFAULT_CONFIG["done_days"])
        self.app._toggle_done("shower")
        self.assertEqual(hf.DEFAULT_CONFIG["done_days"], before)
        self.assertTrue(self.app._is_done("shower"))

    def test_done_days_survives_config_reload(self):
        """load_config 只认 DEFAULT_CONFIG 里的键，done_days 必须在里面。"""
        with open(hf.CONFIG_PATH, "w", encoding="utf-8") as f:
            f.write('{"done_days": {"sleep": "2026-11-24"}}')
        self.assertEqual(hf.load_config()["done_days"], {"sleep": "2026-11-24"})

    def test_menu_lists_both_items(self):
        items = self.menu_items()
        labels = [label for kind, label in items if kind == "command"]
        self.assertTrue(any("☐" in x and "今晚已经洗过" in x for x in labels),
                        f"菜单里没有「今晚已经洗过」：{labels}")
        self.assertTrue(any("☐" in x and "今晚准备睡了" in x for x in labels),
                        f"菜单里没有「今晚准备睡了」：{labels}")

    def test_menu_marks_checked(self):
        self.app._toggle_done("sleep")
        labels = [label for kind, label in self.menu_items() if kind == "command"]
        self.assertTrue(any("☑" in x and "今晚准备睡了" in x for x in labels))
        self.assertFalse(any("☐" in x and "今晚准备睡了" in x for x in labels))

    def test_menu_omits_item_when_time_is_blank(self):
        self.app.cfg["shower_time"] = ""
        labels = [label for kind, label in self.menu_items() if kind == "command"]
        self.assertFalse(any("今晚已经洗过" in x for x in labels),
                         "洗澡提醒都关了，勾选项没有意义")
        self.assertTrue(any("今晚准备睡了" in x for x in labels))

    def test_blackout_screen_has_no_checkbox(self):
        """用户拍板：勾选只放右键菜单。黑屏上不能有一勾就走的出口。"""
        self.show()
        for w in self.app.blackout.winfo_children():
            self.assertEqual(w.winfo_class(), "Label",
                             "黑屏上只能有文字，不能有按钮或勾选框")
        self.assertNotIn("今晚已经洗过", self.app.bo_guilt.cget("text"))
        self.assertNotIn("今晚已经洗过", self.app.bo_count.cget("text"))

    def menu_items(self):
        real_menu, items = tk.Menu, []

        class SpyMenu:
            def __init__(self, *a, **k):
                pass

            def add_command(self, label=None, command=None):
                items.append(("command", label))

            def add_separator(self):
                items.append(("separator", None))

        tk.Menu = SpyMenu
        try:
            self.app._build_menu()
        finally:
            tk.Menu = real_menu
        return items


if __name__ == "__main__":
    unittest.main(verbosity=2)
