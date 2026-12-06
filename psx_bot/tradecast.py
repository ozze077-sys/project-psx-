"""Connect to the AKD Trade Cast desktop app (Java) through the Java Access Bridge.

    python -m psx_bot.tradecast start            open Trade Cast if needed, wait, auto-login
    python -m psx_bot.tradecast login            log in (login window must be open)
    python -m psx_bot.tradecast windows          list Java windows the bridge can see
    python -m psx_bot.tradecast dump [title]     save a window's controls to tradecast_tree.txt
"""
import ctypes
import os
import queue
import sys
import threading
from ctypes import byref, wintypes

JAB_DLL = r"C:\Program Files\Java\jre1.8.0_491\bin\WindowsAccessBridge-64.dll"
MAIN_TITLE = "Trade Cast"
LOG = print          # bots replace this with their timestamped activity log


def start_bridge():
    """Start the Access Bridge with a Windows message pump in a background thread."""
    os.environ.setdefault("RC_JAVA_ACCESS_BRIDGE_DLL", JAB_DLL)
    from JABWrapper.jab_wrapper import JavaAccessBridgeWrapper

    pipe = queue.Queue()

    def pump():
        try:
            jab = JavaAccessBridgeWrapper()
            pipe.put(jab)
            msg = byref(wintypes.MSG())
            user32 = ctypes.windll.user32
            while user32.GetMessageW(msg, 0, 0, 0) > 0:
                user32.TranslateMessage(msg)
                user32.DispatchMessageW(msg)
        except Exception as e:  # surface init errors to the caller
            pipe.put(e)

    threading.Thread(target=pump, daemon=True).start()
    jab = pipe.get(timeout=30)
    if isinstance(jab, Exception):
        raise jab
    return jab


def java_windows(jab):
    return [(w.pid, w.hwnd, w.title) for w in jab.get_windows()]


def _switch_hwnd(jab, hwnd):
    from ctypes import c_long
    from JABWrapper.jab_types import JavaObject
    jab._context_callbacks.clear()
    jab._hwnd = wintypes.HWND(hwnd)
    jab._vmID = c_long()
    jab.context = JavaObject()
    jab._wab.getAccessibleContextFromHWND(jab._hwnd, byref(jab._vmID), byref(jab.context))
    if not jab._vmID or not jab.context:
        raise RuntimeError(f"Could not attach to window {hwnd}")


def attach(jab, title_part=MAIN_TITLE, tries=10):
    import time
    for _ in range(tries):  # the bridge needs a moment to discover Java windows
        for pid, hwnd, title in java_windows(jab):
            if title_part.lower() in (title or "").lower():
                _switch_hwnd(jab, hwnd)  # by handle: titles like "Buy (X Ltd)" break the library's regex
                return title
        time.sleep(1)
    raise RuntimeError(
        f"No Java window with '{title_part}' in its title. Java windows seen: {java_windows(jab)}. "
        "If Trade Cast is open, close and reopen it so it picks up the Access Bridge setting."
    )


def _text(node):
    """Visible text of a text field / label (password fields are never read)."""
    ci = node.context_info
    if "password" in (ci.role or "").lower():
        return "<hidden>"
    try:
        t = getattr(node, "text", None)
        return (getattr(t, "items", None) and t.items.sentence) or ""
    except Exception:
        return ""


def dump(title_part=MAIN_TITLE, out="tradecast_tree.txt", max_depth=None):
    from JABWrapper.context_tree import ContextTree

    jab = start_bridge()
    title = attach(jab, title_part)
    tree = ContextTree(jab, max_depth=max_depth)
    with open(out, "w", encoding="utf-8") as f:
        for node in tree:
            ci = node.context_info
            depth = getattr(node, "ancestry", 0)
            f.write(f"{'  ' * depth}role={ci.role} | name={ci.name!r} | desc={ci.description!r} | "
                    f"states={ci.states} | x={ci.x} y={ci.y} w={ci.width} h={ci.height} | "
                    f"text={_text(node)!r}\n")
    print(f"Attached to '{title}'. Control tree written to {out}")
    return out


def _nodes(tree):
    return [n for n in tree]


LAUNCHER = os.path.expandvars(r"%USERPROFILE%\OneDrive\Desktop\launch.jnlp")
JAVAWS = r"C:\Program Files (x86)\Java\jre1.8.0_491\bin\javaws.exe"


def wait_for_window(jab, title_part, timeout=60):
    import time
    end = time.time() + timeout
    while time.time() < end:
        if any(title_part.lower() in (t or "").lower() for _, _, t in java_windows(jab)):
            return True
        time.sleep(2)
    return False


def start():
    """Open Trade Cast (if not already open), wait for its window, then log in."""
    import subprocess
    jab = start_bridge()
    tasks = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
    running = "jp2launcher.exe" in tasks or "javaws.exe" in tasks  # app, or its launcher still loading
    # The bridge needs a few seconds to discover windows - never launch a 2nd copy
    # (Trade Cast allows only one; a second launch closes the first).
    if running:
        if not wait_for_window(jab, MAIN_TITLE, timeout=180):
            print("Trade Cast is running but its window is not visible to the bridge - restart Trade Cast.")
            return False
    else:
        print("Starting Trade Cast...")
        subprocess.Popen([JAVAWS, LAUNCHER])
        if not wait_for_window(jab, MAIN_TITLE, timeout=180):
            print("Trade Cast did not open within 3 minutes.")
            return False
    return login(jab)


def login(jab=None):
    """Log in to the Trade Cast login window using AKD_USERNAME / AKD_PASSWORD.

    AKD asks for only some password characters (e.g. 3rd, 4th, 7th, 8th) in 12 one-letter boxes;
    the boxes it wants are the *enabled* ones. We fill only those, from left to right.
    """
    import time
    from JABWrapper.context_tree import ContextTree
    from .secrets import load_env

    load_env()
    user, pwd = os.getenv("AKD_USERNAME"), os.getenv("AKD_PASSWORD")
    if not (user and pwd):
        raise RuntimeError("AKD_USERNAME / AKD_PASSWORD not set (put them in .env/.env and save the file)")

    jab = jab or start_bridge()
    # Wait until the bridge can really see a Trade Cast window (it may still be loading, or
    # it may have closed itself - then fail fast instead of hanging).
    if not wait_for_window(jab, MAIN_TITLE, timeout=60):
        raise RuntimeError("Trade Cast window not found - is it open? (run: python -m psx_bot.tradecast start)")
    attach(jab, MAIN_TITLE)
    nodes = _nodes(ContextTree(jab))
    info = [(n, n.context_info) for n in nodes]

    if not any(ci.role == "push button" and ci.name == "Login" for _, ci in info):
        print("No login screen found - Trade Cast is probably already logged in.")
        return True

    user_box = next(n for n, ci in info if ci.role == "text" and "editable" in ci.states)
    boxes = sorted([(ci.x, n, ci) for n, ci in info if ci.role == "password text"], key=lambda t: t[0])
    wanted = [i for i, (_, _, ci) in enumerate(boxes) if "enabled" in ci.states.split(",")]
    if not wanted or max(wanted) >= len(pwd):
        raise RuntimeError(f"Unexpected password boxes (asked positions {[i + 1 for i in wanted]})")
    print(f"AKD is asking for password characters {', '.join(str(i + 1) for i in wanted)}")

    user_box.insert_text(user)
    for i in wanted:
        boxes[i][1].insert_text(pwd[i])
        time.sleep(0.1)
    next(n for n, ci in info if ci.role == "push button" and ci.name == "Login").click()

    for _ in range(60):  # wait up to ~60s for the main window
        time.sleep(1)
        titles = [t for _, _, t in java_windows(jab)]
        if any("akdtrade.com" in (t or "").lower() for t in titles):
            print("Logged in to Trade Cast.")
            return True
    print("Login clicked, but the main window did not appear - check Trade Cast for an error message.")
    return False


# ------------------------------------------------------------------ reading tables (read-only)
def _cell(jab, table_ctx, r, c):
    try:
        cell = jab.get_accessible_table_cell_info(table_ctx, r, c)
        return (jab.get_context_info(cell.accessibleContext).name or "").strip()
    except Exception:
        return ""


def read_table(jab, node, max_rows=300):
    """Return (headers, rows) for a Swing table node."""
    ti = jab.get_accessible_table_info(node.context)
    headers = []
    try:
        hi = jab.get_accessible_table_column_header(node.context)
        headers = [_cell(jab, hi.accessibleTable, 0, c) for c in range(hi.columnCount)]
    except Exception:
        pass
    rows = [[_cell(jab, ti.accessibleTable, r, c) for c in range(ti.columnCount)]
            for r in range(min(ti.rowCount, max_rows))]
    return headers, rows


def read_all_tables(title_part="akdtrade.com"):
    from JABWrapper.context_tree import ContextTree
    jab = start_bridge()
    attach(jab, title_part)
    out = []
    for n in ContextTree(jab):
        if n.context_info.role == "table":
            try:
                h, rows = read_table(jab, n)
                out.append({"headers": h, "rows": rows, "visible": n.context_info.x >= 0})
            except Exception as e:
                out.append({"error": str(e)})
    return out


# ------------------------------------------------------------------ order window
VK_RETURN, VK_TAB = 0x0D, 0x09


def _press(vk):
    u = ctypes.windll.user32
    u.keybd_event(vk, 0, 0, 0)
    u.keybd_event(vk, 0, 2, 0)


def _bring_to_front(hwnd):
    """Make the order window the active window (works around Windows' focus-stealing lock)."""
    import time
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.ShowWindow(hwnd, 9)                                  # SW_RESTORE
    fg = u.GetForegroundWindow()
    fg_thread = u.GetWindowThreadProcessId(fg, None)
    me = k.GetCurrentThreadId()
    target_thread = u.GetWindowThreadProcessId(hwnd, None)
    u.AttachThreadInput(me, fg_thread, True)
    u.AttachThreadInput(target_thread, fg_thread, True)
    try:
        u.keybd_event(0x12, 0, 0, 0); u.keybd_event(0x12, 0, 2, 0)   # ALT tap
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        u.SetActiveWindow(hwnd)
    finally:
        u.AttachThreadInput(target_thread, fg_thread, False)
        u.AttachThreadInput(me, fg_thread, False)
    time.sleep(0.5)
    return _owned_by(u.GetForegroundWindow(), hwnd)


class NotInFront(RuntimeError):
    pass


def _owned_by(fg, hwnd):
    """True if fg is the order window or a popup owned by it (e.g. its scrip drop-down)."""
    u = ctypes.windll.user32
    w = fg
    for _ in range(5):
        if not w:
            return False
        if w == hwnd:
            return True
        w = u.GetWindow(w, 4)  # GW_OWNER
    return False


def _describe(h):
    u = ctypes.windll.user32
    t, c = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(h, t, 256); u.GetClassNameW(h, c, 256)
    pid = wintypes.DWORD(); u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return f"hwnd={h} title='{t.value}' class='{c.value}' pid={pid.value}"


def _guard(hwnd):
    """Refuse to send any real key/mouse input unless the Trade Cast order window is in front.
    If it slipped behind, try (up to 3 times) to bring it back first."""
    import time
    u = ctypes.windll.user32
    for _ in range(3):
        if hwnd is not None and _owned_by(u.GetForegroundWindow(), hwnd):
            return
        _bring_to_front(hwnd)
        time.sleep(0.3)
    raise NotInFront(f"Order window is not in front (front: {_describe(u.GetForegroundWindow())}) "
                     f"- stopped before sending any keys/clicks")


def _click_node(node, hwnd, double=False):
    """Real mouse click in the middle of a control (screen coordinates come from the bridge)."""
    import time
    _guard(hwnd)
    ci = node.context_info
    u = ctypes.windll.user32
    x, y = ci.x + ci.width // 2, ci.y + ci.height // 2
    u.SetCursorPos(x, y)
    for _ in range(2 if double else 1):
        u.mouse_event(0x0002, 0, 0, 0, 0)  # left down
        u.mouse_event(0x0004, 0, 0, 0, 0)  # left up
        time.sleep(0.08)
    time.sleep(0.3)


def _type_keys(text, hwnd, select_all=False):
    import time
    u = ctypes.windll.user32
    _guard(hwnd)
    if select_all:  # Ctrl+A then Delete
        u.keybd_event(0x11, 0, 0, 0); u.keybd_event(0x41, 0, 0, 0)
        u.keybd_event(0x41, 0, 2, 0); u.keybd_event(0x11, 0, 2, 0)
        _press(0x2E)
    for ch in text:
        _guard(hwnd)
        vk = u.VkKeyScanW(ord(ch)) & 0xFF
        shift = (u.VkKeyScanW(ord(ch)) >> 8) & 1
        if shift: u.keybd_event(0x10, 0, 0, 0)
        _press(vk)
        if shift: u.keybd_event(0x10, 0, 2, 0)
        time.sleep(0.05)


def _field_under(info, label):
    """Editable field directly below a column label (e.g. 'Volume', 'Scrip', 'Price', 'PIN')."""
    lab = next((ci for _, ci in info if ci.role == "label" and ci.name == label and ci.x >= 0), None)
    if not lab:
        raise RuntimeError(f"Label '{label}' not found in order window")
    for n, ci in info:
        if ci.role in ("text", "password text") and "editable" in ci.states \
                and abs(ci.x - lab.x) <= 8 and 0 < ci.y - lab.y <= 40:
            return n
    raise RuntimeError(f"No input field under '{label}'")


def _order_windows(jab):
    return [(h, t) for _, h, t in java_windows(jab) if t.startswith(("Buy (", "Sell ("))]


def _status(info):
    """The message line in the order window, e.g. 'Please enter Volume.'"""
    msgs = [ci.name for _, ci in info if ci.role == "label" and ci.width >= 300 and ci.name and ci.x >= 0]
    return msgs[0] if msgs else ""


def _spin_value(jab, info, label):
    """The REAL value held by the spinner under `label` (AccessibleValue), not the displayed text."""
    lab = next((ci for _, ci in info if ci.role == "label" and ci.name == label and ci.x >= 0), None)
    for n, ci in info:
        if lab and ci.role == "spinbox" and abs(ci.x - lab.x) <= 8 and 0 < ci.y - lab.y <= 40:
            try:
                return str(jab.get_current_accessible_value_from_context(n.context)).strip()
            except Exception:
                return None
    return None


def order_log(since_hhmmss=None, jab=None):
    """Trade Cast's own message log lines (order queued / filled / rejected), newest last."""
    from JABWrapper.context_tree import ContextTree
    jab = jab or start_bridge()
    attach(jab, "akdtrade.com")
    best = []
    for n in ContextTree(jab):
        if n.context_info.role != "table":
            continue
        try:
            _, rows = read_table(jab, n, max_rows=500)
        except Exception:
            continue
        lines = [r[0] for r in rows if r and str(r[0]).startswith("PKT")]
        if len(lines) > len(best):
            best = lines
    if since_hhmmss:
        best = [l for l in best if l[4:12] >= since_hhmmss]
    return best


def verify_order(symbol, qty, side, since_hhmmss, jab=None, wait_s=20):
    """Read Trade Cast's log to see what really happened to the order we just sent."""
    import time
    want = f"{int(qty):02d} {symbol.upper()}"
    verb = "Bought" if side.upper() == "BUY" else "Sold"
    seen = []
    for _ in range(max(1, wait_s // 4)):
        seen = [l for l in order_log(since_hhmmss, jab) if symbol.upper() in l.upper()]
        if any(verb in l and want in l for l in seen):
            return "FILLED", seen
        if any(k in l.lower() for l in seen for k in ("reject", "error", "insufficient", "invalid")):
            return "REJECTED", seen
        if any("Queued" in l and want in l for l in seen):
            status = "QUEUED"
        time.sleep(4)
    if any("Queued" in l and want in l for l in seen):
        return "QUEUED (waiting for a seller/buyer at your price)", seen
    if any(symbol.upper() in l and f" {symbol.upper()} " in l and want not in l for l in seen):
        return "WRONG QUANTITY - check Trade Cast now", seen
    return "NOT CONFIRMED - no matching line in Trade Cast's log", seen


def _select_watch_row(jab, symbol):
    """Select `symbol`'s row in the visible watch table (Access Bridge selection, no mouse/keys)."""
    from JABWrapper.context_tree import ContextTree
    for n in ContextTree(jab):
        ci = n.context_info
        if ci.role != "table" or ci.x < 0:      # visible tables only
            continue
        try:
            hd, rows = read_table(jab, n, max_rows=400)
        except Exception:
            continue
        if "Scrip" not in hd:
            continue
        col = hd.index("Scrip")
        for r, row in enumerate(rows):
            if len(row) > col and row[col].strip().upper() == symbol.upper():
                ti = jab.get_accessible_table_info(n.context)
                jab.clear_accessible_selection_from_context(n.context)
                jab.add_accessible_selection_from_context(n.context, r * ti.columnCount + col)
                return True
    return False


# ------------------------------------------------------------------ fast, long-lived session
class TradeCastSession:
    """Maps the Trade Cast main window ONCE (skipping the thousands of table cells) and remembers the
    controls the bot needs: menu items, watch tables, the message log. A full ContextTree walk takes
    ~40 s (8,500 nodes); this index takes ~5 s once, then every action is well under a second."""

    SKIP = {"table", "list", "tree", "text", "label", "push button", "separator", "icon", "check box", "radio button"}

    def __init__(self, jab=None):
        import threading
        self.jab = jab or start_bridge()
        self.lock = threading.RLock()
        self.title = attach(self.jab, "akdtrade.com")
        self.reindex()

    def reindex(self):
        import time
        t = time.time()
        jab, nodes = self.jab, []

        def walk(ctx, limit=5000):
            info = jab.get_context_info(ctx)
            nodes.append((ctx, info))
            if info.role in self.SKIP or len(nodes) > limit:
                return
            for i in range(info.childrenCount):
                try:
                    walk(jab.get_child_context(ctx, i))
                except Exception:
                    pass

        walk(jab.context)
        self.menu = {i.name: c for c, i in nodes if i.role == "menu item" and i.name}
        self.watch, self.msg = [], None
        best = -1
        for c, i in nodes:
            if i.role != "table":
                continue
            try:
                ti = jab.get_accessible_table_info(c)
            except Exception:
                continue
            if ti.columnCount == 1 and ti.rowCount > best:
                self.msg, best = c, ti.rowCount
            elif ti.columnCount > 5:
                try:
                    hi = jab.get_accessible_table_column_header(c)
                    heads = [_cell(jab, hi.accessibleTable, 0, k) for k in range(hi.columnCount)]
                except Exception:
                    heads = []
                if "Scrip" in heads:
                    self.watch.append((c, heads.index("Scrip"), i.x >= 0))
        self.indexed_in = round(time.time() - t, 2)
        return self

    def _node(self, ctx):
        from JABWrapper.context_tree import ContextNode
        return ContextNode(self.jab, ctx, self.lock, parse_children=False)

    def open_menu(self, name):
        n = self._node(self.menu[name])
        acts = n.get_actions()
        n.do_action(acts[0]) if acts else n.click()

    def select_symbol(self, symbol):
        """Find the stock in a watch table by reading ONLY the Scrip column, then select that row."""
        jab = self.jab
        for ctx, col, visible in sorted(self.watch, key=lambda w: not w[2]):   # visible tables first
            ti = jab.get_accessible_table_info(ctx)
            for r in range(min(ti.rowCount, 400)):
                if _cell(jab, ti.accessibleTable, r, col).strip().upper() == symbol.upper():
                    jab.clear_accessible_selection_from_context(ctx)
                    jab.add_accessible_selection_from_context(ctx, r * ti.columnCount + col)
                    return True
        return False

    def live_prices(self):
        """Live prices straight from Trade Cast's watch tables (its real-time feed), by symbol."""
        jab, out = self.jab, {}
        want = ["Scrip", "Last Price", "Change", "%Change", "Total Volume", "L trd Time", "Buy", "Sell", "Market"]

        def num(x):
            try:
                return float(str(x).replace(",", ""))
            except (ValueError, TypeError):
                return None
        for ctx, _, _ in self.watch:
            try:
                hi = jab.get_accessible_table_column_header(ctx)
                heads = [_cell(jab, hi.accessibleTable, 0, k) for k in range(hi.columnCount)]
                ti = jab.get_accessible_table_info(ctx)
            except Exception:
                continue
            cols = {h: heads.index(h) for h in want if h in heads}
            if "Scrip" not in cols or "Last Price" not in cols:
                continue
            for r in range(min(ti.rowCount, 300)):
                row = {h: _cell(jab, ti.accessibleTable, r, c).strip() for h, c in cols.items()}
                sym = row.get("Scrip", "").upper()
                if not sym or sym in out or row.get("Market", "REG") not in ("REG", ""):
                    continue
                price = num(row.get("Last Price"))
                if price:
                    out[sym] = {"price": price, "change": num(row.get("Change")), "pct": num(row.get("%Change")),
                                "volume": num(row.get("Total Volume")), "bid": num(row.get("Buy")),
                                "ask": num(row.get("Sell")), "ltt": row.get("L trd Time")}
        return out

    def log_tail(self, n=15, since_hhmmss=None):
        """Last n lines of Trade Cast's message log (order queued / filled / rejected...)."""
        if self.msg is None:
            return []
        ti = self.jab.get_accessible_table_info(self.msg)
        lines = [_cell(self.jab, ti.accessibleTable, r, 0) for r in range(max(0, ti.rowCount - n), ti.rowCount)]
        lines = [l for l in lines if l.startswith("PKT")]
        return [l for l in lines if not since_hhmmss or l[4:12] >= since_hhmmss]

    def verify(self, symbol, qty, side, since_hhmmss, wait_s=25):
        """Poll the log tail until Trade Cast reports what happened to our order."""
        import time
        want, verb = f"{int(qty):02d} {symbol.upper()}", ("Bought" if side.upper() == "BUY" else "Sold")
        seen, end = [], time.time() + wait_s
        while time.time() < end:
            seen = [l for l in self.log_tail(25, since_hhmmss) if symbol.upper() in l.upper()]
            if any(verb in l and want in l for l in seen):
                return "FILLED", seen
            if any(k in l.lower() for l in seen for k in ("reject", "error", "insufficient", "invalid")):
                return "REJECTED", seen
            time.sleep(1.5)
        if any("Queued" in l and want in l for l in seen):
            return "QUEUED (waiting for a seller/buyer at your price)", seen
        if seen:
            return "CHECK TRADE CAST - order lines found but quantity does not match", seen
        return "NOT CONFIRMED - nothing in Trade Cast's log", seen


def classify_order_lines(lines, symbol, qty, side):
    """What Trade Cast's log says about one order: FILLED / REJECTED / QUEUED / NOT CONFIRMED."""
    sym = symbol.upper()
    want, verb = f"{int(qty):02d} {sym}", ("Bought" if side.upper() == "BUY" else "Sold")
    mine = [l for l in lines if sym in l.upper()]
    if any(verb in l and want in l for l in mine):
        return "FILLED", mine
    if any(k in l.lower() for l in mine for k in ("reject", "error", "insufficient", "invalid")):
        return "REJECTED", mine
    if any("Queued" in l and want in l for l in mine):
        return "QUEUED", mine
    return "NOT CONFIRMED", mine


ACCOUNT_FIELDS = ["Buying Power", "Sell Limit", "Holding", "Pending Buy", "Pending Sell"]


def _num(x):
    try:
        return float(str(x).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def account_numbers(info):
    """Read Buying Power / Sell Limit / Holding / Pending Buy / Pending Sell shown in the Buy/Sell window."""
    out = {}
    for label in ACCOUNT_FIELDS:
        try:
            out[label] = _num(_text(_field_under(info, label)))
        except Exception:
            out[label] = None
    return out


def account_check(side, symbol, qty, price, acct):
    """Return a reason to block the order, or None if Trade Cast's own numbers allow it."""
    from .costs import order_costs
    if side == "SELL":
        can = acct.get("Sell Limit")
        if can is None and acct.get("Holding") is not None:
            can = acct["Holding"] - (acct.get("Pending Sell") or 0)
        if can is None:
            return f"could not read how many {symbol} shares you can sell - blocked to be safe"
        if qty > can:
            return (f"you can sell only {can:g} {symbol} right now (holding {acct.get('Holding')}, pending sell "
                    f"{acct.get('Pending Sell')}) but the order is for {qty} - blocked")
    else:
        bp = acct.get("Buying Power")
        need = order_costs("BUY", qty, price)
        if bp is None:
            return "could not read Buying Power - blocked to be safe"
        if need["total"] > bp:
            return (f"not enough money: this buy needs about Rs {need['total']:,.2f} (shares Rs {need['value']:,.2f} + "
                    f"charges Rs {need['charges']:,.2f}) but Buying Power is Rs {bp:,.2f} - blocked")
    return None


def prepare_order(side, symbol, qty, price, send=False, jab=None, session=None):
    """Open Trade Cast's Buy/Sell window and fill scrip, volume and limit price.

    send=False (test mode): leaves the filled window open for you to look at - PIN is NOT entered
    and 'Send Order' is NOT clicked. send=True also types AKD_PIN and clicks 'Send Order'.
    Returns (ok, message).
    """
    import time
    from JABWrapper.context_tree import ContextTree
    from .secrets import load_env

    side = side.upper()
    assert side in ("BUY", "SELL")
    session = session or TradeCastSession(jab)
    jab = session.jab

    for h, _ in _order_windows(jab):  # close any half-filled order windows first
        ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
    time.sleep(0.5)

    attach(jab, "akdtrade.com")
    # Select the stock's row in a watch table first: the Buy/Sell window opens on the selected
    # stock, so no typing into the order window is needed (typing there is unreliable).
    selected = session.select_symbol(symbol)
    LOG(f"selected {symbol} in the watch list" if selected else f"{symbol} not found in any watch list")
    if not selected:
        return False, f"{symbol} is not in any Trade Cast watch list - add it to a watch first. Nothing sent."
    LOG(f"opening Order -> {side.title()} window")
    session.open_menu(side.title())

    win = None
    for _ in range(15):
        time.sleep(1)
        w = _order_windows(jab)
        if w:
            win = w[0]
            break
    if not win:
        return False, "Order window did not open"
    hwnd, title0 = win
    LOG(f"order window opened: {title0}")
    _switch_hwnd(jab, hwnd)
    info = [(n, n.context_info) for n in ContextTree(jab)]

    # 1. Scrip - type it, press Enter so Trade Cast loads that company, verify by the window title
    scrip = _field_under(info, "Scrip")
    current = (_text(scrip) or "").strip().upper()
    if current != symbol.upper():
        # Trade Cast only loads a scrip on real key presses, so type it like a person would.
        if not _bring_to_front(hwnd):
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
            return False, ("Could not bring the order window to the front (front: "
                           f"{_describe(ctypes.windll.user32.GetForegroundWindow())}) - nothing sent")
        try:
            _click_node(scrip, hwnd)
            _type_keys(symbol.upper(), hwnd, select_all=True)
            _guard(hwnd)
            _press(VK_RETURN)
        except NotInFront as e:
            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
            return False, f"{e}. Window closed, nothing sent."
        time.sleep(2)
    title = next((t for h, t in _order_windows(jab) if h == hwnd), title0)
    info = [(n, n.context_info) for n in ContextTree(jab)]
    scrip_now = (_text(_field_under(info, "Scrip")) or "").strip()
    if scrip_now.upper() != symbol.upper():
        return False, f"Scrip field shows '{scrip_now}', expected {symbol} - not continuing"
    # Strict check: the window title must now name this company (e.g. 'Buy (Pakistan Petroleum Ltd)')
    from .data import company_name
    name = company_name(symbol)
    first = (name or "").split()[0].lower() if name else ""
    if current != symbol.upper() and (title == title0 or (first and first not in title.lower())):
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return False, (f"Trade Cast did not load {symbol} (window still says '{title}', "
                       f"expected '{name}') - window closed, nothing sent")

    # 2. Volume and limit price. Setting the text alone does NOT change what Trade Cast sends (01-Dec bug):
    #    the value must be COMMITTED (notify-field-accept = pressing Enter), and we verify the spinner's
    #    real model value through AccessibleValue - not the displayed text.
    def _commit(node):
        if "notify-field-accept" in (node.get_actions() or []):
            node.do_action("notify-field-accept")

    vol_txt, px_txt = _field_under(info, "Volume"), _field_under(info, "Price")
    jab.set_text_contents(vol_txt.context, str(int(qty))); _commit(vol_txt)
    jab.set_text_contents(px_txt.context, f"{float(price):.2f}"); _commit(px_txt)
    time.sleep(0.6)
    info = [(n, n.context_info) for n in ContextTree(jab)]
    got_qty = _spin_value(jab, info, "Volume")
    got_px = _text(_field_under(info, "Price")).strip()
    summary = f"{side} {qty} {symbol} @ {price} | window: '{title}' | real volume={got_qty} price={got_px}"
    LOG(f"filled form: real volume={got_qty}, price={got_px}")

    # 2b. Account checks from Trade Cast's OWN numbers in this window (Planner suggestions approved by the master):
    #     SELL -> 'Sell Limit' (shares you can sell now: owned, settled, not already pending) must cover the qty.
    #     BUY  -> 'Buying Power' must cover value + commission + sales tax + CVT + fees.
    acct = account_numbers(info)
    LOG("account in order window: " + ", ".join(f"{k}={v}" for k, v in acct.items()))
    block = account_check(side, symbol, qty, price, acct)
    if block:
        LOG(block)
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return False, ("TEST MODE - " if not send else "NOT SENT - ") + block + " | " + summary
    from .costs import order_costs
    c = order_costs(side, qty, price)
    summary += f" | est. charges Rs {c['charges']:,.2f} -> {'total' if side == 'BUY' else 'net'} Rs {c['total']:,.2f}"

    if not send:
        return True, "TEST MODE - filled, checks passed, NOT sent (no PIN, Send not clicked). " + summary

    # 3. Live: final checks on the REAL values (spinner model, window title), then PIN + Send Order.
    #    (01-Dec: the old check read the displayed text and passed, but Trade Cast sent volume 1.)
    def _f(x):
        try:
            return float(str(x).replace(",", ""))
        except ValueError:
            return None
    title_now = next((t for h, t in _order_windows(jab) if h == hwnd), "")
    problems = []
    if _f(got_qty) != float(int(qty)):
        problems.append(f"volume shows {got_qty!r}")
    if _f(got_px) is None or abs(_f(got_px) - float(price)) > 0.001:
        problems.append(f"price shows {got_px!r}")
    if not title_now.upper().startswith(side.upper() + " ("):
        problems.append(f"window is {title_now!r}")
    name_first = ((company_name(symbol) or "").split() or [""])[0].lower()
    if name_first and name_first not in title_now.lower():
        problems.append(f"window does not name {company_name(symbol)!r}")
    if problems:
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        return False, "NOT SENT - final check failed: " + "; ".join(problems)

    load_env()
    pin = os.getenv("AKD_PIN")
    if not pin:
        return False, "AKD_PIN not set - order not sent. " + summary
    LOG("all checks passed - entering PIN")
    jab.set_text_contents(_field_under(info, "PIN").context, pin)
    before = {h for _, h, _ in java_windows(jab)}
    import datetime as _dt
    sent_at = _dt.datetime.now().strftime("%H:%M:%S")
    LOG(f"clicking Send Order at {sent_at}")
    btn = next(n for n, ci in info if ci.role == "push button" and ci.name == "Send Order")
    acts = btn.get_actions()
    btn.do_action(acts[0]) if acts else btn.click()
    time.sleep(2.5)

    # A confirmation dialog may appear: confirm ONLY if it is about this exact order.
    notes = []
    for _, h, t in java_windows(jab):
        if h in before or not t or "akdtrade.com" in t:
            continue
        _switch_hwnd(jab, h)
        dn = [(n, n.context_info) for n in ContextTree(jab)]
        msg = " ".join(ci.name for _, ci in dn if ci.name and ci.role in ("label", "text", "option pane")).strip()
        notes.append(f"{t}: {msg[:200]}")
        m = msg.upper()
        if symbol.upper() in m and side.upper() in m and str(int(qty)) in m:
            yes = next((n for n, ci in dn if ci.role == "push button" and (ci.name or "").strip().lower() in ("yes", "ok", "confirm")), None)
            if yes:
                a = yes.get_actions(); yes.do_action(a[0]) if a else yes.click()
                notes.append("confirmed")
                time.sleep(2)
    _switch_hwnd(jab, hwnd) if any(h == hwnd for h, _ in _order_windows(jab)) else None
    info = [(n, n.context_info) for n in ContextTree(jab)] if _order_windows(jab) else []
    # Never claim success without Trade Cast's own log confirming it.
    attach(jab, "akdtrade.com")
    LOG("reading Trade Cast's own log for the result...")
    result, lines = session.verify(symbol, qty, side, sent_at)
    LOG(f"Trade Cast says: {result}")
    for h, _ in _order_windows(jab):
        ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
    return result.startswith(("FILLED", "QUEUED")), (
        f"{result}. {summary}" + (f" | dialogs: {' / '.join(notes)}" if notes else "")
        + " | Trade Cast log: " + " || ".join(lines[-6:] or ["(no lines yet)"]))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    if cmd == "dump":
        dump(sys.argv[2] if len(sys.argv) > 2 else MAIN_TITLE)
    elif cmd == "windows":
        print(java_windows(start_bridge()))
    elif cmd == "login":
        login()
    elif cmd == "start":
        start()
