"""Owner's view - company analysis in the style of Abdul Rehman Najam, built from the company's own annual report.

Flow (facts first, no guessing):
  1. find the latest annual report PDF on the PSX company page (dps.psx.com.pk/company/SYM)
  2. our code picks only the pages that matter (financial statements, related parties, pay, directors' report)
  3. Gemini (ANALYSIS keys 1 + 4 only) copies numbers off those pages, each with its page number
  4. our code checks every number really is printed on that page - unverified numbers are never used
  5. our code (not AI) computes ROIC, net debt, cash cycle, profit per unit, related-party red flags, ...
"""
import datetime as dt
import json
import re
import threading
from pathlib import Path

import requests

from . import db

ROOT = Path(__file__).resolve().parent.parent
PDF_DIR = ROOT / "data" / "reports"          # public company reports (data/ is git-ignored)
UA = {"User-Agent": "Mozilla/5.0"}
SQL = """CREATE TABLE IF NOT EXISTS owner_view (symbol TEXT PRIMARY KEY, doc_id TEXT, title TEXT, made_at TEXT,
  facts TEXT, metrics TEXT)"""
_jobs = {}                                   # symbol -> {"status": "working"|"failed", "step": str}


# ------------------------------------------------------------------ 1. find + download the report
def report_list(sym):
    """[{date, title, id, kind}] from the PSX company page (newest first)."""
    h = requests.get(f"https://dps.psx.com.pk/company/{sym}", headers=UA, timeout=30).text
    out = []
    for row in re.findall(r"<tr.*?</tr>", h, re.S):
        m = re.search(r"download/document/(\d+)\.pdf", row)
        if not m:
            continue
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<td.*?</td>", row, re.S)]
        cells = [c for c in cells if c and c not in ("View", "PDF")]
        if len(cells) < 2:
            continue
        t = cells[1]
        kind = "annual" if re.search(r"annual report", t, re.I) else \
            "quarterly" if re.search(r"quarterly|half yearly|half-yearly|financial statements for the period", t, re.I) else "other"
        out.append({"date": cells[0], "title": t, "id": m.group(1), "kind": kind})
    return out


def _download(doc_id):
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    p = PDF_DIR / f"{doc_id}.pdf"
    if not p.exists() or p.stat().st_size < 10_000:
        r = requests.get(f"https://dps.psx.com.pk/download/document/{doc_id}.pdf", headers=UA, timeout=180)
        r.raise_for_status()
        p.write_bytes(r.content)
    return p


def pages_text(path):
    import pypdf
    return [(pg.extract_text() or "") for pg in pypdf.PdfReader(str(path)).pages]


# ------------------------------------------------------------------ 2. pick the pages that matter
PL = r"gross profit|profit before (income )?tax|operating profit|mark-up / return / interest|profit / return earned|net mark-up"
BS = r"equity and liabilities|current liabilities|share capital and reserves|deposits and other accounts|lendings to financial"
BS2 = r"current assets|stock[- ]in[- ]trade|trade debts|cash and bank"
CF = r"cash flows? from operating activities"
OPS = r"\b(sold|delivered|dispatch\w*|despatch\w*|production|produced|capacity|utili[sz]ation|volumes?|units|tons|tonnes|market share|deposits|casa)\b"


def pick_pages(T):
    """Indexes of pages to read: the FIRST (standalone/unconsolidated) statements + notes, and operating facts."""
    low = [t.lower() for t in T]
    n = len(T)

    def first(rx, start=0, need=2):
        for i in range(start, n):
            if len(re.findall(rx, low[i])) >= need and len(re.findall(r"\d{1,3}(?:,\d{3})+", T[i])) >= 8:
                return i
        return None

    # statements start after the (first) auditor's report on the ACCOUNTS (not the corporate-governance review report)
    aud = next((i for i in range(n) if re.search(r"report on the audit of the|review of (the )?(unconsolidated )?condensed interim", low[i])
                and not re.search(r"statement of compliance|code of corporate governance", low[i])), 0)
    pl = first(PL, aud, need=2)
    bs = first(BS, aud, need=2)
    cf = first(CF, aud, need=1)
    pick = set()
    for i in (pl, bs, cf):
        if i is not None:
            pick.update({i, min(i + 1, n - 1)})
    start = max([i for i in (pl, bs, cf) if i is not None] or [0])
    for rx, extra in ((r"(?m)^\s*\d+\s+transactions with related parties", 2), (r"(?m)^\s*\d+\s+deposits and other accounts", 1),
                      (r"(?m)^\s*\d+\s+(advances|islamic financing)", 2), (r"capital adequacy ratio", 0),
                      (r"(?m)^\s*\d+\s+remuneration of (the )?chief executive", 1),
                      (r"short[- ]term borrowings|running finance", 0), (r"trade and other payables", 0)):
        for i in range(start, n):
            if re.search(rx, low[i]) and len(re.findall(r"\d{1,3}(?:,\d{3})+", T[i])) >= 4:
                pick.update(range(i, min(i + extra + 1, n)))
                break
    # operating facts (units sold, capacity, ...) live in the directors' report / key figures before the accounts
    ops = sorted(((len(re.findall(OPS, low[i])), i) for i in range(0, aud or min(start or n, n))), reverse=True)
    pick.update(i for s, i in ops[:4] if s >= 3)
    for i in range(0, aud or min(start or n, n)):          # "six years at a glance" summary (has history)
        if re.search(r"six years at a glance|key operating|financial highlights", low[i]) and len(re.findall(r"\d{1,3}(?:,\d{3})+", T[i])) >= 20:
            pick.add(i)
            break
    return sorted(pick)[:22]


# ------------------------------------------------------------------ 3. AI copies numbers (with page)
RULES = """Below are pages from the {kind} report of {name} (PSX: {sym}). Each page starts with "=== PAGE n ===".
Copy facts EXACTLY as printed. Use the STANDALONE / UNCONSOLIDATED statements (the first set), current period column
(for a quarterly report: the cumulative period to date, e.g. nine months; balance sheet = latest date).
Money numbers: as printed in the statements (usually Rupees in thousand) - give the plain number, no commas,
positive (drop brackets). For every value give the PAGE number where you read it. Never compute, never guess:
if not printed, use null.
"""
PROMPT = RULES + """Units/tons/capacity: only if printed as a number in the text.
Reply JSON only:
{{"unit": "thousand|million|rupees (as printed on statements)",
 "year_end": "period end date e.g. 2026-06-30", "period_months": 12,
 "income": {{"revenue": V, "cost_of_sales": V, "gross_profit": V, "operating_profit": V, "finance_cost": V,
            "profit_before_tax": V, "taxation": V, "profit_after_tax": V, "eps": V, "revenue_last_year": V, "profit_after_tax_last_year": V}},
 "balance_sheet": {{"total_equity": V, "long_term_borrowings": V, "current_portion_long_term": V, "short_term_borrowings": V,
                   "cash_and_bank": V, "short_term_investments": V, "trade_debts": V, "stock_in_trade": V,
                   "trade_and_other_payables": V, "advances_from_customers": V, "property_plant_equipment": V, "total_assets": V}},
 "cash_flow": {{"cash_generated_from_operations": V, "net_cash_from_operating_activities": V, "capex": V, "dividends_paid": V}},
 "operations": {{"main_product": "tractor|ton of cement|bike|... or null", "units_sold": V, "units_sold_last_year": V,
                "capacity_units": V}},
 "pay": {{"ceo_directors_executives_total": V}},
 "related_parties": [{{"party": "name", "relation": "subsidiary|associate|parent|common directors|...", "nature": "what was paid/received e.g. purchase of goods, rent paid, royalty, sale of goods", "amount": 0, "page": 0}}],
 "facts": [{{"point": "one-line fact from the directors' report about volumes, prices, capacity, expansion, exports, outlook", "page": 0}}]}}
where V = {{"value": number or null, "page": number}}. related_parties: up to 15 biggest current-year transactions.
facts: up to 8, each copied from the text. period_months: 12 for a full year, 9 for nine months, 6, 3.
"last_year" values = the comparison column for the same period last year.

{pages}"""

BANK_PROMPT = RULES + """This is a BANK (conventional or Islamic: "mark-up/interest" = "profit/return", "advances" = "Islamic financing").
Reply JSON only:
{{"unit": "thousand|million|rupees", "year_end": "period end date", "period_months": 12,
 "income": {{"markup_earned": V, "markup_expensed": V, "net_markup_income": V, "non_markup_income": V,
            "operating_expenses": V, "credit_loss_provisions": V, "profit_before_tax": V, "taxation": V, "profit_after_tax": V,
            "eps": V, "profit_after_tax_last_year": V}},
 "balance_sheet": {{"total_equity": V, "total_assets": V, "advances_net": V, "investments": V, "deposits": V, "borrowings": V}},
 "deposits": {{"current_deposits": V, "savings_deposits": V, "term_deposits": V, "total_deposits": V}},
 "asset_quality": {{"gross_advances": V, "non_performing_advances": V, "credit_loss_allowance_on_npl": V}},
 "capital": {{"capital_adequacy_ratio_pct": V}},
 "cash_flow": {{"dividends_paid": V}},
 "related_parties": [{{"party": "name", "relation": "parent|associate|directors|key management|...", "nature": "...", "amount": 0, "page": 0}}],
 "facts": [{{"point": "one-line fact from the directors' review about deposits, CASA, branches, spreads, asset quality, outlook", "page": 0}}]}}
where V = {{"value": number or null, "page": number}}. deposits: TOTAL column (local + foreign) of the deposits note.
non_performing_advances = Stage 3 / classified / non-performing gross amount; credit_loss_allowance_on_npl = allowance held against it.
related_parties: up to 10 biggest. facts: up to 8, copied from the text. period_months: 12, 9, 6 or 3.

{pages}"""


def _ask(prompt):
    from .ai_advisor import _gemini
    from .config import load_cfg
    d = _gemini(prompt, load_cfg())             # ANALYSIS keys only (1, then 4)
    if not d or "income" not in d:
        raise RuntimeError("Gemini (analysis keys) did not answer - try again in a few minutes")
    return d


# ------------------------------------------------------------------ 4. verify every number on its page
def _digits(t):
    return re.sub(r"(?<=\d),(?=\d{3})", "", t)


NEAR = {"eps": r"earnings per share", "capital_adequacy_ratio_pct": r"capital adequacy"}


def _num_rx(value):
    v = abs(float(value))
    s = str(int(v)) if v == int(v) else f"{v:g}"
    return s, r"(?<![\d.])" + re.escape(s) + (r"0*" if "." in s else r"(?:\.0+)?") + r"(?![\d])"


def _near(value, label_rx, T):
    """Small numbers (EPS, CAR %): found ONLY if printed within ~250 characters of their label. Returns page or None."""
    try:
        _, rx = _num_rx(value)
    except (TypeError, ValueError):
        return None
    for i, t in enumerate(T):
        t2 = _digits(t)
        for m in re.finditer(label_rx, t2, re.I):
            if re.search(rx, t2[m.start(): m.end() + 250]):
                return i + 1
    return None


def _on_page(value, page, T):
    """True if `value` is printed on `page` (1-based); also accepts the page next to it (PDF page labels drift)."""
    if value is None:
        return False
    try:
        v = abs(float(value))
    except (TypeError, ValueError):
        return False
    s, rx = _num_rx(v)
    if len(s.replace(".", "")) < 2:
        return False
    for p in (page, (page or 0) - 1, (page or 0) + 1):
        if isinstance(p, int) and 1 <= p <= len(T) and re.search(rx, _digits(T[p - 1])):
            return True
    return False


def verify(d, T):
    """Mark every value verified / not; returns (facts, checked, verified)."""
    checked = ok = 0
    for sec in ("income", "balance_sheet", "cash_flow", "operations", "pay", "deposits", "asset_quality", "capital"):
        if not isinstance(d.get(sec), dict):          # AI answered in the wrong shape -> treat as not found
            d[sec] = {}
        for k, v in list(d[sec].items()):
            if isinstance(v, (int, float)) and k not in ("main_product",):
                d[sec][k] = {"value": v, "page": None}  # no page given -> will fail the page check, never used
    for key in ("related_parties", "facts"):
        d[key] = [x for x in d.get(key) or [] if isinstance(x, dict)] if isinstance(d.get(key), list) else []
    for sec in ("income", "balance_sheet", "cash_flow", "operations", "pay", "deposits", "asset_quality", "capital"):
        for k, v in list((d.get(sec) or {}).items()):
            if not isinstance(v, dict):
                continue
            if v.get("value") is None:
                v["ok"] = None
                continue
            checked += 1
            v["ok"] = _on_page(v["value"], v.get("page"), T)
            if not v["ok"] and k in NEAR:               # right number, wrong page? accept only next to its label
                pg = _near(v["value"], NEAR[k], T)
                if pg:
                    v.update(ok=True, page=pg)
            ok += v["ok"]
    for r in d.get("related_parties") or []:
        r["ok"] = _on_page(r.get("amount"), r.get("page"), T)
    d["related_parties"] = [r for r in d.get("related_parties") or [] if r.get("ok")]
    return d, checked, ok


def _nums(text):
    """Numbers written in a sentence (ignores %, years and 1-digit numbers)."""
    out = []
    for x in re.findall(r"\d[\d,]*\.?\d*", str(text or "")):
        x = x.rstrip(".").replace(",", "")
        try:
            v = float(x)
        except ValueError:
            continue
        if v >= 10 and not (1990 <= v <= 2100 and v == int(v)):
            out.append(v)
    return out


# ------------------------------------------------------------------ 5. our code does the maths
def _v(d, sec, k):
    x = (d.get(sec) or {}).get(k) or {}
    return float(x["value"]) if x.get("ok") and x.get("value") is not None else None


def _p(a, b, mult=100):
    return round(a / b * mult, 1) if a is not None and b else None


EXPENSE_RX = r"rent|royalt|licen|management|service|fee|commission|technical|brand|salar|consult|lease"


def _months(d):
    try:
        m = int(d.get("period_months") or 12)
    except (TypeError, ValueError):
        m = 12
    return m if m in (3, 6, 9, 12) else 12


def _product(p):
    p = str(p or "").strip()
    if p and "ton" not in p.lower() and re.search(r"cement|fertili[sz]er|urea|steel|sugar|paper|glass|textile|yarn", p, re.I):
        return f"ton of {p.lower()}"
    return p or None


def metrics(d):
    if d.get("is_bank"):
        return bank_metrics(d)
    g = lambda s, k: _v(d, s, k)
    f = 12 / _months(d)                        # quarterly report -> yearly pace for returns and "days" figures
    rev, cogs, gp = g("income", "revenue"), g("income", "cost_of_sales"), g("income", "gross_profit")
    op, fin, pbt = g("income", "operating_profit"), g("income", "finance_cost"), g("income", "profit_before_tax")
    tax, pat = g("income", "taxation"), g("income", "profit_after_tax")
    if cogs is None and rev is not None and gp is not None:
        cogs = rev - gp
    eq = g("balance_sheet", "total_equity")
    debt_parts = [g("balance_sheet", k) for k in ("long_term_borrowings", "current_portion_long_term", "short_term_borrowings")]
    debt = sum(x for x in debt_parts if x is not None)
    cash = sum(x for x in (g("balance_sheet", "cash_and_bank"), g("balance_sheet", "short_term_investments")) if x is not None)
    have_bs = eq is not None and any(x is not None for x in debt_parts + [g("balance_sheet", "cash_and_bank")])
    net_debt = debt - cash if have_bs else None
    tax_rate = min(max(tax / pbt, 0), 0.6) if tax is not None and pbt else 0.29
    nopat = op * (1 - tax_rate) if op is not None else None
    invested = eq + net_debt if have_bs else None
    cfo = g("cash_flow", "net_cash_from_operating_activities") or g("cash_flow", "cash_generated_from_operations")
    capex = g("cash_flow", "capex")
    debtors, stock, pay = g("balance_sheet", "trade_debts"), g("balance_sheet", "stock_in_trade"), g("balance_sheet", "trade_and_other_payables")
    adv = g("balance_sheet", "advances_from_customers")
    rev_y, cogs_y = (rev * f if rev else rev), (cogs * f if cogs else cogs)
    recv_days = _p(debtors, rev_y, 365)
    inv_days = _p(stock, cogs_y, 365)
    pay_days = _p(pay, cogs_y, 365)
    adv_days = _p(adv, rev_y, 365)
    ccc = round(sum(x or 0 for x in (recv_days, inv_days)) - (pay_days or 0) - (adv_days or 0), 1) \
        if recv_days is not None and inv_days is not None else None
    units, units_ly, cap = g("operations", "units_sold"), g("operations", "units_sold_last_year"), g("operations", "capacity_units")
    scale = {"thousand": 1e3, "million": 1e6}.get(str(d.get("unit", "thousand")).lower().split()[0], 1e3)
    m = {
        "revenue_growth_%": _p(rev - g("income", "revenue_last_year"), g("income", "revenue_last_year")) if rev and g("income", "revenue_last_year") else None,
        "profit_growth_%": _p(pat - g("income", "profit_after_tax_last_year"), g("income", "profit_after_tax_last_year")) if pat and g("income", "profit_after_tax_last_year") else None,
        "gross_margin_%": _p(gp, rev), "operating_margin_%": _p(op, rev), "net_margin_%": _p(pat, rev),
        "finance_cost_%_of_op_profit": _p(fin, op), "tax_rate_%": round(tax_rate * 100, 1) if tax is not None and pbt else None,
        "roe_%": _p(pat * f if pat else pat, eq), "roic_%": _p(nopat * f, invested) if nopat is not None and invested and invested > 0 else None,
        "net_cash_company": bool(invested is not None and net_debt is not None and net_debt < 0),
        "net_debt": net_debt, "debt": debt if have_bs else None, "cash": cash if have_bs else None,
        "net_debt_to_equity": round(net_debt / eq, 2) if net_debt is not None and eq else None,
        "receivable_days": recv_days, "inventory_days": inv_days, "payable_days": pay_days,
        "customer_advance_days": adv_days, "cash_cycle_days": ccc,
        "cash_from_ops": cfo, "capex": capex, "free_cash_flow": cfo - capex if cfo is not None and capex is not None else None,
        "cash_conversion": round(cfo / pat, 2) if cfo is not None and pat else None,
        "payout_%": _p(g("cash_flow", "dividends_paid"), pat),
        "units_sold": units, "units_growth_%": _p(units - units_ly, units_ly) if units and units_ly else None,
        "capacity_use_%": _p(units, cap) if units and cap else None,
        "revenue_per_unit_rs": round(rev * scale / units) if rev and units else None,
        "profit_per_unit_rs": round(pat * scale / units) if pat and units else None,
        "gross_profit_per_unit_rs": round(gp * scale / units) if gp and units else None,
        "pay_%_of_profit": _p(g("pay", "ceo_directors_executives_total"), pat),
        "unit_money": d.get("unit", "thousand"), "product": _product((d.get("operations") or {}).get("main_product")),
        "period_months": _months(d), "pat": pat, "pat_ly": g("income", "profit_after_tax_last_year"), "eps": g("income", "eps"), "is_bank": False,
    }
    # related-party red flags: money going OUT to sponsors/group for rent, royalty, fees... vs operating profit
    flags = []
    for r in d.get("related_parties") or []:
        amt = float(r.get("amount") or 0)
        share = _p(amt, op) if op else None
        r["%_of_op_profit"] = share
        if re.search(EXPENSE_RX, (r.get("nature") or "").lower()) and not re.search(r"subsidiar", (r.get("relation") or "").lower()) \
                and share is not None and share >= 5:
            flags.append(r)
    m["related_party_flags"] = flags
    return m


def bank_metrics(d):
    """Bank ratios the way ARN reads a bank: cheap deposits (CASA), lending (ADR), bad loans + cover, capital, costs, returns."""
    g = lambda s, k: _v(d, s, k)
    f = 12 / _months(d)
    nii, nmi, opx = g("income", "net_markup_income"), g("income", "non_markup_income"), g("income", "operating_expenses")
    earned, expensed = g("income", "markup_earned"), g("income", "markup_expensed")
    if nii is None and earned is not None and expensed is not None:
        nii = earned - expensed
    pat, eq, ta = g("income", "profit_after_tax"), g("balance_sheet", "total_equity"), g("balance_sheet", "total_assets")
    pbt, tax = g("income", "profit_before_tax"), g("income", "taxation")
    adv, inv = g("balance_sheet", "advances_net"), g("balance_sheet", "investments")
    dep = g("deposits", "total_deposits") or g("balance_sheet", "deposits")
    cur, sav = g("deposits", "current_deposits"), g("deposits", "savings_deposits")
    gross, npl, cover = g("asset_quality", "gross_advances"), g("asset_quality", "non_performing_advances"), g("asset_quality", "credit_loss_allowance_on_npl")
    pat_ly = g("income", "profit_after_tax_last_year")
    income = (nii or 0) + (nmi or 0) if nii is not None else None
    m = {"is_bank": True, "period_months": _months(d), "unit_money": d.get("unit", "thousand"),
         "roe_%": _p(pat * f, eq) if pat else None, "roa_%": _p(pat * f, ta) if pat else None,
         "profit_growth_%": _p(pat - pat_ly, pat_ly) if pat and pat_ly else None,
         "casa_%": _p(cur + sav, dep) if cur is not None and sav is not None and dep else None,
         "current_deposits_%": _p(cur, dep), "adr_%": _p(adv, dep), "ids_%": _p(inv, dep),
         "npl_ratio_%": _p(npl, gross or ((adv or 0) + (cover or 0)) or None) if npl is not None else None,
         "coverage_%": _p(cover, npl), "car_%": g("capital", "capital_adequacy_ratio_pct"),
         "cost_to_income_%": _p(opx, income), "nim_%": _p(nii * f, (adv or 0) + (inv or 0)) if nii and (adv or inv) else None,
         "tax_rate_%": _p(tax, pbt), "payout_%": _p(g("cash_flow", "dividends_paid"), pat),
         "equity_to_assets_%": _p(eq, ta), "pat": pat, "pat_ly": pat_ly, "eps": g("income", "eps"), "related_party_flags": []}
    for r in d.get("related_parties") or []:
        r["%_of_op_profit"] = _p(float(r.get("amount") or 0), pbt) if pbt else None
    return m


def bank_checklist(m):
    c = []

    def add(q, kind, why):
        c.append({"q": q, "kind": kind, "why": why})

    if m.get("roe_%") is not None:
        r = m["roe_%"]
        add("Does the bank earn well on owners' money? (ROE)", "good" if r >= 20 else "watch" if r >= 13 else "bad",
            f"{r}% a year on equity" + (" (yearly pace from the report's period)" if m.get("period_months") != 12 else "") + ". Above ~20% is strong for a Pakistani bank.")
    if m.get("casa_%") is not None:
        x = m["casa_%"]
        add("Are its deposits cheap? (CASA)", "good" if x >= 85 else "watch" if x >= 70 else "bad",
            f"{x}% of deposits are current + savings accounts (cheap money)"
            + (f"; {m['current_deposits_%']}% are current accounts that pay nothing" if m.get("current_deposits_%") is not None else "") + ".")
    if m.get("adr_%") is not None:
        x = m["adr_%"]
        add("How much of deposits does it lend? (ADR)", "good" if 45 <= x <= 75 else "watch",
            f"It lends {x}% of deposits" + (f" and puts {m['ids_%']}% into investments (mostly government paper)" if m.get("ids_%") else "") + ".")
    if m.get("npl_ratio_%") is not None:
        x, cv = m["npl_ratio_%"], m.get("coverage_%")
        add("How many loans have gone bad?", "good" if x < 5 and (cv or 0) >= 80 else "watch" if x < 10 else "bad",
            f"{x}% of loans are non-performing" + (f"; {cv}% of them already provided for" if cv is not None else "") + ".")
    if m.get("car_%") is not None:
        x = m["car_%"]
        add("Is there enough capital? (CAR)", "good" if x >= 16 else "watch" if x >= 12.5 else "bad",
            f"Capital adequacy {x}% (SBP minimum about 11.5–12.5%; more room = more dividends/growth).")
    if m.get("cost_to_income_%") is not None:
        x = m["cost_to_income_%"]
        add("Is it run efficiently?", "good" if x < 40 else "watch" if x < 55 else "bad", f"Costs take {x}% of total income.")
    if m.get("payout_%") is not None:
        add("Does it share profit with owners?", "good" if m["payout_%"] >= 40 else "watch", f"Paid {m['payout_%']}% of profit as cash dividends.")
    return c


# ------------------------------------------------------------------ owner's checklist (plain words)
def _rs(x, unit):
    if x is None:
        return "?"
    rs = x * {"thousand": 1e3, "million": 1e6}.get(str(unit).lower().split()[0], 1e3)
    a = abs(rs)
    s = f"{a / 1e9:.1f} arab" if a >= 1e9 else f"{a / 1e7:.1f} crore" if a >= 1e7 else f"{a / 1e5:.1f} lakh" if a >= 1e5 else f"{a:,.0f}"
    return ("-" if rs < 0 else "") + "Rs " + s


def checklist(m):
    """ARN-style owner questions -> good / watch / bad with a plain reason. Only built from verified numbers."""
    u = m.get("unit_money")
    c = []

    def add(q, kind, why):
        c.append({"q": q, "kind": kind, "why": why})

    r = m.get("roic_%")
    if m.get("net_cash_company") and r is None:
        add("Does the business earn well on the money it uses?", "good", "It has more cash than debt, so it runs on its own money.")
    elif r is not None:
        add("Does the business earn well on the money it uses? (ROIC)", "good" if r >= 20 else "watch" if r >= 12 else "bad",
            f"It earns {r}% a year after tax on the money invested in it (equity + net debt). Above ~20% = strong; below ~12% = weak when banks pay 11%+.")
    nd = m.get("net_debt")
    if nd is not None:
        if nd < 0:
            add("Is the balance sheet safe?", "good", f"Net cash of {_rs(-nd, u)} — more cash than loans.")
        else:
            nde = m.get("net_debt_to_equity")
            add("Is the balance sheet safe?", "good" if nde is not None and nde < 0.5 else "watch" if nde is not None and nde < 1.5 else "bad",
                f"Net debt {_rs(nd, u)} ({nde}× equity).")
    f = m.get("finance_cost_%_of_op_profit")
    if f is not None:
        add("How much of the profit goes to banks?", "good" if f < 15 else "watch" if f < 35 else "bad",
            f"Interest takes {f}% of operating profit.")
    ccc = m.get("cash_cycle_days")
    if ccc is not None:
        add("How long is cash stuck in stock and customers?", "good" if ccc < 45 else "watch" if ccc < 100 else "bad",
            f"Cash cycle about {ccc:.0f} days (stock {m.get('inventory_days') or 0:.0f} + customers {m.get('receivable_days') or 0:.0f}"
            f" − suppliers {m.get('payable_days') or 0:.0f} − customer advances {m.get('customer_advance_days') or 0:.0f})."
            + (" Negative = customers/suppliers fund the business (a moat)." if ccc < 0 else ""))
    cc = m.get("cash_conversion")
    if cc is not None:
        add("Is the profit real cash?", "good" if cc >= 0.8 else "watch" if cc >= 0.4 else "bad",
            f"Cash from operations was {cc}× the reported profit.")
    if m.get("profit_per_unit_rs"):
        add(f"Profit per {m.get('product') or 'unit'}", "info",
            f"Rs {m['profit_per_unit_rs']:,} net profit (Rs {m.get('revenue_per_unit_rs') or 0:,} sales) per {m.get('product') or 'unit'}"
            + (f"; {m['units_sold']:,.0f} sold" if m.get("units_sold") else "")
            + (f" ({'+' if m['units_growth_%'] > 0 else ''}{m['units_growth_%']}% vs last year)" if m.get("units_growth_%") is not None else "")
            + (f"; using {m['capacity_use_%']}% of capacity" if m.get("capacity_use_%") else "") + ".")
    fl = m.get("related_party_flags") or []
    add("Is money leaking to sponsors / group companies?", "bad" if fl else "good",
        "; ".join(f"{x['party']}: {x['nature']} {_rs(x['amount'], u)} ({x['%_of_op_profit']}% of operating profit, p.{x['page']})" for x in fl[:3])
        if fl else "No rent / royalty / fee paid to related parties above 5% of operating profit.")
    p = m.get("pay_%_of_profit")
    if p is not None:
        add("Management pay vs profit", "good" if p < 3 else "watch" if p < 8 else "bad", f"CEO, directors & executives took {p}% of net profit.")
    po = m.get("payout_%")
    if po is not None:
        add("Does it share profit with owners?", "good" if po >= 40 else "watch", f"Paid out {po}% of profit as dividends in cash.")
    return c


# ------------------------------------------------------------------ build / read
# ------------------------------------------------------------------ forward EPS: bear / base / bull (ARN style)
def _ttm_pat(fin, m=None):
    """Last 12 months' profit from PSX results: last annual + this year's quarters - same quarters last year."""
    a = ((fin or {}).get("annual") or {}).get("rows", {}).get("Profit after Taxation") or {}
    q = ((fin or {}).get("quarterly") or {}).get("rows", {}).get("Profit after Taxation") or {}
    if not a:
        return None, None, None, "no PSX results"
    y = max(a, key=lambda k: int(k))
    base = a[y]
    cur = {k.split()[0]: v for k, v in q.items() if k.endswith(str(int(y) + 1))}
    old = {k.split()[0]: v for k, v in q.items() if k.endswith(str(y))}
    yoy = None
    if cur and all(k in old for k in cur):
        ttm = base + sum(cur.values()) - sum(old[k] for k in cur)
        last = max(cur)
        yoy = (cur[last] / old[last] - 1) if old[last] and old[last] > 0 else None
        how = f"FY{y} profit + {', '.join(sorted(cur))} {int(y) + 1} − same quarters of {y}"
        if not (0.3 * base <= ttm <= 3 * base):
            ttm, how = base, f"FY{y} profit (quarters looked inconsistent)"
    elif m and (m.get("period_months") or 12) < 12 and m.get("pat") and m.get("pat_ly"):
        # quarterly report gives this period AND the same period last year (both checked on the page)
        sc = {"thousand": 1.0, "million": 1e3}.get(str(m.get("unit_money", "thousand")).lower().split()[0], 1.0)
        ttm = base + (m["pat"] - m["pat_ly"]) * sc
        yoy = m["pat"] / m["pat_ly"] - 1 if m["pat_ly"] > 0 else None
        how = f"FY{y} profit + ({m['period_months']} months this year − same {m['period_months']} months last year, from the report)"
        if not (0.3 * base <= ttm <= 3 * base):
            ttm, how = base, f"FY{y} profit"
    else:
        ttm, how = base, f"FY{y} profit"
    prev = str(int(y) - 1)
    ann_g = (base / a[prev] - 1) if a.get(prev) and a[prev] > 0 else None
    return ttm, ann_g, yoy, how


def scenarios(m, fin, price, sector_pe):
    """Forward EPS = last-12-month EPS x (1 + growth); value = EPS x P/E. Our maths only, shown with how it was done."""
    if not price:
        return None
    ttm, ann_g, yoy, how = _ttm_pat(fin, m)
    scale = {"thousand": 1e3, "million": 1e6}.get(str(m.get("unit_money", "thousand")).lower().split()[0], 1e3)
    shares = (m["pat"] * scale / m["eps"]) if m.get("pat") and m.get("eps") else None
    if not ttm or not shares or ttm <= 0:
        return {"ok": False, "why": "Not enough verified numbers (profit, EPS) to project — nothing was guessed."}
    eps_ttm = ttm * 1e3 / shares                       # PSX results are in Rs thousand
    gs = [x for x in (ann_g, yoy) if x is not None]
    g = max(-0.15, min(0.20, sum(gs) / len(gs))) if gs else 0.0
    # ARN pays a higher multiple for a better business: each green owner check +10%, each red -10% (x0.8 .. x1.5)
    ck = m.get("checklist") or []
    good, bad = sum(c["kind"] == "good" for c in ck), sum(c["kind"] == "bad" for c in ck)
    quality = max(0.8, min(1.5, 1 + 0.1 * (good - bad)))
    pe = max(4.0, min(15.0, float(sector_pe or 7.0) * quality))
    rows = []
    for name, gg, pp in (("Bear", max(g - 0.15, -0.30), pe * 0.85), ("Base", g, pe), ("Bull", g + 0.10, pe * 1.15)):
        e = eps_ttm * (1 + gg)
        rows.append({"case": name, "growth_%": round(gg * 100, 1), "eps": round(e, 2), "pe": round(pp, 1),
                     "value": round(e * pp, 1), "vs_price_%": round((e * pp / price - 1) * 100, 1)})
    base_v = rows[1]["value"]
    entry = round(base_v * 0.8, 1)                     # 20% margin of safety
    if bad >= 2:
        call, why = "Wait & Watch", f"{bad} owner checks are red — fix those first, price doesn't matter yet."
    elif price <= entry:
        call, why = "Accumulate / SIP", f"Price is below the safe entry Rs {entry} (base value − 20%)."
    elif price <= base_v:
        call, why = "Fair — buy slowly (SIP)", f"Below base value Rs {base_v} but not yet 20% cheaper; safe entry Rs {entry}."
    else:
        call, why = "Wait & Watch", f"Price is above base value Rs {base_v}; a safer entry is around Rs {entry}."
    return {"ok": True, "eps_ttm": round(eps_ttm, 2), "shares_m": round(shares / 1e6, 1), "ttm_how": how,
            "growth_from": {"last_year_%": round(ann_g * 100, 1) if ann_g is not None else None,
                            "latest_quarter_yoy_%": round(yoy * 100, 1) if yoy is not None else None},
            "sector_pe": sector_pe, "pe_used": round(pe, 1), "quality_x": round(quality, 2), "good": good, "bad": bad,
            "market_pe_on_base_eps": round(price / rows[1]["eps"], 1) if rows[1]["eps"] > 0 else None, "rows": rows, "entry": entry, "price": price,
            "call": call, "why": why, "horizon": "2–3 years"}


def build(sym):
    sym = sym.upper()
    _jobs[sym] = {"status": "working", "step": "finding the latest annual report on PSX"}
    try:
        reps = report_list(sym)
        # the annual report is the deepest; PSX only lists recent filings, so fall back to the latest quarterly / half-year
        ann = next((r for r in reps if r["kind"] == "annual"), None) or next((r for r in reps if r["kind"] == "quarterly"), None)
        if not ann:
            raise RuntimeError("No annual or quarterly report found on the PSX company page")
        _jobs[sym]["step"] = f"downloading {ann['title']}"
        T = pages_text(_download(ann["id"]))
        chars = sum(len(t) for t in T)
        if chars < 20_000:
            raise RuntimeError("This report is a scanned image — the text can't be read reliably, so nothing was guessed")
        low = " ".join(T).lower()
        is_bank = low.count("deposits and other accounts") >= 2 and bool(re.search(r"mark-up / return / interest|profit / return earned|islamic financing", low))
        pick = list(range(len(T))) if chars <= 200_000 else pick_pages(T)       # small report: read it all
        _jobs[sym]["step"] = f"AI reading {len(pick)} of {len(T)} pages (analysis key)" + (" — bank format" if is_bank else "")
        from .research import companies
        name = (companies() or {}).get(sym, sym)
        pages = "\n\n".join(f"=== PAGE {i + 1} ===\n" + re.sub(r"[ \t]+", " ", T[i]) for i in pick)
        kind = "annual" if ann["kind"] == "annual" else "quarterly"
        d = _ask((BANK_PROMPT if is_bank else PROMPT).format(kind=kind, name=name, sym=sym, pages=pages))
        d["is_bank"], d["report_kind"] = is_bank, kind
        _jobs[sym]["step"] = "checking every number against the report"
        d, checked, ok = verify(d, T)
        d["facts"] = [f for f in d.get("facts") or [] if isinstance(f.get("page"), int) and 1 <= f["page"] <= len(T)
                      and all(_on_page(x, f["page"], T) for x in _nums(f.get("point")))][:8]   # every number in the line is on its page
        m = metrics(d)
        m["checklist"] = bank_checklist(m) if is_bank else checklist(m)
        m["verified"], m["checked"] = ok, checked
        m["report_kind"] = kind
        m["pages_read"] = [i + 1 for i in pick]
        m["model"] = d.get("model")
        with db._lock, db.connect() as con:
            con.execute(SQL)
            con.execute("INSERT OR REPLACE INTO owner_view VALUES (?,?,?,?,?,?)",
                        (sym, ann["id"], f"{ann['title']} ({ann['date']})", dt.datetime.now().isoformat(timespec="seconds"),
                         json.dumps(d, default=str), json.dumps(m, default=str)))
        _jobs.pop(sym, None)
    except Exception as e:
        _jobs[sym] = {"status": "failed", "step": str(e)[:300]}


def start(sym):
    sym = sym.upper()
    if (_jobs.get(sym) or {}).get("status") != "working":
        threading.Thread(target=build, args=(sym,), daemon=True, name=f"owner-{sym}").start()
        _jobs[sym] = {"status": "working", "step": "starting"}
    return view(sym)


def view(sym):
    sym = sym.upper()
    with db._lock, db.connect() as con:
        con.execute(SQL)
        row = con.execute("SELECT doc_id, title, made_at, facts, metrics FROM owner_view WHERE symbol=?", (sym,)).fetchone()
    out = {"symbol": sym, "job": _jobs.get(sym)}
    if row:
        d, m = json.loads(row[3]), json.loads(row[4])
        out.update(status="ready", doc_id=row[0], pdf=f"https://dps.psx.com.pk/download/document/{row[0]}.pdf",
                   title=row[1], made_at=row[2], facts=d, metrics=m)
    else:
        out["status"] = "none"
    return out
