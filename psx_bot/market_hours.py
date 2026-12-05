"""PSX trading timetable (Pakistan time), from psx.com.pk 'Trading Hours' (Regular / Ready market).

Mon-Thu:  pre-open 09:15-09:30 · break 09:30-09:32 · OPEN 09:32-15:30 · post-close 15:35-15:50
Friday :  session 1  pre-open 09:00-09:15 · break 09:15-09:17 · OPEN 09:17-12:00
          session 2  pre-open 14:15-14:30 · break 14:30-14:32 · OPEN 14:32-16:30 · post-close 16:35-16:50
Pre-open: limit orders can be entered (matched at the opening price) but NOT changed or cancelled until
the break ends; market orders are not allowed. Public holidays are not in this table - if PSX does not
publish a closing file for a weekday, that day was a holiday.
"""
import datetime as dt

MON_THU = [("pre-open", "09:15", "09:30"), ("break", "09:30", "09:32"), ("open", "09:32", "15:30"),
           ("post-close", "15:35", "15:50")]
FRIDAY = [("pre-open", "09:00", "09:15"), ("break", "09:15", "09:17"), ("open", "09:17", "12:00"),
          ("pre-open", "14:15", "14:30"), ("break", "14:30", "14:32"), ("open", "14:32", "16:30"),
          ("post-close", "16:35", "16:50")]

LABEL = {"pre-open": "Pre-open (orders queue, no cancel)", "break": "Opening match (no new orders)",
         "open": "Market OPEN", "post-close": "Post-close session", "closed": "Market closed",
         "midday": "Friday prayer break", "weekend": "Weekend - closed"}


def _t(s):
    h, m = map(int, s.split(":"))
    return dt.time(h, m)


def schedule(day: dt.date):
    if day.weekday() >= 5:
        return []
    return FRIDAY if day.weekday() == 4 else MON_THU


def session(now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now()
    day, t = now.date(), now.time()
    sched = schedule(day)
    state, ends = None, None
    for name, a, b in sched:
        if _t(a) <= t < _t(b):
            state, ends = name, dt.datetime.combine(day, _t(b))
            break
    if state is None:
        if not sched:
            state = "weekend"
        elif day.weekday() == 4 and _t("12:00") <= t < _t("14:15"):
            state = "midday"
        else:
            state = "closed"
    # next change: next boundary today, else first pre-open of the next weekday
    nxt = None
    for name, a, b in sched:
        start = dt.datetime.combine(day, _t(a))
        if start > now:
            nxt = (name, start)
            break
    if not nxt:
        d = day + dt.timedelta(days=1)
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        first = schedule(d)[0]
        nxt = (first[0], dt.datetime.combine(d, _t(first[1])))
    target = ends if ends else nxt[1]
    secs = int((target - now).total_seconds())
    return {
        "state": state, "label": LABEL[state],
        "is_open": state == "open",
        "orders_allowed": state in ("open", "pre-open"),       # exchange accepts order entry
        "bot_orders_allowed": state == "open",                 # our bot only sends real orders in open trading
        "until": target.isoformat(timespec="minutes"),
        "until_what": ("ends" if ends else f"{LABEL[nxt[0]].split(' (')[0].lower()} starts"),
        "seconds_left": secs,
        "countdown": f"{secs // 3600}h {secs % 3600 // 60}m" if secs >= 3600 else f"{secs // 60}m {secs % 60}s",
        "today": [{"phase": n, "from": a, "to": b} for n, a, b in sched],
        "now": now.isoformat(timespec="seconds"),
    }


def market_open(now=None) -> bool:
    return session(now)["is_open"]
