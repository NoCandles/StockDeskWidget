import json
import os
import queue
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

import tkinter as tk

import app


class CoreLogicTests(unittest.TestCase):
    def test_realtime_display_points_are_pixel_aggregated_but_keep_endpoints(self):
        points = [(index * 0.25, 100 + (1 if index % 2 else -1)) for index in range(400)]
        displayed = app.aggregate_realtime_points(points)
        self.assertLess(len(displayed), len(points) // 2)
        self.assertEqual(displayed[0], points[0])
        self.assertEqual(displayed[-1], points[-1])
        raw_roughness = sum(abs(points[index + 1][1] - points[index][1]) for index in range(len(points) - 1))
        display_roughness = sum(abs(displayed[index + 1][1] - displayed[index][1]) for index in range(len(displayed) - 1))
        self.assertLess(display_roughness, raw_roughness)

    def test_symbol_aliases_are_normalized(self):
        self.assertEqual(app.normalize_symbol("512680.SH"), "512680.SS")
        self.assertEqual(app.normalize_symbol("000001.XSHE"), "000001.SZ")
        self.assertEqual(app.normalize_symbol("600519"), "600519.SS")

    def test_cn_market_boundaries_and_holiday(self):
        self.assertTrue(app.market_status("512680.SS", datetime(2026, 8, 6, 1, 30, tzinfo=timezone.utc))[0])
        self.assertEqual(app.market_status("512680.SS", datetime(2026, 8, 6, 3, 30, tzinfo=timezone.utc))[1], "A股午休")
        self.assertEqual(app.market_status("512680.SS", datetime(2026, 8, 6, 7, 0, tzinfo=timezone.utc))[1], "A股已收盘")
        self.assertEqual(app.market_status("512680.SS", datetime(2026, 10, 1, 2, 0, tzinfo=timezone.utc))[1], "A股休市")

    def test_store_recovers_invalid_types_and_values(self):
        with tempfile.TemporaryDirectory() as temp_dir, mock.patch.dict(os.environ, {"APPDATA": temp_dir}):
            data_path = Path(temp_dir) / "StockDeskWidget" / "data.json"
            data_path.parent.mkdir(parents=True)
            data_path.write_text(json.dumps({
                "settings": {"theme_opacity": "bad", "display": "bad", "topmost": "bad"},
                "positions": [
                    {"id": "same", "symbol": "512680.SH", "name": "A", "shares": "100", "cost": "1.2"},
                    {"id": "same", "symbol": "600519", "name": "B", "shares": 2, "cost": 100},
                    {"id": "bad", "symbol": "000001", "name": "bad", "shares": float("nan"), "cost": 1},
                ],
                "daily_returns": {"2026-08-06": {"profit": "12.5", "base": "1000", "updated_at": 1}},
            }), encoding="utf-8")
            store = app.Store()
            self.assertEqual(store.settings["theme_opacity"], 74)
            self.assertEqual(store.settings["display"], "amount")
            self.assertTrue(store.settings["topmost"])
            self.assertEqual([item.symbol for item in store.positions], ["512680.SS", "600519.SS"])
            self.assertEqual(len({item.id for item in store.positions}), 2)
            self.assertEqual(store.daily_returns["2026-08-06"]["profit"], 12.5)

    def test_invalid_quotes_are_rejected(self):
        with self.assertRaises(ValueError):
            app.QuoteService.validate_quote({"price": float("nan"), "previous_close": 1})
        with self.assertRaises(ValueError):
            app.QuoteService.validate_quote({"price": 1, "previous_close": 0})

    def test_intraday_merge_keeps_us_session_across_china_midnight(self):
        widget = app.StockWidget.__new__(app.StockWidget)
        zone = ZoneInfo("America/New_York")
        first = datetime(2026, 8, 5, 11, 59, tzinfo=zone).timestamp()
        second = datetime(2026, 8, 5, 12, 1, tzinfo=zone).timestamp()
        widget.intraday_points = {"AAPL": [[first, 201.0], [second, 202.0]]}
        merged = widget.merge_intraday_candles("AAPL", [])
        self.assertEqual([item["close"] for item in merged], [201.0, 202.0])

    def test_manual_after_hours_quote_does_not_pollute_intraday_points(self):
        widget = app.StockWidget.__new__(app.StockWidget)
        widget.intraday_day = datetime.now().date().isoformat()
        widget.intraday_points = {}
        widget.last_intraday_save_at = time.time()
        position = app.Position("p", "512680.SS", "ETF", 1, 1, price=1.2, previous_close=1.1)
        with mock.patch.object(app, "market_status", return_value=(False, "A股已收盘")):
            widget.record_intraday_point(position)
        self.assertEqual(widget.intraday_points, {})


class UiRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"APPDATA": self.temp_dir.name, "STOCK_WIDGET_DEBUG_WINDOW": "1"})
        self.env.start()
        self.patches = [
            mock.patch.object(app, "update_market_calendars", lambda callback=None: None),
            mock.patch.object(app, "enable_liquid_glass", lambda *_args: None),
            mock.patch.object(app, "apply_rounded_region", lambda *_args: None),
            mock.patch.object(app, "resize_layered_window", lambda window, geometry, _opacity: window.geometry(geometry)),
            mock.patch.object(app, "set_taskbar_presence", lambda *_args: None),
            mock.patch.object(app, "is_network_available", lambda: True),
            mock.patch.object(app, "autostart_enabled", lambda: False),
        ]
        for patcher in self.patches:
            patcher.start()
        self.widget = app.StockWidget()
        self.position = app.Position("p1", "512680.SS", "军工ETF广发", 236, 1.15, 1.16, 1.17, precision=3)
        self.widget.store.positions = [self.position]
        self.widget.render()
        self.widget.update_idletasks()

    def tearDown(self):
        try:
            self.widget.destroy()
        except tk.TclError:
            pass
        for patcher in reversed(self.patches):
            patcher.stop()
        self.env.stop()
        self.temp_dir.cleanup()

    def test_focus_and_display_switches_do_not_rebuild_rows(self):
        original_title_id = self.widget.row_widgets["p1"]["title"].winfo_id()
        self.widget.set_focus(self.position)
        self.widget.toggle_display()
        self.widget.cycle_focus()
        self.assertEqual(self.widget.row_widgets["p1"]["title"].winfo_id(), original_title_id)

    def test_disconnected_monitor_position_is_clamped_back_on_screen(self):
        x, y = app.clamp_window_position(self.widget, 10**8, 10**8, 288, 440, 20)
        if os.name == "nt":
            user32 = app.ctypes.windll.user32
            right = user32.GetSystemMetrics(76) + user32.GetSystemMetrics(78)
            bottom = user32.GetSystemMetrics(77) + user32.GetSystemMetrics(79)
        else:
            right, bottom = self.widget.winfo_screenwidth(), self.widget.winfo_screenheight()
        self.assertLessEqual(x + 288, right - 20)
        self.assertLessEqual(y + 440, bottom - 20)

    def test_hidden_rows_keep_updating_in_compact_mode(self):
        self.widget.store.settings["compact"] = True
        self.position.price = 1.234
        self.widget.refresh_values()
        self.assertIn("1.234", self.widget.row_widgets["p1"]["price"].cget("text"))

    def test_repeated_compact_toggles_keep_the_same_row_widgets(self):
        original_title_id = self.widget.row_widgets["p1"]["title"].winfo_id()
        for _ in range(6):
            self.widget.toggle_compact()
            self.widget.update_idletasks()
        self.assertEqual(self.widget.row_widgets["p1"]["title"].winfo_id(), original_title_id)
        self.assertFalse(self.widget.store.settings["compact"])

    def test_bad_ui_callback_does_not_block_following_quote(self):
        def fail():
            raise RuntimeError("stale window")

        self.widget.quote_queue = queue.Queue()
        self.widget.quote_queue.put(("ui", fail))
        self.widget.quote_queue.put(("quote", "p1", {
            "price": 1.25, "previous_close": 1.2, "currency": "CNY",
            "precision": 3, "source": "测试", "name": "军工ETF广发",
        }))
        self.widget.poll_quotes()
        self.assertEqual(self.position.price, 1.25)

    def test_single_realtime_point_draws_without_canvas_error(self):
        window = app.InsightsWindow(self.widget, self.position, tab="calendar")
        window.calendar_view.pack_forget()
        window.chart_view.pack(fill="both", expand=True)
        window.active_tab = "chart"
        now = time.time()
        window.candles = [{"timestamp": now, "open": 1.25, "high": 1.25, "low": 1.25, "close": 1.25}]
        window.update_idletasks()
        window.redraw_chart()
        self.assertEqual(window.chart_canvas.itemcget(window.realtime_line_item, "fill"), "#087FC0")
        window.close()

    def test_realtime_axis_is_symmetric_around_open(self):
        window = app.InsightsWindow(self.widget, self.position, tab="calendar")
        window.calendar_view.pack_forget()
        window.chart_view.pack(fill="both", expand=True)
        window.active_tab = "chart"
        now = time.time()
        window.candles = [
            {"timestamp": now - 3, "open": 1.160, "high": 1.160, "low": 1.160, "close": 1.160},
            {"timestamp": now, "open": 1.160, "high": 1.164, "low": 1.160, "close": 1.164},
        ]
        window.update_idletasks()
        window.redraw_chart()
        labels = [window.chart_canvas.itemcget(text, "text") for _, text in window.axis_items]
        percentages = [window.chart_canvas.itemcget(item, "text") for item in window.axis_percent_items]
        self.assertTrue(labels[0].startswith("涨 "))
        self.assertTrue(labels[2].startswith("开盘 "))
        self.assertTrue(labels[4].startswith("跌 "))
        self.assertEqual(percentages[0], "+0.50%")
        self.assertEqual(percentages[2], "0.00%")
        self.assertEqual(percentages[4], "-0.50%")
        left, top, right, bottom = window.chart_bounds
        self.assertAlmostEqual(window.chart_point_coords[0][1], (top + bottom) / 2, delta=0.5)
        window.close()

    def test_chart_motion_events_are_coalesced_to_latest_pointer(self):
        window = app.InsightsWindow(self.widget, self.position, tab="calendar")
        with mock.patch.object(window, "show_chart_hover_at") as render_hover:
            for index in range(50):
                window.queue_chart_hover(SimpleNamespace(x=index, y=100))
            window.update_idletasks()
            render_hover.assert_called_once_with(49.0, 100.0)
            self.assertIsNone(window.hover_after_id)
            self.assertIsNone(window.pending_hover)
        window.close()

    def test_hidden_taskbar_widget_is_not_forced_visible_by_watchdog(self):
        self.widget.store.settings["taskbar_mode"] = True
        self.widget.hidden_to_tray = True
        self.widget.withdraw()
        with mock.patch.object(app, "keep_window_above_taskbar") as keep_above:
            self.widget.maintain_taskbar_z_order()
            keep_above.assert_not_called()


if __name__ == "__main__":
    unittest.main()
