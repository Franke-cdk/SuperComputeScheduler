"""Build the offline x64 setup and portable ZIP in a separate workspace on Windows."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1]
sys.path.insert(0, str(SRC))
from scs import __version__ as VERSION
from scs.distribution import _files
from scs.privacy import scan

SOURCES = {
    "python.3.13.17.nupkg": (
        "https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg",
        "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"),
    "tcltk.msi": (
        "https://www.python.org/ftp/python/3.13.17/amd64/tcltk.msi",
        "ae3e5f9dd998b36d14655cd3444d0af906c1849c60aee40994eeb1e460a3cabf"),
    "nsis.zip": (
        "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.11/nsis-3.11.zip",
        "c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1"),
    "tcl.terms": (
        "https://raw.githubusercontent.com/tcltk/tcl/core-8-6-15/license.terms",
        "c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16"),
    "tk.terms": (
        "https://raw.githubusercontent.com/tcltk/tk/core-8-6-15/license.terms",
        "2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198"),
}


def fetch(cache):
    for name, (url, expected) in SOURCES.items():
        target = cache / name
        if not target.exists():
            with urllib.request.urlopen(url, timeout=90) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("Invalid download: " + name)
            target.write_bytes(data)
        if sha(target) != expected:
            raise ValueError("Unexpected cached file: " + name)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def copy(src, dest):
    dest.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(src, dest)


def pictures(place):
    """Rasterize the original three-layer application mark at native icon sizes."""
    def color(x, y, splash=False):
        if not splash and max(abs(x), abs(y)) > 0.78 and (abs(x)-0.78)**2 + (abs(y)-0.78)**2 > .22**2:
            return (0, 0, 0, 0)
        for offset, rgb in ((-.34, (248, 252, 255)), (.02, (136, 191, 255)), (.38, (63, 224, 200))):
            if abs(x) <= .71 and .47*abs(x)-.32 <= y-offset <= .32-.47*abs(x):
                return (*rgb, 255)
        if splash:
            return (16, 31, 58, 255)
        return (36, int(85 + 24*y), 192, 255)

    sizes = [16, 24, 32, 48, 64, 128]
    entries, images = [], []
    offset = 6 + len(sizes) * 16
    for n in sizes:
        pixels, mask = bytearray(), bytearray()
        for y in reversed(range(n)):
            line = bytearray((n + 31) // 32 * 4)
            for x in range(n):
                r, g, b, a = color((x+.5)*2/n-1, (y+.5)*2/n-1)
                pixels.extend([b,g,r,a])
                if not a:
                    line[x//8] |= 128 >> (x % 8)
            mask.extend(line)
        data = struct.pack("<IiiHHIIiiII",40,n,2*n,1,32,0,len(pixels),0,0,0,0)+pixels+mask
        images.append(data)
        entries.append(struct.pack("<BBBBHHII",n,n,0,0,1,32,len(data),offset))
        offset += len(data)
    (place/"app.ico").write_bytes(struct.pack("<HHH",0,1,len(sizes))+b"".join(entries+images))
    w,h=164,314
    bits = bytearray()
    for y in reversed(range(h)):
        for x in range(w):
            X, Y = x-82, y-118
            r,g,b,_ = color(X/75, Y/75, True)
            if y > 192:
                gap = (y-192+abs(X)*.46) % 15
                if gap < 1.5:
                    r,g,b=32,66+y//5,116+y//5
            elif abs(X)>53 or abs(Y)>58:
                if (X%14==0 and Y%14==0):
                    r,g,b=46,79,112
            bits.extend([b,g,r])
    (place/"splash.bmp").write_bytes(struct.pack("<2sIHHI",b"BM",54+len(bits),0,0,54)
          +struct.pack("<IiiHHIIiiII",40,w,h,1,24,0,len(bits),0,0,0,0)+bits)


def run(*argv, cwd=None):
    subprocess.run([str(arg) for arg in argv], cwd=cwd, check=True, timeout=240,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def runtime(app, temp, cache, windows):
    destination = app / "runtime"
    with zipfile.ZipFile(cache / "python.3.13.17.nupkg") as py:
        for item in py.namelist():
            if not item.startswith("tools/") or item.endswith("/"):
                continue
            name = item[6:]
            if name.startswith(("Lib/site-packages/", "Lib/ensurepip/", "Scripts/", "include/", "libs/")):
                continue
            target = destination / name
            if destination not in target.resolve().parents:
                raise ValueError("Unsafe archive path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(py.read(item))
    # Administrative image only. No interpreter registration or global Python installation.
    unpacked = temp / "tkimage"
    run(windows/"System32/msiexec.exe", "/a", cache/"tcltk.msi", "/qn", "TARGETDIR="+str(unpacked))
    for name in ["DLLs", "Lib/tkinter", "tcl/tcl8", "tcl/tcl8.6", "tcl/tk8.6"]:
        shutil.copytree(unpacked/name, destination/name, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__","demos","test"))
    for name in ["tcl.terms", "tk.terms"]:
        copy(cache/name, destination/name)
    with zipfile.ZipFile(cache/"nsis.zip") as nsis:
        nsis.extractall(temp)
        (destination/"NSIS-COPYING.txt").write_bytes(nsis.read("nsis-3.11/COPYING"))
    (destination/"NOTICE.txt").write_text(
        "CPython 3.13.17 x64 from the Python Software Foundation NuGet distribution.\n"
        "Runtime subset without pip and development tools. See LICENSE.txt.\n"
        "Tcl/Tk 8.6.15 from the CPython distribution. See tcl.terms and tk.terms.\n"
        "Windows installer created with NSIS 3.11. See NSIS-COPYING.txt.\n",
        encoding="utf-8")


def inventory(app, stage):
    files = sorted(p for p in app.rglob("*") if p.is_file())
    (app/"files.sha256").write_text("".join(sha(p)+"  "+p.relative_to(app).as_posix()+"\n" for p in files),
                                  encoding="utf-8")
    for p in files:
        if any(x in p.name for x in ("$", '"', "*", "?")):
            raise ValueError("Unsafe installer filename")
    lines = ['Delete "$INSTDIR\\' + str(p.relative_to(app)) + '"' for p in files+[app/"files.sha256"]]
    lines += ['RMDir "$INSTDIR\\' + str(d.relative_to(app)) + '"'
              for d in sorted((x for x in app.rglob("*") if x.is_dir()), reverse=True)]
    (stage/"remove.nsh").write_text("\n".join(lines)+"\n",encoding="utf-8-sig")


def build(cache, output):
    if os.name != "nt":
        raise SystemExit("Windows x64 build host required")
    for directory in (cache, output):
        if directory == SRC or SRC in directory.parents:
            raise ValueError("Keep all build directories outside the checkout")
        directory.mkdir(exist_ok=True, parents=True)
    if scan(SRC):
        raise ValueError("Review privacy scan before building")
    fetch(cache)
    windows = Path(os.environ["SystemRoot"])
    stem = "SuperComputeScheduler-" + VERSION + "-win-x64"
    with tempfile.TemporaryDirectory(dir=cache, prefix="build-") as work:
        stage = Path(work)
        app = stage / "SuperComputeScheduler"
        for name in _files(SRC):
            copy(SRC/name, app/name)
        if scan(app):
            raise ValueError("Unexpected files in staging directory")
        runtime(app, stage, cache, windows)
        pictures(stage)
        copy(stage/"app.ico",app/"app.ico")
        launcher = "SuperComputeScheduler.exe"
        code = (HERE/"Launcher.cs").read_text(encoding="utf-8").replace("SCS_VERSION", VERSION)
        (stage/"Launcher.cs").write_text(code,encoding="utf-8-sig")
        run(windows/"Microsoft.NET/Framework64/v4.0.30319/csc.exe", "/nologo", "/target:winexe", "/platform:x64",
            "/optimize+", "/debug-", "/win32icon:app.ico", "/r:System.Windows.Forms.dll", "/out:"+launcher,
            "Launcher.cs", cwd=stage)
        copy(stage/launcher, app/launcher)
        inventory(app,stage)
        run(app/launcher, "--verify", cwd=stage)
        run(app/launcher, "--self-test", cwd=stage)
        installer = stage/(stem+"-Setup.exe")
        run(stage/"nsis-3.11/makensis.exe", "/V2", "/INPUTCHARSET", "UTF8",
            "/DVER="+VERSION, "/DART="+str(stage), "/DAPP="+str(app), "/DTARGET="+str(installer), HERE/"Setup.nsi")
        portable = stage/(stem+"-Portable.zip")
        with zipfile.ZipFile(portable, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=8) as z:
            for path in sorted(app.rglob("*")):
                if path.is_file():
                    z.write(path,path.relative_to(stage).as_posix())
        for source in (installer, portable):
            target = output/source.name
            copy(source,target)
            digest = sha(target)
            if sha(source) != digest:
                raise ValueError("Delivery checksum mismatch")
            Path(str(target)+".sha256").write_text(digest+"  "+target.name+"\n", encoding="ascii")
            print(target.name, target.stat().st_size, digest, flush=True)


if __name__ == "__main__":
    options = argparse.ArgumentParser()
    options.add_argument("--cache", type=Path, required=True)
    options.add_argument("--output", type=Path, required=True)
    args = options.parse_args()
    build(args.cache.resolve(),args.output.resolve())
