"""
School Fee Sender — Desktop Launcher
Shows a splash screen while Flask starts, then opens the app as a full-screen
desktop window (no browser chrome).  Double-click launcher.pyw to run.
"""
import sys
import os
import threading
import time
import socket
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).parent.resolve()
os.chdir(str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR))

PORT      = 5000
URL       = f'http://127.0.0.1:{PORT}'
APP_TITLE = 'School Fee Sender'


# ── Utilities ────────────────────────────────────────────────────────────────

def _port_open():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(('127.0.0.1', PORT)) == 0


def _show_error(msg):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, APP_TITLE, 0x10)
    except Exception:
        pass


# ── Flask server ─────────────────────────────────────────────────────────────

def _start_flask():
    import logging
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    from dashboard.app import app
    app.run(debug=False, host='127.0.0.1', port=PORT, use_reloader=False)


# ── Browser window ───────────────────────────────────────────────────────────

def _find_browser():
    candidates = [
        Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'))
            / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe',
        Path(os.environ.get('ProgramFiles', r'C:\Program Files'))
            / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe',
        Path(os.environ.get('ProgramFiles', r'C:\Program Files'))
            / 'Google' / 'Chrome' / 'Application' / 'chrome.exe',
        Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'))
            / 'Google' / 'Chrome' / 'Application' / 'chrome.exe',
        Path(os.environ.get('LOCALAPPDATA', ''))
            / 'Google' / 'Chrome' / 'Application' / 'chrome.exe',
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def _open_app_window(browser_exe):
    profile_dir = BASE_DIR / '.app_profile'
    profile_dir.mkdir(exist_ok=True)
    icon_path = BASE_DIR / 'dashboard' / 'static' / 'app_icon.ico'
    cmd = [
        browser_exe,
        f'--app={URL}',
        f'--user-data-dir={profile_dir}',
        '--start-maximized',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-extensions',
    ]
    if icon_path.exists():
        cmd.append(f'--app-icon={icon_path}')
    return subprocess.Popen(cmd)


# ── Splash screen ─────────────────────────────────────────────────────────────

def _make_splash_bg(w, h):
    """Dark-navy vertical gradient with a soft blue radial glow at the top."""
    from PIL import Image, ImageDraw, ImageFilter

    # Vertical gradient: #1a3457 → #0a1929
    top_c = (26, 52, 87)
    bot_c = (10, 25, 41)
    strip = Image.new('RGB', (1, h))
    for y in range(h):
        t = y / (h - 1)
        pixel = tuple(int(top_c[i] + (bot_c[i] - top_c[i]) * t) for i in range(3))
        strip.putpixel((0, y), pixel)
    base = strip.resize((w, h), Image.NEAREST)

    # Radial blue glow centred at the top
    glow = Image.new('RGB', (w, h), (0, 0, 0))
    gd   = ImageDraw.Draw(glow)
    gd.ellipse([w // 4, -100, 3 * w // 4, h // 2], fill=(29, 78, 216))   # #1d4ed8
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    return Image.blend(base, glow, 0.40)


def _show_splash():
    """
    Borderless splash window with gradient background.
    Appears immediately and blocks until Flask is ready.
    Draggable — click ✕ to exit.
    """
    import tkinter as tk
    import tkinter.ttk as ttk
    from PIL import ImageTk

    W, H = 460, 320

    root = tk.Tk()
    root.title(APP_TITLE)
    root.overrideredirect(True)
    root.attributes('-topmost', True)
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f'{W}x{H}+{(sw - W) // 2}+{(sh - H) // 2}')
    root.configure(bg='#0a1929')

    try:
        root.iconbitmap(str(BASE_DIR / 'dashboard' / 'static' / 'app_icon.ico'))
    except Exception:
        pass

    # ── Gradient background canvas ────────────────────────────────────────────
    bg_img  = _make_splash_bg(W, H)
    bg_photo = ImageTk.PhotoImage(bg_img)

    canvas = tk.Canvas(root, width=W, height=H, highlightthickness=0)
    canvas.place(x=0, y=0)
    canvas.create_image(0, 0, image=bg_photo, anchor='nw')
    canvas._bg = bg_photo                         # prevent GC

    # Top accent bar
    canvas.create_rectangle(0, 0, W, 4, fill='#2563EB', outline='')

    # ── Drag to move (on canvas so the whole surface is draggable) ────────────
    _drag = {'x': 0, 'y': 0}

    def _drag_start(e):
        _drag['x'] = e.x
        _drag['y'] = e.y

    def _drag_move(e):
        root.geometry(f'+{root.winfo_x() + e.x - _drag["x"]}'
                      f'+{root.winfo_y() + e.y - _drag["y"]}')

    canvas.bind('<ButtonPress-1>', _drag_start)
    canvas.bind('<B1-Motion>',     _drag_move)

    # ── Close button ──────────────────────────────────────────────────────────
    close_btn = tk.Label(root, text='✕', fg='#4a6a8a', bg='#1a3457',
                         font=('Segoe UI', 12), cursor='hand2', padx=6, pady=2)
    close_btn.place(x=W - 34, y=6)
    close_btn.bind('<Button-1>', lambda e: os._exit(0))
    close_btn.bind('<Enter>',    lambda e: close_btn.config(fg='white', bg='#c0392b'))
    close_btn.bind('<Leave>',    lambda e: close_btn.config(fg='#4a6a8a', bg='#1a3457'))

    # ── Mortarboard icon (PIL-rendered, anti-aliased) ────────────────────────
    from PIL import Image, ImageDraw, ImageFilter

    ICON_SIZE = 96
    # Draw at 4× for smooth anti-aliasing, then scale down
    S = ICON_SIZE * 4
    ico_img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(ico_img)

    # Outer glow ring (blurred separately and composited)
    glow_layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    gd.ellipse([S*0.04, S*0.04, S*0.96, S*0.96], fill=(37, 99, 235, 180))
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(S * 0.06))
    ico_img = Image.alpha_composite(ico_img, glow_layer)
    d = ImageDraw.Draw(ico_img)

    # Main circle
    d.ellipse([S*0.10, S*0.10, S*0.90, S*0.90], fill='#1E3A5F')

    # Mortarboard cap
    d.polygon([
        (S*0.50, S*0.22), (S*0.82, S*0.40),
        (S*0.50, S*0.58), (S*0.18, S*0.40),
    ], fill='white')

    # Tassel stick
    d.rectangle([S*0.73, S*0.40, S*0.79, S*0.62], fill='white')

    # Tassel ball
    d.ellipse([S*0.69, S*0.60, S*0.83, S*0.74], fill='#F59E0B')

    # Diploma scroll
    d.rounded_rectangle([S*0.31, S*0.58, S*0.69, S*0.78],
                        radius=S*0.04, fill='#2563EB')
    d.line([(S*0.38, S*0.65), (S*0.62, S*0.65)], fill='white', width=max(2, S//60))
    d.line([(S*0.38, S*0.71), (S*0.54, S*0.71)], fill='white', width=max(2, S//60))

    # Scale down with high-quality resampling
    ico_img = ico_img.resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS)

    icon_photo = ImageTk.PhotoImage(ico_img)
    canvas.create_image(W // 2, 110, image=icon_photo, anchor='center')
    canvas._icon = icon_photo                     # prevent GC

    # ── App title & subtitle ──────────────────────────────────────────────────
    canvas.create_text(W // 2, 178,
                       text=APP_TITLE,
                       fill='white',
                       font=('Segoe UI', 20, 'bold'),
                       anchor='center')

    canvas.create_text(W // 2, 202,
                       text='School Fee Management System',
                       fill='#94afc7',
                       font=('Segoe UI', 9),
                       anchor='center')

    # ── Status text (updated by poll loop) ───────────────────────────────────
    status_id = canvas.create_text(W // 2, 232,
                                   text='Starting',
                                   fill='#60a5fa',
                                   font=('Segoe UI', 9),
                                   anchor='center')

    # ── Progress bar (tkk widget placed over canvas) ──────────────────────────
    style = ttk.Style()
    style.theme_use('default')
    style.configure('Splash.Horizontal.TProgressbar',
                    troughcolor='#1a3457',
                    background='#2563EB',
                    bordercolor='#0a1929',
                    lightcolor='#3b82f6',
                    darkcolor='#1d4ed8',
                    thickness=6)
    pb = ttk.Progressbar(root,
                         style='Splash.Horizontal.TProgressbar',
                         mode='indeterminate',
                         length=340)
    pb.place(x=(W - 340) // 2, y=250)
    pb.start(10)

    # ── Footer ────────────────────────────────────────────────────────────────
    canvas.create_text(W // 2, H - 12,
                       text='PAK TURK MAARIF  ·  v1.0',
                       fill='#2a4f7a',
                       font=('Segoe UI', 8),
                       anchor='center')

    # ── Poll Flask — close splash when server is ready ────────────────────────
    _dots = ['', '.', '..', '...']
    _idx  = [0]

    def _poll():
        _idx[0] = (_idx[0] + 1) % 4
        if _port_open():
            pb.stop()
            canvas.itemconfig(status_id, text='Ready  ✓', fill='#4ade80')
            root.after(350, root.destroy)
        else:
            canvas.itemconfig(status_id,
                              text='Starting' + _dots[_idx[0]])
            root.after(400, _poll)

    root.after(400, _poll)
    root.mainloop()


# ── System-tray icon ──────────────────────────────────────────────────────────

def _make_tray_image():
    from PIL import Image, ImageDraw
    sz  = 64
    img = Image.new('RGBA', (sz, sz), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)
    d.ellipse([0, 0, sz - 1, sz - 1], fill='#1E3A5F')
    d.polygon([(32,14),(56,26),(32,38),(8,26)], fill='white')
    d.rectangle([46, 26, 49, 40], fill='white')
    d.ellipse([44, 38, 51, 45], fill='#F59E0B')
    d.rounded_rectangle([20, 36, 44, 50], radius=3, fill='#2563EB')
    return img


def _run_tray(browser_exe):
    try:
        import pystray
    except ImportError:
        while True:
            time.sleep(60)
        return

    def on_open(icon, item):
        _open_app_window(browser_exe)

    def on_quit(icon, item):
        icon.stop()
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem('Open Dashboard', on_open, default=True),
        pystray.MenuItem('Quit', on_quit),
    )
    icon = pystray.Icon(APP_TITLE, _make_tray_image(), APP_TITLE, menu)
    icon.run()


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == '__main__':
    browser = _find_browser()

    if browser is None:
        _show_error(
            'Microsoft Edge or Google Chrome is required to run this app.\n'
            'Please install one and try again.'
        )
        sys.exit(1)

    # Already running — just open a new window
    if _port_open():
        _open_app_window(browser)
        sys.exit(0)

    # Start Flask silently in background
    threading.Thread(target=_start_flask, daemon=True).start()

    # Show splash screen (blocks on main thread until Flask is ready)
    _show_splash()

    # Open the full-screen app window
    _open_app_window(browser)

    # System-tray icon keeps the process alive
    _run_tray(browser)
