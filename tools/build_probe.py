"""시험판(점검용 꾸러미) 만들기 — 개발 PC(Windows)에서 실행.

  --target win : dist/LawScope_점검_Windows.zip
      python/  python.org 공식 '임베드용' Python + onnxruntime, tokenizers, numpy
      LawScope_점검.bat
  --target mac : dist/LawScope_점검_Mac.tar.gz   (Apple Silicon, arm64)
      python/  python-build-standalone(astral-sh) aarch64-apple-darwin, SHA256 검증
      LawScope_점검.command
  공통: model/ (ONNX int8 + tokenizer.json + lawscope_model.json), probe.py

Mac 꾸러미는 실행 권한·심볼릭 링크를 지키기 위해 원본 tar 항목을 그대로 옮겨 담는다
(Windows에서 풀었다 다시 묶지 않음).

사용:
  python tools/build_probe.py --target win --model-dir data/onnx/snowflake-ko-int8
  python tools/build_probe.py --target mac --model-dir data/onnx/snowflake-ko-int8
"""

from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKGS = ["onnxruntime", "tokenizers", "numpy"]
NAME = "LawScope_점검"

WIN_PY_VER = "3.13.5"
WIN_PY_URL = f"https://www.python.org/ftp/python/{WIN_PY_VER}/python-{WIN_PY_VER}-embed-amd64.zip"

# 공개 후 2주 이상 지난 릴리스로 고정 (20261110, 2026-11-11 공개)
MAC_PBS_TAG = "20261110"
MAC_PY_FILE = f"cpython-3.13.18+{MAC_PBS_TAG}-aarch64-apple-darwin-install_only.tar.gz"
MAC_BASE = f"https://github.com/astral-sh/python-build-standalone/releases/download/{MAC_PBS_TAG}/"
MAC_PLATFORMS = [f"macosx_{v}_0_arm64" for v in (11, 12, 13, 14, 15)]

COMMAND_SH = """#!/bin/bash
# LawScope 점검 (macOS). 더블클릭 또는 터미널에서: bash LawScope_점검.command
DIR="$(cd "$(dirname "$0")" && pwd)"
# 인터넷/USB로 받은 파일의 격리 속성 제거(이 폴더 안만)
xattr -dr com.apple.quarantine "$DIR" 2>/dev/null
cd "$DIR"
"$DIR/python/bin/python3" "$DIR/probe.py"
"""


def download(url: str, dest: Path) -> Path:
    if not dest.exists():
        print("내려받는 중:", url)
        urllib.request.urlretrieve(url, dest)
    return dest


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pip_target(target: Path, platforms: list[str], pyver: str) -> None:
    args = [sys.executable, "-m", "pip", "install", "--quiet", "--target", str(target), "--only-binary=:all:",
            "--python-version", pyver]
    for p in platforms:
        args += ["--platform", p]
    subprocess.check_call(args + PKGS)


def build_win(dist: Path, model_dir: Path | None) -> Path:
    out = dist / f"{NAME}_Windows"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    zpath = download(WIN_PY_URL, dist / "_download" / f"python-{WIN_PY_VER}-embed-amd64.zip")
    pydir = out / "python"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(pydir)
    pth = next(pydir.glob("python*._pth"))
    lines = pth.read_text(encoding="utf-8").splitlines()
    if "Lib\\site-packages" not in lines:
        lines.insert(1, "Lib\\site-packages")
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pip_target(pydir / "Lib" / "site-packages", ["win_amd64"], WIN_PY_VER.rsplit(".", 1)[0])
    shutil.copy2(ROOT / "tools" / "probe" / "probe.py", out / "probe.py")
    shutil.copy2(ROOT / "tools" / "probe" / "LawScope_점검.bat", out / "LawScope_점검.bat")
    if model_dir:
        shutil.copytree(model_dir, out / "model")
    zip_out = dist / f"{NAME}_Windows.zip"
    if zip_out.exists():
        zip_out.unlink()
    shutil.make_archive(str(zip_out.with_suffix("")), "zip", root_dir=dist, base_dir=out.name)
    return zip_out


def _add_bytes(tar: tarfile.TarFile, arcname: str, data: bytes, mode: int) -> None:
    ti = tarfile.TarInfo(arcname)
    ti.size = len(data)
    ti.mode = mode
    ti.mtime = int(time.time())
    tar.addfile(ti, io.BytesIO(data))


def _add_tree(tar: tarfile.TarFile, src: Path, arc_prefix: str) -> None:
    for p in sorted(src.rglob("*")):
        rel = p.relative_to(src).as_posix()
        if p.is_dir():
            ti = tarfile.TarInfo(f"{arc_prefix}/{rel}")
            ti.type = tarfile.DIRTYPE
            ti.mode = 0o755
            ti.mtime = int(time.time())
            tar.addfile(ti)
        else:
            mode = 0o755 if p.suffix in (".so", ".dylib") else 0o644
            _add_bytes(tar, f"{arc_prefix}/{rel}", p.read_bytes(), mode)


def build_mac(dist: Path, model_dir: Path | None) -> Path:
    dl = dist / "_download"
    sums = download(MAC_BASE + "SHA256SUMS", dl / f"SHA256SUMS-{MAC_PBS_TAG}")
    tgz = download(MAC_BASE + MAC_PY_FILE.replace("+", "%2B"), dl / MAC_PY_FILE)
    expected = None
    for line in sums.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == MAC_PY_FILE:
            expected = parts[0]
    actual = sha256(tgz)
    if expected != actual:
        tgz.unlink()
        raise SystemExit(f"SHA256 불일치: 기대 {expected}, 실제 {actual}")
    print("SHA256 확인:", actual)

    stage = dist / "_stage_mac_site"
    if stage.exists():
        shutil.rmtree(stage)
    pip_target(stage, MAC_PLATFORMS, "3.13")

    out = dist / f"{NAME}_Mac.tar.gz"
    if out.exists():
        out.unlink()
    with tarfile.open(tgz, "r:gz") as src, tarfile.open(out, "w:gz") as dst:
        site_prefix = None
        for m in src.getmembers():
            if site_prefix is None and m.name.startswith("python/lib/python3.") and "/site-packages" in m.name:
                site_prefix = m.name[: m.name.index("/site-packages") + len("/site-packages")]
            m2 = m
            m2.name = f"{NAME}/{m.name}"
            if m.issym() or m.islnk():
                if m.islnk():
                    m2.linkname = f"{NAME}/{m.linkname}"
                dst.addfile(m2)
            else:
                dst.addfile(m2, src.extractfile(m) if m.isfile() else None)
        if not site_prefix:
            raise SystemExit("standalone Python에서 site-packages 위치를 찾지 못함")
        _add_tree(dst, stage, f"{NAME}/{site_prefix}")
        _add_bytes(dst, f"{NAME}/probe.py", (ROOT / "tools" / "probe" / "probe.py").read_bytes(), 0o644)
        _add_bytes(dst, f"{NAME}/LawScope_점검.command", COMMAND_SH.encode("utf-8"), 0o755)
        if model_dir:
            _add_tree(dst, model_dir, f"{NAME}/model")
    shutil.rmtree(stage)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["win", "mac"], required=True)
    ap.add_argument("--model-dir", type=Path)
    args = ap.parse_args()
    dist = ROOT / "dist"
    (dist / "_download").mkdir(parents=True, exist_ok=True)
    out = build_win(dist, args.model_dir) if args.target == "win" else build_mac(dist, args.model_dir)
    print(f"완료: {out} ({out.stat().st_size / 1e6:.0f}MB)")


if __name__ == "__main__":
    main()
