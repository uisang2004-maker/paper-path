"""수식: 기준선으로 첨자를 되살리는지, 줄 수식이 제자리에 놓이는지, 화면·출력본·저장·번역 보호까지."""

import pytest

from src import formulas as F
from src import patterns as P
from src import printout as PO
from src import saved as SV
from src.extract import analyze, split_sentences
from src.sections import Paper, Section, _take_marks


def word(text, x, base, size=10.0, font="Times", width=5.0):
    chars = [{"text": c, "matrix": (1, 0, 0, 1, x + i * width, base), "fontname": font, "size": size, "x0": x + i * width,
              "x1": x + (i + 1) * width, "top": 100 - base, "bottom": 100 - base + size} for i, c in enumerate(text)]
    return {"text": text, "x0": x, "x1": x + len(text) * width, "top": 100 - base, "bottom": 100 - base + size,
            "size": size, "fontname": font, "upright": True, "chars": chars}


def lines(words):
    return [" ".join(w["text"] for w in r) for r in F.group_rows(words)]


def test_subscript_and_superscript_are_attached():
    got = lines([word("the", 0, 50), word("x", 18, 50, font="CMMI10"), word("i", 23, 48.5, 7, "CMMI7", 3),
                 word("is", 30, 50), word("10", 43, 50), word("4", 53, 53.6, 7, "CMR7", 3)])
    assert got == ["the x_{i} is 10^{4}"]


def test_symbol_with_odd_box_stays_on_its_own_line():
    times = word("×", 18, 50, font="CMSY10")
    times["bottom"] += 8                       # 기호 글꼴은 상자가 아래로 처져 있다: 상자로 묶으면 옆줄로 샌다
    assert lines([word("3", 8, 50), times, word("3", 28, 50), word("next", 8, 38)]) == ["3 × 3", "next"]


def test_words_without_glyph_matrix_fall_back():
    assert F.group_rows([{"text": "a", "x0": 0, "x1": 5, "bottom": 10, "size": 10}]) is None


def test_take_marks_gives_position_between_sentences():
    text, at = _take_marks("First sentence here.\n\n\x1a1\x1a\n\nwhere x is small.\n\n\x1a2\x1a")
    assert text == "First sentence here.\n\nwhere x is small."
    assert at == [[text.index("where"), 1], [len(text), 2]]
    sents = analyze(text).sentences
    assert F.after_sentence(sents, at) == {0: [1], 1: [2]}


@pytest.mark.parametrize("src, html", [
    ("x_{i}", "x<sub>i</sub>"),
    ("10^{4} < 5", "10<sup>4</sup> &lt; 5"),
    ("R^{N×(P^{2}·C)}", "R<sup>N×(P<sup>2</sup>·C)</sup>"),
    ("<script>_{a<b}", "&lt;script&gt;<sub>a&lt;b</sub>"),
    ("snake_case and {a}", "snake_case and {a}"),
])
def test_to_html(src, html):
    assert F.to_html(src) == html


def test_formula_is_protected_from_translation():
    s = "We use d_{model} = 512 and W_{i}^{Q} in R^{N×(P^{2}·C)}, then stop."
    assert [m.group(0) for m in P.FORMULA.finditer(s)] == ["d_{model}", "W_{i}^{Q}", "R^{N×(P^{2}·C)}"]
    assert P.FORMULA in P.PROTECT_PATTERNS
    assert not P.FORMULA.search("plain snake_case words with no scripts")


def test_formula_pattern_is_fast_on_long_text():
    import time
    t = time.perf_counter()
    for s in ("a" * 5000, "_{" * 2000, "x_{" + "a" * 5000, "a^{b" * 1000):
        list(P.FORMULA.finditer(s)), list(P.SCRIPT.finditer(s))
    assert time.perf_counter() - t < 2


def test_no_marks_inside_scripts_and_sentences_stay_whole():
    text = "We may set d_{may} to 512. The result may hold."
    assert len(split_sentences(text)) == 2
    a, b = P.SCRIPT.search(text).span()
    assert not [m for m in analyze(text).marks if a < m.start < b or a < m.end < b]


def test_saved_document_keeps_equations():
    eqs = F.to_dict([F.Equation(1, 0, b"png", 12.0, "(1)"), F.Equation(2, 0, b"gone", 3.0, "")], {1})
    assert list(eqs) == ["1"] and F.saved_dict(eqs) == eqs
    assert F.saved_dict({"1": ["x" * (F.MAX_SAVED + 1), 1.0, ""]}) == {}


def test_printout_places_equation_after_its_sentence():
    text, at = _take_marks("First sentence here.\n\n\x1a1\x1a\n\nwhere x_{i} is small.")
    paper = Paper(title="T", sections=[Section("1 Method", text, eq_at=at)])
    (got, heads, eqs), = PO.groups(paper)
    sents = analyze(got).sentences
    part = PO.Part(sents, got, PO.place_heads(sents, heads), ["첫 문장.", "x_{i}는 작습니다."], eqs=F.after_sentence(sents, eqs))
    html = PO.build("T", [part], (), {"1": ["QUJD", 10.0, "(1)"]})
    assert html.index("첫 문장.") < html.index("base64,QUJD") < html.index("where x<sub>i</sub>") < html.index("x<sub>i</sub>는")
    assert "(1)" in html


def test_tex_symbols_without_text_are_restored():
    prime = word("x", 10, 50, font="CMSY7")
    prime["chars"][0]["text"] = prime["text"] = "(cid:48)"
    assert lines([word("y", 5, 50), prime]) == ["y ′"]


def test_prose_between_equations_is_kept():
    from src.sections import _is_noise
    assert not _is_noise(["where y = y_{1}, · · · , y_{T_{y}} . With an RNN, each conditional probability is modeled as"])
    assert _is_noise(["0.1 0.2 = · · 3 4 5 6 | 7 8"])


@pytest.mark.parametrize("text, noise", [
    ("In Table 11 we first report the results. Our baseline has 39.3% mAP@0.5 on the test-dev set.", False),
    ("The main problem is with the data that we collected, so we clean it before training the model.", False),
    ("We searched the Proceedings of CHI and arXiv:2005.11401 for related work. " * 4, False),
    ("S. Ren is with University of Science and Technology of China, Hefei, China.", True),
    ("K. He and J. Sun are with Visual Computing Group, Microsoft Research.", True),
    ("Contact the authors at {kahe,jiansun}@microsoft.com for the code and the models.", True),
    ("Proceedings of the 31st Conference on Neural Information Processing Systems, Long Beach, 2017.", True),
])
def test_body_paragraphs_are_not_taken_for_front_matter(text, noise):
    from src.sections import _is_noise
    assert _is_noise([text.strip()]) is noise


def test_metric_at_threshold_is_not_an_email():
    assert not P.EMAIL.search("mAP@0.5 and mAP@[.5, .95] and Recall@1.5")
    assert P.EMAIL.search("a.b@vt.edu") and P.EMAIL.search("someone@163.com")
