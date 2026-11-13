"""Install/remove the Linux menu launcher and login autostart (no sudo)."""

import argparse
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remove", action="store_true", help="remove login autostart")
    parser.add_argument("--no-launch", action="store_true", help="install without starting")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    autostart = config / "autostart/local-dictation.desktop"
    launcher = data / "applications/local-dictation.desktop"
    if args.remove:
        autostart.unlink(missing_ok=True)
        print("Login autostart removed. Use the tray menu to quit the running app.")
        return

    # Desktop Exec values have their own quoting rules, independent of a shell.
    command = str(root / "run-linux.sh")
    for char in ('\\', '"', '`', '$'):
        command = command.replace(char, "\\" + char)
    command = command.replace("%", "%%")
    entry = (
        "[Desktop Entry]\nType=Application\nName=Local Dictation\n"
        "Comment=Local speech to clipboard — Ctrl+Alt+Space\n"
        f'Exec="{command}"\n'
        "Icon=audio-input-microphone\nTerminal=false\nCategories=AudioVideo;Audio;\n"
        "StartupNotify=false\nX-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=8\n"
    )
    for path in (autostart, launcher):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(entry, encoding="utf-8")
        print(f"Installed {path}")
    if not args.no_launch:
        with (root / "dictation.out.log").open("a") as output:
            subprocess.Popen([str(root / "run-linux.sh")], cwd=root,
                             stdout=output, stderr=output, start_new_session=True)
        print("Local Dictation started; look for the microphone in your panel.")


if __name__ == "__main__":
    main()
