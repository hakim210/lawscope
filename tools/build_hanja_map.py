"""한자 → 한글 독음 표 만들기 (검색 토큰 전용).

원천: Unicode Unihan 데이터베이스 Unihan_Readings.txt 의 kHangul 필드.
라이선스: Unicode License v3 (https://www.unicode.org/license.txt) — 재배포 시 고지.
결과: src/lawscope/data/hanja_hangul.tsv  (한자<TAB>독음, 교육용 독음 우선)

사용: python tools/build_hanja_map.py
"""

from __future__ import annotations

import io
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = "https://www.unicode.org/Public/UCD/latest/ucd/Unihan.zip"
OUT = ROOT / "src" / "lawscope" / "data" / "hanja_hangul.tsv"


def main() -> None:
    dl = ROOT / "dist" / "_download"
    dl.mkdir(parents=True, exist_ok=True)
    zpath = dl / "Unihan.zip"
    if not zpath.exists():
        print("내려받는 중:", URL)
        urllib.request.urlretrieve(URL, zpath)
    with zipfile.ZipFile(zpath) as z:
        text = z.read("Unihan_Readings.txt").decode("utf-8")
    rows = []
    for line in io.StringIO(text):
        if line.startswith("#") or "\tkHangul\t" not in line:
            continue
        cp, _, value = line.rstrip("\n").split("\t")
        ch = chr(int(cp[2:], 16))
        # 형식 "운:0N 원:0E". 플래그 E=교육용 한자 독음, 0=KS X 1001, N=인명용.
        # 교육용(E) 독음 → KS X 1001(0) 독음 → 첫 독음 순으로 고른다.
        readings = [(r.split(":") + [""])[:2] for r in value.split()]
        pick = (next((r for r, f in readings if "E" in f), None)
                or next((r for r, f in readings if "0" in f), None)
                or readings[0][0])
        rows.append(f"{ch}\t{pick}")
    header = ("# 한자→한글 독음 (Unicode Unihan kHangul, 교육용 독음 우선). Unicode License v3.\n"
              "# Copyright © 1991-2026 Unicode, Inc. https://www.unicode.org/license.txt\n")
    OUT.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
    print(f"{len(rows)}자 → {OUT}")


if __name__ == "__main__":
    main()
