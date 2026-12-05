# LawScope — 의안·법령 통합 조사 도구

국회 의안을 **내용으로** 찾고(M1), 법 조항의 **개정 이력과 근거 의안**을 추적하는(M2) 도구입니다.
해외 법령 검색(M3)은 M1·M2 데모 이후에 추가합니다. 설계는 `docs/PLAN.md`, API 조사는 `docs/api_notes.md`를 보세요.

> 현재 상태: **마일스톤 2 (공통 기반 core)**. 의안 검색·개정 이력 명령은 마일스톤 3·4에서 구현됩니다.

## 설치 (Windows, PowerShell, 개발용)

Python 3.11 이상이 필요합니다.

```powershell
cd C:\Users\USER\Hyuna\project\lawscope
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"

# 임베딩 색인(GPU PC): CUDA용 PyTorch를 먼저 설치한 뒤 sentence-transformers
pip install torch --index-url https://download.pytorch.org/whl/cu128
pip install -e ".[embed]"
```

PowerShell에서 스크립트 실행이 막혀 `Activate.ps1`이 안 되면, 활성화 없이 `.\.venv\Scripts\python.exe -m lawscope.cli ...`로 실행할 수 있습니다.

## 키 설정

발급 절차는 `docs/SETUP_KEYS.md`에 있습니다.

```powershell
lawscope setup          # 누락된 키 점검·입력(기본: Windows 자격 증명 관리자에 저장)
lawscope setup --check  # 점검만
```

개발용으로는 프로젝트 폴더의 `.env`에 써도 됩니다(`.env.example` 참고). `.env`는 git에 올라가지 않습니다.

## 실행 환경 점검

```powershell
lawscope doctor
```

## 테스트

```powershell
python -m pytest                         # 오프라인 테스트(녹화한 실제 응답 사용)
$env:LAWSCOPE_LIVE="1"; python -m pytest tests/integration/test_live_contract.py   # 실제 API 소량 호출
```

## 폴더

| 폴더 | 내용 |
|---|---|
| `src/lawscope/core` | 저장소, HTTP 캐시·재시도, 검색 엔진, LLM 클라이언트, 키 관리, 출력 |
| `src/lawscope/collectors` | 국회(`assembly.py`)·법제처(`moleg.py`) 수집기 |
| `src/lawscope/bills`, `history`, `foreign` | M1·M2·M3 (서로 직접 import 금지) |
| `data/` | DB, API 원본 캐시 (git 제외) |
| `logs/` | LLM 전송 기록, 실행 시간 기록 (git 제외) |
| `eval/` | 평가 스크립트와 결과 |

## 출처 표기

- 법령 정보: 법제처 국가법령정보센터 (출처 표기 의무)
- 의안 정보: 국회 열린국회정보 OpenAPI
