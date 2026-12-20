"""Streamlit 화면 상태 테스트(AppTest). 네트워크를 쓰지 않는다."""

import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def blank():
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    assert not app.exception, app.exception
    return app


@pytest.fixture
def at(blank):
    """예시 문단을 불러온 화면."""
    blank.button(key="demo_btn").click().run()
    assert not blank.exception, blank.exception
    return blank


def md_text(at):
    return "\n".join(m.value for m in at.markdown)


def test_start_screen_hides_results_until_input(blank):
    text = "\n".join(m.value for m in blank.markdown if not m.value.lstrip().startswith("<style"))
    assert "PDF 파일 가져오기" in text and "논문 넣기" in text
    assert 'class="pp-flow"' not in text and "pp-reader-title" not in text and "먼저 읽을 3줄 뼈대" not in text
    assert 'class="pp-hero-sample"' in text and 'class="pp-hero"' in text        # 첫 화면 히어로(견본 문장)
    assert blank.session_state["input_mode"] == "논문 PDF"
    assert not any(b.label == "번역하기" for b in blank.button)


def test_first_screen_shows_demo_skeleton_and_flag(at):
    text = md_text(at)
    assert "실제 논문 아님" in text
    assert "we introduce" in text and "신호 문구로 찾음" in text
    chips = chip_texts(at)
    assert any("약어 1" in o for o in chips) and any("참조 1" in o for o in chips)
    raw = mark_chips(at).options
    assert any(o.startswith(":blue-background[약어]") for o in raw)          # 칩 이름에 본문과 같은 표시(마커)
    assert any(o.startswith(":orange-background[추측·가능성]") for o in raw)


def mark_chips(at):
    return next(g for g in at.get("button_group") if g.key == "mark_pills")


def chip_texts(at):
    """칩 라벨에서 색 표시 문법(:blue-background[…], :violet[…])을 벗긴 화면 글자."""
    return [re.sub(r":[a-z]+(?:-background)?\[([^\]]*)\]", r"\1", o) for o in mark_chips(at).options]


def test_chip_turns_highlight_off_and_on(at):
    """02 칩을 누르면 그 형광펜만 꺼지고, 칩은 흐리게 남아 다시 켤 수 있다."""
    assert 'class="pp-m hedge"' in md_text(at)
    mark_chips(at).unselect("hedge").run()
    assert not at.exception
    assert "HEDGE" not in at.session_state["active_rules"] and 'class="pp-m hedge"' not in md_text(at)
    assert any("추측·가능성 2" in o for o in chip_texts(at))    # 끈 칩도 개수와 함께 남는다
    mark_chips(at).select("hedge").run()
    assert "HEDGE" in at.session_state["active_rules"] and 'class="pp-m hedge"' in md_text(at)


def test_all_marks_off_and_back_on(at):
    """'표시 모두 끄기'는 형광펜을 한 번에 끄고, '표시 다시 켜기'는 끄기 전에 켜 두었던 것만 다시 켠다."""
    mark_chips(at).unselect("hedge").run()                 # 추측은 미리 꺼 둔다
    before = set(mark_chips(at).value)
    at.button(key="marks_all").click().run()
    assert not at.exception
    out = md_text(at)
    assert mark_chips(at).value == [] and 'class="pp-m ' not in out.split("pp-sents", 1)[-1]
    assert at.button(key="marks_all").label == "표시 다시 켜기"
    at.button(key="marks_all").click().run()
    assert set(mark_chips(at).value) == before and "HEDGE" not in at.session_state["active_rules"]


def test_read_settings_font_size_font_and_spacing(at):
    """읽기 설정: 글자 크기를 1px 단위(슬라이더)로, 영어·한국어 글꼴과 줄 간격을 고르면 CSS 변수로 들어가고 설정에 남는다.
    '기본값으로'를 누르면 모두 처음으로."""
    assert ":root { --read-scale" not in md_text(at)                         # 모두 기본값이면 따로 넣지 않는다
    at.slider(key="read_px").set_value(21).run()
    assert not at.exception
    assert "--read-scale:1.1667;" in md_text(at) and at.session_state["prefs"]["read_px"] == 21
    group = {g.key: g for g in at.get("button_group")}
    group["read_font_en"].set_value("sans").run()
    {g.key: g for g in at.get("button_group")}["read_font_ko"].set_value("myeongjo").run()
    {g.key: g for g in at.get("button_group")}["read_lh"].set_value("loose").run()
    out = md_text(at)
    assert "--en-font:Pretendard" in out and '--ko-font:"Noto Serif KR"' in out and "--read-lh:1.15;" in out
    assert at.session_state["prefs"]["read_lh"] == "loose"
    at.button(key="read_reset").click().run()
    assert ":root { --read-scale" not in md_text(at) and "--en-font:" not in md_text(at).split("</style>", 1)[-1]
    assert at.session_state["read_px"] == 18 and at.session_state["prefs"]["read_font_ko"] == "gothic"


def test_translation_not_called_on_load(at, monkeypatch):
    # 번역 패널에는 '번역하기' 버튼만 있고 결과는 없다
    assert any(b.label == "번역하기" for b in at.button)
    assert at.session_state["translations"] == {}


def test_rule_toggle_keeps_input_and_changes_marks(at):
    at.session_state["input_text"] = "The method may be applied to images. These results suggest gains."
    at.toggle(key="show_steps").set_value(True).run()
    assert not at.exception
    before = md_text(at)
    assert 'class="pp-m hedge"' in before
    at.checkbox(key="rule_HEDGE").uncheck().run()
    after = md_text(at)
    assert not at.exception
    assert 'class="pp-m hedge"' not in after
    assert at.session_state["input_text"].startswith("The method may be applied")
    assert "HEDGE" not in at.session_state["active_rules"]


def test_rules_survive_hiding_steps_panel(at):
    at.toggle(key="show_steps").set_value(True).run()
    at.checkbox(key="rule_REFERENCE").uncheck().run()
    at.toggle(key="show_steps").set_value(False).run()
    assert "REFERENCE" not in at.session_state["active_rules"]
    assert "reference" not in mark_chips(at).value              # 끈 표시는 칩이 꺼진 상태로 남는다


def test_translation_result_survives_rule_toggle(at):
    import hashlib

    from src.extract import analyze
    from src.translate import TranslationResult

    a = analyze(at.session_state["input_text"])
    key = (hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16], True)
    fake = TranslationResult(ko=[f"번역 {i}" for i in range(len(a.sentences))], mode="aligned", protected=[[]] * len(a.sentences))
    at.session_state["translations"] = {key: fake}
    at.run()
    assert "번역 0" in md_text(at)
    at.toggle(key="show_steps").set_value(True).run()
    at.checkbox(key="rule_ABBR").uncheck().run()
    assert not at.exception
    assert "번역 0" in md_text(at)
    assert at.session_state["translations"][key].ko[0] == "번역 0"


def test_paste_validation_error(blank):
    blank.session_state["input_mode"] = "텍스트 붙여 넣기"
    blank.run()
    blank.text_area(key="paste_text").set_value("한국어 문장만 있습니다.").run()
    blank.button(key="load_btn").click().run()
    assert any("영어 텍스트가 아닌" in e.value for e in blank.error)
    assert blank.session_state["show_input"] is True        # 실패하면 입력 칸이 그대로 열려 있다


def test_input_panel_closes_after_loading_and_reopens(at):
    keys = lambda: {b.key for b in at.button}
    assert "reinput_btn" in keys() and "load_btn" not in keys() and "demo_btn" not in keys()
    assert "pp-reader-title" in md_text(at)
    at.button(key="reinput_btn").click().run()
    assert "demo_btn" in keys() and "back_btn" in keys()
    assert not any("pp-reader-title" in m.value for m in at.markdown if not m.value.lstrip().startswith("<style"))
    at.button(key="back_btn").click().run()
    assert "reinput_btn" in keys() and at.session_state["input_text"]


def test_pages_render(at):
    for page in ("내 서재", "내 단어장", "논문 읽기"):
        at.radio(key="page").set_value(page).run()
        assert not at.exception, page
    assert "아직 담은 단어가 없습니다" not in md_text(at)


def test_korean_highlights_follow_rules(at):
    import hashlib

    from src.extract import analyze
    from src.translate import TranslationResult

    a = analyze(at.session_state["input_text"])
    key = (hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16], True)
    ko = ["가"] * (len(a.sentences) - 1) + ["도움이 될 수 있음을 시사한다[4]."]
    km = [[] for _ in ko]
    km[-1] = [(11, 15, "hedge", "suggest"), (15, 18, "reference", "[4]")]
    at.session_state["translations"] = {key: TranslationResult(ko=ko, mode="aligned", ko_marks=km,
                                                               protected=[[]] * len(ko))}
    at.run()
    text = md_text(at)
    assert "원문 &#x27;suggest&#x27;" in text or "원문 'suggest'" in text
    at.toggle(key="show_steps").set_value(True).run()
    at.checkbox(key="rule_HEDGE").uncheck().run()
    text = md_text(at)
    assert "원문 &#x27;suggest&#x27;" not in text and "원문 'suggest'" not in text
    assert "원문 &#x27;[4]&#x27;" in text or "원문 '[4]'" in text


def test_cards_show_korean_and_underline(at):
    import hashlib

    from src.extract import analyze
    from src.translate import TranslationResult

    a = analyze(at.session_state["input_text"])
    key = (hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16], True)
    ko = [f"번역문 {i}입니다." for i in range(len(a.sentences))]
    uls = [(0, 3, "problem"), (0, 3, "method"), (0, 3, "result"), None]
    at.session_state["translations"] = {key: TranslationResult(ko=ko, mode="aligned", ko_underlines=uls,
                                                               ko_marks=[[] for _ in ko], protected=[[]] * len(ko))}
    at.run()
    text = md_text(at)
    assert 'class="pp-sk-ko"' in text and " 1입니다." in text   # "번역문"은 밑줄 태그로 감싸져 있다
    assert text.count('class="pp-u method"') >= 2   # 원문 카드·원문 패널·번역 쪽


def test_translation_blocked_after_session_limit(at, monkeypatch, tmp_path):
    from src import translate as T
    from src import usage

    # 가짜 DeepL 키(진짜 호출 전에 제한에서 막히는지만 본다)
    monkeypatch.setattr(T, "load_api_key", lambda name="DEEPL_API_KEY": "fake:fx" if name == "DEEPL_API_KEY" else None)
    at.session_state["deepl_calls"] = usage.MAX_CALLS_PER_SESSION
    at.session_state["input_text"] = "A short new sentence for testing limits. Another sentence here."
    at.run()
    at.button(key="translate_btn").click().run()
    assert not at.exception
    assert any("번까지" in w.value for w in at.warning)


def test_flow_and_glossary_section(at):
    text = md_text(at)
    assert "이해를 돕는 자료" in text and 'class="pp-flow"' in text
    assert "단어표 · " in text and "RAG" in text
    assert any(b.label.startswith("단어표 내려받기") for b in at.get("download_button"))


def test_ai_glossary_column_shows_when_present(at):
    import hashlib

    key = hashlib.sha256(at.session_state["input_text"].encode("utf-8")).hexdigest()[:16]
    assert "AI 풀이" not in md_text(at).split("어려운 단어표")[-1].split("</table>")[0]
    at.session_state["ai_gloss"] = {key: {"RAG": "검색 증강 생성"}}
    at.run()
    assert "검색 증강 생성" in md_text(at) and "참고용</span>" in md_text(at)
    assert next(b for b in at.button if b.key == "ai_gloss_btn").disabled      # 키 없음 + 이미 받음


def test_reading_modes(at):
    import hashlib

    from src.extract import analyze
    from src.translate import TranslationResult

    a = analyze(at.session_state["input_text"])
    key = (hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16], True)
    ko = [f"번역 {i}" for i in range(len(a.sentences))]
    at.session_state["translations"] = {key: TranslationResult(ko=ko, mode="aligned", ko_marks=[[] for _ in ko],
                                                               protected=[[]] * len(ko))}

    def view(mode):
        at.session_state["read_mode"] = mode
        at.run()
        assert not at.exception, mode
        return "\n".join(m.value for m in at.markdown if not m.value.lstrip().startswith("<style"))

    side = view("side")
    assert "영어 원문" in side and side.count('class="pp-side-row"') == len(a.sentences)   # 문장 짝마다 한 행
    assert 'class="pp-side-ko"><div class="pp-text">번역 0' in side
    pair = view("pair")
    assert pair.count('class="pp-pair-ko"') == len(a.sentences) and 'class="pp-sent pp-ko"' not in pair
    en = view("en")
    assert "영어 원문" in en and 'class="pp-sent pp-ko"' not in en and "pp-pair-ko" not in en
    ko_only = view("ko")
    assert 'class="pp-sent pp-ko"' in ko_only and "영어 원문</span>" not in ko_only and "영어 원문 <span" not in ko_only


def test_frequent_term_tooltip_shows_meaning(at):
    import hashlib

    text = ("The reranker scores passages. A reranker is small. We train the reranker on data. "
            "Our reranker helps retrieval.")
    at.session_state["input_text"] = text
    at.run()
    before = md_text(at)
    assert "reranker: 이 글에 4번 나옵니다" in before                          # 뜻을 모르면 횟수만
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    at.session_state["ai_gloss"] = {key: {"reranker": "검색 결과 순위를 다시 매기는 모델"}}
    at.run()
    assert "reranker: 검색 결과 순위를 다시 매기는 모델" in md_text(at)


def test_korean_highlight_tooltip_matches_english(at):
    import hashlib
    import html as H

    from src.extract import analyze
    from src.translate import TranslationResult

    text = ("The reranker scores passages. A reranker is small. We train the reranker on data. "
            "Our reranker may help retrieval.")
    at.session_state["input_text"] = text
    a = analyze(text)
    tk = hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16]
    ko = ["재순위 모델이 문단에 점수를 매긴다.", "재순위 모델은 작다.", "우리는 재순위 모델을 학습한다.",
          "우리의 재순위 모델은 검색에 도움이 될 수 있다."]
    km = [[(0, 6, "term", "reranker")], [(0, 6, "term", "reranker")], [(4, 10, "term", "reranker")],
          [(4, 10, "term", "reranker"), (21, 25, "hedge", "may")]]
    at.session_state["translations"] = {(tk, True): TranslationResult(ko=ko, mode="aligned", ko_marks=km,
                                                                      protected=[[]] * 4)}
    at.session_state["ai_gloss"] = {tk: {"reranker": "검색 결과 순위를 다시 매기는 모델"}}
    at.run()
    out = H.unescape(md_text(at))
    assert "reranker: 검색 결과 순위를 다시 매기는 모델 (이 글에 4번) — 원문 'reranker'" in out
    assert "추측·가능성" in out and "원문 'may'" in out


def test_tables_and_figures_inline_after_first_mention(at):
    from src.tables import TableInfo

    at.session_state["input_text"] = ("We describe the model. Results are in Table 1 and Figure 2. "
                                      "As Table 1 shows, the gains are large.")
    at.session_state["source"] = {"kind": "pdf", "title": "t", "section": "본문", "page": "본문"}
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    at.session_state["paper_tables"] = [TableInfo(1, "Table 1: Scores.", 3, png, width=400, height=100)]
    at.session_state["paper_figures"] = [TableInfo(2, "Figure 2: Curves.", 4, b"\xff\xd8xx", kind="figure",
                                                   width=300, height=200, mime="image/jpeg")]
    at.run()
    assert not at.exception
    text = "\n".join(m.value for m in at.markdown)
    assert ".pp-flt-table-1{background-image:url(data:image/png;base64," in text
    assert text.count('class="pp-float"') == 2                       # 표 1·그림 2, 처음 언급한 문장 아래 한 번씩
    assert 'class="pp-pop"' in text and "Table 1: 문장 2 아래에 있습니다" in text   # 3번째 문장의 두 번째 언급


def test_mentions_open_floats_and_cards_are_jump_targets(at):
    from src.tables import TableInfo

    at.session_state["input_text"] = "We plot the loss in Figures 1 and 2. The scores are in Table A1. See Table 9."
    at.session_state["source"] = {"kind": "pdf", "title": "t", "section": "본문", "page": "본문"}
    at.session_state["paper_tables"] = [TableInfo("A1", "Table A1: <b>Scores</b>.", 9, b"\x89PNG", width=400, height=100)]
    at.session_state["paper_figures"] = [TableInfo(n, f"Figure {n}: Curves.", 4, b"\xff\xd8xx", kind="figure", width=300,
                                                   height=200, mime="image/jpeg") for n in (1, 2)]
    at.run()
    assert not at.exception
    text = "\n".join(m.value for m in at.markdown)
    assert 'role="button" aria-expanded="false" data-flt="figure-1 figure-2"' in text      # 한 번에 둘을 띄운다
    assert 'aria-expanded="false" data-flt="table-A1"' in text
    assert 'class="pp-flt-store"' in text and "Table A1: &lt;b&gt;Scores" in text
    for key in ("figure-1", "figure-2", "table-A1"):
        assert text.count(f'class="pp-float" data-flt="{key}"') == 1                       # 이동할 자리
    assert "table-9" not in text                                                          # 논문에서 찾지 못한 표


def test_cards_follow_the_part_being_read(at):
    from src.tables import TableInfo

    at.session_state["input_text"] = " ".join(
        ["Table 1 lists the scores."] + [f"We describe step number {i} here." for i in range(40)]
        + ["As Table 1 shows, we win."] + ["This is the end of it."] * 5)
    at.session_state["source"] = {"kind": "pdf", "title": "t", "section": "본문", "page": "본문"}
    at.session_state["paper_tables"] = [TableInfo(1, "Table 1: Scores.", 3, b"\x89PNG", width=400, height=100)]
    at.run()
    first = "\n".join(m.value for m in at.markdown)
    assert first.count('class="pp-float"') == 1
    nxt = next(b for b in at.button if b.label.startswith("다음") or "다음" in b.label)
    nxt.click().run()
    assert not at.exception
    second = "\n".join(m.value for m in at.markdown)
    assert "As " in second and second.count('class="pp-float"') == 1      # 뒤 부분에서도 그 부분의 첫 언급 아래에 카드


def test_tables_also_appear_in_korean_translation(at):
    import hashlib

    from src.extract import analyze
    from src.tables import TableInfo
    from src.translate import TranslationResult

    text = "We describe the model. Results are in Table 1. The gains are large."
    at.session_state["input_text"] = text
    at.session_state["source"] = {"kind": "pdf", "title": "t", "section": "본문", "page": "본문"}
    at.session_state["paper_tables"] = [TableInfo(1, "Table 1: Scores.", 3, b"\x89PNG", width=400, height=100)]
    a = analyze(text)
    tk = hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16]
    ko = ["모델을 설명한다.", "결과는 표 1에 있다.", "향상이 크다."]
    at.session_state["translations"] = {(tk, True): TranslationResult(ko=ko, mode="aligned", ko_marks=[[], [], []],
                                                                      protected=[[], [], []])}
    for mode, n in (("side", 1), ("ko", 1), ("en", 1), ("pair", 1)):
        at.session_state["read_mode"] = mode
        at.run()
        out = "\n".join(m.value for m in at.markdown)
        assert out.count('class="pp-float"') == n, mode          # 나란히 보기는 문장 짝 아래에 한 번
    at.session_state["read_mode"] = "ko"
    at.run()
    assert "<b>표 1</b>" in "\n".join(m.value for m in at.markdown)


def test_reopen_saved_pdf_document_without_file(blank):
    import hashlib

    from src import saved as SV
    from src.translate import TranslationResult

    secs = [{"title": "Abstract", "text": "We propose a small reranker. It helps retrieval."},
            {"title": "1 Introduction", "text": "Retrieval is hard. We study it."},
            {"title": "2 Conclusion", "text": "We showed gains."}]
    rec = SV.doc_record("pdf", "A Tiny Paper", secs)
    abstract_key = hashlib.sha256(secs[0]["text"].encode("utf-8")).hexdigest()[:16]
    blank.session_state["browser_docs"] = {rec["id"]: rec}
    blank.session_state["translations"] = {(abstract_key, True): TranslationResult(
        ko=["우리는 작은 재순위 모델을 제안한다.", "검색에 도움이 된다."], mode="aligned", ko_marks=[[], []], protected=[[], []])}
    blank.run()
    text = "\n".join(m.value for m in blank.markdown)
    assert "A Tiny Paper" in text and "번역 1/3절" in text          # 초록만 번역돼 있음(초록·본문 1·결론)
    blank.button(key=f"doc_open_{rec['id']}").click().run()
    assert not blank.exception
    ss = blank.session_state
    assert ss["source"]["kind"] == "pdf" and ss["input_text"] == secs[0]["text"] and not ss["show_input"]
    out = "\n".join(m.value for m in [*blank.markdown, *blank.caption])   # 논문 안내(notes)는 00 아래 caption
    assert "우리는 작은 재순위 모델을 제안한다." in out and "표·그림은 PDF를 다시 넣으면 보입니다." in out
    assert any(e.label.startswith("논문 전체 보기") for e in blank.expander)   # 펼침 칸 셋을 하나(탭)로 묶음
    blank.radio(key="page").set_value("내 서재").run()
    blank.button(key=f"doc_del_{rec['id']}").click().run()
    assert rec["id"] not in blank.session_state["browser_docs"]


def test_glossary_preview_and_cards_above(at):
    words = ["heuristic", "softmax", "concatenation", "sinusoid", "transduction", "monolingual", "entailment",
             "extrapolate", "cosine", "warmup", "optimizer", "superset"]
    at.session_state["input_text"] = " ".join(f"We use a {w} here." for w in words)
    at.run()
    out = "\n".join(m.value for m in at.markdown if not m.value.lstrip().startswith("<style"))
    assert "어려운 단어표 · 12개" in out
    first_table = out[out.index('class="pp-table pp-gloss"'):]
    first_table = first_table[:first_table.index("</table>")]
    assert first_table.count("<tr>") == 1 + 8                       # 머리글 + 처음 8개
    assert any(e.label.startswith("전체 단어표 보기 · 12개") for e in at.expander)
    assert [t.label for t in at.tabs][:3] == ["논문 흐름도", "어려운 단어 12", "약어·규칙 근거 0"]   # 03은 탭으로
    assert "<td>-</td>" not in first_table                          # 빈 칸은 '-' 대신 비움



def test_missing_problem_card_explains_and_zero_chips_hidden(at):
    at.session_state["input_text"] = ("We introduce a new model called Foo for parsing. It parses fast. "
                                      "Results show that Foo improves accuracy by 3%.")
    at.run()
    out = "\n".join(m.value for m in at.markdown if not m.value.lstrip().startswith("<style"))
    assert "첫 문장부터 바로 방법을 소개합니다" in out and "지어낸 문장" not in out
    assert not any("추측·가능성" in o for o in mark_chips(at).options)   # 0개인 표시는 칩이 없다


def test_reading_helper_in_sticky_bar(at):
    assert at.get("popover")                                          # 고정 막대의 '읽기 도우미' 팝오버
    out = "\n".join(m.value for m in at.markdown)
    assert "**RAG** → Retrieval-augmented generation" in out           # 팝오버 안 약어 목록
    assert "pp-intro" not in out or "ACADEMIC READING WORKSPACE" not in out.split("pp-loaded")[0]


def open_paper_doc(blank, sections):
    """절 목록으로 저장된 PDF 문서를 만들어 다시 연 화면."""
    from src import saved as SV
    rec = SV.doc_record("pdf", "A Protocol Paper", sections)
    blank.session_state["browser_docs"] = {rec["id"]: rec}
    blank.run()
    blank.button(key=f"doc_open_{rec['id']}").click().run()
    assert not blank.exception, blank.exception
    return blank


def protocol_sections():
    para = "\n\n"
    steps = para.join(f"{k} Add the simulated fluid to the sample and mix it well for one minute." for k in range(1, 46))
    proc = ("CRITICAL STEP Prepare the salivary fluid fresh on the day of the experiment." + para + steps + para +
            "PAUSE POINT Samples can be frozen at minus twenty degrees." + para + "CAUTION Bile is toxic if swallowed.")
    return [{"title": "Abstract", "text": "We present a static digestion method for foods. It uses standard tools."},
            {"title": "Introduction", "text": "Food digestion matters. We study it in the lab."},
            {"title": "Procedure", "text": proc, "subheads": ["Preparation", "Digestion procedure · Timing 5–8 h"],
             "sub_at": [0, proc.index("20 Add")]},
            {"title": "Conclusion", "text": "The method works well."}]


def test_protocol_section_shows_procedure_cards_and_parts(blank):
    at = open_paper_doc(blank, protocol_sections())
    next(g for g in at.get("button_group") if g.key == "paper_page").set_value("본문").run()
    next(g for g in at.get("button_group") if g.key == "section_pick").set_value(1).run()
    assert not at.exception, at.exception
    out = "\n".join(m.value for m in at.markdown)
    assert "먼저 볼 실험 절차 요점" in out and "먼저 읽을 3줄 뼈대" not in out
    assert 'class="pp-subhead">Preparation</div>' in out                      # 본문 문장 위에 소제목 줄
    assert "CRITICAL STEP" in out and "PAUSE POINT" in out and "번호 단계 <b>1–45</b>" in out
    parts = next(g for g in at.get("button_group") if g.key == "part_pick")
    assert [o.split(" · ")[0] for o in parts.options] == ["Preparation", "Digestion procedure"]
    assert 'class="pp-no">25<' not in out                               # 첫 부분(1~20번째 단계 문장)만 보인다
    assert not any(b.key == "part_prev" for b in at.button)           # 첫 부분에는 '이전'이 없다
    at.button(key="part_next").click().run()
    assert 'class="pp-no">25<' in "\n".join(m.value for m in at.markdown)
    assert not any(b.key == "part_next" for b in at.button)           # 마지막 부분에는 '다음'이 없다
    at.button(key="part_prev").click().run()                           # 이전 부분으로 돌아가기
    assert 'class="pp-no">25<' not in "\n".join(m.value for m in at.markdown)


def test_next_section_button_at_section_end(blank):
    """절 끝(나누지 않은 절, 긴 절의 마지막 부분)에는 '다음 절 ▶', 첫 부분에는 '◀ 이전 절': 초록 → 본문 절 → 결론 순서."""
    at = open_paper_doc(blank, protocol_sections())
    assert at.session_state["source"]["page"] == "초록"
    assert not any(b.key in ("stop_prev", "part_prev") for b in at.button)        # 맨 처음에는 '이전'이 없다
    assert at.button(key="stop_next").label == "다음 절: Introduction ▶"
    at.button(key="stop_next").click().run()
    assert not at.exception, at.exception
    src = at.session_state["source"]
    assert src["page"] == "본문" and src["section"] == "본문 › Introduction"
    assert at.button(key="stop_prev").label == "◀ 이전 쪽: 초록"
    at.button(key="stop_next").click().run()                                       # 긴 절 Procedure의 첫 부분
    assert at.session_state["source"]["section"] == "본문 › Procedure"
    assert at.button(key="stop_prev").label == "◀ 이전 절: Introduction"
    assert not any(b.key == "stop_next" for b in at.button)                       # 부분이 남아 있으면 '다음 부분'만
    at.button(key="part_next").click().run()
    assert at.button(key="stop_next").label == "다음 쪽: 결론 ▶"                    # 마지막 부분에서 다음 절(쪽)로
    at.button(key="stop_next").click().run()
    assert at.session_state["source"]["page"] == "결론"
    assert not any(b.key == "stop_next" for b in at.button)                       # 논문 끝
    rec = next(iter(at.session_state["browser_docs"].values()))
    assert rec["last"]["page"] == "결론"                                           # 넘긴 위치도 저장
    at.button(key="stop_prev").click().run()                                       # 결론 → 본문 마지막 절
    assert at.session_state["source"]["section"] == "본문 › Procedure"
    assert next(g for g in at.get("button_group") if g.key == "section_pick").value == 1   # 위 절 고르기도 맞춰짐


def test_body_section_has_no_position_fallback(blank):
    secs = protocol_sections()
    secs[2] = {"title": "3 Model", "text": "The encoder has six layers. Each layer has two sublayers."}
    at = open_paper_doc(blank, secs)
    next(g for g in at.get("button_group") if g.key == "paper_page").set_value("본문").run()
    next(g for g in at.get("button_group") if g.key == "section_pick").set_value(1).run()
    out = "\n".join(m.value for m in at.markdown)
    assert "먼저 읽을 3줄 뼈대" in out and "분야 배경 (첫 문장)" not in out


def test_side_mode_before_translation_shows_english_only(at):
    out = md_text(at)
    assert at.session_state["read_mode"] == "side" and 'class="pp-side-row"' not in out
    assert 'class="pp-panel pp-narrow"' in out                         # 번역 전에는 영어 원문 한 칸


def test_flow_map_points_to_cards_instead_of_repeating(at):
    out = md_text(at)
    assert "위 01 카드 참고" in out


def test_long_skeleton_sentence_is_clamped():
    from app import SK_CLAMP_CHARS, skeleton_card
    from src.extract import analyze
    long = "We introduce a method that " + "keeps reading the long sentence and " * 12 + "ends here."
    a = analyze(long)
    card = next(c for c in a.skeleton if c.sentence_idx is not None)
    assert len(long) > SK_CLAMP_CHARS and 'class="pp-sk-more"' in skeleton_card(card, a)


def test_mark_tooltip_has_no_duplicate_browser_title(at):
    out = md_text(at)
    assert 'data-tip="' in out
    assert not re.search(r'title="[^"]*" data-tip=', out)              # 브라우저 기본 툴팁과 겹치지 않게


def test_many_parts_use_dropdown(blank):
    secs = protocol_sections()
    para = "\n\n"
    text = para.join(f"{k} Add the simulated fluid to the sample and mix it well for one minute." for k in range(1, 81))
    cuts = [text.index(f"{k} Add") for k in (1, 11, 21, 31, 41, 51, 61, 71)]
    secs[2] = {**secs[2], "text": text, "subheads": [f"Part {c}" for c in "ABCDEFGH"], "sub_at": cuts}
    at = open_paper_doc(blank, secs)
    next(g for g in at.get("button_group") if g.key == "paper_page").set_value("본문").run()
    next(g for g in at.get("button_group") if g.key == "section_pick").set_value(1).run()
    assert at.selectbox(key="part_pick").options[0].startswith("Part A")   # 부분 8개(10문장씩): 버튼 대신 드롭다운
    assert not any(g.key == "part_pick" for g in at.get("button_group"))
    at.selectbox(key="part_pick").set_value(2).run()
    assert not at.exception and 'class="pp-no">21<' in md_text(at)


def test_short_parts_merge_and_numbered_subheads_only():
    """짧은 부분(8문장 미만)은 다음 부분과 합치고, 마지막이 짧으면 앞과 합친다. 머리말 '처음'은 이름에서 건너뛴다."""
    from app import NUMBERED_SUB, merge_short_parts
    parts = [("처음", 0, 2), ("2.1 Binary", 2, 6), ("2.2 Compromise", 6, 10), ("2.3 Scenarios", 10, 39), ("2.5 Four", 39, 44)]
    assert merge_short_parts(parts) == [("2.1 Binary 외 1", 0, 10), ("2.3 Scenarios 외 1", 10, 44)]
    assert merge_short_parts([("처음", 0, 20), ("A", 20, 40)]) == [("처음", 0, 20), ("A", 20, 40)]
    assert NUMBERED_SUB.match("2.1 Binary-Framed Moral Dilemmas") and not NUMBERED_SUB.match("Training")


def test_feedback9_range_rules_and_labels(at):
    import hashlib

    from src.extract import analyze
    from src.translate import TranslationResult

    text = md_text(at)
    assert "· 문장 1–4" in text                                   # 원문 헤더에 지금 읽는 문장 범위
    assert "규칙 근거" in text and "HEDGE" in text                 # 위쪽 막대 팝오버의 규칙 근거
    a = analyze(at.session_state["input_text"])
    key = (hashlib.sha256(a.text.encode("utf-8")).hexdigest()[:16], True)
    ko = [f"번역 {i}" for i in range(len(a.sentences))]
    at.session_state["translations"] = {key: TranslationResult(ko=ko, mode="aligned", ko_marks=[[] for _ in ko],
                                                               protected=[[]] * len(ko))}
    at.run()
    assert not at.exception and "번역 0" in md_text(at)                 # 번역이 문장마다 붙는다
    assert not any(b.key == "compare_btn" for b in at.button)            # '보호 없이 번역해 비교'(마스킹 끔)는 뺐다
    assert "마스킹 끔" not in md_text(at)


def test_position_card_text_is_not_faded(at):
    at.session_state["input_text"] = ("Large models are popular in many fields today. We train a small network on a new corpus. "
                                      "The network reaches high accuracy on the test set.")
    at.run()
    assert 'pp-card' in md_text(at) and ' est"' in md_text(at)    # 위치 추정 카드는 진한 글자 클래스


@pytest.mark.parametrize("before,name", [
    ("Bovine bile ", "Bovine bile"), ("alternatively, porcine bile ", "porcine bile"),
    ("lipase can be used Porcine pancreatin ", "Porcine pancreatin"), ("CAUTION NaOH ", "NaOH"),
    ("Bile Acid Assay Kit ", "Bile Acid Assay Kit"), ("water. 3,5-Dinitrosalicylic acid ", "3,5-Dinitrosalicylic acid"),
    ("2 ", "")])
def test_reagent_name_before_catalog_number(before, name):
    from app import reagent_name
    assert reagent_name(before) == name


def test_materials_section_shows_found_cards_first(blank):
    secs = protocol_sections()
    mat = ("Bovine bile (Sigma-Aldrich, cat. no. B3883) is used for the intestinal phase of the method.\n\n"
           "CAUTION NaOH (Merck, cat. no. 9141) is corrosive and causes severe skin burns.\n\n"
           "Porcine pepsin (Sigma-Aldrich, cat. no. P7012) is stored at minus twenty degrees.")
    secs[2] = {"title": "Materials", "text": mat}
    at = open_paper_doc(blank, secs)
    next(g for g in at.get("button_group") if g.key == "paper_page").set_value("본문").run()
    next(g for g in at.get("button_group") if g.key == "section_pick").set_value(1).run()
    out = md_text(at)
    i_caution, i_reagent = out.index("주의 · CRITICAL·CAUTION"), out.index("시약·제품 · cat. no.")
    assert i_caution < i_reagent and "<b>Bovine bile</b>" in out and "<b>NaOH</b>" in out
    assert "멈춤 지점 · PAUSE POINT" in out and out.index("멈춤 지점 · PAUSE POINT") > i_reagent   # 빈 카드는 뒤로
    assert re.search(r'<span class="pp-cat">\(.*?cat\. no\. B3883\)</span>', out)            # 품번은 흐리게


def test_resume_where_left_off(blank):
    """다시 연 문서에 지난 위치가 있으면 '이어서 보시겠습니까?' → 그 쪽·절·부분·읽기 모드로."""
    from src import saved as SV
    rec = SV.doc_record("pdf", "A Protocol Paper", protocol_sections(),
                        {"last": {"page": "본문", "body": 1, "part": 1, "mode": "en", "label": "본문 › Procedure (2/2 부분)"}})
    blank.session_state["browser_docs"] = {rec["id"]: rec}
    blank.run()
    out = md_text(blank)
    assert "본문 › Procedure (2/2 부분)" in out and 'pp-doc-blank">A<' in out   # 카드: 그림 없으면 첫 글자
    assert any(b.label == "이어서 보기" for b in blank.button)
    blank.button(key=f"doc_open_{rec['id']}").click().run()
    assert "이어서 보시겠습니까?" in md_text(blank)
    blank.button(key="resume_yes").click().run()
    assert not blank.exception
    ss = blank.session_state
    assert ss["source"]["section"] == "본문 › Procedure" and ss["read_mode"] == "en" and ss["part_pick"] == 1
    assert 'class="pp-no">25<' in md_text(blank)                       # 두 번째 부분(20번째 단계부터)


def test_reading_position_is_saved(blank):
    at = open_paper_doc(blank, protocol_sections())
    next(g for g in at.get("button_group") if g.key == "paper_page").set_value("본문").run()
    next(g for g in at.get("button_group") if g.key == "section_pick").set_value(1).run()
    rec = next(iter(at.session_state["browser_docs"].values()))
    assert rec["last"]["page"] == "본문" and rec["last"]["body"] == 1
    assert rec["last"]["label"].startswith("본문 › Procedure")


def test_doc_thumb_prefers_figure_one():
    import io as _io
    from PIL import Image
    from app import doc_thumb
    from src.tables import TableInfo

    def png(w, h):
        buf = _io.BytesIO()
        Image.new("RGB", (w, h), (200, 210, 230)).save(buf, "PNG")
        return buf.getvalue()
    figs = [TableInfo(2, "Figure 2: big", 1, png(800, 600), kind="figure", width=800, height=600),
            TableInfo(1, "Figure 1: teaser", 3, png(600, 300), kind="figure", width=600, height=300)]
    uri = doc_thumb(figs)
    assert uri.startswith("data:image/jpeg;base64,") and len(uri) < 40_000
    im = Image.open(_io.BytesIO(__import__("base64").b64decode(uri.split(",", 1)[1])))
    assert im.size == (360, 180)                                         # 3쪽의 Figure 1을 골라 360px로 줄임
    assert doc_thumb([]) == ""


def test_hard_words_are_dotted_in_text_and_toggle_off(at):
    """단어표의 어려운 단어가 본문에 점선으로 표시되고, 칩으로 끌 수 있다(팀원 피드백: 본문에 표시가 없음)."""
    at.session_state["input_text"] = ("We separate the proteins with electrophoresis before the analysis. "
                                      "Then we measure the samples with chromatography and compare the results.")
    at.run()
    out = md_text(at)
    assert 'class="pp-m jargon"' in out and "electrophoresis:" in out and "어려운 단어" in out
    assert any("어려운 단어" in o for o in mark_chips(at).options)
    mark_chips(at).unselect("jargon").run()
    assert 'class="pp-m jargon"' not in md_text(at)


def tour_scripts(at):
    return [str(x.proto.srcdoc) for x in at.get("iframe") if "pp-tour" in str(x.proto.srcdoc)]


def test_on_screen_tour_shows_once_then_only_on_request(blank):
    """처음 자료를 열면 실제 화면 요소를 하나씩 강조하는 안내가 한 번 뜨고(건너뛰기 버튼 포함), 끝내거나 건너뛰면
    숨은 '안내 끝' 버튼으로 '봤음'이 저장돼 다시 뜨지 않는다. '사용법 보기'로는 언제든 다시 연다."""
    blank.session_state["browser_loaded"] = True          # 브라우저 저장을 불러온 뒤에만 띄운다(설정을 먼저 알아야 함)
    blank.button(key="demo_btn").click().run()
    js = tour_scripts(blank)
    assert len(js) == 1 and "건너뛰기" in js[0] and ".st-key-card_row" in js[0] and ".st-key-chip_row" in js[0]
    blank.button(key="tour_done").click().run()             # 브라우저의 안내 스크립트가 끝·건너뛰기에서 누르는 버튼
    assert blank.session_state["prefs"]["tutorial_done"] is True and not tour_scripts(blank)
    blank.run()
    assert not tour_scripts(blank)
    blank.button(key="tut_open").click().run()              # 다시 보기
    assert len(tour_scripts(blank)) == 1


def test_tour_waits_for_saved_prefs(at):
    assert not tour_scripts(at)                              # 저장된 설정을 아직 못 불러왔으면 띄우지 않는다


def test_logo_goes_home_and_help_in_sticky_bar(at):
    """로고를 누르면 첫 화면(자료 넣기)으로, 읽던 자료는 남는다. '사용법'은 위에 붙은 막대에 있다."""
    assert any(b.key == "tut_open" for b in at.button)
    text = at.session_state["input_text"]
    at.button(key="go_home").click().run()
    assert not at.exception and at.session_state["show_input"] is True and at.session_state["page"] == "논문 읽기"
    assert 'class="pp-hero-sample"' in md_text(at) and at.session_state["input_text"] == text


def test_dark_mode_button_switches_css_and_is_remembered(blank):
    def style():
        return next(m.value for m in blank.markdown if m.value.lstrip().startswith("<style"))

    assert "(prefers-color-scheme: dark)" in style()                                  # 처음에는 기기 설정을 따른다
    blank.button(key="theme_btn").click().run()
    assert not blank.exception, blank.exception
    assert blank.session_state["prefs"]["theme"] == "dark" and "(min-width: 0)" in style()
    assert "(prefers-color-scheme: dark)" not in style() and blank.button(key="theme_btn").label == "밝게"
    blank.button(key="theme_btn").click().run()
    assert blank.session_state["prefs"]["theme"] == "light" and "(max-width: 0)" in style()
    blank.button(key="demo_btn").click().run()
    next(g for g in blank.get("button_group") if g.key == "theme_pick").set_value("auto").run()   # 읽기 설정에서 되돌리기
    assert blank.session_state["prefs"]["theme"] == "auto" and "(prefers-color-scheme: dark)" in style()


def test_reopened_document_shows_equations_in_place(blank):
    from src import saved as SV

    first = "We compute x_{i} as:"
    rec = SV.doc_record("pdf", "A Math Paper", [
        {"title": "Abstract", "text": first + "\n\nHere x is small.", "eq_at": [[len(first) + 2, 1], [len(first) + 18, 2]]},
        {"title": "1 Introduction", "text": "Retrieval is hard."}], {"eqs": {"1": ["QUJD", 10.0, "(1)"]}})
    blank.session_state["browser_docs"] = {rec["id"]: rec}
    blank.run()
    blank.button(key=f"doc_open_{rec['id']}").click().run()
    assert not blank.exception
    out = "\n".join(m.value for m in blank.markdown)
    assert "x<sub>i</sub>" in out and "_{i}" not in out
    assert out.index("x<sub>i</sub>") < out.index("base64,QUJD") < out.rindex("Here x is small.")
    assert "수식 자리입니다. PDF를 다시 넣으면 보입니다." in out          # 그림이 없는 수식은 자리만 알린다
