"""Turn the technical reasons of the morning brief into simple words."""
import re

# (pattern, plain text template, tone)  tone: + good, - bad, 0 neutral/info
RULES = [
    (r"^Uptrend", "Price has been rising for the last few weeks", "+"),
    (r"^Downtrend", "Price has been falling for the last few weeks", "-"),
    (r"^Fresh golden cross", "Price has just turned from falling to rising", "+"),
    (r"^Fresh death cross", "Price has just turned from rising to falling", "-"),
    (r"^RSI (\d+) oversold", "Price dropped a lot recently - it may be cheap now", "+"),
    (r"^RSI (\d+) overbought", "Bought heavily in recent days - price may be stretched for now", "-"),
    (r"^MACD bullish", "Price is picking up speed upwards", "+"),
    (r"^MACD bearish", "Price is losing speed", "-"),
    (r"^Cheap P/E ([\d.]+)", r"Share is cheap compared with the company's profits (P/E \1)", "+"),
    (r"^Expensive P/E ([\d.]+)", r"Share is expensive compared with the company's profits (P/E \1)", "-"),
    (r"^Strong sector: (.+?) #\d+/\d+", r"Its sector (\1) is one of the strongest right now", "+"),
    (r"^Weak sector: (.+?) #\d+/\d+", r"Its sector (\1) is one of the weakest right now", "-"),
    (r"^News helps sector: (.+)", r"Good news for its sector: \1", "+"),
    (r"^News hurts sector: (.+)", r"Bad news for its sector: \1", "-"),
    (r"^News on stock: (.+)", r"In the news: \1", "0"),
    (r"^POSITIVE announcement (\S+): (.+)", r"Good company news (\1): \2", "+"),
    (r"^NEGATIVE announcement (\S+): (.+)", r"Worrying company news (\1): \2", "-"),
    (r"^INSIDER announcement (\S+): (.+)", r"Directors / big owners filed a share-dealing notice (\1): \2", "0"),
    (r"^EVENT announcement (\S+): (.+)", r"Company event coming up or just held (\1): \2", "0"),
    (r"^STOP-LOSS hit", "It has fallen to your stop-loss level - sell to limit the loss", "-"),
    (r"^TAKE-PROFIT hit", "It has reached your profit target - consider taking the profit", "+"),
    (r"^\(already held\)", "You already own this share", "0"),
    (r"^Would be BUY, but market is risky", "Looks good, but the whole market is risky today - better to wait", "0"),
    (r"^BUY-quality, but only the top (\d+)", r"Good, but only the \1 best picks are bought each day - kept on watch", "0"),
]


def translate(reason: str):
    for pat, text, tone in RULES:
        m = re.search(pat, reason)
        if m:
            return m.expand(text) if "\\" in text else text, tone
    return reason, "0"


def explain(entry: dict) -> dict:
    """Adds 'plain_summary' and 'plain_reasons' [(text, tone)] to a brief plan entry."""
    items = [translate(r) for r in entry.get("reasons", [])]
    good = [t for t, tone in items if tone == "+"]
    bad = [t for t, tone in items if tone == "-"]
    a = entry.get("action")
    low = lambda s: s[0].lower() + s[1:] if s else s
    if a == "BUY":
        s = "Buy - mostly good signs: " + "; ".join(low(x) for x in good[:3]) + "."
        if entry.get("limit_price"):
            s += (f" Plan: buy at Rs {entry['limit_price']} or lower. If it falls to Rs {entry.get('stop_loss')}, "
                  f"sell to stop the loss. Aim to sell at Rs {entry.get('take_profit')}.")
    elif a == "SELL":
        s = "Consider selling - mostly bad signs: " + "; ".join(low(x) for x in bad[:3]) + "."
    elif a == "AVOID":
        s = "Stay away for now - mostly bad signs: " + "; ".join(low(x) for x in bad[:3]) + "."
    else:
        raw = " ".join(entry.get("reasons", []))
        if "BUY-quality" in raw:
            s = "Good signs - strong enough to buy, but only the 3 best picks are bought each day, so it is on the watch list."
        elif "Would be BUY" in raw:
            s = "Good signs - but the whole market looks risky today, so better to wait."
        elif good and bad:
            s = f"Wait - mixed signs ({len(good)} good, {len(bad)} bad)."
        elif good:
            s = "Wait - some good signs, but not strong enough to buy yet."
        elif bad:
            s = "Wait - some weak signs; not a buy."
        else:
            s = "Wait - nothing special happening."
    entry["plain_summary"] = s
    entry["plain_reasons"] = items
    return entry
