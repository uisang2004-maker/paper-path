"""문장마다 한영 출력본(가짜 번역기, 네트워크 없음)."""

import json

from src import printout as PO
from src.extract import analyze
from src.sections import Paper, Section
from src.tables import TableInfo
from tests.test_whole_paper import keys, open_paper


def part(text, ko=None, heads=(), paragraph=None):
    a = analyze(text)
    return PO.Part(a.sentences, a.text, PO.place_heads(a.sentences, heads), ko, paragraph)


def table(num, kind="table"):
    return TableInfo(num, f"{kind.title()} {num}: Scores", 3, png=b"x", kind=kind, width=660, height=200)


def test_each_sentence_has_its_korean_below():
    out = PO.build("T", [part("We train a model. It works <well>.", ["모델을 학습합니다.", "잘 됩니다."])])
    order = [out.index(x) for x in ("We train a model.", "모델을 학습합니다.", "It works &lt;well&gt;.", "잘 됩니다.")]
    assert order == sorted(order)


def test_table_goes_below_its_first_mention_once():
    parts = [part("We start here. Table 2 shows scores. We move on.", ["가.", "나.", "다."]),
             part("Table 2 is discussed again. The end.", ["라.", "마."])]
    out = PO.build("T", parts, [table(2), table(5), table(1, "figure")])
    assert out.index("나.") < out.index('alt="Table 2"') < out.index("We move on.")
    assert out.count('alt="Table 2"') == 1
    assert out.index("찾지 못한 표·그림") < out.index('alt="Table 5"') < out.index('alt="Figure 1"')    # 언급이 없어도 빠뜨리지 않는다


def test_untranslated_and_unpaired_parts_say_so():
    out = PO.build("T", [part("Only English here."), part("One more. And two.", paragraph="한 덩어리 번역")])
    assert out.count("영어만 넣었습니다") == 1 and "한 덩어리 번역" in out


def test_groups_follow_translation_units_with_headings():
    paper = Paper("T", [Section("Abstract", "We do it."), Section("1 Intro", "First one. Second one.", subheads=["1.1 Why"], sub_at=[11]),
                        Section("5 Discussion", "We discuss."), Section("6 Conclusion", "We conclude.")])
    got = PO.groups(paper)
    assert [t for t, _, _ in got] == ["We do it.", "First one. Second one.", "We discuss.\n\nWe conclude."]
    heads = [PO.place_heads(analyze(t).sentences, h) for t, h, _ in got]
    assert heads[1] == {0: [(2, "1 Intro")], 1: [(3, "1.1 Why")]}
    assert heads[2] == {0: [(2, "5 Discussion")], 1: [(2, "6 Conclusion")]}


def test_print_button_sends_the_whole_paper(monkeypatch):
    from streamlit.components import v1 as components

    sent = []
    monkeypatch.setattr(components, "html", lambda code, **kw: sent.append(code))
    at = open_paper(monkeypatch)
    assert at.button(key="print_btn").disabled                     # 번역 전에는 낼 것이 없다
    at.button(key="translate_btn").click().run()
    sent.clear()
    at.button(key="print_btn").click().run()
    assert not at.exception, at.exception
    docs = [c for c in sent if "pp-print" in c]
    assert len(docs) == 1
    body = docs[0].split("s.textContent = ", 1)[1].split(";\n  D.body", 1)[0]
    code = json.loads(body)                                        # 부모 문서에 심는 코드
    page = json.loads(code.split("f.srcdoc = ", 1)[1].split(";\n", 1)[0])
    assert "</" not in body
    for text in ("We introduce a small model.", "번역 We introduce a small model.", "<h2>2 Method</h2>", "It is useful."):
        assert text in page
    sent.clear()
    at.run()
    assert not any("pp-print" in c for c in sent)                  # 다른 조작에 인쇄 창이 다시 열리지 않는다
    assert "print_btn" in keys(at)
