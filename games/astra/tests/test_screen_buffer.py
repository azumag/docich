"""
Unit tests for ScreenBuffer, ANSI escape generation, and HUD overlays.
"""

import unittest
from types import SimpleNamespace
from src.renderer.screen_buffer import ScreenBuffer
from src.engine.camera import Camera
from src.world.city_map import CityMap
from src.world.day_night import DayNightCycle
from src.world.weather import WeatherSystem
from src.renderer.hud import HUD


class TestScreenBufferAndHUD(unittest.TestCase):
    def test_screen_buffer_operations(self):
        buf = ScreenBuffer(width=40, height=20, use_color=True)
        self.assertEqual(buf.width, 40)
        self.assertEqual(buf.height, 20)

        buf.set_pixel(5, 5, '@', (255, 0, 0), (0, 0, 255))
        p = buf.pixels[5][5]
        self.assertEqual(p.char, '@')
        self.assertEqual(p.fg, (255, 0, 0))
        self.assertEqual(p.bg, (0, 0, 255))

        buf.draw_string(2, 2, "HELLO", (100, 100, 100))
        for i, ch in enumerate("HELLO"):
            self.assertEqual(buf.pixels[2][2 + i].char, ch)

        ansi_str = buf.render_to_ansi()
        self.assertTrue(len(ansi_str) > 0)
        self.assertIn("\033[H", ansi_str)

    def test_hud_rendering(self):
        buf = ScreenBuffer(width=80, height=30, use_color=True)
        cam = Camera(x=12.5, y=6.5)
        city_map = CityMap(width=42, height=42)
        day_night = DayNightCycle()
        weather = WeatherSystem()
        from src.audio.soundscape import SoundscapeManager
        sound = SoundscapeManager(enabled=False)
        hud = HUD(show_minimap=True)
        hud.render(cam, city_map, [], day_night, weather, sound, 60.0, "[E] ENTER", None, buf)
        
        # Verify top header bar rendered
        p_top = buf.pixels[0][2]
        self.assertNotEqual(p_top.char, ' ')
        
        # Verify bottom bar rendered
        p_bot = buf.pixels[29][2]
        self.assertNotEqual(p_bot.char, ' ')

    def _render_hud_bottom_row(self, width, vehicle_ctrl=None):
        buf = ScreenBuffer(width=width, height=30, use_color=True)
        cam = Camera(x=12.5, y=6.5)
        city_map = CityMap(width=42, height=42, seed=12345)
        hud = HUD(show_minimap=False)
        hud.render(
            cam,
            city_map,
            [],
            DayNightCycle(),
            WeatherSystem(),
            None,
            60.0,
            None,
            None,
            buf,
            vehicle_ctrl,
        )
        return "".join(p.char for p in buf.pixels[-1])

    def test_bottom_bar_preserves_telemetry_in_eighty_column_broadcast_viewport(self):
        row = self._render_hud_bottom_row(80)
        self.assertIn("POS X:12.5", row)
        self.assertIn("SPD:", row)
        self.assertIn("[WASD]", row)
        self.assertLess(row.index("POS"), row.index("[WASD]"))
        self.assertEqual(len(row), 80)

    def test_bottom_bar_uses_full_control_legend_on_wide_terminal(self):
        row = self._render_hud_bottom_row(176)
        self.assertIn("POS: X:", row)
        self.assertIn("[Drag] Look", row)
        self.assertIn("[Esc] Quit", row)

    def test_driving_bottom_bar_preserves_speed_and_compact_controls_at_eighty_columns(self):
        vehicle_ctrl = SimpleNamespace(
            is_driving=True,
            speed=10.0,
            nitro_meter=50.0,
            max_forward_speed=20.0,
            nitro_active=False,
            current_vehicle=SimpleNamespace(vtype=SimpleNamespace(value="SEDAN")),
        )
        row = self._render_hud_bottom_row(80, vehicle_ctrl)
        self.assertIn("SEDAN", row)
        self.assertIn("36 KM/H", row)
        self.assertIn("NITRO:", row)
        self.assertIn("[W/S] Drive", row)
        self.assertLess(row.index("SEDAN"), row.index("[W/S]"))


if __name__ == "__main__":
    unittest.main()
