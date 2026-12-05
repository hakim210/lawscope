"""시험판(점검용 꾸러미) 만들기 — 개발 PC에서 실행.

결과: dist/LawScope_점검.zip
  python/   : python.org 공식 '임베드용' Python (설치 불필요) + onnxruntime, tokenizers, numpy
  model/    : ONNX(int8) 임베딩 모델 + tokenizer.json + lawscope_model.json
  probe.py, LawScope_점검.bat

사용:
  python tools/build_probe.py --model-dir data/onnx/snowflake-ko-int8
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_VER = "3.13.5"  # 개발 PC와 같은 버전(휠 호환)
PY_URL = f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip"
PKGS = ["onnxruntime", "tokenizers", "numpy"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", type=Path, required=False)
    args = ap.parse_args()

    dist = ROOT / "dist"
    out = dist / "LawScope_점검"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    dl_dir = dist / "_download"  # 내려받은 파일 전용 폴더
    dl_dir.mkdir(parents=True, exist_ok=True)
    zpath = dl_dir / f"python-{PY_VER}-embed-amd64.zip"
    if not zpath.exists():
        print("내려받는 중:", PY_URL)
        urllib.request.urlretrieve(PY_URL, zpath)
    pydir = out / "python"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(pydir)
    pth = next(pydir.glob("python*._pth"))
    lines = pth.read_text(encoding="utf-8").splitlines()
    if "Lib\\site-packages" not in lines:
        lines.insert(1, "Lib\\site-packages")
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")

    site = pydir / "Lib" / "site-packages"
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(site),
                           "--only-binary=:all:", "--platform", "win_amd64",
                           "--python-version", PY_VER.rsplit(".", 1)[0], *PKGS])

    shutil.copy2(ROOT / "tools" / "probe" / "probe.py", out / "probe.py")
    shutil.copy2(ROOT / "tools" / "probe" / "LawScope_점검.bat", out / "LawScope_점검.bat")
    if args.model_dir:
        shutil.copytree(args.model_dir, out / "model")

    zip_out = dist / "LawScope_점검.zip"
    if zip_out.exists():
        zip_out.unlink()
    shutil.make_archive(str(zip_out.with_suffix("")), "zip", root_dir=dist, base_dir=out.name)
    size = zip_out.stat().st_size / 1e6
    print(f"완료: {zip_out} ({size:.0f}MB)")


if __name__ == "__main__":
    main()
