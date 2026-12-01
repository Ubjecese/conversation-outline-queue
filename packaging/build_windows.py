"""Build the portable Windows ZIP and its SHA-256 checksum."""

from hashlib import file_digest
from importlib.metadata import distribution
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from comtypes.client import GetModule


ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "ChatGPT Desktop Outline"


def write_version_resource(path, version):
    numbers = tuple(int(part) for part in version.split(".")) + (0,)
    path.write_text(
        f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=63, flags=0,
                      OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904B0', [
        StringStruct('FileDescription', {APP_NAME!r}),
        StringStruct('ProductName', {APP_NAME!r}),
        StringStruct('FileVersion', {version!r}),
        StringStruct('ProductVersion', {version!r}),
        StringStruct('OriginalFilename', {f'{APP_NAME}.exe'!r}),
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)""",
        encoding="utf-8",
    )


def copy_licenses(bundle):
    notices = bundle / "third-party-licenses"
    notices.mkdir()
    python_home = Path(sys.base_prefix)
    shutil.copyfile(python_home / "LICENSE.txt", notices / "Python.txt")
    shutil.copyfile(python_home / "tcl" / "tk8.6" / "license.terms", notices / "Tcl-Tk.txt")
    for package in ("comtypes", "pyinstaller"):
        metadata = distribution(package)
        licenses = [item for item in (metadata.files or ())
                    if ".dist-info" in item.as_posix() and "licenses" in item.parts]
        if not licenses:
            raise RuntimeError(f"Missing installed license files for {package}")
        target = notices / package
        target.mkdir()
        for item in licenses:
            shutil.copyfile(metadata.locate_file(item), target / item.name)


def build():
    if sys.platform != "win32" or platform.machine().upper() not in {"AMD64", "X86_64"}:
        raise SystemExit("Build this package with 64-bit Python on Windows x64.")
    sys.path.insert(0, str(ROOT))
    from outline import APP_VERSION

    # Generate the COM wrappers before analysis so the packaged app can load them locally.
    GetModule("UIAutomationCore.dll")
    slug = f"chatgpt-desktop-outline-v{APP_VERSION}-windows-x64"
    build_root = ROOT / ".release-build"
    build_root.mkdir(exist_ok=True)
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=build_root, prefix="package-") as work:
        workspace = Path(work)
        version_info = workspace / "version.txt"
        write_version_resource(version_info, APP_VERSION)
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
            "--name", APP_NAME, "--workpath", str(workspace / "build"),
            "--distpath", str(workspace / "bundles"), "--specpath", str(workspace),
            "--version-file", str(version_info), "--hidden-import", "comtypes.gen.UIAutomationClient",
            str(ROOT / "outline.py"),
        ], check=True, cwd=ROOT)
        bundle = workspace / "bundles" / APP_NAME
        shutil.copyfile(ROOT / "packaging" / "README.txt", bundle / "README.txt")
        copy_licenses(bundle)
        archive = workspace / f"{slug}.zip"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as zip_file:
            for item in sorted(bundle.rglob("*")):
                if item.is_file():
                    zip_file.write(item, (Path(slug) / item.relative_to(bundle)).as_posix())
        with archive.open("rb") as file:
            checksum = file_digest(file, "sha256").hexdigest()
        target = output / archive.name
        archive.replace(target)
        target.with_suffix(".zip.sha256").write_text(f"{checksum}  {target.name}\n", encoding="ascii")
        print(target)


if __name__ == "__main__":
    build()
