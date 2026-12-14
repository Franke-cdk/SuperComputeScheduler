"""Launch a Windows lab without tying its lifetime to a terminal window."""
import os
import subprocess
import sys
from pathlib import Path


def start():
    offline = "--results" in sys.argv
    role = next((flag for flag in ("--client", "--server", "--manage", "--home", "--pool") if flag in sys.argv), None)
    if sys.version_info < (3, 11):
        print("SuperComputeScheduler requires Python 3.11 or later.")
        return 1
    try:
        import tkinter
    except ImportError:
        print("Install Python with the Tcl/Tk component to run the Windows client.")
        return 1
    if os.name == "nt" and "--windowed" not in sys.argv:
        try:
            from .doctor import tk_check
            if tk_check() != "tk_ok":
                raise ImportError()
        except Exception:
            print("Unable to initialize the desktop. Run Check-Setup.cmd or see docs/local-lab.html.")
            return 1
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if os.name == "nt" and pythonw.is_file() and "--windowed" not in sys.argv:
        try:
            args = [str(pythonw), "-B", "-m", "scs.launcher", "--windowed"]
            if offline:
                args.append("--results")
            elif role:
                args.append(role)
            subprocess.Popen(args, cwd=Path(__file__).resolve().parents[1],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW)
            return 0
        except OSError:
            pass  # A console Python with Tcl/Tk can still open the lab directly.
    from tkinter import messagebox
    try:
        from .desktop import error_text
    except Exception:
        def error_text(_):
            return "客户端程序文件无法载入，请完整解压源码包。"
    try:
        if role == "--home":
            from .hub import main
        elif role == "--pool":
            from .sharing_ui import lab as main
        elif offline:
            from .library_ui import main
        elif role == "--client":
            from .gui import main
        elif role == "--server":
            from .host import main
        elif role == "--manage":
            from .distribution import setup as main
        else:
            from .local_lab import main
        # Setup only inspects distribution files and must not initialize user state.
        if role in ("--home","--manage"):
            main()
        else:
            from .updates import activity
            with activity():
                main()
        return 0
    except Exception as error:
        root = tkinter.Tk()
        root.withdraw()
        try:
            messagebox.showerror("SuperComputeScheduler", error_text(error) +
                                 "\n请检查启动环境。可从启动中心打开离线教程或重新安装。", parent=root)
        finally:
            root.destroy()
        return 1


if __name__ == "__main__":
    raise SystemExit(start())
