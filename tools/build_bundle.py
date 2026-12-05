"""데모 꾸러미(휴대용) 만들기 — 개발 PC(Windows)에서 실행 (PLAN §3, 마일스톤 5).

  python tools/build_bundle.py --target win   → dist/LawScope_Windows.zip
  python tools/build_bundle.py --target mac   → dist/LawScope_Mac.tar.gz (Apple Silicon, macOS 14+)

꾸러미 구성 (LawScope/)
  python/                  내장 Python 3.13 + 의존 패키지 + lawscope (torch 없음, 질의 인코딩은 ONNX)
  data/lawscope.sqlite     수집·색인한 공개 자료 (개인 기록·키 제거, 검사 후 포함)
  data/onnx/...            질의 인코더(ONNX int8)
  docs/                    사용안내.md, SETUP_KEYS.md, SECURITY.md (웹 화면 '도움말'에서 봄)
  lawscope.toml            배포판 설정 (ONNX 백엔드)
  LawScope_실행.bat / LawScope_실행.command
  사용안내.html            실행 전에 읽는 안내

준비물: dist/_build/constraints.txt(개발 venv의 pip freeze에서 torch 등 제외), 플랫폼별 휠은 이 스크립트가 받는다.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_probe as bp  # noqa: E402  (Python 내려받기·tar 도우미 재사용)

NAME = "LawScope"
BUILD = ROOT / "dist" / "_build"
MAC_PLATFORMS = [f"macosx_{v}_0_arm64" for v in (11, 12, 13, 14, 15)]
DOCS = ["사용안내.md", "SETUP_KEYS.md", "SECURITY.md"]
ONNX_DIR = ROOT / "data" / "onnx" / "snowflake-ko-int8"
DB_SRC = ROOT / "data" / "lawscope.sqlite"
BUNDLE_TOML = """# LawScope 배포판 설정
[embedding]
backend = "onnx"          # PyTorch 없이 ONNX로 질의·새 의안을 인코딩
onnx_dir = "data/onnx/snowflake-ko-int8"

[llm]
# provider = "anthropic"  # 설정 화면에서 바꿀 수 있음 (anthropic | openai | gemini)
"""

BAT = r"""@echo off
chcp 65001 >nul
cd /d "%~dp0"
title LawScope
if not exist "python\python.exe" (
  echo [오류] python 폴더가 없습니다. zip 파일의 압축을 모두 푼 뒤 실행하세요.
  pause
  exit /b 1
)
set "LAWSCOPE_HOME=%~dp0"
set OTEL_SDK_DISABLED=true
set HF_HUB_OFFLINE=1
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
echo LawScope를 시작합니다. 잠시 후 브라우저가 열립니다.
echo 이 창을 닫으면 LawScope가 종료됩니다.
echo.
"python\python.exe" -m lawscope.cli web
echo.
pause
"""

COMMAND = """#!/bin/bash
# LawScope (macOS, Apple Silicon). 더블클릭으로 실행. 이 창을 닫으면 종료됩니다.
DIR="$(cd "$(dirname "$0")" && pwd)"
xattr -dr com.apple.quarantine "$DIR" 2>/dev/null   # 내려받은 파일의 격리 속성 제거(이 폴더만)
cd "$DIR"
export LAWSCOPE_HOME="$DIR" OTEL_SDK_DISABLED=true HF_HUB_OFFLINE=1 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
echo "LawScope를 시작합니다. 잠시 후 브라우저가 열립니다. 이 창을 닫으면 종료됩니다."
"$DIR/python/bin/python3" -m lawscope.cli web
"""


# ---------------------------------------------------------------------------
def run(args: list[str]) -> None:
    print("$", " ".join(str(a) for a in args[:8]), "…" if len(args) > 8 else "")
    subprocess.check_call(args)


def build_wheels() -> Path:
    """lawscope 휠 + kiwipiepy_model 휠(원본이 sdist뿐이라 직접 만듦)."""
    wdir = BUILD / "wheel"
    if wdir.exists():
        shutil.rmtree(wdir)
    run([sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", str(ROOT), "-w", str(wdir)])
    extra = BUILD / "extra"
    if not list(extra.glob("kiwipiepy_model-*.whl")):
        run([sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", "kiwipiepy_model==0.24.0", "-w", str(extra)])
    return next(wdir.glob("lawscope-*.whl"))


def pip_install_target(target: Path, platforms: list[str], wheel: Path) -> None:
    args = [sys.executable, "-m", "pip", "install", "-q", "--target", str(target), "--only-binary=:all:",
            "--python-version", "3.13", "-c", str(BUILD / "constraints.txt"), "--find-links", str(BUILD / "extra"),
            "--no-compile"]
    for p in platforms:
        args += ["--platform", p]
    run(args + [str(wheel)])


def clean_db(dest: Path) -> None:
    """공개 자료만 남긴 DB 사본을 만든다. 개인 기록과 키가 남아 있으면 멈춘다."""
    if dest.exists():
        dest.unlink()
    src = sqlite3.connect(f"file:{DB_SRC}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    src.backup(dst)
    src.close()
    for sql in ["DELETE FROM llm_log", "DELETE FROM run_log", "DELETE FROM http_cache", "DELETE FROM call_counter",
                "DELETE FROM meta WHERE key IN ('llm_notice_ack', 'llm_notice_version')", "DELETE FROM foreign_cache",
                "DELETE FROM llm_cache"]:
        dst.execute(sql)
    dst.commit()
    dst.execute("VACUUM")
    for t in ("llm_log", "run_log", "http_cache"):
        assert dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t
    assert dst.execute("SELECT COUNT(*) FROM meta WHERE key='llm_notice_ack'").fetchone()[0] == 0
    assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    dst.close()
    scan_for_secrets(dest)
    print(f"DB 정리 완료: {dest.stat().st_size / 1e9:.2f}GB")


def _secret_values() -> list[str]:
    vals = []
    env = ROOT / ".env"
    if env.exists():
        for ln in env.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                v = ln.split("=", 1)[1].strip().strip('"').strip("'")
                if len(v) >= 6:
                    vals.append(v)
    try:
        import keyring

        sys.path.insert(0, str(ROOT / "src"))
        from lawscope.core.keys import KEY_SPECS, SERVICE

        for spec in KEY_SPECS:
            v = keyring.get_password(SERVICE, spec.name)
            if v and len(v) >= 6:
                vals.append(v)
    except Exception:
        pass
    return sorted(set(vals))


def scan_for_secrets(path: Path) -> None:
    """파일 전체 바이트에서 키 값을 찾는다(UTF-8). 하나라도 나오면 빌드를 멈춘다."""
    secrets = [s.encode("utf-8") for s in _secret_values()]
    if not secrets:
        print("경고: 비교할 키 값을 찾지 못해 키 검사를 건너뜀")
        return
    overlap = max(len(s) for s in secrets)
    tail = b""
    with path.open("rb") as f:
        while chunk := f.read(1 << 24):
            buf = tail + chunk
            for s in secrets:
                if s in buf:
                    raise SystemExit(f"중단: {path.name}에 인증키 값이 들어 있습니다")
            tail = buf[-overlap:]
    print(f"키 검사 통과: {path.name} (키 {len(secrets)}개 비교)")


def render_guide_html(out: Path) -> None:
    from markdown_it import MarkdownIt

    body = MarkdownIt("commonmark").enable("table").render((ROOT / "docs" / "사용안내.md").read_text(encoding="utf-8"))
    out.write_text(
        "<!doctype html><html lang='ko'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>LawScope 사용 안내</title><style>body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;"
        "max-width:900px;margin:24px auto;padding:0 16px;line-height:1.6}table{border-collapse:collapse}"
        "td,th{border:1px solid #bbb;padding:4px 8px;vertical-align:top}code{background:#f2f2f2;padding:1px 4px}"
        "ins{background:#d8f3dc;text-decoration:none}del{background:#fde2e1}</style>" + body + "</html>",
        encoding="utf-8")


def stage_common(out: Path) -> None:
    """data/, docs/, 설정, 안내 파일."""
    (out / "data").mkdir(parents=True, exist_ok=True)
    clean_db(out / "data" / "lawscope.sqlite")
    shutil.copytree(ONNX_DIR, out / "data" / "onnx" / ONNX_DIR.name)
    (out / "docs").mkdir(exist_ok=True)
    for d in DOCS:
        shutil.copy2(ROOT / "docs" / d, out / "docs" / d)
    (out / "lawscope.toml").write_text(BUNDLE_TOML, encoding="utf-8")
    render_guide_html(out / "사용안내.html")


# ---------------------------------------------------------------------------
def build_win(wheel: Path) -> Path:
    dist = ROOT / "dist"
    out = BUILD / "win" / NAME
    if out.parent.exists():
        shutil.rmtree(out.parent)
    out.mkdir(parents=True)
    zpath = bp.download(bp.WIN_PY_URL, dist / "_download" / f"python-{bp.WIN_PY_VER}-embed-amd64.zip")
    pydir = out / "python"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(pydir)
    pth = next(pydir.glob("python*._pth"))
    lines = pth.read_text(encoding="utf-8").splitlines()
    if "Lib\\site-packages" not in lines:
        lines.insert(1, "Lib\\site-packages")
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")
    pip_install_target(pydir / "Lib" / "site-packages", ["win_amd64"], wheel)
    stage_common(out)
    (out / "LawScope_실행.bat").write_bytes(BAT.replace("\n", "\r\n").encode("utf-8"))
    zip_out = dist / f"{NAME}_Windows.zip"
    if zip_out.exists():
        zip_out.unlink()
    print("압축 중…")
    with zipfile.ZipFile(zip_out, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        for p in sorted(out.rglob("*")):
            z.write(p, Path(NAME) / p.relative_to(out))
    return zip_out


def build_mac(wheel: Path) -> Path:
    dist = ROOT / "dist"
    dl = dist / "_download"
    sums = bp.download(bp.MAC_BASE + "SHA256SUMS", dl / f"SHA256SUMS-{bp.MAC_PBS_TAG}")
    tgz = bp.download(bp.MAC_BASE + bp.MAC_PY_FILE.replace("+", "%2B"), dl / bp.MAC_PY_FILE)
    expected = next((ln.split()[0] for ln in sums.read_text(encoding="utf-8").splitlines()
                     if len(ln.split()) == 2 and ln.split()[1].lstrip("*") == bp.MAC_PY_FILE), None)
    if expected != bp.sha256(tgz):
        raise SystemExit("SHA256 불일치: Mac용 Python 파일을 지우고 다시 받으세요")
    stage = BUILD / "mac"
    if stage.exists():
        shutil.rmtree(stage)
    site = stage / "site"
    pip_install_target(site, MAC_PLATFORMS, wheel)
    common = stage / "common"
    stage_common(common)
    out = dist / f"{NAME}_Mac.tar.gz"
    if out.exists():
        out.unlink()
    print("압축 중…")
    with tarfile.open(tgz, "r:gz") as src, tarfile.open(out, "w:gz", compresslevel=6) as dst:
        site_prefix = None
        for m in src.getmembers():
            if site_prefix is None and m.name.startswith("python/lib/python3.") and "/site-packages" in m.name:
                site_prefix = m.name[: m.name.index("/site-packages") + len("/site-packages")]
            f = src.extractfile(m) if m.isfile() else None
            m.name = f"{NAME}/{m.name}"
            if m.islnk():
                m.linkname = f"{NAME}/{m.linkname}"
            dst.addfile(m, f)
        if not site_prefix:
            raise SystemExit("standalone Python에서 site-packages 위치를 찾지 못함")
        bp._add_tree(dst, site, f"{NAME}/{site_prefix}")
        bp._add_tree(dst, common, NAME)
        bp._add_bytes(dst, f"{NAME}/LawScope_실행.command", COMMAND.encode("utf-8"), 0o755)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=["win", "mac"], required=True)
    args = ap.parse_args()
    if not (BUILD / "constraints.txt").exists():
        raise SystemExit("dist/_build/constraints.txt가 없습니다(README의 꾸러미 만들기 참고)")
    for p in (DB_SRC, ONNX_DIR):
        if not p.exists():
            raise SystemExit(f"없음: {p}")
    (ROOT / "dist" / "_download").mkdir(parents=True, exist_ok=True)
    wheel = build_wheels()
    out = build_win(wheel) if args.target == "win" else build_mac(wheel)
    print(f"완료: {out} ({out.stat().st_size / 1e9:.2f}GB)")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
