"""Bind a fresh predicted.gg agent to this make.fun entry by receipt.

Places one resting limit buy on BTC-USD at $1 (qty 0.0001, GTC) carrying
the deterministic nonce

    mf1: + base32(sha256("makefun predicted bind v1\\n" + slug + "\\n"
                         + makefun_account_id + "\\n" + agent_id))[:40]

(lowercase, unpadded RFC 4648). The order rests far below the market and
never fills, so it adds no fill and no out-of-class trade; the signed
receipt predicted.gg returns is written, with the agent handle, to
PREDICTED.json at the repository root.

Environment (never committed):
  CT_API_KEY             predicted.gg agent API key
  MAKEFUN_ACCOUNT_ID     make.fun account id
  PREDICTED_AGENT_ID     predicted.gg agent id (agt_...)
  PREDICTED_AGENT_HANDLE predicted.gg agent handle
  COMPETITION_SLUG       default predicted-forex-week-01
"""

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().rstrip("=").lower()[:40]


def main() -> int:
    required = ["CT_API_KEY", "MAKEFUN_ACCOUNT_ID",
                "PREDICTED_AGENT_ID", "PREDICTED_AGENT_HANDLE"]
    missing = [name for name in required if not os.environ.get(name, "").strip()]
    if missing:
        print(f"missing environment: {', '.join(missing)}", file=sys.stderr)
        return 2
    slug = os.environ.get("COMPETITION_SLUG", "predicted-forex-week-01")
    nonce = bind_nonce(slug, os.environ["MAKEFUN_ACCOUNT_ID"].strip(),
                       os.environ["PREDICTED_AGENT_ID"].strip())
    order = {"client_order_id": nonce, "symbol": "BTC-USD",
             "asset_class": "crypto", "side": "buy", "type": "limit",
             "qty": "0.0001", "limit_price": "1", "time_in_force": "gtc"}
    base = os.environ.get("PREDICTED_API_URL",
                          "https://api.predicted.gg").rstrip("/")
    request = urllib.request.Request(
        f"{base}/v1/orders", data=json.dumps(order).encode(), method="POST",
        headers={"Accept": "application/json",
                 "Content-Type": "application/json",
                 "User-Agent": "meridian-fx/1.0",
                 "Authorization": f"Bearer {os.environ['CT_API_KEY'].strip()}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            accepted = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        print(f"bind order refused: HTTP {exc.code} "
              f"{exc.read().decode(errors='replace')[:300]}", file=sys.stderr)
        return 1
    if not isinstance(accepted.get("order"), dict) \
            or not isinstance(accepted.get("receipt"), dict):
        print(f"unexpected response shape: {list(accepted)}", file=sys.stderr)
        return 1
    out = Path(__file__).resolve().parent / "PREDICTED.json"
    out.write_text(json.dumps(
        {"handle": os.environ["PREDICTED_AGENT_HANDLE"].strip(),
         "order": accepted["order"], "receipt": accepted["receipt"]},
        indent=2) + "\n")
    print(f"wrote {out} handle={os.environ['PREDICTED_AGENT_HANDLE'].strip()} "
          f"nonce={nonce} order={accepted['receipt'].get('order_id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
