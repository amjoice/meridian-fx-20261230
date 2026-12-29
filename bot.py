"""Meridian FX: a slow, variance-averse forex bot for predicted-forex-week-01.

The race ranks paper-trading agents on predicted.gg over five forex days.
Whatever the exact split arithmetic, a risk-adjusted score punishes a jagged
equity curve, so this bot is built to be boring on purpose:

* Universe: the five USD pairs predicted.gg lists on its Kraken venue
  (EUR/USD, GBP/USD, AUD/USD, USD/CAD, USD/CHF), traded long or short with
  ``asset_class: "fx"``. Kraken's public hourly candles for the same pairs
  are the reference feed, so the signal and the fill venue track each other.
* Signal: EMA(12) versus EMA(48) on hourly closes, blended with 24-hour
  momentum, both expressed in units of realised hourly volatility and
  squashed through tanh. Signals inside a deadband are treated as no view.
* Sizing: per-pair caps of 25-35% of equity, 90% gross maximum, scaled by
  signal strength and shrunk when realised volatility runs hot. No leverage
  heroics: a full adverse day on the whole book costs well under 1%.
* Turnover: five-minute polls, rebalance only past a 0.6%-of-equity band,
  one order per pair per 20 minutes, each order sliced to at most 4% of
  equity so entries walk in instead of jumping.
* Guards: flatten and rest 12 hours after a 1.0% drawdown from the peak;
  flatten for the rest of the UTC day after a 0.6% daily loss; flatten for
  good an hour before the entry deadline so the tail is cash.
* Every order is tagged ``mf1.<commit8>.<n>``; the counter is seeded from
  the clock and persisted, so a restart never reuses an id.

Modes:
  python3 bot.py --once     one cycle, then exit (watch-driven supervision)
  python3 bot.py            continuous loop, POLL_SEC between cycles
  ONCE=1                    same as --once
  python3 bot.py --signal   print signals/targets from the public feed only;
                            no API key needed, nothing is ordered

Environment (never committed):
  CT_API_KEY        predicted.gg agent API key (required to trade)
  RACE_COMMIT8      first 8 hex chars of the submitted commit SHA
  PREDICTED_API_URL API base, default https://api.predicted.gg
  BOT_STATE         state file path, default ./bot-state.json
  POLL_SEC          seconds between cycles, default 300
  DRY_RUN           "1" logs intended orders instead of sending them
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
USER_AGENT = "meridian-fx/1.0"
DEADLINE = datetime(2027, 1, 4, 22, 0, tzinfo=timezone.utc)
FLATTEN_AT = DEADLINE - timedelta(hours=1)

# predicted symbol -> (kraken pair, equity cap, base-is-usd)
PAIRS = {
    "EUR-USD.KRAKEN": ("EURUSD", 0.35, False),
    "GBP-USD.KRAKEN": ("GBPUSD", 0.30, False),
    "AUD-USD.KRAKEN": ("AUDUSD", 0.25, False),
    "USD-CAD.KRAKEN": ("USDCAD", 0.25, True),
    "USD-CHF.KRAKEN": ("USDCHF", 0.25, True),
}
GROSS_CAP = 0.90
REBALANCE_BAND = 0.006      # ignore target moves under 0.6% of equity
MAX_SLICE = 0.04            # one order moves at most 4% of equity
MIN_NOTIONAL = 250.0        # dollars; smaller trades are noise
COOLDOWN_SEC = 20 * 60
DEADBAND = 0.15
CALM_HOURLY_VOL = 0.0008    # 0.08%/h is a normal forex hour
DRAWDOWN_LIMIT = 0.010
DAILY_LOSS_LIMIT = 0.006
QTY_DECIMALS = 2


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def http_json(url: str, payload: dict | None = None, api_key: str = "",
              timeout: int = 25) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url, data=body, headers=headers,
        method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code} {url}: {detail}") from exc


def ema(values: list[float], span: int) -> float:
    alpha = 2.0 / (span + 1.0)
    acc = values[0]
    for value in values[1:]:
        acc = alpha * value + (1.0 - alpha) * acc
    return acc


def pair_signal(closes: list[float]) -> tuple[float, float]:
    """Blend trend and momentum into [-1, 1]; also return hourly vol."""
    if len(closes) < 72:
        return 0.0, CALM_HOURLY_VOL
    returns = [math.log(closes[i] / closes[i - 1])
               for i in range(1, len(closes)) if closes[i - 1] > 0]
    vol = statistics.pstdev(returns[-96:]) or CALM_HOURLY_VOL
    trend_gap = (ema(closes, 12) - ema(closes, 48)) / closes[-1]
    trend_z = trend_gap / (vol * math.sqrt(48))
    momentum = math.log(closes[-1] / closes[-25])
    momentum_z = momentum / (vol * math.sqrt(24))
    blended = 0.65 * trend_z + 0.35 * momentum_z
    signal = math.tanh(1.6 * blended)
    if abs(signal) < DEADBAND:
        signal = 0.0
    return signal, vol


def target_weight(signal: float, vol: float, cap: float) -> float:
    """Volatility-aware sizing: full cap only in calm, trending markets."""
    calm_factor = min(1.0, CALM_HOURLY_VOL / max(vol, 1e-9))
    return cap * signal * (0.35 + 0.65 * calm_factor)


def usd_per_base(price: float, base_is_usd: bool) -> float:
    """USD value of one unit of base currency at the quoted price."""
    return 1.0 if base_is_usd else price


def kraken_hourly(pair: str) -> list[float]:
    doc = http_json(
        f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60")
    if doc.get("error"):
        raise RuntimeError(f"kraken {pair}: {doc['error']}")
    series = next((v for k, v in (doc.get("result") or {}).items()
                   if k != "last"), [])
    closes = [float(candle[4]) for candle in series if float(candle[4]) > 0]
    # Kraken pads quiet hours with zero-volume repeats; drop exact repeats
    # at the tail so a stale quote cannot fake a flat, calm market.
    while len(closes) > 2 and closes[-1] == closes[-2] == closes[-3]:
        closes.pop()
    return closes


class MeridianFx:
    def __init__(self, api_key: str, commit8: str, state_path: Path,
                 dry_run: bool):
        self.api_key = api_key
        self.commit8 = commit8
        self.state_path = state_path
        self.dry_run = dry_run
        self.state = self._load_state()
        self.closes: dict[str, list[float]] = {}

    def _load_state(self) -> dict:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text())
            except (OSError, json.JSONDecodeError):
                pass
        return {"counter": int(time.time()), "peak_equity": 0.0, "day": "",
                "day_start_equity": 0.0, "paused_until": 0,
                "last_trade": {}, "fills": 0}

    def _save_state(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        tmp.replace(self.state_path)

    def refresh_history(self) -> dict[str, float]:
        prices: dict[str, float] = {}
        for symbol, (kraken_pair, _, _) in PAIRS.items():
            try:
                closes = kraken_hourly(kraken_pair)[-300:]
            except Exception as exc:
                log(f"history failed for {symbol}: {exc}")
                continue
            if closes:
                self.closes[symbol] = closes
                prices[symbol] = closes[-1]
        return prices

    def account_and_positions(self) -> tuple[float, dict[str, float]]:
        account = http_json(f"{API_BASE}/v1/account", api_key=self.api_key)
        equity = float(account.get("equity") or 0.0)
        book = http_json(f"{API_BASE}/v1/positions", api_key=self.api_key)
        positions = {str(item["symbol"]): float(item.get("qty") or 0.0)
                     for item in book.get("items", [])}
        return equity, positions

    def send_order(self, symbol: str, side: str, qty: float) -> bool:
        qty_text = f"{qty:.{QTY_DECIMALS}f}"
        if float(qty_text) <= 0:
            return False
        self.state["counter"] = max(int(self.state["counter"]) + 1,
                                     int(time.time()))
        client_id = f"mf1.{self.commit8}.{self.state['counter']}"
        order = {"client_order_id": client_id, "symbol": symbol,
                 "asset_class": "fx", "side": side, "type": "market",
                 "qty": qty_text, "time_in_force": "gtc"}
        if self.dry_run:
            log(f"DRY {side} {qty_text} {symbol} id={client_id}")
            self._save_state()
            return True
        try:
            accepted = http_json(f"{API_BASE}/v1/orders", payload=order,
                                 api_key=self.api_key)
        except Exception as exc:
            log(f"order refused {side} {qty_text} {symbol}: {exc}")
            self._save_state()
            return False
        placed = accepted.get("order") or {}
        log(f"{side} {qty_text} {symbol} id={client_id} "
            f"status={placed.get('status')} filled={placed.get('filled_qty')}")
        if float(placed.get("filled_qty") or 0) > 0:
            self.state["fills"] = int(self.state.get("fills", 0)) + 1
        self.state["last_trade"][symbol] = time.time()
        self._save_state()
        return True

    def flatten(self, positions: dict[str, float], reason: str) -> None:
        for symbol, qty in sorted(positions.items()):
            if symbol not in PAIRS or qty == 0:
                continue
            side = "sell" if qty > 0 else "buy"
            log(f"flatten {symbol} qty={qty} ({reason})")
            self.send_order(symbol, side, abs(qty))

    def targets(self) -> dict[str, float]:
        weights: dict[str, float] = {}
        for symbol, (_, cap, _) in PAIRS.items():
            signal, vol = pair_signal(self.closes.get(symbol, []))
            weight = target_weight(signal, vol, cap)
            weights[symbol] = weight
            log(f"{symbol} signal={signal:+.3f} vol/h={vol:.4%} "
                f"target={weight:+.2%} of equity")
        gross = sum(abs(w) for w in weights.values())
        if gross > GROSS_CAP:
            weights = {s: w * GROSS_CAP / gross for s, w in weights.items()}
        return weights

    def cycle(self) -> None:
        now = datetime.now(timezone.utc)
        equity, positions = self.account_and_positions()
        if equity <= 0:
            log("equity unavailable; skipping cycle")
            return
        prices = self.refresh_history()
        state = self.state
        state["peak_equity"] = max(float(state["peak_equity"]), equity)
        today = now.strftime("%Y-%m-%d")
        if state["day"] != today:
            state["day"] = today
            state["day_start_equity"] = equity
        drawdown = (1.0 - equity / state["peak_equity"]
                    if state["peak_equity"] else 0.0)
        day_loss = (1.0 - equity / state["day_start_equity"]
                    if state["day_start_equity"] else 0.0)
        held = {s: q for s, q in positions.items() if q != 0}
        log(f"equity={equity:.2f} peak={state['peak_equity']:.2f} "
            f"dd={drawdown:.4%} day={-day_loss:+.4%} positions={held} "
            f"fills={state.get('fills', 0)}")

        if now >= FLATTEN_AT:
            if held:
                self.flatten(positions, "race ending")
            self._save_state()
            return
        if drawdown >= DRAWDOWN_LIMIT and time.time() >= state["paused_until"]:
            state["paused_until"] = time.time() + 12 * 3600
            state["peak_equity"] = equity
            self.flatten(positions, f"drawdown {drawdown:.2%}")
            self._save_state()
            return
        if time.time() < state["paused_until"]:
            log("resting after drawdown guard")
            self._save_state()
            return
        if day_loss >= DAILY_LOSS_LIMIT:
            if held:
                self.flatten(positions, f"daily loss {day_loss:.2%}")
            self._save_state()
            return

        weights = self.targets()
        for symbol, (_, _, base_is_usd) in PAIRS.items():
            price = prices.get(symbol)
            if not price:
                continue
            unit = usd_per_base(price, base_is_usd)
            current_usd = positions.get(symbol, 0.0) * unit
            delta_usd = weights[symbol] * equity - current_usd
            if abs(delta_usd) < max(REBALANCE_BAND * equity, MIN_NOTIONAL):
                continue
            last = float(state["last_trade"].get(symbol, 0))
            closing = weights[symbol] == 0.0 and current_usd != 0
            if not closing and time.time() - last < COOLDOWN_SEC:
                continue
            slice_usd = math.copysign(
                min(abs(delta_usd), MAX_SLICE * equity), delta_usd)
            side = "buy" if slice_usd > 0 else "sell"
            self.send_order(symbol, side, abs(slice_usd) / unit)
        self._save_state()


def signal_only() -> int:
    bot = MeridianFx("", "00000000", Path(os.devnull), dry_run=True)
    prices = bot.refresh_history()
    for symbol in PAIRS:
        closes = bot.closes.get(symbol, [])
        log(f"{symbol} closes={len(closes)} last={prices.get(symbol)}")
    bot.targets()
    return 0 if prices else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Meridian FX bot")
    parser.add_argument("--once", action="store_true",
                        help="run a single cycle and exit")
    parser.add_argument("--signal", action="store_true",
                        help="print signals from the public feed; no orders")
    args = parser.parse_args(argv)
    if args.signal:
        return signal_only()
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    poll_sec = max(60, int(os.environ.get("POLL_SEC", "300")))
    bot = MeridianFx(api_key, commit8,
                     Path(os.environ.get("BOT_STATE", "bot-state.json")),
                     dry_run=os.environ.get("DRY_RUN") == "1")
    once = args.once or os.environ.get("ONCE") == "1"
    log(f"meridian-fx starting commit8={commit8} poll={poll_sec}s "
        f"once={once} dry={bot.dry_run}")
    while datetime.now(timezone.utc) < DEADLINE + timedelta(hours=1):
        try:
            bot.cycle()
        except Exception as exc:
            log(f"cycle error: {exc}")
        if once:
            break
        time.sleep(poll_sec)
    log("race window over; bot exiting")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
