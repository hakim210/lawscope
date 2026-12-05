import csv
import io

from lawscope.core import output
from lawscope.core.keys import KeyStore, mask
from lawscope.core.timing import timed


def test_key_lookup_order(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("ASSEMBLY_API_KEY=fromfile\nMOLEG_OC=ocfile\n", encoding="utf-8")
    ks = KeyStore(env, use_keyring=False)
    monkeypatch.delenv("ASSEMBLY_API_KEY", raising=False)
    monkeypatch.delenv("MOLEG_OC", raising=False)
    assert ks.lookup("ASSEMBLY_API_KEY") == ("fromfile", "dotenv")
    monkeypatch.setenv("ASSEMBLY_API_KEY", "fromenv")
    assert ks.lookup("ASSEMBLY_API_KEY") == ("fromenv", "env")
    ks.set("MOLEG_OC", "newoc", backend="env")
    assert "MOLEG_OC=newoc" in env.read_text(encoding="utf-8")
    assert env.read_text(encoding="utf-8").count("MOLEG_OC=") == 1


def test_missing_messages_mention_limited_features(tmp_path, monkeypatch):
    for k in ("ASSEMBLY_API_KEY", "MOLEG_OC", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    ks = KeyStore(tmp_path / ".env", use_keyring=False)
    msgs = ks.missing_messages("ANTHROPIC_API_KEY")
    assert any("의안 수집" in m for m in msgs)
    assert any("Claude" in m for m in msgs)
    assert not any("OpenAI" in m for m in msgs)  # 선택하지 않은 공급사는 안내하지 않음


def test_mask():
    assert mask("0123456789") == "012*****89"
    assert "456" not in mask("0123456789")


ROWS = [{"no": "2100001", "name": "공직선거법 일부개정법률안", "ev": ["문장1", "문장2"]}]
COLS = [("no", "의안번호"), ("name", "의안명"), ("ev", "근거 문장")]


def test_exports(tmp_path):
    md = output.export(ROWS, COLS, "md", title="t", footer=["출처: 국회"])
    assert "| 의안번호 |" in md and "문장1<br>문장2" in md and "출처: 국회" in md
    p = output.export(ROWS, COLS, "csv", tmp_path / "a.csv")
    text = p.read_text(encoding="utf-8-sig")
    assert list(csv.reader(io.StringIO(text)))[1][0] == "2100001"
    h = output.export(ROWS, COLS, "html")
    assert "<th>의안명</th>" in h
    d = output.export(ROWS, COLS, "docx", tmp_path / "a.docx", title="t")
    assert d.exists() and d.stat().st_size > 0


def test_timed_records(db):
    with timed(db, "M1", "search", {"q": "x"}) as info:
        info["n"] = 3
    row = db.execute("SELECT module, ok, details_json FROM run_log").fetchone()
    assert row[0] == "M1" and row[1] == 1 and '"n": 3' in row[2]
