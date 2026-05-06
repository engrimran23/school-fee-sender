"""
Run this ONCE to create the desktop shortcut.
After that, double-click "School Fee Sender" on your desktop to launch.
"""
import os
import sys
import struct
import subprocess
from pathlib import Path

BASE_DIR   = Path(__file__).parent.resolve()
LAUNCHER   = BASE_DIR / 'launcher.pyw'
ICON_FILE  = BASE_DIR / 'dashboard' / 'static' / 'app_icon.ico'
DESKTOP    = Path(os.path.join(os.environ['USERPROFILE'], 'Desktop'))
SHORTCUT   = DESKTOP / 'School Fee Sender.lnk'


def build_ico():
    """Convert the mortarboard art to a .ico file with multiple sizes."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("Pillow not found — shortcut will use default icon.")
        return None

    def draw(size):
        img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
        d   = ImageDraw.Draw(img)
        s   = size / 64
        d.ellipse([0, 0, size-1, size-1], fill='#1E3A5F')
        d.polygon([
            (int(32*s), int(14*s)),
            (int(56*s), int(26*s)),
            (int(32*s), int(38*s)),
            (int(8*s),  int(26*s)),
        ], fill='white')
        d.rectangle([int(46*s), int(26*s), int(49*s), int(40*s)], fill='white')
        d.ellipse([int(44*s), int(38*s), int(51*s), int(45*s)], fill='#F59E0B')
        d.rounded_rectangle([int(20*s), int(36*s), int(44*s), int(50*s)],
                            radius=max(1, int(3*s)), fill='#2563EB')
        return img

    sizes  = [16, 32, 48, 64, 128, 256]
    frames = [draw(s) for s in sizes]
    frames[0].save(str(ICON_FILE), format='ICO', sizes=[(s, s) for s in sizes],
                   append_images=frames[1:])
    print(f"Icon saved: {ICON_FILE}")
    return str(ICON_FILE)


def find_pythonw():
    """Return path to pythonw.exe (runs without a console window)."""
    exe = Path(sys.executable)
    # sys.executable is usually python.exe — swap to pythonw.exe
    pw  = exe.parent / 'pythonw.exe'
    if pw.exists():
        return str(pw)
    # Fallback: pythonw on PATH
    import shutil
    found = shutil.which('pythonw')
    return found or str(exe)   # last resort: use python.exe


def create_shortcut(icon_path):
    pythonw = find_pythonw()

    vbs = f'''
Set WshShell  = CreateObject("WScript.Shell")
Set oShortcut = WshShell.CreateShortcut("{SHORTCUT}")
oShortcut.TargetPath       = "{pythonw}"
oShortcut.Arguments        = """{LAUNCHER}"""
oShortcut.WorkingDirectory = "{BASE_DIR}"
oShortcut.Description      = "School Fee Sender Dashboard"
'''
    if icon_path:
        vbs += f'oShortcut.IconLocation = "{icon_path}"\n'
    vbs += 'oShortcut.Save\n'

    vbs_path = BASE_DIR / '_make_shortcut.vbs'
    vbs_path.write_text(vbs, encoding='utf-8')
    subprocess.run(['cscript', '//nologo', str(vbs_path)], check=True)
    vbs_path.unlink()
    print(f"Shortcut created: {SHORTCUT}")


if __name__ == '__main__':
    print("Setting up School Fee Sender desktop shortcut...\n")
    icon = build_ico()
    create_shortcut(icon)
    print("\nDone! Double-click 'School Fee Sender' on your Desktop to launch.")
    input("\nPress Enter to close...")
