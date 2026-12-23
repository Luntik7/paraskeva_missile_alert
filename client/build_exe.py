"""Build a Windows client: PyInstaller one-file, or an offline portable folder."""

import argparse
import importlib.metadata as metadata
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path


CLIENT = Path(__file__).resolve().parent
ROOT = CLIENT.parent
DEPENDENCIES = (
    "httpx", "httpcore", "anyio", "certifi", "idna", "h11", "typing_extensions",
    "pycaw", "comtypes", "psutil",
)
OPTIONAL_DEPENDENCIES = ("sniffio", "exceptiongroup")


def copy_dependency(name, target, *, optional=False):
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        if optional:
            return
        raise
    for item in dist.files or ():
        if ".." in item.parts or "__pycache__" in item.parts or item.suffix == ".pyc":
            continue
        source = dist.locate_file(item)
        if source.is_file():
            destination = target / item
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)


def build_portable(output):
    """Bundle the existing CPython runtime with an ordinary GUI launcher."""
    base = Path(sys.base_prefix)
    runtime = output / "runtime"
    runtime.mkdir()
    for pattern in ("python.exe", "pythonw.exe", "python*.dll", "vcruntime*.dll", "LICENSE.txt", "NEWS.txt"):
        for file in base.glob(pattern):
            if file.is_file():
                shutil.copy2(file, runtime / file.name)
    ignored = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages", "test", "tests", "idlelib", "ensurepip", "turtledemo", "venv")
    for directory in ("Lib", "DLLs", "tcl"):
        shutil.copytree(base / directory, runtime / directory, ignore=ignored)
    site = runtime / "Lib" / "site-packages"
    site.mkdir()
    for name in DEPENDENCIES:
        copy_dependency(name, site)
    for name in OPTIONAL_DEPENDENCIES:
        copy_dependency(name, site, optional=True)
    # Restrict the embedded interpreter to the bundled paths, not system or user Python.
    pth = runtime / f"python{sys.version_info.major}{sys.version_info.minor}._pth"
    pth.write_text("Lib\nDLLs\nLib/site-packages\n../app\n", encoding="utf-8")

    app = output / "app"
    app.mkdir()
    shutil.copy2(ROOT / "client.py", app / "client.py")
    shutil.copytree(CLIENT, app / "client", ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", "tests", "client_config.json", "server_config.json",
        "build_exe.py", "portable_launcher.cs"))

    windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
    compilers = [windows / "Microsoft.NET" / framework / "v4.0.30319" / "csc.exe"
                 for framework in ("Framework64", "Framework")]
    compiler = next((p for p in compilers if p.is_file()), None)
    if compiler is None:
        raise RuntimeError("Не знайдено компілятор .NET Framework; встановіть PyInstaller для one-file збірки.")
    subprocess.run([
        str(compiler), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu",
        "/reference:System.Windows.Forms.dll", f"/win32icon:{CLIENT / 'assets/icons/gray.ico'}",
        f"/out:{output / 'ParaskevaAlert.exe'}", str(CLIENT / "portable_launcher.cs"),
    ], check=True)


def build_onefile(output):
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
        "--name", "ParaskevaAlert", "--distpath", str(output),
        "--workpath", str(ROOT / "build" / "client"), "--specpath", str(ROOT / "build"),
        "--icon", str(CLIENT / "assets/icons/gray.ico"),
        "--add-data", f"{CLIENT / 'assets'};client/assets",
        "--add-data", f"{CLIENT / 'client_config.example.json'};client",
        "--add-data", f"{CLIENT / 'server_config.example.json'};client",
        str(ROOT / "client.py"),
    ], cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "ParaskevaAlert")
    parser.add_argument("--portable", action="store_true", help="Bundle CPython without PyInstaller")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows is required")
    output = args.output.resolve()
    if output.exists():
        parser.error(f"Output already exists: {output}; choose a new --output directory")
    output.mkdir(parents=True)
    portable = args.portable or importlib.util.find_spec("PyInstaller") is None
    if portable:
        build_portable(output)
    else:
        build_onefile(output)
    for name in ("client_config", "server_config"):
        shutil.copy2(CLIENT / f"{name}.example.json", output / f"{name}.json")
    shutil.copy2(CLIENT / "README.md", output / "README.md")
    archive = shutil.make_archive(str(output), "zip", output.parent, output.name)
    print(f"{'Portable' if portable else 'One-file'} EXE: {output / 'ParaskevaAlert.exe'}")
    print(f"Archive: {archive}")


if __name__ == "__main__":
    main()
