"""PSX trading costs (estimates) - used by the Trade Cast bot before a BUY and by the model's scores.

Defaults are typical online-broker rates; set your exact AKD rates in settings (costs: ...) from your contract note.
  commission      : % of value, but at least Rs X per share (PSX brokers charge the higher of the two)
  sales tax       : Sindh sales tax on the commission (15%)
  CVT             : capital value tax on purchases (0.02% of value)
  fees            : CDC + NCCPL + SECP levies, roughly 0.01% of value
  min per order   : small orders pay a minimum - calibrated from the real PAKRI buy (4 shares, Rs 68 -> Rs 70 cash)
  CGT             : tax on PROFIT when you sell (15%) - not part of the cash needed to buy
"""
DEFAULTS = {"commission_pct": 0.15, "commission_min_per_share": 0.03, "sales_tax_pct": 15.0,
            "cvt_pct": 0.02, "fees_pct": 0.01, "min_charges_per_order": 2.0, "cgt_pct": 15.0}


def rates(cfg=None):
    if cfg is None:
        from .config import load_cfg
        cfg = load_cfg()
    return {**DEFAULTS, **(cfg.get("costs") or {})}


def order_costs(side, qty, price, cfg=None):
    """Cash breakdown for one order. BUY total = value + all charges; SELL net = value - charges (before CGT)."""
    r = rates(cfg)
    value = qty * price
    commission = max(value * r["commission_pct"] / 100, qty * r["commission_min_per_share"])
    tax = commission * r["sales_tax_pct"] / 100
    cvt = value * r["cvt_pct"] / 100 if side.upper() == "BUY" else 0.0
    fees = value * r["fees_pct"] / 100
    charges = max(commission + tax + cvt + fees, r["min_charges_per_order"])
    total = value + charges if side.upper() == "BUY" else value - charges
    return {"value": round(value, 2), "commission": round(commission, 2), "sales_tax": round(tax, 2), "cvt": round(cvt, 2),
            "fees": round(fees, 2), "charges": round(charges, 2), "total": round(total, 2),
            "charges_pct": round(charges / value * 100, 3) if value else 0}


def round_trip_pct(price, qty=100, cfg=None):
    """Cost of buying then selling, as % of value - what a trade must earn just to break even (before CGT)."""
    b, s = order_costs("BUY", qty, price, cfg), order_costs("SELL", qty, price, cfg)
    return round((b["charges"] + s["charges"]) / b["value"] * 100, 3) if b["value"] else 0
