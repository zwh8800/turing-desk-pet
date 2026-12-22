import os
from pathlib import Path

root = Path(SPECPATH).parent
libusb = Path(os.environ["TURING_LIBUSB_PATH"]).resolve(strict=True)
a = Analysis(
    [str(root / "packaging" / "core_entry.py")],
    pathex=[str(root)],
    binaries=[(str(libusb), ".")],
    datas=[],
    hiddenimports=["usb.backend.libusb1"],
    excludes=["pytest", "tkinter"],
    optimize=1,
)
usb_names = {"libusb-1.0.dylib", "libusb-1.0.0.dylib"}
a.binaries = [entry for entry in a.binaries if entry[0] not in usb_names]
a.binaries.extend((name, str(libusb), "BINARY") for name in sorted(usb_names))
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="pet-core",
    console=True,
    strip=False,
    upx=False,
    target_arch="arm64",
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="pet-core")
