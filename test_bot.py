"""Offline unit tests for Meridian FX (python3 -m unittest)."""

import math
import unittest

import bind
import bot


def series(start: float, drift: float, n: int = 200,
           wiggle: float = 0.0004) -> list[float]:
    return [start * math.exp(drift * i + wiggle * math.sin(i / 5.0))
            for i in range(n)]


class SignalTests(unittest.TestCase):
    def test_uptrend_is_long(self):
        signal, vol = bot.pair_signal(series(1.10, 0.0006))
        self.assertGreater(signal, 0.3)
        self.assertGreater(vol, 0)

    def test_downtrend_is_short(self):
        signal, _ = bot.pair_signal(series(1.10, -0.0006))
        self.assertLess(signal, -0.3)

    def test_flat_market_is_flat(self):
        signal, _ = bot.pair_signal([1.10] * 200)
        self.assertEqual(signal, 0.0)

    def test_short_history_is_flat(self):
        signal, vol = bot.pair_signal([1.10, 1.11])
        self.assertEqual(signal, 0.0)
        self.assertEqual(vol, bot.CALM_HOURLY_VOL)

    def test_signal_is_bounded(self):
        signal, _ = bot.pair_signal(series(1.10, 0.01))
        self.assertLessEqual(abs(signal), 1.0)


class SizingTests(unittest.TestCase):
    def test_calm_full_signal_reaches_cap(self):
        self.assertAlmostEqual(
            bot.target_weight(1.0, bot.CALM_HOURLY_VOL / 2, 0.35), 0.35)

    def test_hot_volatility_shrinks_size(self):
        calm = bot.target_weight(1.0, bot.CALM_HOURLY_VOL, 0.35)
        hot = bot.target_weight(1.0, bot.CALM_HOURLY_VOL * 8, 0.35)
        self.assertLess(hot, calm * 0.6)

    def test_no_signal_no_position(self):
        self.assertEqual(bot.target_weight(0.0, 0.001, 0.35), 0.0)

    def test_usd_per_base(self):
        self.assertEqual(bot.usd_per_base(1.42, True), 1.0)
        self.assertEqual(bot.usd_per_base(1.10, False), 1.10)

    def test_gross_cap_below_one(self):
        self.assertLess(bot.GROSS_CAP, 1.0)
        caps = sum(cap for _, cap, _ in bot.PAIRS.values())
        self.assertGreater(caps, bot.GROSS_CAP)  # cap actually binds


class BindTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self):
        nonce = bind.bind_nonce("predicted-forex-week-01", "acct", "agt_x")
        self.assertTrue(nonce.startswith("mf1:"))
        self.assertEqual(len(nonce), 44)
        self.assertEqual(
            nonce, bind.bind_nonce("predicted-forex-week-01", "acct", "agt_x"))
        self.assertNotEqual(
            nonce, bind.bind_nonce("predicted-forex-week-01", "acct", "agt_y"))


if __name__ == "__main__":
    unittest.main()
