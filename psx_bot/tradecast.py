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


def prepare_order(side, symbol, qty, price, send=False, jab=None):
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
    jab = jab or start_bridge()

    for h, _ in _order_windows(jab):  # close any half-filled order windows first
        ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
    time.sleep(1)

    attach(jab, "akdtrade.com")
    menu = next(n for n in ContextTree(jab)
                if n.context_info.role == "menu item" and n.context_info.name == side.title())
    acts = menu.get_actions()
    menu.do_action(acts[0]) if acts else menu.click()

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

    # 2. Volume and limit price
    jab.set_text_contents(_field_under(info, "Volume").context, str(int(qty)))
    jab.set_text_contents(_field_under(info, "Price").context, f"{float(price):.2f}")
    time.sleep(0.5)
    info = [(n, n.context_info) for n in ContextTree(jab)]
    got_qty = _text(_field_under(info, "Volume")).strip()
    got_px = _text(_field_under(info, "Price")).strip()
    summary = f"{side} {qty} {symbol} @ {price} | window: '{title}' | fields: volume={got_qty} price={got_px}"

    if not send:
        return True, "TEST MODE - filled, NOT sent (no PIN, Send not clicked). " + summary

    # 3. Live: PIN + Send Order
    load_env()
    pin = os.getenv("AKD_PIN")
    if not pin:
        return False, "AKD_PIN not set in .env - order not sent. " + summary
    jab.set_text_contents(_field_under(info, "PIN").context, pin)
    btn = next(n for n, ci in info if ci.role == "push button" and ci.name == "Send Order")
    btn.click()
    time.sleep(2)
    info = [(n, n.context_info) for n in ContextTree(jab)] if _order_windows(jab) else []
    return True, f"SENT. {summary} | status: {_status(info) or 'window closed'}"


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
