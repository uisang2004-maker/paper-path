"""PaperPath — 처음 읽는 영어 논문 도우미 (Streamlit).

실행: .venv/Scripts/python.exe -m streamlit run app.py
외형은 docs/design/paperpath-v03, 기능은 docs/PLAN.md를 따른다.
"""

import base64
import hashlib
import html
import io
import json
import os
import re
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from src import patterns as P
from src import translate as T
from src import usage
from src.collect import ArxivError, fetch_abstract
from src import glossary as G
from src.explain import MAX_TERMS, explain_terms
from src.extract import ROLE_ORDER, analyze
from src.pdf_text import PdfError, extract as extract_pdf
from src.sections import PAGES as PAPER_PAGES, Paper, Section, paper_pages, split_paper
from src.tables import find_floats, first_mentions, mention_keys
from src import saved as SV
from src import store as S
from src import quota as Q
from src import words as W
from src import printout as PO
from src import formulas as F

# 브라우저 저장(localStorage) 컴포넌트: components/browser_store/index.html. 화면에는 보이지 않는다
_browser_store = components.declare_component(
    "browser_store", path=str(Path(__file__).resolve().parent / "components" / "browser_store"))

PAGES = ("논문 읽기", "내 서재", "내 단어장")
SHELVES = {"all": "전체", "reading": "읽는 중", "later": "나중에", "done": "다 읽음"}      # 내 서재에서 나누는 자리
RECENT_DOCS = 3                      # 첫 화면에 보일 최근 논문 수(나머지는 내 서재에서)
WORDS_STEP = 20                      # 내 단어장에 한 번에 보일 단어 수
MODES = ("논문 PDF", "arXiv ID", "텍스트 붙여 넣기")
M_PDF, M_ARXIV, M_PASTE = MODES
MODE_LABEL = {M_PDF: ":material/picture_as_pdf: 논문 PDF", M_ARXIV: ":material/tag: arXiv ID",   # 넣는 방식 버튼에 아이콘
              M_PASTE: ":material/content_paste: 텍스트 붙여 넣기"}
MAX_PASTE = 20000
MAX_PDF_MB = 20
CHIPS = (("abbr", "약어", "blue"), ("hedge", "추측·가능성", "amber"), ("confident", "확신", "teal"),
         ("reference", "참조", "violet"), ("definition", "용어 설명", "blue"), ("term", "반복 용어", "blue"),
         ("number", "수치", "teal"), ("jargon", "어려운 단어", "gray"))
CHIP_RULE = {"abbr": "ABBR", "hedge": "HEDGE", "confident": "CONFIDENT", "reference": "REFERENCE",
             "definition": "DEFINITION", "term": "TERM", "number": "NUMBER", "jargon": "JARGON"}     # 칩 → 켜고 끌 규칙
CHIP_COLOR = {"blue": "blue", "amber": "orange", "teal": "green", "violet": "violet", "gray": "gray"}
JARGON_RULE = "JARGON"                # 단어표의 어려운 단어(wordfreq 기준)를 본문에 점선으로. 정규식 규칙이 아니라 화면 표시 켜고 끄기
SK_CLAMP_CHARS = 200                 # 뼈대 카드 문장이 이보다 길면 4줄까지만 보이고 '전체 보기'
GLOSS_PREVIEW = 8                    # 단어표는 처음 8개만 보이고 나머지는 '전체 단어표 보기'로
TIMES = re.compile(r"(\d+)번")      # 반복 용어 표시 설명에서 등장 횟수
READ_MODES = ("side", "pair", "en", "ko")      # 읽기 모드: 한영 나란히 / 문장마다 한영 / 원문만 / 한국어만
READ_MODE_LABEL = {"side": "한영 나란히", "pair": "문장마다 한영", "en": "영어 원문만", "ko": "한국어만"}

# 화면 예시용으로 직접 작성한 문단(실제 논문 아님). v03 시안과 같은 문장이다.
DEMO_TEXT = (
    "Retrieval-augmented generation (RAG) can ground language models in external documents, but selecting "
    "reliable evidence remains challenging. To address this issue, we introduce a lightweight reranking module "
    "that scores retrieved passages using contextual relevance. Experiments on three public benchmarks show that "
    "the proposed module significantly improves retrieval precision by 8.4% compared with the baseline. These "
    "findings suggest that a compact reranker may help smaller models use evidence more consistently [4]."
)

KIND_META = {
    "problem": ("문제", "blue"),
    "method": ("방법", "teal"),
    "result": ("결과", "violet"),
}
BASIS_TEXT = {"signal": "신호 문구", "position": "위치 추정", "none": "없음"}
MARK_LABEL = {"abbr": "약어", "abbr-missing": "약어", "hedge": "추측·가능성", "confident": "확신", "reference": "참조",
              "definition": "용어 설명", "number": "수치 근거", "term": "반복 용어", "jargon": "어려운 단어"}
CAT_RULE = {"abbr": "ABBR", "abbr-missing": "ABBR", "hedge": "HEDGE", "confident": "CONFIDENT", "reference": "REFERENCE",
            "definition": "DEFINITION", "number": "NUMBER", "term": "TERM", "jargon": "JARGON"}
UL_TITLE = {"problem": "무엇이 어려운지 밝힌 부분", "method": "무엇을 만들었는지 밝힌 부분",
            "result": "무엇을 발견했는지 밝힌 부분", "def": "용어 설명"}

ICON = {
    "doc": '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h6"/></svg>',
    "search": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="11" cy="11" r="6"/><path d="m20 20-4-4M11 8v6M8 11h6"/></svg>',
    "shield": '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3 5 6v6c0 4 3 7 7 9 4-2 7-5 7-9V6z"/><path d="m9 12 2 2 4-4"/></svg>',
    "info": '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/></svg>',
    "list": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M5 7h14M5 12h9M5 17h11"/><circle cx="18" cy="17" r="2"/></svg>',
    "rule": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m4 18 5-12 4 9 3-5 4 8"/></svg>',
}

# 화면 스타일은 src/ui/style.css에 따로 둔다(app.py를 짧게, CSS는 CSS 파일로)
CSS = "<style>\n" + (Path(__file__).parent / "src" / "ui" / "style.css").read_text(encoding="utf-8") + "</style>\n"


# 화면 밝기: 기기 설정을 따르거나(auto) 직접 고른다(light·dark). 고른 값은 이 브라우저·내 계정에 기억한다
THEMES = {"auto": "기기 설정", "light": "밝게", "dark": "어둡게"}
THEME_COOKIE = "pp_theme"              # 다음에 열 때 첫 화면부터 맞추려고(브라우저 저장은 첫 화면을 그린 뒤에야 읽힌다)
DARK_QUERY = "(prefers-color-scheme: dark)"


def theme_mode() -> str:
    """지금 고른 밝기. 저장된 설정을 아직 읽기 전(첫 화면)에는 쿠키로 안다."""
    mode = st.session_state.get("prefs", {}).get("theme") or st.context.cookies.get(THEME_COOKIE)
    return mode if mode in THEMES else "auto"


def css_for(mode: str) -> str:
    """style.css의 어두운 화면 규칙(@media …dark)을, 어둡게면 늘 적용되게, 밝게면 적용되지 않게 조건만 바꾼다."""
    always = {"dark": "(min-width: 0)", "light": "(max-width: 0)"}
    return CSS.replace(DARK_QUERY, always[mode]) if mode in always else CSS


def is_dark() -> bool:
    """지금 화면이 어두운가(기기 설정을 따를 때는 브라우저가 알려 준 값)."""
    mode = theme_mode()
    return mode == "dark" or (mode == "auto" and st.context.theme.type == "dark")


def toggle_dark() -> None:
    set_pref("theme", "light" if is_dark() else "dark")


def on_theme_pick() -> None:
    if st.session_state.get("theme_pick"):
        set_pref("theme", st.session_state.theme_pick)


# Streamlit 기본 부품(버튼·입력 칸)의 색은 Streamlit 테마를 따른다. 파이썬으로는 바꿀 수 없어, 화면에 숨겨 둔 앱 메뉴의
# System·Light·Dark 버튼을 대신 누른다(새로고침이 없어 읽던 자리가 남는다). 메뉴를 찾지 못하면 저장만 해 다음에 열 때 맞춘다
THEME_CORE = """(function () {
  const want = "__WANT__", D = document;
  D.cookie = "__COOKIE__=__MODE__; path=/; max-age=31536000; SameSite=Lax";
  const item = () => D.querySelector('[data-testid="stMainMenuItem-theme-' + want + '"]');
  const menu = D.querySelector('button[data-testid="stMainMenuButton"]');
  const later = () => { try { localStorage.setItem("stActiveTheme-" + location.pathname + "-v2", JSON.stringify(want)); } catch (e) {} };
  if (!menu) { later(); return; }
  const focus = D.activeElement;
  if (!item()) menu.click();
  let n = 0;
  const t = setInterval(function () {
    const it = item();
    if (!it && ++n < 80) return;
    clearInterval(t);
    if (it) it.click(); else later();
    setTimeout(function () { if (item()) menu.click(); if (focus && focus.focus) focus.focus({ preventScroll: true }); }, 60);
  }, 25);
})();"""


def apply_theme(mode: str) -> None:
    """고른 밝기가 바뀌었을 때만 Streamlit 기본 부품의 색도 맞춘다(쿠키에 같은 값이 있으면 이미 맞춰져 있다)."""
    ss = st.session_state
    if ss.setdefault("theme_applied", st.context.cookies.get(THEME_COOKIE) or "auto") == mode:
        return
    ss.theme_applied = mode
    want = {"auto": "System", "light": "Light", "dark": "Dark"}[mode]
    code = THEME_CORE.replace("__WANT__", want).replace("__COOKIE__", THEME_COOKIE).replace("__MODE__", mode)
    components.html(TOUR_JS.replace("__CODE__", json.dumps(code)), height=0)


# ================================================================ 상태

def init_state() -> None:
    ss = st.session_state
    ss.setdefault("page", PAGES[0])
    ss.setdefault("input_mode", M_PDF)
    ss.setdefault("arxiv_id", "")
    ss.setdefault("paste_text", "")
    ss.setdefault("input_text", "")         # 자료를 넣기 전에는 비어 있고, 아래 결과 창들을 그리지 않는다
    ss.setdefault("source", {"kind": "none"})
    ss.setdefault("active_rules", set(P.DEFAULT_ACTIVE_RULES) | {JARGON_RULE})
    ss.setdefault("translations", {})
    ss.setdefault("show_steps", False)
    ss.setdefault("show_translation", True)
    ss.setdefault("input_error", None)
    ss.setdefault("deepl_calls", 0)
    ss.setdefault("paper", None)              # PDF에서 나눈 절 목록(src.sections.Paper). 파일 자체는 저장하지 않는다
    ss.setdefault("paper_cur", "초록")        # PDF 논문에서 지금 보는 쪽(초록·본문·결론)
    ss.setdefault("body_cur", 0)              # 본문 쪽에서 지금 보는 절 번호
    ss.setdefault("show_input", True)         # 자료를 넣으면 입력 칸을 닫고, '다시 넣기'로 다시 연다
    ss.setdefault("ai_gloss", {})             # {글 해시: {단어: AI 풀이}}
    ss.setdefault("saved_sig", {})            # 이 브라우저에 저장했거나 불러온 글: 해시 → 저장 표시(src.saved.signature)
    ss.setdefault("browser_ver", 0)           # 브라우저 저장 요청 번호(바뀔 때만 컴포넌트가 저장한다)
    ss.setdefault("browser_loaded", False)    # 이 화면을 연 뒤 브라우저에 저장된 결과를 불러왔는지
    ss.setdefault("browser_keys", set())      # 지금 이 브라우저에 저장돼 있는 글 해시(화면 표시용)
    ss.setdefault("browser_docs", {})         # 이 브라우저에 저장된 '다시 열 문서' {id: 기록}(src.saved.doc_record)
    ss.setdefault("docs_pending", {})         # 다음 실행에 브라우저에 저장할 문서
    ss.setdefault("docs_delete", [])          # 다음 실행에 브라우저에서 지울 문서 id
    ss.setdefault("account_loaded", False)    # 로그인 뒤 내 계정 저장소에서 불러왔는지
    ss.setdefault("account_sig", {})          # 내 계정에 올린 결과 항목: 해시 → 저장 표시
    ss.setdefault("account_docs", {})         # 내 계정에 올린 문서: id → (저장 시각, 지난 위치)
    ss.setdefault("prefs", {})                # 사용 안내를 봤는지 등(이 브라우저·내 계정)
    ss.setdefault("prefs_pending", {})
    ss.setdefault("account_msg", None)        # 내 계정 저장소 오류 안내
    ss.setdefault("current_doc", None)        # 지금 읽는 문서 id(번역 한도를 세는 단위, src/quota.py)
    ss.setdefault("guest_chars", 0)           # 로그인하지 않고 이 화면에서 번역한 글자 수(맛보기 한도)


@st.cache_resource
def engine_ok() -> bool:
    try:
        return analyze("We introduce a method (ABC) that may work [1].").sentences != []
    except Exception:
        return False


def text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@contextmanager
def busy(text: str, stoppable: bool = False):
    """기다리는 동안 화면 한가운데에 도는 고리와 지금 하는 일을 보여 준다. 예: say("표를 찾는 중 3/16쪽", 3 / 16).
    stoppable이면 '그만하기' 버튼도 둔다(누르면 Streamlit이 이 실행을 멈추고 화면을 다시 그린다)."""
    box = st.empty()
    with box.container(), st.container(key="busy_box"), st.container(key="busy_card"):
        st.markdown('<div class="pp-spin" aria-hidden="true"></div>', unsafe_allow_html=True)
        slot = st.empty()                  # 글만 바꿔 고리가 처음부터 다시 돌지 않게 한다
        if stoppable:
            st.button("그만하기", key="busy_stop", type="tertiary")

    def say(now: str, part: float | None = None) -> None:
        bar = "" if part is None else f'<div class="pp-busy-bar"><i style="width:{min(max(part, 0), 1) * 100:.0f}%"></i></div>'
        slot.markdown(f'<div class="pp-busy-text" role="status">{esc(now)}</div>{bar}', unsafe_allow_html=True)

    say(text)
    try:
        yield say
    except Exception:
        box.empty()
        raise
    box.empty()


def go_page(name: str) -> None:
    st.session_state.page = name


def load_demo() -> None:
    st.session_state.input_text = DEMO_TEXT
    st.session_state.source = {"kind": "demo"}
    st.session_state.input_error = None
    st.session_state.paper = None
    st.session_state.show_input = False


def set_view() -> None:
    """지금 고른 쪽(초록·본문·결론)과 본문 절에 맞춰 읽을 글을 바꾼다. 번역은 글마다 따로 남는다."""
    ss = st.session_state
    pages = paper_pages(ss.paper)
    page = ss.paper_cur if ss.paper_cur in pages else next(iter(pages))
    ids = pages[page]
    if page == "본문":
        ids = [ids[min(ss.body_cur, len(ids) - 1)]]
    secs = [ss.paper.sections[i] for i in ids]
    ss.input_text = "\n\n".join(s.text for s in secs)        # 결론 쪽은 Discussion·Conclusion을 이어 붙인다
    label = page if page != "본문" else f"본문 › {secs[0].title}"
    if page != "본문" and (len(secs) > 1 or page != "초록"):
        label += " (" + ", ".join(s.title for s in secs) + ")"
    ss.source = {**ss.source, "section": label, "section_ids": ids, "page": page}


def on_page_change() -> None:
    ss = st.session_state
    if ss.paper_page is not None:          # 같은 버튼을 다시 눌러 선택이 풀리면 지금 쪽을 유지
        ss.paper_cur = ss.paper_page
    set_view()
    track_position(new_section=True)


def pick_section() -> None:
    ss = st.session_state
    if ss.section_pick is not None:
        ss.body_cur = ss.section_pick
    set_view()
    track_position(new_section=True)


def set_show_input(on: bool) -> None:
    st.session_state.show_input = on
    st.session_state.input_error = None


def loaded_bar(a) -> None:
    """자료를 넣은 뒤 맨 위에 붙어 있는 막대: 지금 읽는 자료, 사용법, 약어·어려운 단어 팝오버, 결과 파일, 다시 넣기.
    스크롤해도 따라오므로 읽는 도중에 약어·어려운 단어를 바로 펼쳐 볼 수 있다."""
    with st.container(key="loaded_bar"):
        c1, c5, c4, c3, c2 = st.columns([2.9, 0.95, 1.15, 1.3, 1], vertical_alignment="center")
        with c4.popover("약어·단어·규칙", icon=":material/menu_book:", use_container_width=True):
            reading_helper(a)
        c5.button("사용법", key="tut_open", icon=":material/help:", on_click=open_tutorial, use_container_width=True,
                  help="화면을 하나씩 짚어 가며 기능을 알려 줍니다")   # 스크롤해도 늘 보이게 위 막대에
        c1.markdown(f'<div class="pp-loaded"><span class="pp-loaded-label">지금 읽는 자료</span>'
                    f'<span class="pp-loaded-src">{esc(source_flag())}</span>'
                    f'<a class="pp-jump" href="#pp-03">03 자료로 ↓</a></div>', unsafe_allow_html=True)
        ss = st.session_state
        items = SV.pack_items(ss.translations, ss.ai_gloss)
        c3.download_button("결과 파일 내려받기", SV.to_file(items, ss.source.get("title", ""), ss.browser_docs, my_words()),
                           file_name="paperpath_results.json", mime="application/json", key="saved_dl",
                           icon=":material/download:", use_container_width=True, disabled=not items,
                           help="번역·뜻 풀이 결과와 단어장을 파일로 받습니다. 다른 PC의 '내 서재'에서 불러오면 다시 번역하지 않습니다.")
        c2.button("다시 넣기", key="reinput_btn", icon=":material/upload_file:", use_container_width=True,
                  on_click=set_show_input, args=(True,), help="다른 PDF·arXiv ID·텍스트를 넣습니다")
        # 논문을 어디까지 읽었는지: 막대 아래 가는 진행선(초록 → 본문 절 → 결론). PDF 논문일 때만
        stops = reading_stops()
        at = stop_now(stops) if stops else None
        if at is not None and len(stops) > 1:
            pct = round((at + 1) / len(stops) * 100)
            st.markdown(f'<div class="pp-progress" role="progressbar" aria-label="논문 읽은 위치" aria-valuemin="1" '
                        f'aria-valuemax="{len(stops)}" aria-valuenow="{at + 1}" '
                        f'title="논문 순서 {at + 1} / {len(stops)} · {esc(stops[at][2])}">'
                        f'<span style="width:{pct}%"></span></div>', unsafe_allow_html=True)


def reading_helper(a) -> None:
    """'약어·단어·규칙' 팝오버(고정 막대): 이 글의 약어, 어려운 단어 상위 8개(뜻과 함께), 걸린 규칙 근거."""
    ss = st.session_state
    tr = ss.translations.get((text_key(a.text), True))
    rows = new_to_me(G.build(a, G.korean_marks(tr)))
    meanings = ss.ai_gloss.get(text_key(a.text))
    if meanings:
        G.apply_ai(rows, meanings)
    st.markdown(f"**어려운 단어** · {len(rows)}개")
    if rows:
        lines = []
        for e in rows[:GLOSS_PREVIEW]:
            mean = e.ai_meaning or (e.explanation if e.explanation and "정의를 찾지" not in e.explanation else "") or e.korean
            lines.append(f"- **{e.term}**" + (f" — {mean}" if mean else ""))
        st.markdown("\n".join(lines))
        st.caption("전체 목록은 아래 '03 이해를 돕는 자료 → 어려운 단어' 탭에 있습니다. 뜻은 참고용입니다.")
    else:
        st.caption("이 글에는 한국어로 옮겨도 안 풀릴 전문용어가 없습니다.")
    word_picker(a, rows, "pick_bar")
    st.markdown("**약어**")
    if a.acronyms:
        st.markdown("\n".join(f"- **{k}** → {v or '이 글에서 정의를 찾지 못함'}" for k, v in a.acronyms.items()))
    else:
        st.caption("이 글에는 약어가 없습니다.")
    rule_summary(a)


def word_picker(a, rows, key: str) -> None:
    """단어장에 담기: 이 글의 어려운 단어를 누르면 뜻·문장·논문 제목과 함께 담기고, 다시 누르면 빠진다.
    목록에 없는 단어는 아래 칸에 적어 담는다. 위 막대 팝오버와 단어표 두 곳에 같은 것을 둔다(key만 다름)."""
    ss = st.session_state
    facts = {}                             # 단어 → 담을 내용
    for e in rows:
        sent = a.sentences[e.first_sentence - 1].text if e.first_sentence else ""
        known = e.explanation if e.explanation and "정의를 찾지" not in e.explanation else ""
        facts[e.term] = {"mean": e.ai_meaning or known or e.korean, "sent": sent, "title": ss.source.get("title", "")}
    words = my_words()
    fill = {t: f for t, f in facts.items() if f["mean"] and (w := words.get(W.key(t))) and not w.get("gone") and not w["mean"]}
    for t, f in fill.items():              # 뜻 없이 담아 둔 단어는 번역·뜻 풀이를 받은 뒤 채운다
        words = W.put(words, t, mean=f["mean"])
    if fill:
        set_words(words)
    if facts:
        ss[key] = [t for t in facts if (w := words.get(W.key(t))) and w.get("state") == W.LEARN]
        st.pills("단어장에 담기", list(facts), selection_mode="multi", key=key, on_change=on_pick, args=(key, facts),
                 help="누르면 내 단어장에 담기고, 다시 누르면 빠집니다")
    st.text_input("다른 단어 담기" if facts else "단어장에 담기", key=f"{key}_new", placeholder="본문에 나온 단어를 적고 Enter",
                  on_change=on_pick_new, args=(f"{key}_new", a))
    if ss.get("pick_msg"):
        st.caption(ss.pick_msg)


def on_pick(key: str, facts: dict) -> None:
    ss = st.session_state
    words, chosen = my_words(), set(ss.get(key) or [])
    for t, f in facts.items():
        w = words.get(W.key(t)) or {}
        saved = w.get("state") == W.LEARN
        if t in chosen and not saved:
            words = W.put(words, t, state=W.LEARN, **f)
        elif t not in chosen and saved:
            words = W.remove(words, [W.key(t)])
    set_words(words)
    ss.pick_msg = None


def on_pick_new(key: str, a) -> None:
    ss = st.session_state
    term = (ss.get(key) or "").strip()
    ss[key] = ""
    if not term or not W.key(term):
        return
    hit = re.search(rf"(?<![A-Za-z]){re.escape(term)}", a.text, re.I)
    sent = next((x.text for x in a.sentences if hit and x.start <= hit.start() < x.end), "")
    set_words(W.put(my_words(), term, state=W.LEARN, sent=sent, title=ss.source.get("title", ""),
                    mean=ss.get("term_tips", {}).get(text_key(a.text), {}).get(G.term_key(term), "")))
    ss.pick_msg = f"'{term}'을(를) 담았습니다." + ("" if sent else " 이 글에서는 찾지 못해 문장 없이 담았습니다.")


def rule_summary(a) -> None:
    """팝오버의 '규칙 근거': 이 글에서 걸린 표시 종류마다 개수·규칙 이름·예시 표현 두 개(정규식이 찾은 그대로)."""
    groups: dict[str, list[str]] = {}
    for m in a.marks:
        phrase = a.text[m.start:m.end]
        lst = groups.setdefault(m.category, [])
        if phrase not in lst:
            lst.append(phrase)
    st.markdown(f"**규칙 근거** · {sum(len(v) for v in groups.values())}개 표현")
    if not groups:
        st.caption("이 글에서 걸린 규칙이 없습니다.")
        return
    order = [c for c in MARK_LABEL if c in groups]
    st.markdown("\n".join(f"- **{MARK_LABEL[c]}** `{CAT_RULE[c]}` · {len(groups[c])}개 — "
                          + ", ".join(f"_{x[:30]}_" for x in groups[c][:2]) for c in order))
    st.caption("각 규칙의 정규식·예시·일부러 놓치는 경우는 아래 '03 이해를 돕는 자료 → 약어·규칙 근거'의 '규칙 보기'에 있습니다.")


DOC_CARDS_PER_ROW = 3


def shelf_of(d: dict) -> str:
    return d.get("shelf") if d.get("shelf") in ("later", "done") else "reading"


def doc_place(d: dict) -> tuple[int, int]:
    """PDF 논문을 어디까지 읽었는지: (몇 번째 절, 전체 절). 아직 옮겨 다닌 적이 없으면 0번째."""
    if d["kind"] != "pdf":
        return 0, 0
    pages = paper_pages(paper_from_doc(d))
    stops = [(p, j if p == "본문" else 0) for p, ids in pages.items() for j in range(len(ids) if p == "본문" else 1)]
    last = d.get("last") or {}
    here = (last.get("page"), int(last.get("body") or 0) if last.get("page") == "본문" else 0)
    return (stops.index(here) + 1 if here in stops else 0), len(stops)


def doc_card(d: dict) -> str:
    """논문 카드: 대표 그림(없으면 제목 첫 글자), 제목, 종류·날짜·번역된 절, 읽은 위치 막대."""
    done, total = doc_progress(d)
    when = time.strftime("%Y.%m.%d", time.localtime(d.get("ts", 0)))
    kind = {"pdf": "PDF", "arxiv": "arXiv", "paste": "붙여 넣은 글"}[d["kind"]]
    title = d.get("title") or "제목 없음"
    thumb = d.get("thumb") or ""
    if thumb.startswith("data:image/jpeg;base64,"):
        pic = f'<div class="pp-doc-thumb" style="background-image:url({thumb})"></div>'
    else:
        initial = next((ch for ch in title if ch.isalnum()), "P").upper()
        pic = f'<div class="pp-doc-thumb pp-doc-blank">{esc(initial)}</div>'
    at, n = doc_place(d)
    last = (d.get("last") or {}).get("label")
    if shelf_of(d) == "done":
        where, at = "다 읽음", n or 1
    elif last:
        where = (f"{at}/{n}절 · " if at else "") + last
    else:
        where = "나중에 읽기" if shelf_of(d) == "later" else "아직 읽기 전"
    bar = f'<div class="pp-doc-bar"><i style="width:{round(at / max(n, 1) * 100)}%"></i></div>'
    return (f'<div class="pp-doc-card">{pic}<div class="pp-doc-body"><div class="pp-doc-title" title="{esc(title)}">'
            f'{esc(title)}</div><div class="pp-meta">{kind} · {when} · 번역 {done}/{total}절</div>'
            f'<div class="pp-doc-last" title="{esc(where)}">{esc(where)}</div>{bar}</div></div>')


def my_docs() -> list[dict]:
    """저장된 논문, 최근에 연 순서."""
    return sorted(st.session_state.browser_docs.values(), key=lambda d: -d.get("ts", 0))


def doc_grid(docs: list[dict], manage: bool) -> None:
    """한 줄에 카드 3장. manage면 '관리'(자리 옮기기·삭제)도 둔다(내 서재)."""
    for row in range(0, len(docs), DOC_CARDS_PER_ROW):
        cols = st.columns(DOC_CARDS_PER_ROW)
        for col, d in zip(cols, docs[row:row + DOC_CARDS_PER_ROW]):
            with col.container(key=f"doc_card_{d['id']}"):
                st.markdown(doc_card(d), unsafe_allow_html=True)
                b1, b2 = st.columns([1.5, 1], vertical_alignment="center") if manage else (st.columns(1)[0], None)
                b1.button("이어서 보기" if d.get("last") else "열기", key=f"doc_open_{d['id']}", on_click=open_doc,
                          args=(d["id"],), type="primary", use_container_width=True,
                          icon=":material/play_arrow:" if d.get("last") else ":material/menu_book:")
                if b2 is not None:
                    with b2.popover("관리", use_container_width=True):
                        key = f"doc_shelf_{d['id']}"
                        st.session_state[key] = shelf_of(d)
                        st.segmented_control("어디에 둘까요", [k for k in SHELVES if k != "all"], key=key, format_func=SHELVES.get,
                                             on_change=on_shelf, args=(d["id"], key))
                        st.button("서재에서 지우기", key=f"doc_del_{d['id']}", on_click=delete_doc, args=(d["id"],),
                                  type="tertiary", icon=":material/delete:", help="저장된 글과 읽은 위치를 지웁니다. 번역은 남습니다")


def on_shelf(doc_id: str, key: str) -> None:
    ss = st.session_state
    rec = ss.browser_docs.get(doc_id)
    if rec and ss.get(key):                # 같은 버튼을 다시 눌러 선택이 풀리면 그대로 둔다
        ss.browser_docs[doc_id] = ss.docs_pending[doc_id] = {**rec, "shelf": ss[key]}


def recent_panel() -> None:
    """첫 화면 입력 칸 아래: 최근에 읽은 논문 몇 편과 내 서재로 가는 버튼."""
    docs = [d for d in my_docs() if shelf_of(d) != "done"][:RECENT_DOCS]
    if not docs:
        return
    with st.container(key="recent_head", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.markdown('<div class="pp-sub-title">최근에 읽은 논문</div>', unsafe_allow_html=True)
        st.button(f"내 서재 보기 ({len(st.session_state.browser_docs)}편)", key="to_library", type="tertiary", on_click=go_page,
                  args=(PAGES[1],), icon=":material/shelves:")
    doc_grid(docs, manage=False)


def remember_doc(rec: dict, current: bool = False) -> None:
    """읽은 문서를 '저장된 문서'에 넣는다(다음 실행에서 브라우저에 저장). current: 지금 읽기 시작한 문서(번역 한도를 셀 문서)."""
    ss = st.session_state
    old = ss.browser_docs.get(rec["id"]) or {}
    rec = {**{k: old[k] for k in ("last", "shelf", "thumb") if k in old}, **rec}     # 같은 PDF를 다시 넣어도 읽은 위치·자리를 지킨다
    ss.browser_docs[rec["id"]] = rec
    ss.docs_pending[rec["id"]] = rec
    if current:
        ss.current_doc = rec["id"]


def doc_texts(rec: dict) -> list[str]:
    """문서를 열었을 때 읽게 되는 글들(PDF면 초록·본문 절마다·결론 묶음). 번역이 저장돼 있는지 세는 데 쓴다."""
    if rec["kind"] != "pdf":
        return [s["text"] for s in rec["sections"]]
    return paper_texts(paper_from_doc(rec))


def paper_texts(paper: Paper) -> list[str]:
    """논문을 읽는 순서대로 초록·본문 절마다·결론 묶음의 글(reading_stops와 같은 순서)."""
    out = []
    for page, ids in paper_pages(paper).items():
        if page == "본문":
            out += [paper.sections[i].text for i in ids]
        else:
            out.append("\n\n".join(paper.sections[i].text for i in ids))
    return out


def doc_progress(rec: dict) -> tuple[int, int]:
    texts = doc_texts(rec)
    ss = st.session_state
    return sum((SV.text_hash(t), True) in ss.translations for t in texts), len(texts)


def paper_from_doc(rec: dict) -> Paper:
    return Paper(title=rec.get("title", ""), notes=list(rec.get("notes") or []),
                 sections=[Section(s.get("title", ""), text=s["text"], subheads=list(s.get("subheads") or []),
                                   sub_at=[int(x) for x in (s.get("sub_at") or [])],
                                   eq_at=[list(x) for x in (s.get("eq_at") or [])])
                           for s in rec["sections"]])


def open_doc(doc_id: str) -> None:
    """저장된 문서 다시 열기: PDF 없이 절 글자로 다시 만든다. 표·그림 이미지는 PDF를 다시 넣어야 보인다."""
    ss = st.session_state
    rec = ss.browser_docs.get(doc_id)
    if not rec:
        return
    rec = {**rec, "ts": time.time(), "shelf": "done" if shelf_of(rec) == "done" else "reading"}    # '나중에' 둔 논문을 열면 '읽는 중'으로
    remember_doc(rec, current=True)        # 최근에 연 문서가 위로 오게
    ss.page = PAGES[0]                     # 내 서재에서 열었으면 읽기 화면으로
    ss.input_error = None
    ss.paper_tables, ss.paper_figures, ss.paper_eqs = [], [], dict(rec.get("eqs") or {})
    if rec["kind"] == "pdf":
        paper = paper_from_doc(rec)
        if "표·그림은 PDF를 다시 넣으면 보입니다." not in paper.notes:
            paper.notes.append("표·그림은 PDF를 다시 넣으면 보입니다.")
        ss.paper = paper
        ss.paper_page_count = None                 # 다시 연 문서는 PDF 쪽 수를 모른다(앞 PDF의 쪽 수가 남지 않게)
        ss.paper_cur, ss.body_cur = PAPER_PAGES[0], 0
        for k in ("paper_page", "section_pick"):
            ss.pop(k, None)
        ss.source = {"kind": "pdf", "title": paper.title}
        set_view()
        last = rec.get("last")
        ss.resume_offer = ({"doc": doc_id, **last}
                           if last and (last.get("page") != PAPER_PAGES[0] or last.get("body") or last.get("part")) else None)
    else:
        ss.resume_offer = None
        ss.paper = None
        ss.input_text = rec["sections"][0]["text"]
        ss.source = ({"kind": "arxiv", "id": rec.get("arxiv_id", ""), "title": rec.get("title", "")}
                     if rec["kind"] == "arxiv" else {"kind": "paste"})
    ss.show_input = False


TOUR_STEPS = (
    # (가리킬 화면 요소 CSS 선택자, 제목, 설명) — 실제 화면 위에서 하나씩 강조하며 보여 준다
    (".st-key-card_row", "먼저 읽을 3줄 뼈대",
     "이 글의 <b>문제, 방법, 결과</b> 문장입니다. 정규식이 신호 문구(<i>we propose</i>, <i>results show</i>…)로 찾았고, "
     "진한 밑줄은 그 문장의 핵심 내용입니다. 오른쪽 위의 '신호 문구로 찾음'은 확실한 문장이고, '추정'이 붙은 것은 위치로 고른 문장입니다."),
    (".st-key-chip_row", "표시 켜고 끄기",
     "색마다 뜻이 있습니다: <b>파랑</b> 약어·용어 설명, <b>노랑</b> 추측·가능성, <b>초록</b> 확신·수치, <b>보라</b> 참조, "
     "보라 <b>점선</b> 어려운 단어. 칩을 누르면 그 표시만 꺼지고, 다시 누르면 켜집니다."),
    (".pp-sents .pp-m", "마우스를 올려 보십시오",
     "표시된 말에 마우스를 올리면(휴대폰은 누르면) <b>뜻 · 규칙 · 이 글에 나온 횟수</b>가 뜹니다. 'Table 2'·'Fig. 3'을 누르면 "
     "그 표·그림이 떠서 <b>보면서 읽거나 그 위치로 이동</b>할 수 있습니다."),
    (".st-key-read_mode_bar", "읽기 모드",
     "<b>한영 나란히 · 문장마다 한영 · 영어만 · 한국어만</b> 중에서 고릅니다. 번역하기를 누르면 문장마다 한국어가 붙습니다 "
     "(AI 번역, 참고용)."),
    (".st-key-part_bar", "긴 절은 나눠 읽기",
     "40문장이 넘는 절은 <b>소제목 단위</b>로 나뉩니다. 여기서 고르거나 글 아래 <b>◀ 이전 · 다음 ▶</b>으로 넘깁니다."),
    (".st-key-loaded_bar [data-testid='stPopover']", "약어·단어·규칙",
     "스크롤 위치와 상관없이 이 글의 <b>약어 · 어려운 단어 · 걸린 규칙</b>을 바로 펼쳐 볼 수 있습니다. "
     "전체 단어표와 흐름도는 맨 아래 <b>03</b>에 있습니다."),
    (".st-key-tut_open", "언제든 다시 보기",
     "읽던 곳은 자동으로 저장돼서 다음에 '저장된 문서'에서 <b>이어서 보기</b>를 고를 수 있습니다. "
     "이 안내는 위 막대의 <b>'사용법'</b>으로 언제든 다시 볼 수 있습니다."),
)

TOUR_CORE = r"""
(function () {
  const W = window, D = document, STEPS = __STEPS__, NONCE = "__NONCE__";
  const old = D.getElementById("pp-tour");
  if (old && old.dataset.nonce === NONCE) return;
  if (old) old.remove();
  D.querySelectorAll(".pp-tour-on").forEach(e => e.classList.remove("pp-tour-on"));
  const css = D.getElementById("pp-tour-css") || D.head.appendChild(Object.assign(D.createElement("style"), {id: "pp-tour-css"}));
  css.textContent = `
    #pp-tour-hole { position:fixed; z-index:100000; border-radius:12px; pointer-events:none;
      transition:left .2s ease-out, top .2s ease-out, width .2s ease-out, height .2s ease-out;
      box-shadow:0 0 0 9999px rgba(15,30,50,.55), 0 0 0 3px #ffd84d, 0 0 26px 8px rgba(255,216,77,.75); }
    #pp-tour-card { position:fixed; z-index:100001; width:min(380px, calc(100vw - 32px)); background:var(--paper, #fff); border-radius:12px;
      box-shadow:0 12px 36px rgba(0,0,0,.28); padding:16px 20px 16px; font-family:Pretendard, 'Malgun Gothic', sans-serif; }
    #pp-tour-card .n { font-size:12px; font-weight:700; color:var(--link, #2a5d8f); font-variant-numeric:tabular-nums; }
    #pp-tour-card .t { font-size:18px; font-weight:700; color:var(--ink, #1b2733); margin:2px 0 8px; text-wrap:balance; }
    #pp-tour-card .b { font-size:14px; line-height:1.6; color:var(--text, #34404c); text-wrap:pretty; }
    #pp-tour-card .row { display:flex; justify-content:space-between; align-items:center; margin-top:12px; gap:8px; }
    #pp-tour-card button { border:0; border-radius:8px; padding:8px 16px; min-height:36px; font-weight:700; font-size:13px; cursor:pointer;
      transition:background-color .15s ease-out; }
    #pp-tour-card .skip { background:transparent; color:var(--pencil, #52606d); padding-left:0; }
    #pp-tour-card .prev { background:var(--wash, #f4f6f8); color:var(--ink, #1b2733); }
    #pp-tour-card .next { background:var(--action, #1f3a5f); color:#fff; }
    .pp-tour-on { background:#fff3b8 !important; border-radius:4px; animation:pp-tour-pulse 1.1s ease-in-out infinite; }
    @media (prefers-reduced-motion: reduce) {      /* 움직임 줄이기: 깜빡임·미끄러짐 없이 테두리만 */
      .pp-tour-on { animation:none; box-shadow:0 0 0 3px #ffd84d; }
      #pp-tour-hole, #pp-tour-card button { transition:none; } }
    @keyframes pp-tour-pulse { 0%,100% { box-shadow:0 0 0 2px #ffd84d, 0 0 10px 3px rgba(255,216,77,.8); }
                               50% { box-shadow:0 0 0 4px #ffd84d, 0 0 22px 8px rgba(255,216,77,.95); } }
    .pp-m.pp-tour-on::after { content: attr(data-tip); position:absolute; left:0; bottom:calc(100% + 8px); z-index:20;
      background:#17293f; color:#fff; font-size:12px; font-weight:400; line-height:1.5; padding:8px 8px; border-radius:8px;
      width:max-content; max-width:300px; white-space:normal; box-shadow:0 6px 16px rgba(0,0,0,.18); }
    .st-key-card_row, .st-key-chip_row, .st-key-read_mode_bar, .st-key-part_bar, .st-key-tut_open, .pp-sents .pp-m {
      scroll-margin-top:110px; scroll-margin-bottom:260px; }`;
  const root = Object.assign(D.createElement("div"), {id: "pp-tour"}); root.dataset.nonce = NONCE;
  root.innerHTML = '<div id="pp-tour-hole"></div><div id="pp-tour-card"><div class="n"></div><div class="t"></div>' +
    '<div class="b"></div><div class="row"><button class="skip">건너뛰기</button><span>' +
    '<button class="prev">◀ 이전</button> <button class="next">다음 ▶</button></span></div></div>';
  D.body.appendChild(root);
  const hole = root.querySelector("#pp-tour-hole"), card = root.querySelector("#pp-tour-card");
  const steps = STEPS.filter(s => D.querySelector(s[0]));          // 이 화면에 없는 요소(짧은 글의 나눠 읽기 등)는 건너뛴다
  let i = 0;
  function target() { return D.querySelector(steps[i][0]); }
  function place() {
    const el = target(); if (!el) return;
    const r = el.getBoundingClientRect(), pad = 6;
    const up = el.classList.contains("pp-m") ? 64 : 0;            // 표시 단어는 위에 뜨는 설명창까지 밝게
    Object.assign(hole.style, {left: (r.left - pad) + "px", top: (r.top - pad - up) + "px",
                               width: (r.width + pad * 2) + "px", height: (r.height + pad * 2 + up) + "px"});
    if (up) Object.assign(hole.style, {width: Math.min(320, W.innerWidth - r.left) + "px"});
    const ch = card.offsetHeight, cw = card.offsetWidth, vh = W.innerHeight, vw = W.innerWidth;
    if (vw < 700) {                                                // 좁은 화면: 설명 카드는 화면 아래에 붙인다
      Object.assign(card.style, {top: "auto", bottom: "12px", left: Math.max(10, (vw - cw) / 2) + "px"});
      return;
    }
    let top = r.bottom + 14; if (top + ch > vh - 10) top = Math.max(10, r.top - up - ch - 14);
    let left = Math.min(Math.max(10, r.left), vw - cw - 10);
    Object.assign(card.style, {top: top + "px", bottom: "auto", left: left + "px"});
  }
  function show() {
    const s = steps[i], el = target();
    D.querySelectorAll(".pp-tour-on").forEach(e => e.classList.remove("pp-tour-on"));
    if (el.classList.contains("pp-m")) el.classList.add("pp-tour-on");   // 단어는 빛나게, 설명창도 미리 띄운다
    card.querySelector(".n").textContent = (i + 1) + " / " + steps.length;
    card.querySelector(".t").textContent = s[1];
    card.querySelector(".b").innerHTML = s[2];
    card.querySelector(".prev").style.visibility = i ? "visible" : "hidden";
    card.querySelector(".next").textContent = i + 1 < steps.length ? "다음 ▶" : "시작하기";
    el.scrollIntoView({block: W.innerWidth < 700 ? "start" : "center"});   // 바로 옮겨야 위치 계산이 맞다
    place(); setTimeout(place, 150);
  }
  function finish() {                                              // 끝내기·건너뛰기
    root.remove();
    D.querySelectorAll(".pp-tour-on").forEach(e => e.classList.remove("pp-tour-on"));
    W.removeEventListener("resize", place, true); D.removeEventListener("scroll", place, true);
    try {                                                          // '봤음'을 이 브라우저에 바로 저장(앱이 바빠도 남게)
      const k = "paperpath-prefs-v1", v = JSON.parse(localStorage.getItem(k) || "{}") || {};
      v.tutorial_done = true; localStorage.setItem(k, JSON.stringify(v));
    } catch (e) {}
    const b = D.querySelector(".st-key-tour_done_box button"); if (b) b.click();   // 앱(내 계정 저장)에도 알린다
  }
  card.querySelector(".skip").onclick = finish;
  card.querySelector(".prev").onclick = () => { if (i) { i--; show(); } };
  card.querySelector(".next").onclick = () => { if (i + 1 < steps.length) { i++; show(); } else finish(); };
  W.addEventListener("resize", place, true); D.addEventListener("scroll", place, true);
  if (steps.length) show(); else finish();
})();
"""

# 안내 코드는 앱 화면(부모 문서)에 직접 심는다. Streamlit이 끼워 넣는 작은 창(iframe) 안에서 돌리면, 앱이 다시 그려질 때
# 그 창이 지워지면서 버튼 동작도 함께 사라져 '시작하기'를 눌러도 반응이 없었다(팀원 피드백).
TOUR_JS = """<script>
(function () {
  const D = window.parent.document, s = D.createElement("script");
  s.textContent = __CODE__;
  D.body.appendChild(s);
  s.remove();
})();
</script>"""


# 표시 설명창(.pp-m::after)은 단어 왼쪽에 맞춰 뜨므로, 화면 오른쪽 끝 단어(휴대폰에서는 대부분)는 설명창이 화면 밖으로
# 잘렸다. CSS만으로는 단어가 화면 어디에 있는지 알 수 없어, 설명창이 뜰 때 폭을 재어 넘치는 만큼만 안쪽으로 민다.
TIP_FIT_CORE = """(function () {
  if (window.__ppTipFit) return; window.__ppTipFit = true;
  const GAP = 12;
  function fit(e) {
    const m = e.target && e.target.closest && e.target.closest(".pp-m[data-tip]");
    if (!m) return;
    m.style.removeProperty("--tip-dx");
    requestAnimationFrame(function () {
      const cs = getComputedStyle(m, "::after");
      if (!cs.content || cs.content === "none") return;
      const w = parseFloat(cs.width) + parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
      const r = m.getClientRects()[0] || m.getBoundingClientRect();
      const vw = document.documentElement.clientWidth, start = r.left + (parseFloat(cs.left) || 0);
      let dx = 0;
      if (start + w > vw - GAP) dx = vw - GAP - (start + w);
      if (start + dx < GAP) dx = GAP - start;
      if (dx) m.style.setProperty("--tip-dx", Math.round(dx) + "px");
    });
  }
  document.addEventListener("mouseover", fit, true);
  document.addEventListener("focusin", fit, true);
})();"""


def tip_fit() -> None:
    """설명창 위치 맞추기 코드를 앱 화면에 한 번 심는다(화면이 다시 그려져도 부모 문서에 남는다)."""
    ss = st.session_state
    if ss.get("tip_fit_on"):
        return
    ss.tip_fit_on = True
    components.html(TOUR_JS.replace("__CODE__", json.dumps(TIP_FIT_CORE)), height=0)


# 본문의 'Table 1'·'Fig. 3'을 누르면 그 표·그림을 화면 아래에 띄워 둔다. 읽는 동안 그대로 있고,
# 닫거나(✕·Esc·같은 말 다시 누르기) 카드가 놓인 문장으로 이동한 뒤 읽던 문장으로 돌아올 수 있다.
# 내용은 화면에 숨겨 둔 원본(.pp-flt-store)을 베낀다. 앱 화면에 한 번만 심고, 눌린 자리는 매번 새로 찾는다.
FLOAT_DOCK_CORE = """(function () {
  if (window.__ppDock) return; window.__ppDock = true;
  const D = document, REF = ".pp-m[data-flt]";
  let from = null, dock = null, back = null;
  const el = (tag, cls, text) => { const e = D.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; };
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  const source = k => D.querySelector('.pp-flt-store > [data-flt="' + k + '"]');
  const place = k => [...D.querySelectorAll('.pp-float[data-flt="' + k + '"]')].find(e => e.getClientRects().length);
  function button(cls, text, run) { const b = el("button", cls, text); b.type = "button"; b.onclick = run; return b; }
  function close(refocus) {
    if (dock) dock.remove();
    dock = null;
    D.querySelectorAll(".pp-docked").forEach(e => { e.classList.remove("pp-docked"); e.setAttribute("aria-expanded", "false"); });
    if (refocus && from && from.isConnected) from.focus({preventScroll: true});
  }
  function forget() { if (back) back.remove(); back = null; }
  function jump(k) {
    const card = place(k), start = from;
    if (!card) return;
    close(false); forget();
    const d = card.querySelector("details"); if (d) d.open = true;
    card.scrollIntoView({block: card.offsetHeight > innerHeight - 160 ? "start" : "center", behavior: calm()});
    card.classList.add("pp-arrived"); setTimeout(() => card.classList.remove("pp-arrived"), 2400);
    const s = card.querySelector("summary"); if (s) s.focus({preventScroll: true});
    if (!start) return;
    back = button("pp-dock-back", "↩ 읽던 문장으로", () => {
      forget();
      if (!start.isConnected) return;
      start.scrollIntoView({block: "center", behavior: calm()}); start.focus({preventScroll: true});
    });
    D.body.appendChild(back);
  }
  function open(ref) {
    const keys = ref.dataset.flt.split(" ").filter(source);
    if (!keys.length) return;
    close(false); forget(); from = ref;
    ref.classList.add("pp-docked"); ref.setAttribute("aria-expanded", "true");
    dock = el("div", "pp-dock");
    dock.setAttribute("role", "dialog"); dock.setAttribute("aria-label", "표·그림 보기");
    const list = el("div", "pp-dock-list"); list.tabIndex = 0;
    for (const k of keys) {
      const src = source(k), item = el("div", "pp-dock-item"), head = el("div", "pp-dock-head");
      head.appendChild(el("b", "", src.dataset.label));
      if (place(k)) head.appendChild(button("pp-dock-go", "이 위치로 이동", () => jump(k)));
      item.appendChild(head);
      const body = el("div", ""); body.innerHTML = src.innerHTML; item.appendChild(body);
      list.appendChild(item);
    }
    const x = button("pp-dock-x", "✕", () => close(true)); x.setAttribute("aria-label", "닫기");
    dock.appendChild(x); dock.appendChild(list); D.body.appendChild(dock);
    x.focus({preventScroll: true});
    // 읽던 문장이 창에 가리면 가린 만큼만 글을 올린다(문장이 길어 다 안 들어가면 누른 말이 보이게)
    const room = innerHeight - dock.offsetHeight - 150;
    const row = ref.closest(".pp-side-row, .pp-sent"), keep = row && row.offsetHeight < room ? row : ref;
    keep.style.scrollMargin = "120px 0 " + (dock.offsetHeight + 28) + "px 0";
    keep.scrollIntoView({block: "nearest", behavior: calm()});
    keep.style.scrollMargin = "";
  }
  D.addEventListener("click", e => {
    const ref = e.target.closest && e.target.closest(REF);
    if (ref) { if (String(getSelection())) return; ref.classList.contains("pp-docked") && dock ? close(false) : open(ref); }
    else if (dock && !dock.contains(e.target)) setTimeout(() => { if (from && !from.isConnected) close(false); }, 1500);
    if (back && !back.contains(e.target)) setTimeout(() => { if (back && !D.querySelector(REF)) forget(); }, 1500);
  });
  D.addEventListener("keydown", e => {
    const ref = e.target.matches && e.target.matches(REF) && e.target;
    if (ref && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(ref); }
    if (e.key === "Escape" && dock) {
      const z = dock.querySelector(".pp-zoom[open]");
      if (z) z.open = false; else close(true);
    }
  });
  // 마우스 미리보기: 화면 오른쪽·아래로 넘치지 않게 밀고 줄인다
  function fit(e) {
    const ref = e.target.closest && e.target.closest(REF), pop = ref && ref.querySelector(".pp-pop");
    if (!pop || pop.contains(e.target)) return;
    pop.style.removeProperty("--pop-dx"); pop.style.removeProperty("--pop-h");
    requestAnimationFrame(() => {
      const a = pop.getBoundingClientRect(); if (!a.width) return;
      pop.style.setProperty("--pop-h", Math.max(140, innerHeight - a.top - 24) + "px");
      const over = pop.getBoundingClientRect().right - (D.documentElement.clientWidth - 12);
      if (over > 0) pop.style.setProperty("--pop-dx", -Math.min(over, Math.max(0, a.left - 12)) + "px");
    });
  }
  D.addEventListener("mouseover", fit, true); D.addEventListener("focusin", fit, true);
})();"""


def float_dock() -> None:
    """표·그림 띄우기 코드를 앱 화면에 한 번 심는다."""
    ss = st.session_state
    if ss.get("float_dock_on"):
        return
    ss.float_dock_on = True
    components.html(TOUR_JS.replace("__CODE__", json.dumps(FLOAT_DOCK_CORE, ensure_ascii=False)), height=0)


def open_tutorial() -> None:
    st.session_state.tour_pending = True


def finish_tour() -> None:
    """화면 안내를 끝냈거나 건너뛰었다: '봤음'을 이 브라우저·내 계정에 저장한다(다시 보려면 '사용법 보기')."""
    set_pref("tutorial_done", True)


def maybe_tutorial() -> None:
    """화면 맨 끝에서 부른다(가리킬 요소가 다 그려진 뒤). 처음 자료를 열었을 때 한 번, 또는 '사용법 보기'를 눌렀을 때
    실제 화면 위에서 요소를 하나씩 강조하며 안내한다. 안내는 브라우저에서만 움직이고, 끝나면 숨은 버튼으로 알려 온다."""
    ss = st.session_state
    with st.container(key="tour_done_box"):
        st.button("안내 끝", key="tour_done", on_click=finish_tour)
    first = not ss.prefs.get("tutorial_done") and ss.get("browser_loaded") and not ss.get("tour_shown")
    if not (first or ss.pop("tour_pending", False)):
        return
    ss.tour_shown = True                   # 건너뛰지 않고 새로 고쳐도 이번 화면에서는 다시 띄우지 않는다
    ss.tour_nonce = ss.get("tour_nonce", 0) + 1
    steps = json.dumps([list(t) for t in TOUR_STEPS], ensure_ascii=False)
    code = TOUR_CORE.replace("__STEPS__", steps).replace("__NONCE__", str(ss.tour_nonce))
    components.html(TOUR_JS.replace("__CODE__", json.dumps(code, ensure_ascii=False).replace("</", "<\\/")), height=0)


def resume_reading() -> None:
    """'이어서 보기': 지난번에 보던 쪽·절·부분·읽기 모드로 옮긴다."""
    ss = st.session_state
    last = ss.pop("resume_offer", None)
    if not last or ss.get("paper") is None:
        return
    pages = paper_pages(ss.paper)
    ss.paper_cur = last.get("page") if last.get("page") in pages else next(iter(pages))
    ss.body_cur = int(last.get("body") or 0)
    for k in ("paper_page", "section_pick"):
        ss.pop(k, None)
    set_view()
    ss.part_resume = int(last.get("part") or 0)
    if last.get("mode") in READ_MODES:
        ss.read_mode = last["mode"]
    rec = ss.browser_docs.get(last.get("doc") or "")
    if rec:                                # 이어 본 위치를 그대로 지난 위치로 둔다(부분 수는 다음 화면에서 채워짐)
        ss.browser_docs[rec["id"]] = {**rec, "last": {k: v for k, v in last.items() if k != "doc"}}


def dismiss_resume() -> None:
    st.session_state.resume_offer = None


def resume_prompt() -> None:
    """다시 연 문서에 지난 위치가 있으면 맨 위에 '이어서 보시겠습니까?'(스크롤 위치는 기억하지 못해 그 부분의 처음으로)."""
    last = st.session_state.get("resume_offer")
    if not last:
        return
    with st.container(key="resume_box"):
        c1, c2, c3 = st.columns([4, 1.1, 0.9], vertical_alignment="center")
        c1.markdown(f'<div class="pp-resume">지난번에 <b>{esc(last.get("label") or "본문")}</b>까지 읽었습니다. '
                    f'이어서 보시겠습니까?</div>', unsafe_allow_html=True)
        c2.button("이어서 보기", key="resume_yes", type="primary", on_click=resume_reading, use_container_width=True)
        c3.button("처음부터", key="resume_no", on_click=dismiss_resume, use_container_width=True)


def track_position(new_section: bool = False, user: bool = True) -> None:
    """지금 읽는 위치(쪽·절·부분·읽기 모드)를 문서 기록에 남긴다. 바뀔 때만 저장(브라우저·내 계정).
    이동 버튼의 콜백에서 부른다: 콜백은 화면을 그리기 전에 돌아서, 같은 실행의 브라우저 저장에 바로 실린다
    (화면을 다 그린 뒤 부르면 브라우저 저장이 이미 끝나 한 번 늦게 저장됐다). new_section이면 새 절의 첫 부분.
    user: 사용자가 직접 옮긴 것(이어 보기 물음은 닫는다)."""
    ss = st.session_state
    if user:
        ss.resume_offer = None
    rec = ss.browser_docs.get(ss.get("current_doc") or "")
    if not rec or rec.get("kind") != "pdf" or ss.get("paper") is None or ss.get("resume_offer"):
        return
    part = 0 if new_section else (ss.get("part_pick") or 0)
    parts_n = 0 if new_section else ss.get("parts_n", 0)
    label = ss.source.get("section", "") + (f" ({part + 1}/{parts_n} 부분)" if parts_n else "")
    pos = {"page": ss.paper_cur, "body": ss.body_cur, "part": part, "mode": ss.get("read_mode"), "label": label}
    if rec.get("last") != pos:
        rec = {**rec, "last": pos}
        ss.browser_docs[rec["id"]] = rec
        ss.docs_pending[rec["id"]] = rec


def delete_doc(doc_id: str) -> None:
    ss = st.session_state
    ss.browser_docs.pop(doc_id, None)
    ss.docs_pending.pop(doc_id, None)
    ss.docs_delete.append(doc_id)
    user = current_user()
    if user:                               # 로그인했으면 내 계정에서도 지운다
        try:
            get_store().delete_doc(user, doc_id)
            ss.account_docs.pop(doc_id, None)
        except S.StoreError as e:
            ss.account_msg = str(e)


def on_saved_upload() -> None:
    """결과 파일(B) → 이 화면에 합치고, 브라우저 저장에도 넣는다(다음 실행에서 자동 저장)."""
    ss = st.session_state
    f = ss.get("saved_file")
    if f is None:
        return
    ss.saved_err = None
    try:
        tr, gl = SV.unpack_items(SV.from_file(f.getvalue()))
    except ValueError as e:
        ss.saved_msg, ss.saved_err = None, str(e)
        return
    ss.translations.update(tr)
    ss.ai_gloss.update(gl)
    docs = SV.docs_from_file(f.getvalue())
    for rec in docs.values():
        remember_doc(rec)
    words = W.clean(SV.words_from_file(f.getvalue()))
    if words:
        set_words(W.merge(my_words(), words))
    n = len({k for k, _ in tr} | set(gl))
    ss.saved_msg = (f"논문 {len(docs)}편, 번역 {n}개" + (f", 단어 {len(W.alive(words))}개" if words else "") + "를 불러왔습니다.")


def clear_browser() -> None:
    ss = st.session_state
    ss.browser_clear = True
    ss.saved_msg = "이 브라우저에 저장된 번역을 지웠습니다(지금 화면의 결과는 새로고침하면 사라집니다)."


def browser_sync() -> None:
    """A: 이 브라우저(localStorage)와 번역·뜻 풀이 결과를 맞춘다. 처음 열 때 저장된 결과를 불러오고,
    새로 생긴 결과만 저장한다. 컴포넌트는 화면에 보이지 않는다(높이 0)."""
    ss = st.session_state
    items = SV.pack_items(ss.translations, ss.ai_gloss)
    clear = ss.pop("browser_clear", False)
    if clear:                              # 지우기: 지금 화면에 남은 결과는 다시 저장하지 않는다(새 결과만 저장)
        ss.saved_sig = {k: SV.signature(v) for k, v in items.items()}
        ss.browser_keys = set()
    pending = {k: v for k, v in items.items() if ss.saved_sig.get(k) != SV.signature(v)}
    if clear:
        ss.browser_docs, ss.docs_pending = {}, {}
    docs, deletes, prefs = ss.docs_pending, ss.docs_delete, ss.prefs_pending
    if pending or clear or docs or deletes or prefs:
        ss.browser_ver += 1
    with st.container(key="browser_store_box"):
        value = _browser_store(save=pending or None, save_docs=docs or None, delete_docs=deletes or None, clear=clear,
                               save_prefs=prefs or None, ver=str(ss.browser_ver), max=SV.MAX_BYTES,
                               max_docs=SV.MAX_DOCS, key="browser_store", default=None)
    ss.docs_pending, ss.docs_delete, ss.prefs_pending = {}, [], {}
    for k, v in pending.items():
        ss.saved_sig[k] = SV.signature(v)
        ss.browser_keys.add(k)
    if value and not ss.browser_loaded:
        ss.browser_loaded = True
        take_prefs(value.get("prefs") or {})
        stored = value.get("items") or {}
        ss.browser_keys |= set(stored)
        for k, rec in (value.get("docs") or {}).items():
            if SV.valid_doc(rec):
                ss.browser_docs.setdefault(k, rec)
        tr, gl = SV.unpack_items(stored)
        for k, r in tr.items():
            ss.translations.setdefault(k, r)
        for k, g in gl.items():
            ss.ai_gloss.setdefault(k, g)
        for k, item in stored.items():
            ss.saved_sig.setdefault(k, SV.signature(item))


def on_pdf_drop() -> None:
    """PDF를 끌어다 놓거나 고르면 버튼 없이 바로 분석한다. 여기서는 표시만 하고, 읽는 일은 open_dropped_pdf가 한다."""
    ss = st.session_state
    ss.pdf_dropped = ss.get("pdf_file") is not None     # 올린 파일을 지운 경우: 지금 보던 결과는 그대로 둔다


def open_dropped_pdf() -> None:
    """방금 놓은 PDF를 읽는다. 콜백 안에서 읽으면 기다리는 화면이 맨 앞 자리의 CSS를 밀어내 그동안 화면 꾸밈이
    모두 사라졌다. 그래서 CSS와 머리말을 그린 다음, 본문을 그리기 전에 읽는다."""
    ss = st.session_state
    f = ss.get("pdf_file")
    if not ss.pop("pdf_dropped", False) or f is None:
        return
    with busy("PDF를 여는 중") as say:
        ss.input_error = load_pdf(f.getvalue(), f.name, say)


THUMB_SIZE = (360, 220)               # 저장 문서 카드의 대표 그림 크기(px)
THUMB_MAX_BYTES = 40_000              # 이보다 크면 저장하지 않는다(브라우저 저장 공간)


def doc_thumb(figures) -> str:
    """저장 문서 카드에 쓸 대표 그림: 4쪽 안의 Figure 1, 없으면 1~2쪽에서 가장 큰 그림을 작은 JPEG(data URI)로.
    대개 논문 맨 앞의 큰 그림이 그 논문을 대표한다. 찾지 못하면 빈 글자."""
    from PIL import Image

    usable = [t for t in figures if t.png and not t.whole_page]
    first = [t for t in usable if t.num == 1 and t.page <= 4]
    early = [t for t in usable if t.page <= 2]
    pick = first[0] if first else (max(early, key=lambda t: t.width * t.height) if early else None)
    if pick is None:
        return ""
    try:
        im = Image.open(io.BytesIO(pick.png)).convert("RGB")
        im.thumbnail(THUMB_SIZE)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=70, optimize=True)
    except Exception:
        return ""
    uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    return uri if len(uri) <= THUMB_MAX_BYTES else ""


def load_pdf(data: bytes, name: str, say=lambda now, part=None: None) -> str | None:
    """PDF → 절 나누기. 실패하면 화면에 보여 줄 이유를 돌려준다. say(지금 하는 일, 0~1)로 진행을 알린다."""
    ss = st.session_state

    def pages_of(what: str):
        return lambda n, total: say(f"{what} 중 {n}/{total}쪽", n / total)

    if len(data) > MAX_PDF_MB * 1024 * 1024:
        return f"PDF가 너무 큽니다({len(data) / 1024 / 1024:.1f}MB). {MAX_PDF_MB}MB 이하만 올릴 수 있습니다."
    try:
        pdf = extract_pdf(data, pages_of("글자를 읽는"))
    except PdfError as e:
        return str(e)
    say("절을 나누는 중")
    paper = split_paper(pdf.lines, pdf.title or name)
    if not paper.sections:
        return "PDF에서 본문을 찾지 못했습니다."
    try:                                         # 캡션(정규식) + 글자·선·이미지 위치로 잘라 낸 표·그림 이미지
        ss.paper_tables, ss.paper_figures = find_floats(data, pages_of("표와 그림을 찾는"))
    except Exception:                            # 표·그림 찾기가 실패해도 본문 분석은 그대로 보여 준다
        ss.paper_tables, ss.paper_figures = [], []
    paper.notes = [f"PDF {pdf.read_pages}쪽을 읽었습니다" + (f"(2단 편집 {pdf.two_column_pages}쪽은 왼쪽 단 → 오른쪽 단 순서로)"
                                                       if pdf.two_column_pages else "") + "."] + pdf.notes + paper.notes
    ss.paper_eqs = F.to_dict(pdf.equations, {n for s in paper.sections for _, n in s.eq_at})     # 줄 수식 그림
    ss.paper_page_count = pdf.read_pages          # 00 제목 줄에 'n쪽'으로(자세한 안내는 ⓘ에)
    ss.paper = paper
    ss.paper_cur, ss.body_cur = PAPER_PAGES[0], 0
    for k in ("paper_page", "section_pick"):     # 앞 논문의 선택 위젯 상태를 지운다
        ss.pop(k, None)
    ss.source = {"kind": "pdf", "title": paper.title}
    set_view()
    ss.show_input = False
    extra = {"notes": paper.notes, "eqs": F.saved_dict(ss.paper_eqs)}
    thumb = doc_thumb(ss.paper_figures)
    if thumb:
        extra["thumb"] = thumb
    remember_doc(SV.doc_record("pdf", paper.title or name,
                               [{"title": s.title, "text": s.text, "subheads": s.subheads, "sub_at": s.sub_at, "eq_at": s.eq_at}
                                for s in paper.sections], extra), current=True)
    return None


def seed_rule_widgets() -> None:
    """규칙 체크박스는 패널이 닫히면 위젯 상태가 지워지므로, 매번 active_rules에서 다시 채운다."""
    for r in P.TOGGLEABLE_RULES:
        st.session_state.setdefault(f"rule_{r.name}", r.name in st.session_state.active_rules)


def on_rule_change(name: str) -> None:
    rules = set(st.session_state.active_rules)
    (rules.add if st.session_state[f"rule_{name}"] else rules.discard)(name)
    st.session_state.active_rules = rules


def mark_chips(a) -> None:
    """02 표시 칩: 누르면 그 종류의 형광펜만 켜고 끈다(색이 한꺼번에 많으면 읽기 피곤하므로).
    끈 표시도 칩은 흐리게 남아 다시 켤 수 있다. 0개는 처음부터 숨긴다. 칩 색은 원문 형광펜 색."""
    ss = st.session_state
    rules = a.active_rules - {JARGON_RULE}
    full = dict(a.counts if rules == P.DEFAULT_ACTIVE_RULES else analyze(a.text).counts)   # 끈 표시도 개수는 그대로
    full["jargon"] = len({m.tip.split(":")[0] for m in hard_marks(a)})                   # 어려운 단어 가짓수
    opts = [k for k, _, _ in CHIPS if full[k]]
    if not opts:
        st.markdown('<div class="pp-chips"><span class="pp-meta">표시할 표현이 없습니다</span></div>', unsafe_allow_html=True)
        return
    # 칩이 곧 범례: 본문에서 마커로 칠하는 표시는 이름에 같은 마커(배경색 → CSS가 마커 획으로), 밑줄 표시(반복 용어 실선,
    # 어려운 단어 점선)는 이름에 같은 밑줄(글자색 → CSS가 밑줄로). 끈 칩은 CSS가 표시를 지운다
    under = {"term": "blue", "jargon": "violet", "reference": "gray"}   # 참조는 끊긴 밑줄(CSS가 회색 글자를 보라 끊긴 밑줄로)
    label = {k: (f":{under[k]}[{name}] {full[k]}" if k in under else f":{CHIP_COLOR[color]}-background[{name}] {full[k]}")
             for k, name, color in CHIPS}
    ss.mark_pills = [k for k in opts if CHIP_RULE[k] in ss.active_rules]   # 규칙 체크박스와 같은 상태를 쓴다
    st.pills("표시 켜고 끄기", opts, selection_mode="multi", format_func=label.get, key="mark_pills",
             on_change=on_chip_change, args=(tuple(opts),), label_visibility="collapsed",
             help="누르면 그 표시의 형광펜을 끄고, 다시 누르면 켭니다")
    # 표시를 하나씩 끄지 않고 한 번에: 깨끗한 원문만 읽다가 다시 한 번에 켠다(끄기 전 고른 칩을 기억)
    any_on = bool(ss.mark_pills)
    st.button("표시 모두 끄기" if any_on else "표시 다시 켜기", key="marks_all", type="tertiary",
              icon=":material/ink_eraser:" if any_on else ":material/ink_highlighter:",
              on_click=toggle_all_marks, args=(tuple(opts), any_on),
              help="형광펜·밑줄 표시를 한 번에 끄고 원문만 봅니다" if any_on else "끄기 전 켜 두었던 표시를 다시 켭니다")


def toggle_all_marks(opts: tuple, turn_off: bool) -> None:
    ss = st.session_state
    if turn_off:
        ss.marks_saved = list(ss.mark_pills or [])
        ss.mark_pills = []
    else:
        ss.mark_pills = [k for k in (ss.get("marks_saved") or opts) if k in opts] or list(opts)
    on_chip_change(opts)


# 읽기 설정: 사람마다 눈이 편한 글자 크기·글꼴·줄 간격이 달라서 직접 고르게 한다(고른 값은 브라우저·계정에 기억)
READ_PX_DEFAULT, READ_PX_MIN, READ_PX_MAX = 18, 14, 26        # 영어 원문 글자 크기(px). 번역·뼈대 인용은 같은 비율로
READ_FONTS_EN = ("serif", "sans")
READ_FONT_EN_LABEL = {"serif": "세리프", "sans": "산세리프"}
READ_FONTS_KO = ("gothic", "myeongjo")
READ_FONT_KO_LABEL = {"gothic": "고딕", "myeongjo": "명조"}
READ_LH = ("tight", "normal", "loose")
READ_LH_LABEL = {"tight": "좁게", "normal": "보통", "loose": "넓게"}
READ_LH_SCALE = {"tight": 0.9, "normal": 1.0, "loose": 1.15}
READ_PREFS = {"read_px": READ_PX_DEFAULT, "read_font_en": "serif", "read_font_ko": "gothic", "read_lh": "normal"}


def read_cfg() -> dict:
    """읽기 설정의 진짜 값(위젯 상태와 따로 둔다). 처음에는 브라우저·계정에 기억된 값, 없으면 기본값."""
    ss = st.session_state
    loaded = bool(ss.get("browser_loaded"))     # 브라우저에 기억된 설정은 앱이 뜬 뒤 조금 늦게 도착한다
    if "read_cfg" not in ss or (loaded and not ss.get("read_cfg_synced")):
        ss.read_cfg = {name: ss.prefs.get(name, value) for name, value in READ_PREFS.items()}
        ss.read_cfg_synced = loaded
    return ss.read_cfg


def on_read_pref(name: str) -> None:
    value = st.session_state.get(name)
    if value is None:                           # 같은 버튼을 다시 눌러 선택이 풀리면 기본값으로
        value = READ_PREFS[name]
    read_cfg()[name] = value
    set_pref(name, value)                       # 이 브라우저(와 내 계정)에 기억


def reset_read_prefs() -> None:
    for name, value in READ_PREFS.items():
        read_cfg()[name] = value
        set_pref(name, value)


def read_settings() -> None:
    """02 제목 줄의 '읽기 설정' 창: 원문 글자 크기(1px 단위), 영어·한국어 글꼴, 줄 간격.
    창 안의 위젯은 한 번도 열지 않으면 브라우저에 그려지지 않아, 다시 그릴 때 값이 기본값(14px·선택 없음)으로
    돌아갔다. 그래서 진짜 값은 read_cfg에 두고, 그릴 때마다 위젯 값을 거기서 채운다."""
    ss = st.session_state
    for name, value in read_cfg().items():
        ss[name] = value
    with st.popover("읽기 설정", icon=":material/tune:", width="content",   # 이름이 바뀌면 창이 닫히므로 고정
                    help="글자 크기·글꼴·줄 간격을 눈이 편하게"):
        st.slider("영어 원문 글자 크기(px)", READ_PX_MIN, READ_PX_MAX, step=1, key="read_px",
                  on_change=on_read_pref, args=("read_px",), help="한국어 번역과 3줄 뼈대 인용도 같은 비율로 바뀝니다")
        st.segmented_control("영어 원문 글꼴", READ_FONTS_EN, key="read_font_en", format_func=READ_FONT_EN_LABEL.get,
                             on_change=on_read_pref, args=("read_font_en",))
        st.segmented_control("한국어 번역 글꼴", READ_FONTS_KO, key="read_font_ko", format_func=READ_FONT_KO_LABEL.get,
                             on_change=on_read_pref, args=("read_font_ko",))
        st.segmented_control("줄 간격", READ_LH, key="read_lh", format_func=READ_LH_LABEL.get,
                             on_change=on_read_pref, args=("read_lh",))
        ss.theme_pick = theme_mode()
        st.segmented_control("화면 밝기", list(THEMES), key="theme_pick", format_func=THEMES.get, on_change=on_theme_pick)
        st.button("기본값으로", key="read_reset", type="tertiary", icon=":material/restart_alt:", on_click=reset_read_prefs)


# 출력: 인쇄용 문서를 앱 화면(부모 문서)의 보이지 않는 창에 넣고 그 창만 인쇄한다. Streamlit 창 안에서 하면
# 앱이 다시 그려질 때 함께 지워져 인쇄가 끊길 수 있다. __HTML__에는 문서 전체가 들어간다
PRINT_CORE = """(function () {
  const old = document.getElementById("pp-print"); if (old) old.remove();
  const f = document.createElement("iframe");
  f.id = "pp-print"; f.title = "출력할 문서"; f.setAttribute("aria-hidden", "true"); f.tabIndex = -1;
  f.style.cssText = "position:fixed;left:-10000px;top:0;width:800px;height:1000px;border:0";
  f.onload = function () {
    const title = document.title;                 // PDF로 저장할 때 파일 이름이 논문 제목이 되게
    document.title = f.contentDocument.title;
    f.contentWindow.focus(); f.contentWindow.print();
    document.title = title;
  };
  f.srcdoc = __HTML__;
  document.body.appendChild(f);
})();"""


def js_text(value: str) -> str:
    """<script> 안에 넣어도 안전한 글자 값(논문 글 속 '</script>'가 코드를 끊지 않게)."""
    return json.dumps(value).replace("<", "\\u003c")


def print_parts(a) -> list:
    """출력본에 넣을 글들: PDF면 논문 전체(초록·본문·결론), 아니면 지금 글."""
    ss = st.session_state
    out = []
    for text, heads, eqs in (PO.groups(ss.paper) if reading_stops() else [(a.text, [], [])]):
        full = analyze(text)
        res = ss.translations.get((text_key(full.text), True)) or ss.translations.get((text_key(text), True))
        if full.text != text:              # 글을 정리하며 위치가 달라졌으면 맨 앞 제목만 쓴다
            heads, eqs = heads[:1], []
        out.append(PO.Part(full.sentences, full.text, PO.place_heads(full.sentences, heads),
                           res.ko if res else None, res.paragraph if res else None,
                           eqs=F.after_sentence(full.sentences, eqs)))
    return out


def print_html(a, figures: bool) -> str:
    ss = st.session_state
    floats = []
    if reading_stops():
        floats = list(ss.get("paper_tables") or []) + (list(ss.get("paper_figures") or []) if figures else [])
    return PO.build(ss.source.get("title") or "PaperPath 한영 출력본", print_parts(a), floats, ss.get("paper_eqs"))


def print_menu(a) -> None:
    """'출력' 창: 문장마다 한영, 표·그림은 처음 언급한 문장 아래. 문서는 누를 때만 만든다(이미지가 들어 있어 크다)."""
    ss = st.session_state
    with st.popover("출력", icon=":material/print:", width="content", help="문장마다 한영으로 인쇄하거나 PDF로 저장합니다"):
        paper = bool(reading_stops())
        texts = paper_texts(ss.paper) if paper else [a.text]
        ready = sum(translated(t) for t in texts)
        st.markdown("**논문 전체를 문장마다 한영으로**" if paper else "**이 글을 문장마다 한영으로**")
        if not ready:
            st.caption("아직 번역이 없습니다. 먼저 번역하면 문장마다 한국어가 함께 나옵니다.")
        elif ready < len(texts):
            st.caption(f"{len(texts)}개 절 가운데 {ready}개를 번역했습니다. 나머지 절은 영어만 나옵니다.")
        figures = True
        if paper and (ss.get("paper_tables") or ss.get("paper_figures")):
            st.caption("표는 처음 언급한 문장 바로 아래에 나옵니다.")
            if ss.get("paper_figures"):
                figures = st.toggle("그림도 넣기", value=True, key="print_figures")
        elif paper:
            st.caption("표·그림은 PDF를 다시 넣어야 나옵니다. 저장된 번역은 그대로 씁니다.")
        if st.button("인쇄·PDF로 저장", key="print_btn", type="primary", icon=":material/print:", disabled=not ready,
                     help="인쇄 창의 프린터 목록에서 'PDF로 저장'을 고르면 파일로 남습니다"):
            ss.print_no = ss.get("print_no", 0) + 1        # 같은 문서를 다시 눌러도 인쇄 창이 다시 열리게
            ss.print_doc = print_html(a, figures)
        st.download_button("파일로 받기(HTML)", lambda: print_html(a, figures), file_name="paperpath_bilingual.html",
                           mime="text/html", key="print_dl", type="tertiary", icon=":material/download:", disabled=not ready,
                           on_click="ignore", help="인쇄 창이 열리지 않으면 이 파일을 열어 인쇄하십시오")


def send_print() -> None:
    """방금 누른 출력본을 브라우저로 보내 인쇄 창을 연다."""
    ss = st.session_state
    doc = ss.pop("print_doc", None)
    if doc:
        code = f"/* {ss.print_no} */" + PRINT_CORE.replace("__HTML__", js_text(doc))
        components.html(TOUR_JS.replace("__CODE__", js_text(code)), height=0)


def read_size_style() -> str:
    """고른 읽기 설정을 CSS 변수로(원문·번역·3줄 뼈대 인용에 같이 적용). 모두 기본값이면 아무것도 넣지 않는다."""
    cfg = read_cfg()
    px = cfg["read_px"] or READ_PX_DEFAULT
    rules = []
    if px != READ_PX_DEFAULT:
        rules.append(f"--read-scale:{round(px / READ_PX_DEFAULT, 4)};")
    if (cfg["read_lh"] or "normal") != "normal":
        rules.append(f"--read-lh:{READ_LH_SCALE[cfg['read_lh']]};")
    if cfg["read_font_en"] == "sans":
        rules.append('--en-font:Pretendard, "Malgun Gothic", sans-serif;')
    if cfg["read_font_ko"] == "myeongjo":
        rules.append('--ko-font:"Noto Serif KR", "Batang", serif;')
    return f"<style>:root {{ {' '.join(rules)} }}</style>" if rules else ""


def on_chip_change(opts: tuple) -> None:
    ss = st.session_state
    rules = set(ss.active_rules)
    on = set(ss.mark_pills or [])
    for k in opts:
        name = CHIP_RULE[k]
        (rules.add if k in on else rules.discard)(name)
        ss[f"rule_{name}"] = k in on          # '읽기 전용 단계 보기'의 체크박스도 같이 맞춘다
    ss.active_rules = rules


def rule_toggles(container_cols: int = 3) -> None:
    seed_rule_widgets()
    cols = st.columns(container_cols)
    for i, r in enumerate(P.TOGGLEABLE_RULES):
        with cols[i % container_cols]:
            st.checkbox(f"{r.label} ({r.name})", key=f"rule_{r.name}", on_change=on_rule_change, args=(r.name,),
                        help=r.desc)


# ================================================================ 렌더링 도우미

def esc(s: str) -> str:
    return html.escape(s, quote=True)


def as_wrappers(u) -> list:
    """밑줄 값(하나, 목록, None)을 목록으로 맞춘다."""
    if not u:
        return []
    return [u] if isinstance(u[0], int) else list(u)


def render_layers(text: str, spans, underline=None) -> str:
    """형광펜(spans)과 밑줄(underline: 핵심 내용·용어 설명)을 함께 그린다.

    spans: [(시작, 끝, CSS 클래스, 툴팁)] — 서로 겹치지 않는다.
    underline: (시작, 끝, 종류[, 툴팁]) 하나 또는 목록. 앞의 것이 우선이고 겹치는 뒤의 것은 버린다.
    형광펜을 자르지 않도록 밑줄 경계를 넓힌다. 밑줄 안의 형광펜은 CSS에서 배경을 빼고 글자색만 남긴다.
    """
    scripts = [m.span() for m in P.SCRIPT.finditer(text)]      # 수식 첨자(x_{i}) 가운데에서는 자르지 않는다
    spans = sorted(sp for sp in spans if 0 <= sp[0] < sp[1] <= len(text)
                   and not any(a < sp[0] < b or a < sp[1] < b for a, b in scripts))
    wraps = []
    for w in as_wrappers(underline):
        ua, ub, kind = w[0], w[1], w[2]
        for a, b in scripts:
            ua, ub = (a if a < ua < b else ua), (b if a < ub < b else ub)
        if not (0 <= ua < ub <= len(text)):
            continue
        for a, b, *_ in spans:
            if a < ua < b:
                ua = a
            if a < ub < b:
                ub = b
        # 겹치지 않으면 그대로, 용어 설명이 핵심 내용 밑줄 안에 통째로 들어가면 안쪽에 겹쳐 그린다(교차하면 버림)
        inside = [o for o in wraps if o[0] <= ua and ub <= o[1]]
        crossing = [o for o in wraps if not (ub <= o[0] or ua >= o[1]) and o not in inside]
        if crossing or (inside and kind != "def"):
            continue
        wraps.append((ua, ub, kind, w[3] if len(w) > 3 else UL_TITLE.get(kind, "")))
    cuts = sorted({0, len(text), *(e for sp in spans for e in sp[:2]), *(e for w in wraps for e in w[:2])})
    out = []
    for x, y in zip(cuts, cuts[1:]):
        for w in sorted((w for w in wraps if w[0] == x), key=lambda w: -(w[1] - w[0])):   # 바깥 밑줄부터 연다
            out.append(f'<span class="pp-u {w[2]}" title="{esc(w[3])}">')
        sp = next((sp for sp in spans if sp[0] == x and sp[1] == y), None)
        if sp:
            tip = esc(sp[3])
            extra, attrs = sp[4:6] if len(sp) > 5 else ("", "")       # 표·그림 미리보기처럼 표시 안에 넣을 HTML과 속성
            out.append(f'<span class="{sp[2]}" tabindex="0" data-tip="{tip}" aria-label="{tip}"{attrs}>'
                       f'{F.to_html(text[x:y])}{extra}</span>')
        else:
            out.append(F.to_html(text[x:y]))
        out.extend("</span>" for w in wraps if w[1] == y)
    return "".join(out)


def render_ko(ko: str, ko_marks, active, underline=None, en_tips: dict | None = None, pop=None) -> str:
    """번역문 형광펜·밑줄. 툴팁은 영어 원문의 같은 표시와 같은 설명(뜻·규칙)을 보여 주고,
    위치는 번역기가 옮긴 태그에서 복원한 것이라 '원문 ○○'을 덧붙인다. pop=(표·그림 맥락, 문장 번호)."""
    spans, last = [], -1
    for a, b, cat, en in ko_marks:
        if CAT_RULE.get(cat) in active and a >= last:
            tip = (en_tips or {}).get((cat, (en or "").lower())) or MARK_LABEL[cat]
            more = extra = attrs = ""
            if cat == "reference" and pop and pop[0]:
                more, extra, attrs = float_pop(en or "", pop[1], pop[0])
            spans.append((a, b, f"pp-m {cat}", f"{tip} — 원문 '{en}'{more}", extra, attrs))
            last = b
    return render_layers(ko, spans, underline)


def mark_tip(m) -> str:
    """표시 툴팁: '범주: 설명'. 설명이 이미 범주 이름으로 시작하면 두 번 쓰지 않는다."""
    label = MARK_LABEL[m.category]
    return m.tip if m.tip.startswith(label) else f"{label}: {m.tip}"


def en_tips(a, i: int) -> dict[tuple[str, str], str]:
    """i번째 문장의 영어 표시 툴팁: (범주, 영어 표현 소문자) → 영어 쪽과 같은 설명. 반복 용어는 뜻 풀이."""
    s = a.sentences[i]
    tips = st.session_state.get("term_tips", {}).get(text_key(a.text), {})
    out = {}
    for m in all_marks(a):                 # 어려운 단어도 한국어 쪽에서 같은 설명이 뜨게
        if m.end > s.start and m.start < s.end:
            phrase = a.text[m.start:m.end]
            out.setdefault((m.category, phrase.lower()),
                           term_tip(phrase, m.tip, tips) if m.category == "term" else mark_tip(m))
    return out


def card_underlines(a) -> dict[int, list]:
    """문장 번호 → 그 문장의 밑줄 목록(문장 안 위치). 핵심 내용(신호 문구로 찾은 카드)이 먼저, 용어 설명이 뒤."""
    out: dict[int, list] = {}
    for c in a.skeleton:
        if c.sentence_idx is not None and c.underline:
            out.setdefault(c.sentence_idx, []).append((*c.underline, c.kind))
    for x, y, tip in a.explanations:
        s = next((s for s in a.sentences if s.start <= x < s.end), None)
        if s:
            out.setdefault(s.idx, []).append((x - s.start, min(y, s.end) - s.start, "def", tip))
    return out


def translation_layers(raw_text: str, full=None):
    """번역에 보낼 문장별 영어 형광펜·밑줄. 규칙 켜고 끄기와 상관없이 기본 규칙으로 만들어 캐시를 안정시킨다."""
    full = full or analyze(raw_text)
    uls = card_underlines(full)
    marks = [[(m.start - s.start, m.end - s.start, m.category) for m in full.marks if s.start <= m.start and m.end <= s.end]
             for s in full.sentences]
    jargon = G.jargon_marks(full)   # 단어표의 한국어 대응어를 얻으려는 태그(화면에는 그리지 않음)
    for s, row in zip(full.sentences, marks):
        row += [(x - s.start, y - s.start, c) for x, y, c in jargon if s.start <= x and y <= s.end
                and all(y - s.start <= a or x - s.start >= b for a, b, _ in row)]
    return marks, [[w[:3] for w in uls.get(s.idx, [])] for s in full.sentences]


def render_marked(text: str, start: int, end: int, marks, underline=None) -> str:
    """원문 문장(text[start:end]) 렌더링. underline은 문장 안 위치."""
    ss = st.session_state
    tips = ss.get("term_tips", {}).get(text_key(text), {})
    ctx = ss.get("float_ctx", {}).get(text_key(text))
    ctx = ctx and (ctx["floats"], ctx["first"], ctx["starts"])
    spans = []
    for m in marks:
        if not (m.end > start and m.start < end):
            continue
        phrase = text[m.start:m.end]
        tip = term_tip(phrase, m.tip, tips) if m.category == "term" else mark_tip(m)
        extra = attrs = ""
        if m.category == "reference" and ctx:          # 'Table 2'·'Fig. 3': 마우스를 올리면 미리보기, 누르면 띄우기
            more, extra, attrs = float_pop(phrase, ctx[2].get(start), ctx[:2])
            tip += more
        spans.append((max(m.start, start) - start, min(m.end, end) - start, f"pp-m {m.category}", tip, extra, attrs))
    return render_layers(text[start:end], spans, underline)


def term_tip(term: str, tip: str, tips: dict[str, str]) -> str:
    """반복 용어 툴팁: 뜻을 알면 뜻을 먼저, 모르면 뜻을 받는 방법을 알려 준다."""
    n = TIMES.search(tip)
    times = f" (이 글에 {n.group(1)}번)" if n else ""
    mean = tips.get(G.term_key(term))
    if mean:
        return f"{term}: {mean}{times}"
    return f"{term}: 이 글에 {n.group(1)}번 나옵니다" if n else term


def skeleton_card(card, a, ko: str | None = None, ko_ul=None) -> str:
    title, color = KIND_META[card.kind]
    basis_cls = card.basis
    basis_tip = {"signal": "신호 문구로 찾은 문장입니다. 밑줄은 신호 문구가 가리키는 핵심 내용입니다.",
                 "position": "신호 문구가 없어 위치로 고른 추정 문장입니다. 근거가 없어 핵심 내용 밑줄은 긋지 않습니다.",
                 "none": "규칙에 맞는 문장을 찾지 못했습니다."}[card.basis]
    reason = card.reason
    if card.sentence_idx is None:
        body, reason = missing_card_text(card, a)
        basis = BASIS_TEXT["none"]
    else:
        s = a.sentences[card.sentence_idx].text
        spans = [(*card.signal, f"pp-sig-{color}", f"신호 문구: {card.reason}")] if card.signal else []
        ul = card_underlines(a).get(card.sentence_idx, [])
        body = (f'<div class="pp-sk-text"><span class="pp-sk-no">문장 {card.sentence_idx + 1}</span>'
                f'{render_layers(s, spans, ul)}</div>')
        if len(s) > SK_CLAMP_CHARS:        # 긴 문장은 4줄까지만 보이고 눌러서 전체(세 카드 높이를 맞춤)
            body = f'<details class="pp-sk-more"><summary>{body}<span class="pp-more-btn">전체 보기</span></summary></details>'
        if ko:
            body += f'<div class="pp-sk-ko">{render_layers(ko, [], ko_ul)}</div>'
        basis = card.label
    est = " est" if card.basis == "position" else ""
    est += " missing" if card.sentence_idx is None else ""   # 찾지 못한 카드는 가볍게(찾은 문장에 눈이 먼저 가게)
    return (f'<div class="pp-panel pp-card {color}{est}"><div class="pp-card-head"><div class="pp-kind">'
            f'<span class="pp-kdot"></span>{title}</div><div class="pp-basis {basis_cls}" title="{esc(basis_tip)}">'
            f'{esc(basis)}</div></div>'
            f'{body}<div class="pp-reason">{ICON["info"]}<span>{esc(reason)}</span></div></div>')


def missing_card_text(card, a) -> tuple[str, str]:
    """찾지 못한 카드: 비어 보이지 않게 왜 없는지를 문장으로 알려 준다(지어낸 문장으로 채우지 않음)."""
    first_used = any(c.sentence_idx == 0 and c.kind != card.kind for c in a.skeleton)
    if card.kind == "problem" and first_used:
        msg = "이 글은 문제를 따로 밝히지 않고 첫 문장부터 바로 방법을 소개합니다."
    else:
        msg = {"problem": "문제를 직접 밝힌 문장이 없습니다.", "method": "방법을 소개하는 문장이 없습니다.",
               "result": "결과를 말하는 문장이 없습니다."}[card.kind]
    return (f'<div class="pp-sk-missing">{esc(msg)}</div>', "")


ROLE_META = {"background": ("배경", "gray"), "problem": ("문제", "blue"), "method": ("방법", "teal"),
             "result": ("결과", "violet"), "limit": ("한계", "gray")}


def flow_map(a, tr=None) -> str:
    """논문 흐름도: 문장 역할(배경 → 문제 → 방법 → 결과 → 한계)을 순서대로 이어 보여 준다."""
    uls = {c.sentence_idx: c.underline for c in a.skeleton if c.sentence_idx is not None and c.underline}
    in_cards = {c.sentence_idx for c in a.skeleton if c.sentence_idx is not None}
    steps = []
    for role in ROLE_ORDER:
        idxs = [i for i, r in enumerate(a.roles) if r == role]
        if not idxs:
            continue
        name, color = ROLE_META[role]
        i = idxs[0]
        s = a.sentences[i].text
        if i in in_cards:                  # 01 카드에 이미 나온 문장은 다시 쓰지 않고 가리키기만 한다
            steps.append(f'<div class="pp-flow-step {color}"><div class="pp-flow-head"><b>{name}</b>'
                         + "".join(f'<span class="pp-flow-no">{j + 1}</span>' for j in idxs)
                         + f'</div><div class="pp-flow-text pp-meta">문장 {i + 1} · 위 01 카드 참고</div></div>')
            continue
        if i in uls:
            snippet = s[uls[i][0]:uls[i][1]]
        else:
            words = s.split()
            snippet = " ".join(words[:14]) + (" …" if len(words) > 14 else "")
        ko = ""
        if tr and tr.ko and i < len(tr.ko):
            k = tr.ko[i]
            ko = f'<div class="pp-flow-ko">{esc(clip(F.to_plain(k), 61))}</div>'
        nums = "".join(f'<span class="pp-flow-no">{j + 1}</span>' for j in idxs)
        steps.append(f'<div class="pp-flow-step {color}"><div class="pp-flow-head"><b>{name}</b>{nums}</div>'
                     f'<div class="pp-flow-text">{F.to_html(snippet)}</div>{ko}</div>')
    if not steps:
        return '<div class="pp-meta">문장이 없습니다.</div>'
    detail = [i + 1 for i, r in enumerate(a.roles) if r == "detail"]
    note = ""   # 보충 문장 목록은 화면에서 뺐다(흐름 단계로 나누지 않은 문장 번호 나열이라 읽는 데 도움이 적었음)
    arrow = '<div class="pp-flow-arrow" aria-hidden="true">→</div>'
    return f'<div class="pp-flow">{arrow.join(steps)}</div>{note}'


def names_line(a, rows) -> str:
    """단어표에 넣지 않은 모델·데이터셋·기관 이름을 한 줄로(뜻을 풀 용어가 아니라 이름이라서)."""
    in_table = {e.term for e in rows}
    names = [n for n in G.proper_names(a) if n not in in_table]
    if not names:
        return ""
    chips = "".join(f'<span class="pp-chip gray">{esc(n)}</span>' for n in names[:30])
    more = f' <span class="pp-meta">외 {len(names) - 30}개</span>' if len(names) > 30 else ""
    return (f'<div class="pp-names"><span class="pp-names-label">이 글에 나온 모델·데이터셋·기관 이름 {len(names)}개</span>'
            f'<span class="pp-meta"> · 뜻을 풀 용어가 아니라 이름이라 단어표에서 뺐습니다</span>'
            f'<div class="pp-chips" style="margin-top:4px">{chips}{more}</div></div>')


def glossary_table(rows) -> str:
    ai = any(e.ai_meaning for e in rows)
    if not rows:
        return '<div class="pp-meta">이 글에는 한국어로 옮겨도 뜻이 안 풀릴 전문용어가 없습니다.</div>'
    body = "".join(
        f"<tr><td><b>{esc(e.term)}</b></td><td>{esc(', '.join(G.KIND_LABEL[k] for k in e.kinds))}</td>"
        f"<td>{esc(e.level)}</td>"
        f"<td>{e.count}</td><td>{('문장 ' + str(e.first_sentence)) if e.first_sentence else ''}</td>"
        f"<td>{esc(e.explanation)}</td><td>{esc(e.korean)}</td>"
        + (f'<td class="pp-ai">{esc(e.ai_meaning)}</td>' if ai else "") + "</tr>" for e in rows)
    ai_head = '<th>AI 풀이 <span class="pp-ai-badge">참고용</span></th>' if ai else ""
    # 짧은 칸(종류·난이도·횟수·위치)은 좁게, 설명·뜻 칸은 넓게. 값이 없는 칸은 '-' 대신 비운다(열 이름과 헷갈리지 않게)
    cols = ('<colgroup><col style="width:16%"><col style="width:10%"><col style="width:6%"><col style="width:6%">'
            '<col style="width:9%"><col style="width:23%"><col style="width:12%">'
            + ('<col style="width:18%">' if ai else "") + '</colgroup>')
    return (f'<div class="pp-panel" style="padding:6px 8px; overflow-x:auto"><table class="pp-table pp-gloss">{cols}<thead><tr>'
            f'<th>용어</th><th>종류</th><th>난이도</th><th>횟수</th><th>처음 나온 곳</th><th>풀네임·설명(원문)</th><th>한국어</th>'
            f'{ai_head}</tr></thead><tbody>{body}</tbody></table></div>')


SIGNAL_ROLE = {"problem": "문제", "method": "방법", "result": "결과"}


def paper_overview(paper) -> None:
    """PDF 논문 전체 지도: 절 고르기, 절별 요약 표(정규식이 찾은 핵심 문장), 논문 전체 어려운 단어표."""
    ss = st.session_state
    titles = [s.title for s in paper.sections]
    pages = paper_pages(paper)
    # 읽은 쪽 수 같은 알림은 제목 줄 오른쪽 설명에 함께(원문까지의 세로 거리를 줄인다)
    count = ss.get("paper_page_count") if ss.get("paper") is paper else None
    note = f"{len(titles)}개 절" + (f" · PDF {count}쪽" if count else "")
    tip = f"{paper.title} · 약 {paper.chars:,}자" + (" · " + " ".join(paper.notes) if paper.notes else "")
    st.markdown(sec_head("00", "논문 쪽 고르기", note, tip), unsafe_allow_html=True)
    with st.container(key="paper_nav"):
        ss.setdefault("paper_page", ss.source.get("page"))     # 입력 칸을 열었다 닫으면 위젯 상태가 지워져 다시 채운다
        labels = {p: (f"{p} · {len(ids)}개 절" if p == "본문" else p) for p, ids in pages.items()}
        st.segmented_control("쪽", list(pages), format_func=labels.get, key="paper_page", on_change=on_page_change,
                             label_visibility="collapsed")
        if "결론" not in pages:
            st.caption("결론·논의 절 제목을 찾지 못해 '결론' 쪽이 없습니다. 마지막 본문 절을 확인해 보십시오.")
        if ss.source.get("page") == "본문":
            body = pages["본문"]
            ss.setdefault("section_pick", ss.body_cur)
            st.markdown('<div class="pp-nav-label">본문 절 고르기</div>', unsafe_allow_html=True)
            st.pills("본문 절 고르기", list(range(len(body))), format_func=lambda j: titles[body[j]], key="section_pick",
                     on_change=pick_section, label_visibility="collapsed")

    analyses = [analyze(s.text) for s in paper.sections]
    rows = []
    for i, (sec, a) in enumerate(zip(paper.sections, analyses)):
        found = [(SIGNAL_ROLE[c.kind], a.sentences[c.sentence_idx].text) for c in a.skeleton
                 if c.sentence_idx is not None and c.basis == "signal"]
        key = "<br>".join(f'<span class="pp-chip blue">{r}</span> {esc(t[:110] + ("…" if len(t) > 110 else ""))}'
                          for r, t in found[:2]) or '<span class="pp-meta">신호 문구로 찾은 문장 없음</span>'
        subs = esc(", ".join(sec.subheads)) or "-"
        now = ' style="background:var(--blue-soft)"' if i in ss.source.get("section_ids", []) else ""
        rows.append(f"<tr{now}><td><b>{esc(sec.title)}</b></td><td>{len(a.sentences)}</td><td>{key}</td>"
                    f"<td>{subs}</td></tr>")
    tables = ss.get("paper_tables") or []
    figures = ss.get("paper_figures") or []
    # 펼침 칸 셋을 하나로 묶어(안은 탭) 01 뼈대 카드가 첫 화면에 들어오게 한다
    with st.expander(f"논문 전체 보기 (표 {len(tables)}개, 그림 {len(figures)}개)"):
        st.caption("참고문헌, 부록, 각주, 저자 정보는 분석하지 않습니다.")
        tab_map, tab_fl, tab_gl = st.tabs(["절별 지도", f"표·그림 {len(tables) + len(figures)}", "전체 단어표"])
    with tab_map:
        st.markdown(f'<div class="pp-panel" style="padding:6px 8px; overflow-x:auto"><table class="pp-table pp-overview">'
                    f'<thead><tr><th>절</th><th>문장</th><th>신호 문구로 찾은 핵심 문장</th><th>소제목</th></tr></thead>'
                    f'<tbody>{"".join(rows)}</tbody></table></div>', unsafe_allow_html=True)
    with tab_fl:
        st.caption("본문을 읽을 때는 표·그림을 처음 언급한 문장 바로 아래에 넣어 보여 줍니다. 여기는 전체 목록입니다.")
        if not tables and not figures:
            st.caption("'Table 1:'·'Figure 1:'처럼 시작하는 설명(캡션)을 찾지 못했습니다.")
        for t in tables + figures:
            table_card(t, "all")
    with tab_gl:
        whole = analyze("\n\n".join(s.text for s in paper.sections))
        entries = G.build(whole)
        st.download_button("전체 단어표 내려받기(CSV)", G.to_csv(entries), file_name="paperpath_paper_glossary.csv",
                           mime="text/csv", key="paper_glossary_csv", disabled=not entries)
        st.markdown(glossary_table(entries), unsafe_allow_html=True)
        st.markdown(names_line(whole, entries), unsafe_allow_html=True)
        st.caption("'처음 나온 곳'은 모든 절을 이어 붙였을 때의 문장 번호입니다. 한국어 대응어는 절마다 번역했을 때 그 절의 단어표에 나옵니다.")


def info_tip(text: str) -> str:
    """ⓘ 아이콘: 마우스를 올리거나 Tab으로 가면 설명이 뜬다(자잘한 안내를 화면에 늘 펼쳐 두지 않으려고)."""
    return f'<span class="pp-info" tabindex="0" role="note" aria-label="{esc(text)}" data-tip="{esc(text)}">ⓘ</span>'


def sec_head(num: str, title: str, note: str = "", tip: str = "") -> str:
    return (f'<div class="pp-sec"><div class="pp-sec-title"><span class="pp-sec-num">{num}</span>{esc(title)}</div>'
            f'<div class="pp-sec-note">{esc(note)}{" " + info_tip(tip) if tip else ""}</div></div>')


# ================================================================ 상단 바·소개

def go_home() -> None:
    """로고를 누르면: '논문 읽기'의 첫 화면(히어로·자료 넣기·저장된 문서). 읽던 자료와 번역은 그대로 남아 '다시 열기'로 돌아온다."""
    ss = st.session_state
    ss.page = PAGES[0]
    ss.show_input = True
    ss.resume_offer = None


def topbar() -> None:
    ok = engine_ok()
    with st.container(key="topbar"):
        c1, c2, c3 = st.columns([1.25, 2.1, 1.25], vertical_alignment="center")
        with c1.container(key="brand_home"):   # 로고·이름을 누르면 첫 화면(읽던 자료는 그대로 남는다)
            st.markdown(f'<div class="pp-brand"><div class="pp-mark">{ICON["doc"]}</div><div>'
                        f'<div class="pp-name">PaperPath</div><div class="pp-sub">처음 읽는 영어 논문 도우미</div></div></div>',
                        unsafe_allow_html=True)
            st.button("첫 화면으로", key="go_home", on_click=go_home, help="첫 화면으로")
        with c2, st.container(key="nav"):
            st.radio("페이지", PAGES, key="page", horizontal=True, label_visibility="collapsed")
        with c3.container(key="top_tools", horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
            if not ok:                     # 평소에는 상태 표시를 두지 않고(뜻 없는 장식), 규칙 엔진에 문제가 있을 때만 알린다
                st.markdown('<div class="pp-status"><span role="status"><span class="pp-dot err"></span>규칙 엔진 오류</span></div>',
                            unsafe_allow_html=True)
            dark = is_dark()
            st.button("밝게" if dark else "어둡게", key="theme_btn", on_click=toggle_dark,
                      icon=":material/light_mode:" if dark else ":material/dark_mode:",
                      help="기기 설정을 따르게 하려면 '읽기 설정'에서 바꿉니다")
            if not auth_ready():
                return
            if current_user():
                try:
                    name = st.user.get("name") or "로그인됨"
                except Exception:
                    name = "로그인됨"
                st.button("로그아웃", key="logout_btn", on_click=st.logout, help=f"{name} · 내 계정 기록은 남습니다")
            else:
                st.button("로그인", key="login_btn", on_click=st.login, icon=":material/login:",
                          help="Google 계정으로 로그인하면(선택) 번역 결과가 내 계정에 저장돼 다른 PC에서도 이어 볼 수 있습니다")


def clip(s: str, n: int) -> str:
    """n자보다 길면 단어 경계에서 자르고 '…'를 붙인다(단어 중간에서 끊겨 오타처럼 보이지 않게)."""
    s = (s or "").strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0] if " " in s[:n] else s[:n]
    return cut.rstrip(" ,:;·-") + "…"


def source_flag() -> str:
    src = st.session_state.source
    if src["kind"] == "none":
        return "아직 넣은 자료가 없습니다"
    if src["kind"] == "demo":
        return "화면 예시 데이터 · 직접 작성, 실제 논문 아님"
    if src["kind"] == "arxiv":
        return f"arXiv {src['id']} · {clip(src.get('title', ''), 40)} · 메타데이터 CC0"
    if src["kind"] == "pdf":
        return f"{clip(src.get('title', ''), 36)} — {src.get('section', '')}"
    return "붙여 넣은 텍스트 · 앱에 저장하지 않음"


# ================================================================ 논문 읽기

def input_panel() -> None:
    ss = st.session_state
    with st.container(key="input_panel"):
        c1, c2 = st.columns([1.6, 4.7], vertical_alignment="center")   # 개인정보 안내는 이름 옆 ⓘ로
        c1.markdown(f'<div class="pp-input-copy"><div>'
                    f'<div class="pp-field-label">분석할 논문 넣기 '
                    + info_tip(f"올린 파일·붙여 넣은 글은 서버에 남기지 않고, 읽은 문서와 번역은 이 브라우저에만 저장됩니다. "
                               f"번역할 때만 {engine_name()}로 보냅니다.") + '</div></div></div>', unsafe_allow_html=True)   # 넣는 방식은 옆 버튼이 말해 준다
        with c2:
            mode = st.segmented_control("입력 방식", MODES, key="input_mode", label_visibility="collapsed",
                                        format_func=MODE_LABEL.get) or M_PDF
        clicked = False
        if mode == M_PDF:
            with st.container(key="pdf_drop"):
                st.markdown(
                            '<div class="pp-drop-title">PDF 파일 가져오기</div>'
                            f'<div class="pp-drop-hint">{MAX_PDF_MB}MB 이하 '
                            + info_tip("글자를 선택할 수 있는 PDF만 읽습니다. 스캔한 이미지 PDF는 읽지 못합니다.") + '</div>', unsafe_allow_html=True)
                st.file_uploader("논문 PDF", type=["pdf"], key="pdf_file", label_visibility="collapsed",
                                 on_change=on_pdf_drop,
                                 help="스캔한 이미지 PDF는 글자가 없어 읽지 못합니다.")
        elif mode == M_ARXIV:
            i1, i2 = st.columns([3, 1], vertical_alignment="center")
            i1.text_input("arXiv ID", key="arxiv_id", placeholder="arXiv ID  예: 2402.08910",
                          label_visibility="collapsed")
            clicked = i2.button("초록 불러오기", type="primary", use_container_width=True, key="load_btn")
        else:
            st.text_area("영어 텍스트", key="paste_text", height=150, label_visibility="collapsed",
                         placeholder="영어 논문 초록이나 단락을 붙여 넣으십시오. PDF 복사 잔재(줄바꿈·쪽번호·머리말)는 자동으로 정리합니다.")
            clicked = st.button("분석하기", type="primary", key="load_btn")
        b1, b2 = st.columns([1, 1])
        b1.button("예시 문단으로 보기", key="demo_btn", type="tertiary", icon=":material/article:", on_click=load_demo)
        if ss.input_text:                  # 다시 넣다가 그만두면 보던 결과로 돌아간다
            b2.button("← 보던 결과로 돌아가기", key="back_btn", type="tertiary", on_click=set_show_input, args=(False,))
        recent_panel()

        if clicked:
            ss.input_error = None
            if mode == M_ARXIV:
                with busy("arXiv에서 초록을 불러오는 중"):
                    try:
                        row = fetch_abstract(ss.arxiv_id)
                        ss.input_text = row["abstract"]
                        ss.source = {"kind": "arxiv", "id": row["id"], "title": row["title"]}
                        ss.paper = None
                        ss.show_input = False
                        remember_doc(SV.doc_record("arxiv", row["title"], [{"title": "Abstract", "text": row["abstract"]}],
                                                   {"arxiv_id": row["id"]}), current=True)
                    except ArxivError as e:
                        ss.input_error = str(e)
            else:
                txt = ss.paste_text.strip()
                letters = sum(ch.isalpha() for ch in txt)
                if not txt:
                    ss.input_error = "붙여 넣은 텍스트가 없습니다."
                elif len(txt) > MAX_PASTE:
                    ss.input_error = f"텍스트가 너무 깁니다({len(txt):,}자). {MAX_PASTE:,}자 이하로 나눠 넣어 주십시오."
                elif letters and sum(ch.isascii() for ch in txt if ch.isalpha()) / letters < 0.8:
                    ss.input_error = "영어 텍스트가 아닌 것 같습니다. 영어 초록이나 단락을 넣어 주십시오."
                else:
                    ss.input_text = txt
                    ss.source = {"kind": "paste"}
                    ss.paper = None
                    ss.show_input = False
                    first = txt.split(".")[0][:60]
                    remember_doc(SV.doc_record("paste", f"붙여 넣은 글 · {first}", [{"title": "붙여 넣은 글", "text": txt}]),
                                 current=True)
            if not ss.input_error:
                st.rerun()                 # 위쪽 출처 표시까지 새 글 기준으로 다시 그린다
        if ss.input_error:
            st.error(ss.input_error)


def steps_panel(a) -> None:
    with st.container(key="steps_panel"):
        n_def = sum(1 for v in a.acronyms.values() if v)
        picks = ", ".join(f"{KIND_META[c.kind][0].split(' ·')[0]}={'문장 ' + str(c.sentence_idx + 1) if c.sentence_idx is not None else '없음'}"
                          for c in a.skeleton)
        steps = [
            ("① 전처리", f"최소 방어선 5종 적용. 지운 줄 {len(a.removed_lines)}개"),
            ("② 문장 분리", f"{len(a.sentences)}문장. 수식·인용·URL 안 마침표는 가림"),
            ("③ 약어 탐지", f"후보 {len(a.acronyms)}개, 풀네임 {n_def}개"),
            ("④ 뼈대 선택", picks),
            ("⑤ 추측·확신·참조", f"추측 {a.counts['hedge']} · 확신 {a.counts['confident']} · 참조 {a.counts['reference']}"),
            ("⑥ 번역(선택)", "버튼을 눌렀을 때만 번역 API 호출(Claude Haiku 또는 DeepL)"),
        ]
        st.markdown('<div class="pp-steps">' + "".join(f'<div class="pp-step"><b>{esc(t)}</b><span>{esc(d)}</span></div>'
                                                        for t, d in steps) + "</div>", unsafe_allow_html=True)
        if a.removed_lines:
            st.caption("제거된 줄: " + " / ".join(a.removed_lines[:8]))
        st.markdown("**준비된 규칙 켜고 끄기** · 끄면 위 원문 표시가 바로 바뀝니다(자유 정규식 입력은 없음)")
        rule_toggles()


def secret(name: str) -> str | None:
    """배포 사이트는 Streamlit 비밀값(st.secrets), 로컬은 .env에서 키를 읽는다. 키 값은 화면·로그에 내보내지 않는다."""
    try:
        key = st.secrets.get(name)
    except Exception:          # 로컬에 secrets.toml이 없으면 예외가 난다
        key = None
    return key or T.load_api_key(name)


# ================================================================ 로그인(선택)·내 계정 저장(C)

@st.cache_resource
def get_store():
    """내 계정 저장소. Supabase 주소·키가 없으면 None(로그인 기능을 숨긴다)."""
    if os.environ.get("PAPERPATH_TEST_STORE"):      # 테스트 전용: 서버 메모리 저장소
        return S.MemoryStore()
    url, key = secret("SUPABASE_URL"), secret("SUPABASE_SERVICE_KEY")
    return S.SupabaseStore(url, key) if url and key else None


def auth_ready() -> bool:
    """Google 로그인 설정([auth])·저장소 키·사용자 해시 소금이 모두 있을 때만 로그인 버튼을 보여 준다."""
    if os.environ.get("PAPERPATH_TEST_STORE"):
        return True
    try:
        ok = "auth" in st.secrets and bool(st.secrets["auth"].get("client_id"))
    except Exception:
        ok = False
    return ok and get_store() is not None and bool(secret("USER_ID_SALT"))


def current_user() -> str | None:
    """로그인한 사용자의 저장소 키(로그인 ID의 해시). 로그인하지 않았거나 설정이 없으면 None."""
    if not auth_ready():
        return None
    test = os.environ.get("PAPERPATH_TEST_USER")    # 테스트 전용: 로그인한 것처럼
    if test:
        return S.user_key(test, "test")
    try:
        sub = st.user.get("sub") if st.user.is_logged_in else None
    except Exception:
        return None
    return S.user_key(sub, secret("USER_ID_SALT")) if sub else None


PREFS_DAY = "prefs"                   # 내 계정 설정은 사용 기록 표(paperpath_usage)의 이 'day' 줄에 둔다(표를 새로 만들지 않음)


def doc_mark(d: dict) -> tuple:
    """내 계정에 다시 올릴지 볼 표시: 저장 시각, 지난 위치, 서재 자리(하나라도 바뀌면 올린다)."""
    return (d.get("ts", 0), repr(d.get("last")), d.get("shelf"))


def set_pref(name: str, value) -> None:
    """설정 하나를 이 브라우저와(로그인했으면) 내 계정에 저장한다."""
    ss = st.session_state
    ss.prefs[name] = value
    ss.prefs_pending[name] = value
    ss.prefs_account = True


def take_prefs(stored: dict) -> None:
    """브라우저·내 계정에서 불러온 설정을 받는다. 설정은 먼저 있던 값을 지키고, 단어장은 단어마다 나중에 바뀐 쪽으로 합친다."""
    ss = st.session_state
    for k, v in stored.items():
        if k != "words":
            ss.prefs.setdefault(k, v)
    theirs = W.clean(stored.get("words"))
    if theirs or my_words():
        both = W.merge(my_words(), theirs)
        if both != theirs or both != my_words():       # 한쪽에만 있던 단어를 양쪽에 저장한다
            set_words(both)


def my_words() -> dict:
    return st.session_state.prefs.get("words") or {}


def set_words(words: dict) -> None:
    set_pref("words", words)


def known_keys() -> frozenset[str]:
    """'아는 단어'로 표시한 단어: 본문 점선·어려운 단어표·AI 뜻 풀이 요청에서 뺀다."""
    return frozenset(k for k, _ in W.alive(my_words(), W.KNOWN))


def new_to_me(rows: list) -> list:
    known = known_keys()
    return [e for e in rows if W.key(e.term) not in known]


def account_sync() -> None:
    """C: 로그인했으면 내 계정 저장소와 번역·뜻 풀이 결과·다시 열 문서를 맞춘다.
    처음 한 번 계정의 기록을 불러오고(다른 PC에서 한 번역도 API 없이 보임), 그 뒤엔 새로 생긴 것만 올린다."""
    ss = st.session_state
    user = current_user()
    if not user:
        return
    store = get_store()
    try:
        if not ss.account_loaded:
            items, docs = store.load_all(user)
            ss.account_loaded = True               # 불러오기에 성공했을 때만(실패하면 다음 실행에서 다시 시도)
            tr, gl = SV.unpack_items(items)
            for k, r in tr.items():
                ss.translations.setdefault(k, r)
            for k, g in gl.items():
                ss.ai_gloss.setdefault(k, g)
            for k, item in items.items():
                ss.account_sig[k] = SV.signature(item)
            take_prefs(store.get_usage(user, PREFS_DAY) or {})
            for k, rec in docs.items():
                if SV.valid_doc(rec):
                    ss.account_docs[k] = doc_mark(rec)
                    if k not in ss.browser_docs:
                        remember_doc(rec)              # 이 브라우저의 '저장된 문서'에도 넣는다
        items = SV.pack_items(ss.translations, ss.ai_gloss)
        pending = {k: v for k, v in items.items() if ss.account_sig.get(k) != SV.signature(v)}
        docs = {k: d for k, d in ss.browser_docs.items() if ss.account_docs.get(k) != doc_mark(d)}
        if pending:
            store.put_items(user, pending)
            ss.account_sig.update({k: SV.signature(v) for k, v in pending.items()})
        if docs:
            store.put_docs(user, docs)
            ss.account_docs.update({k: doc_mark(d) for k, d in docs.items()})
        if ss.pop("prefs_account", False):
            # 계정 기록을 모두 지운 뒤에는, 단어장을 새로 바꾸기 전까지 이 브라우저의 단어장을 다시 올리지 않는다
            held = ss.get("words_held") is not None and ss.words_held == ss.prefs.get("words")
            store.put_usage(user, PREFS_DAY, {k: v for k, v in ss.prefs.items() if not (held and k == "words")})
        ss.account_msg = None
    except S.StoreError as e:
        ss.account_msg = str(e)


def account_delete_all() -> None:
    ss = st.session_state
    user = current_user()
    if not user:
        return
    ss.words_held = ss.prefs.get("words")
    try:
        get_store().delete_all(user)
        get_store().put_usage(user, PREFS_DAY, {k: v for k, v in ss.prefs.items() if k != "words"})   # 단어장도 계정에서 지운다
    except S.StoreError as e:
        ss.account_msg = str(e)
        return
    # 지금 화면에 남은 결과를 다음 동기화 때 다시 올리지 않도록 '올린 것'으로 표시해 둔다
    ss.account_sig = {k: SV.signature(v) for k, v in SV.pack_items(ss.translations, ss.ai_gloss).items()}
    ss.account_docs = {k: doc_mark(d) for k, d in ss.browser_docs.items()}
    ss.saved_msg = "내 계정에 저장된 기록을 모두 지웠습니다(이 브라우저에 저장된 것은 그대로입니다)."


def engine():
    """번역 엔진: Claude 키가 있으면 Claude Haiku 5.5, 없으면 DeepL."""
    return T.pick_engine(secret("ANTHROPIC_API_KEY"), secret("DEEPL_API_KEY"))


def engine_name() -> str:
    return "Claude(Anthropic) API" if engine()[0] == "claude" else "DeepL API"


class CountingCaller:
    """번역 API 호출을 세는 감싸개. 긴 글 묶음은 여러 스레드에서 동시에 부르므로 화면 상태(session_state)를
    건드리지 않고 잠금 아래에서 글자 수·호출 수만 센다(캐시에서 답하면 부르지 않으니 세지 않는다)."""

    def __init__(self, fn):
        self.fn, self.chars, self.calls, self.lock = fn, 0, 0, threading.Lock()
        self.slots, self.stop = threading.Semaphore(T.PARALLEL), None      # 여러 절을 함께 번역해도 동시 요청은 이만큼만

    def count(self, chars: int, calls: int) -> None:
        with self.lock:
            self.chars += chars
            self.calls += calls

    def __call__(self, texts: list[str], key: str, split: str) -> list[str]:
        with self.slots:
            if self.stop is not None and self.stop.is_set():
                raise T.TranslationError("번역을 그만두었습니다.")
            n = sum(T.plain_len(t) for t in texts)     # 태그(<s>·<m>·<u>)를 뺀 글자 수로 센다
            self.count(n, 1)                           # 보낼 때 센다: 도중에 그만둬도 이미 보낸 글자는 한도에 들어간다
            try:
                return self.fn(texts, key, split)
            except Exception:
                self.count(-n, -1)
                raise


def frequent_term_items(a, skip: set[str]) -> list[tuple[str, str, str]]:
    """반복 용어(밑줄 친 자주 나오는 단어) 중 단어표에 없는 것도 뜻 풀이 요청에 넣는다."""
    out, seen = [], set(skip)
    for m in a.marks:
        if m.category != "term":
            continue
        term = a.text[m.start:m.end]
        k = G.term_key(term)
        if k in seen:
            continue
        seen.add(k)
        sent = next((s.text for s in a.sentences if s.start <= m.start < s.end), "")
        out.append((term, sent, ""))
    return out


def meaning_items(a, rows) -> list[tuple[str, str, str]]:
    """AI 풀이로 보낼 단어: 원문에 밑줄로 보이는 반복 용어를 먼저 넣고(40개 상한에 밀리지 않게), 단어표 단어를 이어 붙인다."""
    freq = frequent_term_items(a, set())
    seen = {G.term_key(t) for t, _, _ in freq}
    return (freq + [it for it in G.ai_items(a, rows) if G.term_key(it[0]) not in seen])[:MAX_TERMS]


def fetch_meanings(todo: list[tuple], say) -> None:
    """AI 풀이: 글마다 단어표의 단어 + 반복 용어의 뜻을 Claude에 한 번씩 보낸다(결과는 이 화면에만 저장).
    단어표 칸과 원문 반복 용어 밑줄의 툴팁에 함께 쓴다. todo = [(분석 결과, 단어표 줄)]."""
    ss = st.session_state
    ss.ai_gloss_error = None
    key = secret("ANTHROPIC_API_KEY")
    jobs = []                              # [(글 열쇠, 보낼 단어, 글자 수)]
    for a, rows in todo:
        items = meaning_items(a, rows)
        if items:
            jobs.append((text_key(a.text), items, sum(len(t) + len(x) + len(k) for t, x, k in items)))
    # 단어 40개 × 문장 300자까지라 번역의 '한 번 4,000자' 한도와 성격이 달라 화면·하루 한도만 본다
    while jobs and (reason := usage.check(sum(j[2] for j in jobs), ss.deepl_calls + len(jobs) - 1, engine="claude",
                                          per_request=False)):
        ss.ai_gloss_error = reason
        jobs.pop()                         # 한도를 넘는 만큼 뒤의 글부터 뺀다

    def task(items):
        return lambda note, stop: None if stop.is_set() else explain_terms(items, key)

    def now(n: int) -> None:
        say("단어 뜻을 풀이하는 중" + (f" {min(n + 1, len(jobs))}/{len(jobs)}절" if len(jobs) > 1 else ""),
            n / len(jobs) if len(jobs) > 1 else None)

    if not jobs:
        return
    done = 0
    now(done)
    try:
        with closing(T.run_together([task(items) for _, items, _ in jobs])) as news:
            for kind, i, got in news:
                if kind == "done":
                    usage.record(jobs[i][2])
                    ss.deepl_calls += 1
                    ss.ai_gloss[jobs[i][0]] = got
                    done += 1
                now(done)
    except T.TranslationError as e:
        ss.ai_gloss_error = str(e)


def term_meanings(a, tr) -> dict[str, str]:
    """반복 용어 툴팁에 쓸 뜻: AI 풀이 → 원문에서 찾은 풀네임·설명 → 번역기의 한국어 대응어 순서로."""
    ai = st.session_state.ai_gloss.get(text_key(a.text), {})
    out = {}
    for e in G.build(a, G.korean_marks(tr)):
        explained = e.explanation if e.explanation and e.explanation != "이 글에서 정의를 찾지 못함" else ""
        mean = ai.get(e.term) or explained or (f"한국어로 '{e.korean}'" if e.korean else "")
        if mean:
            out[G.term_key(e.term)] = mean
    for term, mean in ai.items():
        out.setdefault(G.term_key(term), mean)
    return out


def translated(text: str) -> bool:
    res = st.session_state.translations.get((text_key(text), True))
    return res is not None and (res.ko is not None or res.paragraph is not None)


def texts_to_translate() -> list[str]:
    """논문에서 아직 번역하지 않은 글: 지금 읽는 곳부터 뒤로, 그다음 앞쪽 순서. 논문이 아니면 지금 글만."""
    ss = st.session_state
    stops = reading_stops()
    at = stop_now(stops)
    if at is None:
        return [] if translated(ss.input_text) else [ss.input_text]
    texts = paper_texts(ss.paper)
    return [t for t in texts[at:] + texts[:at] if not translated(t)]


def translate_texts(a, texts: list[str], file_cache: bool) -> None:
    """글(논문이면 절) 여러 개를 함께 번역한다. 보내기 전에 한도를 확인해 들어가는 만큼만 앞에서부터 보내고,
    절 하나가 끝날 때마다 바로 저장한다(도중에 그만두거나 한 절이 실패해도 끝난 절은 남는다)."""
    ss = st.session_state
    name, key, fn = engine()
    lim = usage.LIMITS[name]
    ss.translate_note = None
    with busy("번역할 문장을 고르는 중", stoppable=True) as say:
        jobs = []                          # [(분석 결과, 문장들, 묶음별 글자 수)]
        for text in texts:
            full = analyze(text)
            sents = [x.text for x in full.sentences]
            jobs.append((full, sents, [sum(len(x) + 1 for x in sents[i:j]) for i, j in T.chunk_ranges(sents, lim.per_request)]))
        asked, why, gate = len(jobs), None, None
        while jobs and key:
            sizes = [n for _, _, row in jobs for n in row]
            reason = usage.check_batch(sizes, ss.deepl_calls, engine=name)
            gate = None if reason else quota_gate(a, sum(sizes))
            reason = reason or (gate and gate[0])
            if not reason:
                break
            why = reason
            jobs.pop()                     # 한도를 넘으면 뒤의 절부터 뺀다
        if not jobs:
            if translated(a.text):         # 지금 글은 이미 번역됐고 남은 절이 한도에 걸린 경우
                ss.translate_note = (ss.current_doc, why)
            else:
                ss.translations[(text_key(a.text), True)] = T.TranslationResult(ko=None, mode="none", error=why)
            return

        caller = CountingCaller(fn)
        layers = [translation_layers(full.text, full) for full, _, _ in jobs]

        def task(full, sents, layer):
            def run(note, stop):
                caller.stop = stop
                return T.translate_chunked(sents, lim.per_request, marks=layer[0], underlines=layer[1], on_part=note,
                                           acronyms=full.acronyms, use_file_cache=file_cache, api_key=key, caller=caller,
                                           engine=name)
            return run

        total, parts, done, failed = sum(len(row) for _, _, row in jobs), 0, 0, []

        def now() -> None:
            say("번역 중" + (f" {min(done + 1, len(jobs))}/{len(jobs)}절" if len(jobs) > 1 else ""), parts / max(total, 1))

        now()
        try:
            with closing(T.run_together([task(full, sents, layer) for (full, sents, _), layer in zip(jobs, layers)])) as news:
                for kind, i, res in news:
                    parts += kind == "part"
                    if kind == "done":
                        done += 1
                        k = text_key(jobs[i][0].text)
                        ok = res.ko is not None or res.paragraph is not None
                        if not ok:
                            failed.append(res.error)
                        if ok or k == text_key(a.text):           # 실패는 지금 읽는 글만 그 자리에 알린다
                            ss.translations[(k, True)] = res
                    now()
        finally:                           # 그만두기를 눌러도 이미 보낸 글자는 센다
            if caller.calls:
                usage.record(caller.chars)
                ss.deepl_calls += caller.calls             # 엔진과 상관없이 이 화면의 번역 호출 수
                quota_record(gate, caller.chars)
        if asked > len(jobs):
            ss.translate_note = (ss.current_doc, f"{len(jobs) - len(failed)}개 절을 번역했습니다. 남은 {asked - len(jobs)}개 절은 "
                                                 f"한도 때문에 번역하지 않았습니다. {why}")
        elif failed and len(jobs) > 1:
            ss.translate_note = (ss.current_doc, f"{len(failed)}개 절은 번역하지 못했습니다. {failed[0]}")
        # Claude로 번역했으면 같은 김에 단어 뜻도 받아 둔다(반복 용어 툴팁·단어표). 이미 Claude로 보내는 글이라 안내 범위 안
        if name == "claude":
            got = [full for full, _, _ in jobs if text_key(full.text) not in ss.ai_gloss
                   and (r := ss.translations.get((text_key(full.text), True))) is not None and r.ko is not None]
            fetch_meanings([(full, new_to_me(G.build(full))) for full in got], say)


# ---------------------------------------------------------------- 사용자별 번역 한도(src/quota.py)

def quota_doc(a) -> tuple[str, bool]:
    """번역 한도를 셀 문서 id와, 오늘 전에 이미 번역을 시작한 문서인지(저장된 번역이 있는 글이 있으면)."""
    ss = st.session_state
    rec = ss.browser_docs.get(ss.current_doc) if ss.current_doc else None
    if rec is None:
        return text_key(a.text), False
    return rec["id"], doc_progress(rec)[0] > 0


def quota_gate(a, chars: int):
    """보내기 전 확인. 로그인 설정이 없으면(로컬 개발) 사용자별 한도를 두지 않는다.
    돌려주는 값: (막는 이유 또는 None, 기록에 쓸 정보)."""
    if not auth_ready():
        return None
    ss = st.session_state
    user = current_user()
    if not user:
        return Q.check_guest(ss.guest_chars, chars), ("guest",)
    doc_id, started = quota_doc(a)
    try:
        day_usage = get_store().get_usage(user, usage._today())
    except S.StoreError:
        return None, None                  # 저장소가 잠깐 안 되면 사이트 전체 한도만 적용한다
    started = started and doc_id not in (day_usage.get("docs") or {})
    return Q.check_user(day_usage, doc_id, started, chars), ("user", user, doc_id, started)


def quota_record(gate, chars: int) -> None:
    """번역 API를 실제로 부른 글자 수만 기록한다(저장된 번역·캐시는 세지 않음)."""
    if not gate or not gate[1]:
        return
    ss = st.session_state
    info = gate[1]
    if info[0] == "guest":
        ss.guest_chars += chars
        return
    _, user, doc_id, started = info
    try:
        day = usage._today()
        get_store().put_usage(user, day, Q.add_user(get_store().get_usage(user, day), doc_id, started, chars))
    except S.StoreError as e:
        ss.account_msg = str(e)


def quota_line() -> str | None:
    """번역 칸에 보여 줄 오늘 남은 번역. 로그인 설정이 없으면 None."""
    if not auth_ready():
        return None
    ss = st.session_state
    user = current_user()
    if not user:
        return (f"로그인 없이 맛보기 번역 {ss.guest_chars:,}/{Q.GUEST_CHARS:,}자 · 로그인하면 하루에 논문 "
                f"{Q.PAPERS_PER_DAY}편을 끝까지 번역할 수 있습니다")
    try:
        day_usage = get_store().get_usage(user, usage._today())
    except S.StoreError:
        return None
    docs = day_usage.get("docs") or {}
    cur = docs.get(ss.current_doc or "", {})
    return (f"오늘 새 논문 {Q.new_papers(day_usage)}/{Q.PAPERS_PER_DAY}편 번역 · 이 논문 오늘 {cur.get('chars', 0):,}/"
            f"{Q.MAX_CHARS_PER_PAPER:,}자 · 저장된 번역을 다시 여는 것은 세지 않습니다")


def ko_html(res, i: int, a) -> str:
    """i번째 문장의 한국어 번역(형광펜·밑줄 포함)."""
    marks_ko, uls_ko = res.ko_marks or [], res.ko_underlines or []
    body = render_ko(res.ko[i], marks_ko[i] if i < len(marks_ko) else [], a.active_rules,
                     as_wrappers(uls_ko[i]) if i < len(uls_ko) else None,
                     en_tips(a, i) if i < len(a.sentences) else None,
                     (cur_float_ctx(a)[:2], i))
    return f'<div class="pp-text">{body}</div>'


def hard_marks(a) -> list:
    """단어표의 어려운 단어('rare': 일상 영어에서 아주 드문 말)를 본문 위치마다 점선 표시로. 설명창에는 뜻(AI 풀이·원문 설명·
    번역 대응어 중 있는 것)·난이도·이 글에 나온 횟수. 정규식 표시(약어·반복 용어 등)와 겹치는 곳은 그쪽을 남긴다."""
    from src.extract import Mark

    ss = st.session_state
    key = text_key(a.text)
    tips = ss.get("term_tips", {}).get(key, {})
    cache = ss.setdefault("hard_marks_cache", {})
    known = known_keys()
    sig = (key, len(tips), tuple(sorted(tips.items()))[:3], known)
    if cache.get("sig") == sig:
        return cache["marks"]
    rows = {G.term_key(e.term): e for e in G.build(a) if "rare" in e.kinds}
    taken = [(m.start, m.end) for m in a.marks]
    out = []
    for x, y, low in G.rare_word_spans(a.text, frozenset(t.start for t in a.sentences)):
        e = rows.get(G.term_key(low))
        if e is None or W.key(e.term) in known or any(x < b and y > s0 for s0, b in taken):
            continue
        mean = tips.get(G.term_key(e.term)) or "뜻 풀이는 아직 없습니다"
        level = f", 난이도 {e.level}" if e.level else ""
        out.append(Mark(x, y, "jargon", JARGON_RULE, f"{e.term}: {mean} (이 글에 {e.count}번{level})"))   # 앞에 '어려운 단어 · '는 mark_tip이 붙인다
    cache.clear()
    cache.update(sig=sig, marks=out)
    return out


def all_marks(a) -> list:
    """화면에 그릴 표시: 정규식 표시 + (켜져 있으면) 어려운 단어 점선."""
    if JARGON_RULE not in a.active_rules:
        return a.marks
    return sorted([*a.marks, *hard_marks(a)], key=lambda m: m.start)


def en_html(a, s, uls) -> str:
    html_ = render_marked(a.text, s.start, s.end, all_marks(a), uls.get(s.idx))
    # 시약 품번 괄호 '(Sigma-Aldrich, cat. no. B3883)'는 작고 흐리게: 지우지 않고 시약 이름이 눈에 띄게만 한다
    html_ = CATALOG_HTML.sub(dim_catalog, html_)
    return f'<div class="pp-text">{html_}</div>'


def current_translation(a):
    """지금 글의 번역 결과(문장별로 짝이 맞은 것만). 번역을 껐거나 아직 없으면 None."""
    ss = st.session_state
    res = ss.translations.get((text_key(a.text), True))
    if not ss.show_translation or res is None or res.ko is None:
        return None
    return res


def table_card(t, prefix: str) -> None:
    """표 하나: 번호·쪽·캡션, 잘라 낸 이미지, 칸이 깔끔하면 '표로 보기'(CSV)."""
    where = "쪽 전체(영역을 찾지 못함)" if t.whole_page else ("표 영역" if t.kind == "table" else "그림 영역")
    st.markdown(f'<div class="pp-table-cap"><b>{esc(t.label)}</b> <span class="pp-meta">· {t.page}쪽 · {where}</span><br>'
                f'{esc(t.caption)}</div>', unsafe_allow_html=True)
    st.image(t.png, width=min(t.view_width, 900))    # 고해상도 이미지를 인쇄 크기의 1.5배로(오른쪽 위 버튼으로 전체 화면)
    if t.grid:
        with st.expander(f"Table {t.num} 표로 보기(자동 인식, 원본 이미지와 비교해 주십시오)"):
            import pandas as pd
            width = max(len(r) for r in t.grid)
            rows = [r + [""] * (width - len(r)) for r in t.grid]
            df = pd.DataFrame(rows[1:], columns=[c or f"열{i + 1}" for i, c in enumerate(rows[0])]) \
                if len(set(rows[0])) == width else pd.DataFrame(rows)
            st.dataframe(df, hide_index=True, use_container_width=True)
            st.download_button("CSV로 내려받기", df.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"table_{t.num}.csv", mime="text/csv", key=f"tcsv_{prefix}_{t.num}")


def float_context(a) -> dict:
    """지금 글이 언급하는 표·그림(정규식 TABLE_MENTION·FIGURE_MENTION) {(table|figure, 번호): TableInfo}.
    논문 전체의 표·그림에서 찾으므로 다른 절에 있는 표도 띄울 수 있다. PDF가 아니면 비어 있다."""
    ss = st.session_state
    if ss.source["kind"] != "pdf":
        return {}
    pool = {(t.kind, t.num): t for t in (ss.get("paper_tables") or []) + (ss.get("paper_figures") or [])}
    return {k: pool[k] for k in first_mentions(a.text, a.sentences) if k in pool}


def cur_float_ctx(a) -> tuple:
    """지금 글의 (표·그림, 처음 언급 문장, 문장 시작 위치 → 번호). 긴 절을 나눠 읽을 때는 보이는 부분에서 처음 언급한
    문장에 카드를 둔다(그래야 어느 부분을 읽든 그 표·그림으로 이동할 수 있다)."""
    ctx = st.session_state.get("float_ctx", {}).get(text_key(a.text))
    if not ctx:
        return {}, {}, {}
    part = shown(a)
    span = (part[0].idx, part[-1].idx) if part else None
    if ctx["span"] != span:
        ctx["span"] = span
        ctx["first"] = {k: i for k, i in first_mentions(a.text, part).items() if k in ctx["floats"]}
    return ctx["floats"], ctx["first"], ctx["starts"]


def float_store(floats: dict) -> str:
    """눌러서 띄울 내용(캡션·이미지·크게 보기)을 화면에 숨겨 둔다. FLOAT_DOCK_CORE가 베껴 쓴다."""
    items = "".join(
        f'<div data-flt="{k}-{n}" data-label="{esc(t.label)} · {t.page}쪽">'
        f'<div class="pp-float-cap">{esc(t.caption)}</div>{float_box((k, n), t, "pp-full", 900)}{zoom_box((k, n), t, t.label)}</div>'
        for (k, n), t in floats.items())
    return f'<div class="pp-flt-store" style="display:none">{items}</div>' if items else ""


def float_style(floats: dict) -> str:
    """표·그림 이미지를 CSS 클래스 하나에 한 번만 싣는다(본문 카드·마우스 미리보기가 같은 이미지를 나눠 씀)."""
    import base64
    rules = "".join(f".pp-flt-{k}-{n}{{background-image:url(data:{t.mime};base64,{base64.b64encode(t.png).decode()})}}"
                    for (k, n), t in floats.items())
    return f"<style>{rules}</style>" if rules else ""


def float_box(key, t, cls: str, max_w: int, max_h: int | None = None, fixed: bool = False, native: bool = False) -> str:
    """이미지 자리(배경 이미지 + 원래 가로세로 비율). max_h를 주면 그 높이에 맞춰 줄인 미리보기.
    fixed면 너비를 픽셀로 고정한다(마우스 미리보기 상자는 내용 너비를 따르므로 %를 쓰면 0이 된다)."""
    # 고해상도 이미지는 인쇄 크기의 1.5배로 줄여 보인다. native면 이미지 픽셀 그대로(크게 보기)
    w = (t.width or 600) if native else t.view_width
    if max_h and t.height:
        w = min(w, int(max_h * t.width / t.height))
    ratio = f"{t.width or 4} / {t.height or 3}"
    return (f'<span class="pp-flt pp-flt-{key[0]}-{key[1]} {cls}" role="img" aria-label="{esc(t.label)}" '
            f'style="aspect-ratio:{ratio}; width:{f"{min(w, max_w)}px" if fixed else f"min(100%, {min(w, max_w)}px)"}"></span>')


def zoom_box(key, t, label: str) -> str:
    """'크게 보기': 누르면 화면 전체를 덮는 창에 원본 해상도로(넘치면 스크롤), 다시 누르면(✕ 닫기) 닫힌다.
    Streamlit 버튼은 글 상자 안에 둘 수 없어 HTML details만으로 만든다(스크립트 없이, 키보드 Enter로도 열고 닫힘)."""
    return (f'<details class="pp-zoom"><summary><span class="pp-zoom-open">크게 보기</span>'
            f'<span class="pp-zoom-close">✕ 닫기</span></summary>'
            f'<div class="pp-zoom-view" role="dialog" aria-label="{esc(label)} 크게 보기">'
            f'<div class="pp-zoom-cap">{esc(t.caption)}</div>'
            f'{float_box(key, t, "pp-zoom-img", t.width or 1200, fixed=True, native=True)}'
            f'</div></details>')


def float_cards(i: int, ctx, ko: bool = False) -> str:
    """i번째 문장이 처음 언급한 표·그림 카드: 작은 미리보기, 누르면 원래 크기.
    ko면 한국어 번역 쪽 카드(이름을 '표 2'·'그림 1'로, 캡션은 원문 그대로)."""
    floats, first = ctx[0], ctx[1]
    out = []
    for key, idx in first.items():
        if idx != i:
            continue
        t = floats[key]
        icon = "📊" if t.kind == "table" else "🖼️"
        label = f"{'표' if t.kind == 'table' else '그림'} {t.num}" if ko else t.label
        where = " · 쪽 전체(영역을 찾지 못함)" if t.whole_page else ""
        cap = t.caption if len(t.caption) <= 160 else t.caption[:159] + "…"
        # 기본은 한 줄(이름·쪽·캡션 앞부분)로 접어 두어 문장 흐름을 끊지 않는다. 누르면 원래 크기로 펼친다
        short = cap if len(cap) <= 70 else cap[:69] + "…"
        out.append(f'<div class="pp-float" data-flt="{key[0]}-{key[1]}"><details><summary><div class="pp-float-head">{icon} <b>{esc(label)}</b>'
                   f' <span class="pp-meta">· {t.page}쪽{where} · 펼치기</span>'
                   f' <span class="pp-float-short">{esc(short)}</span></div></summary>'
                   f'<div class="pp-float-cap">{esc(cap)}</div>{float_box(key, t, "pp-full", 900)}'
                   f'{zoom_box(key, t, label)}</details></div>')
    return "".join(out)


def eq_rows(a) -> dict[int, list[int]]:
    """지금 글의 {문장 번호: 바로 뒤에 놓을 줄 수식 번호들}."""
    ss = st.session_state
    if ss.get("paper") is None or ss.source.get("kind") != "pdf":
        return {}
    secs = [ss.paper.sections[i] for i in ss.source.get("section_ids") or []]
    if "\n\n".join(s.text for s in secs) != a.text:
        return {}
    marks, at = [], 0
    for s in secs:
        marks += [[at + i, n] for i, n in s.eq_at]
        at += len(s.text) + 2
    return F.after_sentence(a.sentences, marks)


def eq_cards(a, i: int) -> str:
    """i번째 문장 뒤에 놓인 줄 수식: 원문에서 잘라 낸 그림(투명 바탕이라 밝고 어두운 화면 모두 글자색을 따른다)."""
    ss = st.session_state
    key = (text_key(a.text), ss.get("current_doc"))
    cache = ss.setdefault("eq_rows_cache", {})
    if key not in cache:
        cache.clear()
        cache[key] = eq_rows(a)
    out = []
    for n in cache[key].get(i, []):
        eq = (ss.get("paper_eqs") or {}).get(str(n))
        if eq is None:
            out.append('<div class="pp-eq pp-meta">수식 자리입니다. PDF를 다시 넣으면 보입니다.</div>')
            continue
        png, em, label = eq
        number = f'<span class="pp-eq-no">{esc(label)}</span>' if label else ""
        out.append(f'<div class="pp-eq"><div class="pp-eq-box"><img style="--em:{float(em)}" alt="{esc(f"수식 {label}".strip())}" '
                   f'src="data:image/png;base64,{esc(png)}"></div>{number}</div>')
    return "".join(out)


def float_pop(phrase: str, sent_idx: int | None, ctx) -> tuple[str, str, str]:
    """'Table 2'·'Figures 1 and 4' 표시에 붙일 (툴팁 덧말, 마우스를 올리면 뜨는 미리보기 HTML, 눌러서 띄우는 속성)."""
    floats, first = ctx[0], ctx[1]
    keys = [k for k in mention_keys(phrase) if k in floats]
    if not keys:
        return "", "", ""
    where = []
    for k in keys:
        idx = first.get(k)
        if idx is not None:
            where.append(f"{floats[k].label}: " + ("바로 아래에 있습니다" if idx == sent_idx else f"문장 {idx + 1} 아래에 있습니다"))
    names = " ".join(f"{k}-{n}" for k, n in keys)
    return (f" · {', '.join(where) or floats[keys[0]].label}(누르면 띄워 놓고 볼 수 있습니다)",
            f'<span class="pp-pop">{float_box(keys[0], floats[keys[0]], "", 520, fixed=True)}</span>',
            f' role="button" aria-expanded="false" data-flt="{names}"')


LONG_SENTS = 40                       # 문장이 이보다 많은 글은 나눠 읽는다
PART_SENTS = 30                       # 소제목 위치를 모를 때 한 부분의 문장 수
PART_MIN = 8                          # 소제목으로 나눈 부분이 이보다 짧으면 다음 부분과 합친다
CATALOG_HTML = re.compile(r"\((?:[^()]*?,\s*)?cat\.\s*no\.[^()]*\)")   # 렌더된 HTML 안 품번 괄호


def dim_catalog(m) -> str:
    """품번 괄호를 흐린 글씨로 감싼다. 안에 형광펜 태그('Sigma-Aldrich' 반복 용어)가 있어도 짝이 맞을 때만 감싼다."""
    inner = m.group()
    if inner.count("<span") != inner.count("</span>"):
        return inner
    return f'<span class="pp-cat">{inner}</span>'
PART_PILLS_MAX = 6                    # 부분이 이보다 많으면 버튼 대신 드롭다운


def section_now():
    """지금 읽는 PDF 절(본문 쪽에서 절 하나를 고른 경우). 아니면 None."""
    ss = st.session_state
    ids = ss.source.get("section_ids") or []
    if ss.get("paper") is None or ss.source.get("kind") != "pdf" or len(ids) != 1:
        return None
    return ss.paper.sections[ids[0]]


def fallback_ok() -> bool:
    """위치로 대신 고르는 뼈대 카드(첫 문장=분야 배경 등)를 써도 되는 글: 초록·서론·결론 쪽, PDF가 아닌 글."""
    ss = st.session_state
    if ss.source.get("kind") != "pdf" or ss.source.get("page") != "본문":
        return True
    sec = section_now()
    return sec is None or bool(P.FALLBACK_TITLE.match(sec.title))


def protocol_section(a) -> bool:
    """실험 절차 절: 제목이 Procedure·Materials·Timing 등이거나, 원문에 주의·멈춤 지점 표시가 3개 이상."""
    sec = section_now()
    if sec is not None and P.PROTO_SECTION.match(sec.title):
        return True
    return sum(bool(P.PROTO_CAUTION.search(s.text) or P.PROTO_PAUSE.search(s.text)) for s in a.sentences) >= 3


def reagent_name(before: str) -> str:
    """품번 괄호 바로 앞 글자에서 시약 이름: 마지막 문장·목록 경계 뒤, 대문자(또는 '3,5-Di…'처럼 숫자+글자)로
    시작하는 마지막 낱말부터. 대문자가 없으면 끝 세 낱말('porcine bile'). 글자가 없으면 ''."""
    tail = re.split(r"[;.)\n]\s*|,\s+", before)[-1].split()
    starts = [i for i, w in enumerate(tail) if w[:1].isupper() and w != "CAUTION" or re.match(r"\d[\d,]*-[A-Za-z]", w)]
    if starts:
        i = starts[-1]
        while i - 1 in starts:             # 'Bile Acid Assay Kit'처럼 대문자 낱말이 이어지면 처음부터
            i -= 1
        words = tail[i:]
    else:
        words = tail[-3:]
    name = " ".join(words).strip(" ,")
    return name if re.search(r"[A-Za-z]{3}", name) else ""


def protocol_cards(a) -> None:
    """절차 요점 카드 3장: 주의(CRITICAL·CAUTION) · 멈춤 지점(PAUSE POINT) · 단계와 소요 시간 · 시약·제품(품번) 중
    원문에서 찾은 것이 있는 카드부터. 모두 원문 글자 그대로."""
    def items(pat, limit=3):
        hits = [s for s in a.sentences if pat.search(s.text)]
        lis = []
        for s in hits[:limit]:
            m = pat.search(s.text)
            body = (esc(s.text[:m.start()]) + f'<span class="pp-proto-tag">{esc(m.group())}</span>'
                    + esc(s.text[m.end():][:220]) + ("…" if len(s.text) - m.end() > 220 else ""))
            lis.append(f'<li><span class="pp-sk-no">문장 {s.idx + 1}</span>{body}</li>')
        return hits, "".join(lis)

    sec = section_now()
    steps = [int(m.group("n")) for m in P.PROTO_STEP.finditer(a.text)]
    timed = [h for h in (sec.subheads if sec else []) if "Timing" in h]
    cards = []                             # (찾았는지, 제목, 색, 개수, 본문)
    for title, color, pat, none_msg in (
            ("주의 · CRITICAL·CAUTION", "blue", P.PROTO_CAUTION, "이 절에는 주의(CRITICAL·CAUTION) 표시가 없습니다."),
            ("멈춤 지점 · PAUSE POINT", "teal", P.PROTO_PAUSE, "이 절에는 멈춰도 되는 지점(PAUSE POINT) 표시가 없습니다.")):
        hits, lis = items(pat)
        body = (f'<ul class="pp-proto-list">{lis}</ul>' if hits else f'<div class="pp-sk-missing">{none_msg}</div>')
        more = " · 처음 3개만" if len(hits) > 3 else ""
        cards.append((bool(hits), title, color, f"{len(hits)}개{more}", body))
    hits, lis = items(P.PROTO_TIMING)
    head = []
    if steps:
        head.append(f"<li>번호 단계 <b>{min(steps)}–{max(steps)}</b> · {len(set(steps))}개</li>")
    head += [f"<li>{esc(h)}</li>" for h in timed[:3]]
    body = (f'<ul class="pp-proto-list">{"".join(head)}{lis}</ul>' if head or hits else
            '<div class="pp-sk-missing">이 절에는 번호 단계나 소요 시간 표시가 없습니다.</div>')
    cards.append((bool(head or hits), "단계 · 소요 시간", "violet", f"단계 {len(set(steps))}개", body))
    # 시약·제품: 'Bovine bile (Sigma-Aldrich, cat. no. B3883)'처럼 품번이 붙은 항목. 이름은 괄호 바로 앞 낱말들
    names = []
    for m in P.CATALOG_PAREN.finditer(a.text):
        name = reagent_name(a.text[max(0, m.start() - 80):m.start()])
        if name and name not in names:
            names.append(name)
    lis = "".join(f"<li><b>{esc(n)}</b></li>" for n in names[:5])
    body = (f'<ul class="pp-proto-list">{lis}</ul>' if names else
            '<div class="pp-sk-missing">이 절에는 품번(cat. no.)이 붙은 시약·제품이 없습니다.</div>')
    more = " · 처음 5개만" if len(names) > 5 else ""
    cards.append((bool(names), "시약·제품 · cat. no.", "blue", f"{len(names)}개{more}", body))
    # 찾은 것이 있는 카드부터 3장(빈 카드만 나란히 서지 않게). 순서는 위에 적은 차례를 지킨다
    shown_cards = ([c for c in cards if c[0]] + [c for c in cards if not c[0]])[:3]
    for col, (_, title, color, count, body) in zip(st.columns(3), shown_cards):
        col.markdown(f'<div class="pp-panel pp-card {color}"><div class="pp-card-head"><div class="pp-kind">'
                     f'<span class="pp-kdot"></span>{title}</div><div class="pp-basis signal">{esc(count)}</div></div>'
                     f'{body}<div class="pp-reason">{ICON["info"]}<span>실험 절차 절이라 문제·방법·결과 대신 원문에 '
                     f'표시된 요점을 보여 줍니다.</span></div></div>', unsafe_allow_html=True)


NUMBERED_SUB = re.compile(r"^\d+(?:\.\d+)+\.?\s")   # '2.1 Binary-Framed …'처럼 번호 붙은 소제목


def merge_short_parts(parts: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """PART_MIN문장보다 짧은 부분은 다음 부분과 합친다(마지막이 짧으면 앞과). 2문장짜리 머리말·4문장짜리 소절이
    따로 한 화면을 차지하면 넘기기만 잦다. 이름은 첫 소제목(머리말 '처음'은 건너뜀) + 합친 수."""
    groups: list[list[tuple[str, int, int]]] = []
    for p in parts:
        if groups and sum(hi - lo for _, lo, hi in groups[-1]) < PART_MIN:
            groups[-1].append(p)
        else:
            groups.append([p])
    if len(groups) > 1 and sum(hi - lo for _, lo, hi in groups[-1]) < PART_MIN:
        last = groups.pop()                # 먼저 꺼낸 뒤 붙인다(groups[-2] += groups.pop()은 꺼내기 전 자리를 가리켜 틀린다)
        groups[-1] += last
    out = []
    for g in groups:
        names = [name for name, _, _ in g if name != "처음"] or ["처음"]
        label = names[0] + (f" 외 {len(names) - 1}" if len(names) > 1 else "")
        out.append((label, g[0][1], g[-1][2]))
    return out


def reading_parts(a) -> list[tuple[str, int, int]]:
    """긴 글을 나눠 읽을 부분 [(이름, 시작 문장, 끝 문장(제외))]. 소제목 위치를 알면 소제목마다, 모르면 30문장씩.
    짧은 글이나 나눌 곳이 없으면 []."""
    n = len(a.sentences)
    if n <= LONG_SENTS:
        return []
    starts: dict[int, str] = {}
    sec = section_now()
    if sec is not None and sec.text == a.text:
        for name, at in zip(sec.subheads, sec.sub_at):
            i = next((s.idx for s in a.sentences if s.end > at), None) if at >= 0 else None
            if i is not None:
                starts.setdefault(i, name)
    # 번호 붙은 소제목(2.1, 3.2 …)이 있으면 그것만 부분을 나눈다. 번호 없는 작은 제목(Training, Error score)은 본문 안 소제목 줄로만
    if any(NUMBERED_SUB.match(name) for name in starts.values()):
        starts = {i: name for i, name in starts.items() if NUMBERED_SUB.match(name)}
    if len(starts) >= 2 or (starts and 0 not in starts):
        starts.setdefault(0, "처음")
        idx = sorted(starts)
        parts = merge_short_parts([(starts[i], i, idx[k + 1] if k + 1 < len(idx) else n) for k, i in enumerate(idx)])
    else:
        parts = [(f"문장 {i + 1}–{min(i + PART_SENTS, n)}", i, min(i + PART_SENTS, n)) for i in range(0, n, PART_SENTS)]
    return parts if len(parts) > 1 else []


def part_picker(a) -> list[tuple[str, int, int]]:
    """긴 글이면 '읽을 부분' 버튼을 보이고 고른 범위를 기억한다. 번역·형광펜·뼈대는 글 전체 그대로."""
    ss = st.session_state
    key = text_key(a.text)
    parts = reading_parts(a)
    if not parts:
        ss.pop("part_resume", None)
        ss.parts_n = 0
        ss.part_range = {key: (0, len(a.sentences))}
        return []
    if "part_resume" in ss:                 # '이어서 보기'로 연 부분
        ss.part_of = key
        ss.part_pick = min(ss.pop("part_resume"), len(parts) - 1)
    elif ss.get("part_of") != key or ss.get("part_pick") is None or ss.part_pick >= len(parts):
        ss.part_of = key
        ss.part_pick = ss.get("part_last", 0) if ss.get("part_of_last") == key else 0
    ss.parts_n = len(parts)
    by_sub = not parts[0][0].startswith("문장 ")
    labels = {k: f"{name} · {hi - lo}문장" for k, (name, lo, hi) in enumerate(parts)}
    with st.container(key="part_bar"):
        what = "이 절 안의 소제목" if by_sub else "이 글 안의 부분(30문장씩)"
        st.markdown(f'<div class="pp-nav-label">{what} · {len(a.sentences)}문장을 나눠 보여 줍니다</div>',
                    unsafe_allow_html=True)
        st.caption("번역·형광펜·뼈대는 글 전체 기준입니다. 아래 ◀ ▶ 버튼으로도 넘길 수 있습니다.")
        if len(parts) > PART_PILLS_MAX:    # 부분이 많으면 버튼이 여러 줄로 쌓이므로 드롭다운 하나로
            st.selectbox("읽을 부분", list(range(len(parts))), format_func=labels.get, key="part_pick",
                         label_visibility="collapsed", on_change=track_position)
        else:
            st.pills("읽을 부분", list(range(len(parts))), format_func=labels.get, key="part_pick",
                     label_visibility="collapsed", on_change=track_position)
    k = ss.part_pick if ss.part_pick is not None else 0
    ss.part_last, ss.part_of_last = k, key
    ss.part_range = {key: parts[k][1:]}
    if ss.pop("part_scroll", False):
        ss.part_scroll_n = ss.get("part_scroll_n", 0) + 1   # 내용이 같으면 Streamlit이 다시 실행하지 않아 번호를 바꿔 넣는다
        components.html(f"<script>/* {ss.part_scroll_n} */ const b = window.parent.document.querySelector('.st-key-part_bar');"
                        "if (b) b.scrollIntoView({block: 'start'});</script>", height=0)
    return parts


def go_part(k: int) -> None:
    st.session_state.part_pick = k
    st.session_state.part_scroll = True      # 글 아래 버튼으로 넘기면 새 부분의 처음으로 올라간다
    track_position()


def reading_stops() -> list[tuple[str, int, str]]:
    """PDF 논문을 처음부터 읽는 순서 [(쪽, 본문 절 번호, 이름)]: 초록 → 본문 절 하나씩 → 결론. PDF가 아니면 []."""
    ss = st.session_state
    if ss.get("paper") is None or ss.source.get("kind") != "pdf":
        return []
    stops = []
    for page, ids in paper_pages(ss.paper).items():
        if page == "본문":
            stops += [(page, j, ss.paper.sections[i].title) for j, i in enumerate(ids)]
        else:
            stops.append((page, 0, page))
    return stops


def stop_now(stops) -> int | None:
    """지금 읽는 곳이 reading_stops의 몇 번째인지."""
    ss = st.session_state
    page = ss.source.get("page")
    body = ss.get("body_cur", 0) if page == "본문" else 0
    return next((k for k, s in enumerate(stops) if s[:2] == (page, body)), None)


def go_stop(page: str, body: int) -> None:
    """글 아래 '다음 절 ▶ / ◀ 이전 절': 그 쪽·절의 첫 부분으로 옮기고, 화면은 절 고르기 막대로 올린다."""
    ss = st.session_state
    ss.paper_cur, ss.body_cur = page, body
    for k in ("paper_page", "section_pick"):   # 위 쪽·절 고르기 버튼도 새 위치로 다시 채운다
        ss.pop(k, None)
    set_view()
    track_position(new_section=True)
    ss.stop_scroll = True


def stop_label(stop) -> str:
    return f"절: {stop[2]}" if stop[0] == "본문" else f"쪽: {stop[2]}"


def part_nav_buttons(parts, narrow: bool = False) -> None:
    """글 바로 아래 막대: '◀ 이전 · 지금 위치 · 다음 ▶'. 긴 절 안에서는 부분끼리 넘기고, 절의 마지막 부분(나누지 않은
    절은 그 끝)에서는 '다음 절 ▶', 첫 부분에서는 '◀ 이전 절'로 논문 순서(초록 → 본문 절 → 결론)대로 넘어간다.
    본문 칸과 같은 폭(영어만·한국어만이면 가운데 960px)으로 붙여, 버튼이 본문 밖에 떠 보이지 않게 한다."""
    ss = st.session_state
    stops = reading_stops()
    at = stop_now(stops)
    if not parts and at is None:
        return
    k = (ss.get("part_pick") or 0) if parts else 0
    box = st.container(key="part_nav_narrow" if narrow else "part_nav")
    prev_col, mid_col, next_col = box.columns([1, 0.8, 1], vertical_alignment="center")
    if parts and k > 0:
        prev_col.button(f"◀ 이전 부분: {parts[k - 1][0]}", key="part_prev", on_click=go_part, args=(k - 1,))
    elif at is not None and at > 0:
        prev = stops[at - 1]
        prev_col.button(f"◀ 이전 {stop_label(prev)}", key="stop_prev", on_click=go_stop, args=prev[:2])
    sec = section_now()
    if parts:
        where = f"{sec.title} 안 " if sec is not None else ""
        mid = f"{where}{k + 1} / {len(parts)} 부분"
    else:
        mid = f"논문 순서 {at + 1} / {len(stops)}"   # 절 이름은 위 막대·버튼에 있어 짧게(두 줄로 꺾이지 않게)
    mid_col.markdown(f'<div class="pp-meta" style="text-align:center">{esc(mid)}</div>', unsafe_allow_html=True)
    with next_col.container(key="part_next_box"):
        if parts and k + 1 < len(parts):
            st.button(f"다음 부분: {parts[k + 1][0]} ▶", key="part_next", on_click=go_part, args=(k + 1,))
        elif at is not None and at + 1 < len(stops):
            nxt = stops[at + 1]
            st.button(f"다음 {stop_label(nxt)} ▶", key="stop_next", type="primary", on_click=go_stop, args=nxt[:2])
    if ss.pop("stop_scroll", False):      # 새 절로 넘어가면 절 고르기 막대(어느 절인지 보이게)부터
        ss.stop_scroll_n = ss.get("stop_scroll_n", 0) + 1
        components.html(f"<script>/* {ss.stop_scroll_n} */ const b = window.parent.document.querySelector('.st-key-paper_nav');"
                        "if (b) b.scrollIntoView({block: 'start'});</script>", height=0)


def range_note(a) -> str:
    """원문 헤더에 붙일 '지금 읽는 구간': 절 이름 · 문장 범위 · (논문이면) 논문 전체 문장 수."""
    ss = st.session_state
    n = len(a.sentences)
    lo, hi = ss.get("part_range", {}).get(text_key(a.text), (0, n))
    where = ss.source.get("section", "") if ss.source.get("kind") == "pdf" else ""
    span = f"문장 {lo + 1}–{hi}" + (f" / 이 글 {n}문장" if (lo, hi) != (0, n) else "")
    total = paper_sentences(ss.paper) if ss.paper is not None and ss.source.get("kind") == "pdf" else 0
    parts = [where, span] + ([f"논문 전체 {total}문장"] if total else [])
    return " · ".join(esc(x) for x in parts if x)


def paper_sentences(paper) -> int:
    """논문 전체 문장 수(초록·본문·결론, 감사의 글 제외). 논문마다 한 번만 센다."""
    ss = st.session_state
    key = text_key("\n".join(s.text for s in paper.sections))
    cache = ss.setdefault("paper_sent_total", {})
    if key not in cache:
        cache[key] = sum(len(analyze(paper.sections[i].text).sentences)
                         for ids in paper_pages(paper).values() for i in ids)
    return cache[key]


def sub_starts(a) -> dict[int, list[str]]:
    """{문장 번호: 그 문장에서 시작하는 소제목들}. 지금 읽는 PDF 절의 소제목(번호 소제목·문단 첫머리 굵은 제목) 위치로 정한다."""
    sec = section_now()
    if sec is None or sec.text != a.text:
        return {}
    out: dict[int, list[str]] = {}
    for name, at in zip(sec.subheads, sec.sub_at):
        i = next((s.idx for s in a.sentences if s.end > at), None) if at >= 0 else None
        if i is not None:
            out.setdefault(i, []).append(name)
    return out


def sub_row(a, i: int) -> str:
    """i번째 문장 바로 위에 넣을 소제목 줄(목차처럼). 소제목이 없으면 빈 글자."""
    ss = st.session_state
    key = text_key(a.text)
    cache = ss.setdefault("sub_starts_cache", {})
    if key not in cache:
        cache.clear()
        cache[key] = sub_starts(a)
    names = cache[key].get(i)
    return "".join(f'<div class="pp-subhead">{esc(n)}</div>' for n in names) if names else ""


def shown(a):
    """지금 보여 줄 문장들(긴 글이면 고른 부분만)."""
    lo, hi = st.session_state.get("part_range", {}).get(text_key(a.text), (0, len(a.sentences)))
    return a.sentences[lo:hi]


def in_part(a, i: int) -> bool:
    lo, hi = st.session_state.get("part_range", {}).get(text_key(a.text), (0, len(a.sentences)))
    return lo <= i < hi


def side_panel(a) -> None:
    """한영 나란히: 문장 짝마다 한 행(왼쪽 영어, 오른쪽 한국어). 두 칸을 따로 그리면 줄 수 차이가 쌓여
    뒤쪽 문장이 어긋나므로 행 단위로 묶는다. 표·그림 카드는 그 문장 짝 아래에 한 번."""
    ss = st.session_state
    res = current_translation(a)
    uls = card_underlines(a)
    ctx = cur_float_ctx(a)
    ko_head = ("한국어 번역" if res else
               ("번역을 껐습니다" if not ss.show_translation else "위의 번역하기를 누르면 여기에 붙습니다"))
    rows = [f'{sub_row(a, s.idx)}<div class="pp-side-row"><div class="pp-no">{s.idx + 1}</div>'
            f'<div class="pp-side-en">{en_html(a, s, uls)}</div>'
            f'<div class="pp-side-ko">{ko_html(res, s.idx, a) if res and s.idx < len(res.ko) else ""}</div></div>'
            f'{eq_cards(a, s.idx)}{float_cards(s.idx, ctx)}' for s in shown(a)]
    st.markdown(f'<div class="pp-panel"><div class="pp-side-head"><div></div>'
                f'<div class="pp-reader-title"><span class="pp-lang">EN</span>영어 원문 '
                f'<span class="pp-meta">· {range_note(a)}</span></div>'
                f'<div class="pp-reader-title"><span class="pp-lang">KO</span><span class="pp-meta">{esc(ko_head)}</span></div>'
                f'</div><div class="pp-sents">{"".join(rows) or "<div class=pp-meta>문장이 없습니다.</div>"}</div></div>',
                unsafe_allow_html=True)


def interleaved_panel(a) -> None:
    """문장마다 한영: 영어 문장 바로 아래에 그 문장의 한국어 번역."""
    ss = st.session_state
    res = current_translation(a)
    uls = card_underlines(a)
    rows = []
    ctx = cur_float_ctx(a)
    for s in shown(a):
        ko = (f'<div class="pp-pair-ko"><span class="pp-lang">KO</span>{ko_html(res, s.idx, a)}</div>'
              if res and s.idx < len(res.ko) else "")
        rows.append(f'{sub_row(a, s.idx)}<div class="pp-sent pp-pair"><div class="pp-no">{s.idx + 1}</div><div>'
                    f'<div class="pp-pair-en">{en_html(a, s, uls)}</div>{ko}</div></div>{eq_cards(a, s.idx)}{float_cards(s.idx, ctx)}')
    note = "" if res else '<span class="pp-meta"> · 위 번역 칸에서 번역하면 문장마다 한국어가 붙습니다</span>'
    st.markdown(f'<div class="pp-panel pp-narrow"><div class="pp-reader-head"><div class="pp-reader-title">'
                f'<span class="pp-lang">EN·KO</span>문장마다 한영 <span class="pp-meta">· {range_note(a)}</span>'
                f'{note}</div></div><div class="pp-sents">{"".join(rows)}</div></div>', unsafe_allow_html=True)


def translation_panel(a, rows_on: bool = True, floats_on: bool = False, where: str = "") -> None:
    """한국어 번역 칸. rows_on=False면 번역 문장 없이 버튼·안내·사용량만(문장마다 한영 모드).
    floats_on이면(한국어만 모드) 표·그림을 처음 언급한 문장 아래에 끼운다."""
    ss = st.session_state
    tkey = text_key(a.text)
    file_cache = ss.source["kind"] in ("demo", "arxiv")   # 붙여 넣은 텍스트의 번역은 파일에 남기지 않는다
    with st.container(key="ko_panel"):
        # 번역 전에는 제목·번역하기·전송 안내·켜기를 한 줄로(원문까지의 세로 거리를 줄인다)
        pending = ss.show_translation and ss.translations.get((tkey, True)) is None
        if pending:
            todo = texts_to_translate()
            h1, hb, hn, h2 = st.columns([1.15, 1.95 if len(todo) > 1 else 0.9, 1.55 if len(todo) > 1 else 2.6, 1],
                                        vertical_alignment="center")
        else:
            h1, h2 = st.columns([3, 1.3], vertical_alignment="center")
            hb = hn = None
        h1.markdown('<div class="pp-reader-title"><span class="pp-lang">KO</span>한국어 번역 '
                    + ('' if pending else '<span class="pp-meta">· 문장별 대응</span>') + '</div>', unsafe_allow_html=True)
        with h2:
            on = st.toggle("번역 켜짐", key="show_translation")
        if not on:
            st.markdown('<div class="pp-notice">번역을 껐습니다. 원문 표시와 3줄 뼈대는 그대로 동작합니다.</div>',
                        unsafe_allow_html=True)
            return

        res = ss.translations.get((tkey, True))
        told = ss.get("translate_note")    # 논문 전체 번역에서 번역하지 못한 절이 있으면 그 이유
        if told and told[0] == ss.current_doc and not (res and res.error):   # 지금 글의 실패는 아래에서 알린다
            st.warning(told[1])
        if res is None:
            # 버튼과 전송 안내를 한 줄로(원문까지의 거리를 줄인다). 보관 정책은 ⓘ에, 전송 사실·개인정보 주의는 늘 보이게
            b1, b2 = (hb, hn) if hb is not None else st.columns([1, 4.2], vertical_alignment="center")
            send = f"영어 문장을 {engine_name()}로 보내 번역합니다. 개인정보는 넣지 마십시오."
            b2.markdown(f'<div class="pp-send-note">AI 번역(참고용) {info_tip(send)}</div>', unsafe_allow_html=True)
            with b1.container(key="translate_row", horizontal=True, vertical_alignment="center", gap="small"):
                whole = st.button("논문 전체 번역" if len(todo) > 1 else "번역하기", type="primary", key="translate_btn", help=send)
                one = len(todo) > 1 and st.button("이 절만", key="translate_one", help=send)
            if whole or one:
                translate_texts(a, [ss.input_text] if one else todo, file_cache)
                st.rerun()
            return

        if res.error and res.ko is None and res.paragraph is None:
            st.warning(res.error)
            if st.button("다시 시도", key="retry_btn"):
                ss.translations.pop((tkey, True), None)
                st.rerun()
            return

        detail = {"aligned": "원문 문장과 1:1로 연결했습니다(문단을 한 번에 보내고 문장 표시로 짝을 맞춤).",
                  "per_sentence": "원문 문장과 1:1로 연결했습니다(문장 짝이 어긋나 문장 번호로 다시 맞춤).",
                  "paragraph": ""}[res.mode]
        short = "AI 번역(Claude) · 참고용" if engine()[0] == "claude" else "DeepL 번역 · 참고용"
        note = "문장 수가 맞지 않아 문단 단위로 보여 줍니다 · " if res.mode == "paragraph" else ""
        st.markdown(f'<div class="pp-meta">{note}{short}{" · 저장된 번역" if res.cached else ""} '
                    f'<span class="pp-info" title="{esc(T.ENGINE_LABEL[engine()[0]] + ". " + detail)}">ⓘ</span></div>',
                    unsafe_allow_html=True)
        left = texts_to_translate() if reading_stops() else []
        if left and st.button(f"남은 {len(left)}개 절도 번역", key="translate_rest", type="tertiary", icon=":material/translate:",
                              help=f"영어 문장을 {engine_name()}로 보내 번역합니다. 개인정보는 넣지 마십시오."):
            translate_texts(a, left, file_cache)
            st.rerun()
        if res.ko is not None and rows_on:
            ctx = cur_float_ctx(a)
            rows = [f'{sub_row(a, i)}<div class="pp-sent pp-ko"><div class="pp-no">{i + 1:02d}</div><div>{ko_html(res, i, a)}</div></div>'
                    + (eq_cards(a, i) if floats_on else "") + (float_cards(i, ctx, ko=True) if floats_on else "") for i in range(len(res.ko)) if in_part(a, i)]
            st.markdown(f'<div class="pp-sents" style="padding:0">{"".join(rows)}</div>', unsafe_allow_html=True)
        elif res.ko is not None:
            st.markdown(f'<div class="pp-meta">번역 문장은 {where} 보입니다.</div>', unsafe_allow_html=True)
        else:
            st.markdown(f'<div class="pp-text">{F.to_html(res.paragraph or "")}</div>', unsafe_allow_html=True)

        lim = usage.LIMITS[engine()[0]]
        line = quota_line()
        if line:
            st.caption(line)
        if ss.deepl_calls >= lim.per_session * 0.8:     # 평소에는 숨기고 한도에 가까울 때만 알린다
            st.caption(f"번역 {ss.deepl_calls}/{lim.per_session}회",
                       help=f"이 화면에서 번역을 {lim.per_session}번까지 쓸 수 있습니다. 오늘 사이트 전체 {usage.used_today():,}/"
                            f"{lim.daily:,}자 사용. 긴 글은 {lim.per_request:,}자씩 나눠 동시에 번역합니다.")


def hero() -> None:
    """첫 화면 히어로: 왼쪽 소개 문구, 오른쪽은 배경 이미지(밝은 화면 static/hero.jpg·어두운 화면 static/hero_dark.jpg,
    이의상 님이 만든 이미지)."""
    # 앱의 중심은 정규식 분석이고 번역은 참고용이라, 소개 문구도 그 순서로(영문 대문자 머리표는 두지 않는다)
    st.markdown('<div class="pp-hero"><div class="pp-hero-text">'
                '<h1 class="pp-hero-h1">영어 논문을<br>더 쉽고 편하게.</h1>'
                '<div class="pp-hero-desc">문제, 방법, 결과 문장을 먼저 짚고 약어와 추측 표현을 원문에 표시합니다. '
                '번역은 옆에서 돕는 참고용입니다.</div>'
                # 배지 대신 실제 읽기 화면과 같은 형광펜을 칠한 문장 한 줄(예시 문단의 마지막 문장): 무엇을 해 주는지 바로 보이게
                '<figure class="pp-hero-sample"><p>These findings suggest that a '
                '<span class="pp-m term" data-tip="반복 용어: 글에서 여러 번 나오는 핵심 용어">compact reranker</span> '
                '<span class="pp-m hedge" data-tip="추측·가능성: may — 저자가 단정하지 않는 표현">may</span> help smaller models '
                'use evidence more consistently '
                '<span class="pp-m reference" data-tip="참조: [4] — 다른 연구를 가리키는 번호">[4]</span>.</p>'
                '</figure>'
                '</div></div>', unsafe_allow_html=True)


def empty_guide() -> None:
    """자료를 넣기 전 화면: 결과 창들은 숨기고 쓰는 순서만 보여 준다."""
    steps = [("1", "논문 넣기", "PDF를 위 칸에 끌어다 놓거나, arXiv ID·텍스트를 넣습니다."),
             ("2", "절 고르기", "PDF는 Abstract·Introduction처럼 절로 나뉩니다. 읽을 절을 누릅니다."),
             ("3", "읽기", "3줄 뼈대 → 형광펜·밑줄 원문 → 번역 → 흐름도·어려운 단어표 순서로 봅니다.")]
    cards = "".join(f'<div class="pp-guide-step"><div class="pp-guide-no">{n}</div><div><b>{t}</b>'
                    f'</div></div>' for n, t, d in steps)   # 설명 줄은 뺐다(제목만으로 순서가 보인다)
    st.markdown(f'<div class="pp-guide">{cards}</div>', unsafe_allow_html=True)


def reading_page() -> None:
    ss = st.session_state
    if ss.show_input or not ss.input_text:
        hero()                             # 첫 화면·다시 넣기: 큰 히어로
        input_panel()
        if not ss.input_text:
            empty_guide()
        return                             # 입력 칸이 열려 있는 동안은 결과 창을 숨긴다

    # 자료를 넣은 뒤: 큰 제목 없이, 스크롤해도 위에 붙어 있는 막대 하나(약어·어려운 단어·결과 파일·다시 넣기)
    rules = set(ss.active_rules)
    if not fallback_ok():
        rules.discard("SK_FALLBACK")       # 본문 절의 첫 문장은 '분야 배경'이 아니므로 위치로 대신 고르지 않는다
    a = analyze(ss.input_text, frozenset(rules))
    loaded_bar(a)
    resume_prompt()
    if ss.paper is not None and ss.source["kind"] == "pdf":
        paper_overview(ss.paper)
    ss.term_tips = {text_key(a.text): term_meanings(a, ss.translations.get((text_key(a.text), True)))}
    ss.float_ctx = {text_key(a.text): {"floats": float_context(a), "first": {}, "span": None,
                                       "starts": {s.start: s.idx for s in a.sentences}}}

    where = f" · {ss.source['section']}" if ss.source["kind"] == "pdf" else ""
    if protocol_section(a):                # 실험 절차 절: 문제·방법·결과 대신 원문의 주의·멈춤 지점·소요 시간 표시
        st.markdown(sec_head("01", f"먼저 볼 실험 절차 요점{where}", "원문에 표시된 주의·멈춤 지점·소요 시간 · 정규식으로 찾음"),
                    unsafe_allow_html=True)
        with st.container(key="card_row"):
            protocol_cards(a)
    else:
        st.markdown(sec_head("01", f"먼저 읽을 3줄 뼈대{where}"),
                    unsafe_allow_html=True)
        cols = st.container(key="card_row").columns(3)
        tr = ss.translations.get((text_key(a.text), True))
        for col, card in zip(cols, a.skeleton):
            i = card.sentence_idx
            ko = tr.ko[i] if tr and tr.ko and i is not None and i < len(tr.ko) else None
            ko_ul = as_wrappers(tr.ko_underlines[i]) if ko and tr.ko_underlines and i < len(tr.ko_underlines) else None
            col.markdown(skeleton_card(card, a, ko, ko_ul), unsafe_allow_html=True)
    if a.limit_idx:
        st.markdown(f'<div class="pp-limit">한계·향후 과제 문장: {", ".join("문장 " + str(i + 1) for i in a.limit_idx)}</div>',
                    unsafe_allow_html=True)

    # 제목 줄(02 · 단계 보기 토글) 아래에 칩을 한 줄 전체 폭으로: 가운데 좁은 칸에 두면 칩이 많을 때 토글을 덮었다
    # 오른쪽 끝에 읽기 설정·단계 보기를 한 묶음으로(넓은 칸 가운데 떠 있던 버튼을 글자 폭만큼, 제목과 같은 높이에)
    t1, t2 = st.columns([1, 1], vertical_alignment="center")
    t1.markdown(sec_head("02", "원문과 번역 읽기"), unsafe_allow_html=True)
    with t2, st.container(key="read_size_bar", horizontal=True, horizontal_alignment="right",
                          vertical_alignment="center", gap="medium"):
        print_menu(a)     # 문장마다 한영 출력본
        read_settings()   # 눈이 편한 글자 크기·글꼴·줄 간격을 사람마다
        st.toggle("읽기 전용 단계 보기", key="show_steps")
    st.markdown(read_size_style(), unsafe_allow_html=True)
    # 읽기 도구 한 줄: 형광펜 칩(왼쪽)과 읽기 모드(오른쪽). 원문까지의 거리를 줄인다(칩 설명은 칩의 도움말 ⓘ에)
    ss.setdefault("read_mode", READ_MODES[0])
    with st.container(key="read_tools"):
        tc1, tc2 = st.columns([1.15, 1], vertical_alignment="center")
        with tc1, st.container(key="chip_row"):
            mark_chips(a)
        with tc2, st.container(key="read_mode_bar"):
            st.segmented_control("읽기 모드", READ_MODES, key="read_mode", format_func=lambda m: READ_MODE_LABEL[m],
                                 label_visibility="collapsed", on_change=track_position)
    if ss.show_steps:
        steps_panel(a)
    mode = ss.read_mode or READ_MODES[0]       # 같은 버튼을 다시 눌러 선택이 풀려도 기본 모드로 보여 준다
    parts = part_picker(a)                     # 긴 글은 소제목(없으면 30문장) 단위로 나눠 읽는다
    uls = card_underlines(a)
    ctx = cur_float_ctx(a)
    if ctx[0]:
        st.markdown(float_style(ctx[0]) + float_store(ctx[0]), unsafe_allow_html=True)   # 이 글이 언급한 표·그림 이미지(한 번만)
        float_dock()
    rows = "".join(f'{sub_row(a, s.idx)}<div class="pp-sent"><div class="pp-no">{s.idx + 1}</div>{en_html(a, s, uls)}</div>'
                   f'{eq_cards(a, s.idx)}{float_cards(s.idx, ctx)}' for s in shown(a))   # 처음 언급한 문장 바로 아래에 표·그림
    en_panel = (f'<div class="pp-panel pp-narrow"><div class="pp-reader-head"><div class="pp-reader-title">'
                f'<span class="pp-lang">EN</span>영어 원문 <span class="pp-meta">· {range_note(a)}</span></div>'
                f'</div>'
                f'<div class="pp-sents">{rows or "<div class=pp-meta>문장이 없습니다.</div>"}</div></div>')
    if mode == "side":
        if current_translation(a) is None:     # 번역 전에는 오른쪽 칸이 통째로 비므로 영어 원문만 한 칸으로
            with st.container(key="ko_narrow"):   # 번역 칸도 아래 영어 칸과 같은 가운데 960px(왼쪽 끝을 맞춘다)
                translation_panel(a, rows_on=False, where="아래에서 영어 문장과 한 줄씩 나란히")
            st.markdown(en_panel, unsafe_allow_html=True)
        else:
            translation_panel(a, rows_on=False, where="아래에서 영어 문장과 한 줄씩 나란히")
            side_panel(a)                  # 문장 짝마다 한 행: 영어·한국어 높이가 같이 늘어 끝까지 어긋나지 않는다
    elif mode == "pair":
        with st.container(key="ko_narrow"):   # 한 줄이 논문 본문 폭이 되게 가운데 좁은 칸
            translation_panel(a, rows_on=False, where="아래 원문 문장마다 바로 아래에")   # 번역하기 버튼을 문장 목록 위에
        interleaved_panel(a)
    elif mode == "en":
        st.markdown(en_panel, unsafe_allow_html=True)      # 한 언어만 볼 때는 줄이 너무 길지 않게 가운데 좁은 폭
    else:
        with st.container(key="ko_only"):
            translation_panel(a, floats_on=True)
    # 이전·다음(부분, 절 끝이면 절)은 본문 바로 끝에, 본문과 같은 폭(표·그림 안내는 그 아래)
    narrow = mode in ("en", "ko", "pair") or (mode == "side" and current_translation(a) is None)   # 본문이 가운데 좁은 칸일 때
    part_nav_buttons(parts, narrow=narrow)
    if ctx[0]:
        st.caption(f"이 글에 나온 표·그림 {len(ctx[0])}개({', '.join(t.label for t in ctx[0].values())})는 처음 언급한 "
                   "문장 바로 아래에 접어 두었습니다. 누르면 펼쳐지고, 'Table 2'·'Fig. 3' 표시에 마우스를 올리면 미리보기가 뜹니다.")
    st.markdown('<hr class="pp-end">', unsafe_allow_html=True)   # 본문 끝과 03 보조 자료를 나누는 선
    track_position(user=False)             # 처음 연 위치 등 콜백 없이 바뀐 위치(다음 실행의 브라우저 저장에 실림)

    st.markdown('<div id="pp-03"></div>' + sec_head("03", "이해를 돕는 자료"),
                unsafe_allow_html=True)
    tr = ss.translations.get((text_key(a.text), True))
    found = G.build(a, G.korean_marks(tr))
    rows = new_to_me(found)
    tab_flow, tab_gloss, tab_rule = st.tabs(["논문 흐름도", f"어려운 단어 {len(rows)}", f"약어·규칙 근거 {len(a.acronyms)}"])
    with tab_flow:                         # 세로 길이를 줄이려고 한 번에 하나만 보이는 탭으로
        st.markdown(flow_map(a, tr), unsafe_allow_html=True)
    with tab_rule:
        evidence_cards(a)
    with tab_gloss:
        glossary_block(a, rows, len(found) - len(rows))

    st.markdown('<div class="pp-foot"><span>원문은 고치거나 요약으로 바꾸지 않습니다.</span></div>',
                unsafe_allow_html=True)
    send_print()
    maybe_tutorial()                       # 화면 위 안내는 가리킬 요소가 다 그려진 맨 끝에서


def glossary_block(a, rows, known: int = 0) -> None:
    """어려운 단어표(AI 뜻 풀이·CSV 버튼, 처음 8개 + 전체 보기, 이름 칩)."""
    ss = st.session_state
    meanings = ss.ai_gloss.get(text_key(a.text))
    if meanings:
        G.apply_ai(rows, meanings)
    g1, g2, g3 = st.columns([3, 1.1, 1.1], vertical_alignment="bottom")
    g1.markdown(f'<div class="pp-sub-title">{f"어려운 단어표 · {len(rows)}개" if rows else "어려운 단어 없음"}</div>',
                unsafe_allow_html=True)
    claude_ok = engine()[0] == "claude"
    if g2.button("AI로 뜻 풀이 받기", key="ai_gloss_btn", icon=":material/auto_awesome:", use_container_width=True,
                 disabled=not rows or not claude_ok or bool(meanings),
                 help=("단어 선정은 정규식, 뜻 풀이만 Claude Haiku가 씁니다(참고용). 단어와 처음 나온 문장이 Claude로 전송됩니다."
                       if claude_ok else "Claude API 키가 있을 때만 쓸 수 있습니다.")):
        with busy("단어 뜻을 풀이하는 중") as say:
            fetch_meanings([(a, rows)], say)
        st.rerun()
    g3.download_button("단어표 내려받기(CSV)", G.to_csv(rows), file_name="paperpath_glossary.csv", mime="text/csv",
                       key="glossary_csv", disabled=not rows, use_container_width=True)
    if ss.get("ai_gloss_error"):
        st.warning(ss.ai_gloss_error)
    st.caption("한국어로 옮겨도 뜻이 바로 안 풀릴 전문용어만 모았습니다. 한국어·AI 풀이는 참고용입니다.",
               help="고르는 기준: 일상 영어에서 아주 드문 말(wordfreq Zipf 3.0 미만, 자주 나오는 말은 3.5 미만), 글 안에 풀네임이 "
                    "있는 약어. 흔한 말에 접사가 붙은 말(unlabeled, bidirectional)·부사·사람 이름(et al. 같은 인용 표시가 붙는 말)·"
                    "수식 기호는 뺐습니다. 같은 낱말의 어형(annotate·annotating)은 한 줄로 묶고 횟수를 합칩니다. "
                    f"'한국어'는 번역기가 옮긴 대응어, 'AI 풀이'는 Claude Haiku가 쓴 뜻풀이입니다(AI 풀이는 {MAX_TERMS}개까지).")
    word_picker(a, rows, "pick_table")
    if known:
        st.caption(f"아는 단어 {known}개는 뺐습니다(내 단어장에서 바꿀 수 있습니다).")
    st.markdown(glossary_table(rows[:GLOSS_PREVIEW]), unsafe_allow_html=True)
    if len(rows) > GLOSS_PREVIEW:
        with st.expander(f"전체 단어표 보기 · {len(rows)}개"):
            st.markdown(glossary_table(rows), unsafe_allow_html=True)
    st.markdown(names_line(a, rows), unsafe_allow_html=True)


def evidence_cards(a) -> None:
    """탐지된 약어·규칙 근거 카드(단어표 위). 버튼은 아이콘을 붙여 눌러지는 것임을 분명히 한다."""
    b1, b2 = st.columns(2)
    defined = {k: v for k, v in a.acronyms.items() if v}
    first = next(iter(defined.items()), None)
    with b1, st.container(key="ev_abbr"):
        m1, m2 = st.columns([4, 1.1], vertical_alignment="center")
        snip = f'<span class="pp-snip">{esc(first[0])} → {esc(first[1])}</span>' if first else ""
        m1.markdown(f'<div class="pp-mini"><div class="pp-mini-icon">{ICON["list"]}</div><div>'
                    f'<div class="pp-mini-title">탐지된 약어 {len(a.acronyms)}개 {snip}</div>'
                    f'<div class="pp-mini-desc">괄호 안 약어 후보를 찾고, 앞 단어의 첫 글자를 맞춰 풀네임을 확인합니다.</div>'
                    f'</div></div>', unsafe_allow_html=True)
        with m2.popover("정의 확인", icon=":material/menu_book:", use_container_width=True):
            if a.acronyms:
                st.markdown("\n".join(f"- **{k}** → {v if v else '정의를 찾지 못함'}" for k, v in a.acronyms.items()))
            else:
                st.write("탐지된 약어가 없습니다.")
    with b2, st.container(key="ev_rule"):
        m1, m2 = st.columns([4, 1.1], vertical_alignment="center")
        m1.markdown(f'<div class="pp-mini"><div class="pp-mini-icon">{ICON["rule"]}</div><div>'
                    f'<div class="pp-mini-title">규칙 근거 <span class="pp-snip">may / might / could</span></div>'
                    f'<div class="pp-mini-desc">추측·가능성 표현을 한 등급으로 표시하고, 가능·허용 의미는 제외합니다.</div>'
                    f'</div></div>', unsafe_allow_html=True)
        pop = m2.popover("규칙 보기", icon=":material/rule:", use_container_width=True, key="rules_pop", on_change="rerun")
        if pop.open:                       # 규칙이 많아 열었을 때만 그린다
            with pop:
                rule_list()


def rule_list() -> None:
    """준비된 규칙마다 잡는 것·예·일부러 놓치는 경우·정규식(src/patterns.py에서 그대로)."""
    for r in (*P.TOKEN_RULES, *P.SKELETON_RULES, P.POSITION_FALLBACK_RULE):
        with st.expander(r.label):
            st.write(r.desc)
            if r.examples:
                st.markdown("**잡는 예**: " + " / ".join(f"`{e}`" for e in r.examples))
            if r.misses:
                st.markdown("**일부러 놓치는 경우**: " + " / ".join(f"`{e}`" for e in r.misses))
            st.code(r.pattern.pattern, language="regex")


def page_head(title: str, desc: str) -> None:
    st.markdown(f'<div class="pp-intro"><div><h1 class="pp-h1">{esc(title)}</h1><div class="pp-desc">{esc(desc)}</div></div></div>',
                unsafe_allow_html=True)


# ================================================================ 내 서재

def library_page() -> None:
    """읽은 논문을 모아 본다: 자리(읽는 중·나중에·다 읽음)와 제목으로 찾기, 이어서 보기, 저장·옮기기."""
    ss = st.session_state
    docs = my_docs()
    count = {k: sum(shelf_of(d) == k for d in docs) for k in SHELVES}
    count["all"] = len(docs)
    page_head("내 서재", f"논문 {len(docs)}편 · 다 읽음 {count['done']}편 · 담은 단어 {len(W.alive(my_words()))}개")
    if docs:
        with st.container(key="lib_tools", horizontal=True, vertical_alignment="center", gap="medium"):
            shelf = st.segmented_control("자리", list(SHELVES), key="lib_shelf", default="all", label_visibility="collapsed",
                                         format_func=lambda k: f"{SHELVES[k]} {count[k]}") or "all"
            find = st.text_input("논문 찾기", key="lib_find", placeholder="제목으로 찾기", label_visibility="collapsed",
                                 icon=":material/search:", width=260)
        hits = [d for d in docs if shelf in ("all", shelf_of(d)) and find.strip().lower() in (d.get("title") or "").lower()]
        if hits:
            doc_grid(hits, manage=True)
        else:
            st.markdown('<div class="pp-empty">조건에 맞는 논문이 없습니다.</div>', unsafe_allow_html=True)
    else:
        with st.container(key="lib_empty"):
            st.markdown('<div class="pp-empty">아직 읽은 논문이 없습니다. 논문을 넣으면 읽은 위치와 번역이 여기에 모입니다.</div>',
                        unsafe_allow_html=True)
            st.button("논문 넣으러 가기", key="lib_start", type="primary", on_click=go_home)
    if ss.get("account_msg"):
        st.warning(ss.account_msg)
    with st.expander("저장과 옮기기", expanded=bool(ss.get("saved_msg") or ss.get("saved_err"))):
        storage_panel(docs)


def storage_panel(docs: list[dict]) -> None:
    """어디에 저장되는지, 얼마나 찼는지, 결과 파일로 옮기기, 지우기."""
    ss = st.session_state
    items = SV.pack_items(ss.translations, ss.ai_gloss)
    if current_user():
        st.caption("읽은 논문의 글자, 번역, 단어장이 이 브라우저와 내 계정에 저장됩니다. PDF 파일과 표·그림, 이메일, 이름은 저장하지 않습니다.")
    else:
        used = SV.size_of(items, ss.browser_docs) / SV.MAX_BYTES
        st.caption("읽은 논문의 글자, 번역, 단어장이 이 브라우저에만 저장됩니다."
                   + (" 로그인하면 다른 PC에서도 이어 볼 수 있습니다." if auth_ready() else " 다른 PC에서는 결과 파일로 옮길 수 있습니다.")
                   + f" 지금 저장 공간의 약 {min(used, 1):.0%}를 씁니다.")
        if used > 0.8 or len(docs) >= SV.MAX_DOCS - 5:
            st.warning(f"저장 공간이 거의 찼습니다. 더 넣으면 오래된 번역부터, 그다음 오래된 논문부터 빠집니다(논문은 {SV.MAX_DOCS}편까지). "
                       "남기고 싶으면 결과 파일로 내려받아 두십시오.")
    c1, c2 = st.columns([1, 1.6])
    c1.download_button("결과 파일 내려받기", SV.to_file(items, "", ss.browser_docs, my_words()), file_name="paperpath_results.json",
                       mime="application/json", key="lib_dl", icon=":material/download:", disabled=not (items or docs or my_words()))
    c2.file_uploader("결과 파일 불러오기(.json)", type=["json"], key="saved_file", on_change=on_saved_upload)
    if ss.get("saved_err"):
        st.error(ss.saved_err)
    if ss.get("saved_msg"):
        st.success(ss.saved_msg)
    if items or docs:
        st.button("이 브라우저의 논문과 번역 모두 지우기", key="saved_clear", type="tertiary", on_click=clear_browser,
                  help="단어장은 남습니다. 되돌릴 수 없습니다")
    if current_user():
        st.button("내 계정에 저장된 기록 모두 지우기", key="account_clear", type="tertiary", on_click=account_delete_all,
                  help="논문, 번역, 단어장을 내 계정에서 지웁니다. 되돌릴 수 없습니다")


# ================================================================ 내 단어장

def word_html(w: dict, show_mean: bool = True) -> str:
    """단어 하나: 단어, 뜻, 나온 문장(단어에 밑줄), 논문 제목."""
    sent = F.to_html(w["sent"])
    hit = re.search(re.escape(esc(w["term"])), sent, re.I)
    if hit:
        sent = f"{sent[:hit.start()]}<b>{hit.group(0)}</b>{sent[hit.end():]}"
    mean = esc(w["mean"]) if w["mean"] else '<span class="pp-meta">뜻을 아직 적지 않았습니다</span>'
    return (f'<div class="pp-word"><div class="pp-word-term">{esc(w["term"])}</div>'
            + (f'<div class="pp-word-mean">{mean}</div>' if show_mean else "")
            + (f'<div class="pp-word-sent">{sent}</div>' if sent else "")
            + (f'<div class="pp-meta">{esc(clip(w["title"], 70))}</div>' if w["title"] else "") + "</div>")


def set_word(k: str, **fields) -> None:
    words = my_words()
    if k in words and not words[k].get("gone"):
        set_words({**words, k: {**words[k], **fields, "ts": time.time()}})


def on_mean(k: str, key: str) -> None:
    set_word(k, mean=(st.session_state.get(key) or "").strip()[:W.LIMITS["mean"]])


def drop_words(keys) -> None:
    set_words(W.remove(my_words(), keys))


def on_word_add() -> None:
    ss = st.session_state
    if (ss.get("word_term") or "").strip():
        set_words(W.put(my_words(), ss.word_term, state=W.LEARN, mean=(ss.get("word_mean") or "").strip()))


def start_review() -> None:
    st.session_state.review = {"keys": W.review_order(my_words()), "at": 0, "open": False, "known": 0}


def review_step(answer: str | None) -> None:
    """뜻 보기(None) → '다시 볼 단어'(again) 또는 '아는 단어'(known)로 다음 단어."""
    ss = st.session_state
    r = ss.get("review")
    if not r:
        return
    if answer is None:
        ss.review = {**r, "open": True}
        return
    k = r["keys"][r["at"]]
    set_word(k, seen=time.time(), **({"state": W.KNOWN} if answer == "known" else {}))
    ss.review = {**r, "at": r["at"] + 1, "open": False, "known": r["known"] + (answer == "known")}


def review_box() -> None:
    """복습: 단어와 문장만 먼저 보고 뜻을 떠올린 다음 확인한다. 본 지 오래된 단어부터 한 번에 20개까지."""
    ss = st.session_state
    r, words = ss.review, my_words()
    with st.container(key="review_box"):
        if r["at"] >= len(r["keys"]):
            st.markdown(f'<div class="pp-word"><div class="pp-word-term">{len(r["keys"])}개를 모두 보았습니다</div>'
                        f'<div class="pp-word-mean">{r["known"]}개를 아는 단어로 옮겼습니다.</div></div>', unsafe_allow_html=True)
            st.button("닫기", key="review_close", on_click=lambda: ss.update(review=None))
            return
        w = words.get(r["keys"][r["at"]]) or {}
        if not w or w.get("gone"):         # 복습하는 사이 지운 단어는 건너뛴다
            ss.review = {**r, "at": r["at"] + 1}
            st.rerun()
        st.markdown(f'<div class="pp-meta">{r["at"] + 1} / {len(r["keys"])}</div>' + word_html(w, r["open"]), unsafe_allow_html=True)
        with st.container(horizontal=True, gap="small"):
            if r["open"]:
                st.button("다시 볼 단어", key="review_again", on_click=review_step, args=("again",))
                st.button("아는 단어", key="review_known", type="primary", on_click=review_step, args=("known",),
                          help="본문에서 점선을 긋지 않습니다")
            else:
                st.button("뜻 보기", key="review_show", type="primary", on_click=review_step, args=(None,))
            st.button("그만하기", key="review_stop", type="tertiary", on_click=lambda: ss.update(review=None))


def words_page() -> None:
    """담은 단어를 모아 본다: 배우는 중·아는 단어, 찾기, 복습, 뜻 고치기, CSV."""
    ss = st.session_state
    words = my_words()
    learn, known = W.alive(words, W.LEARN), W.alive(words, W.KNOWN)
    page_head("내 단어장", f"배우는 단어 {len(learn)}개 · 아는 단어 {len(known)}개. 아는 단어에는 본문에서 점선을 긋지 않습니다.")
    if ss.get("review"):
        review_box()                       # 복습하는 동안은 뜻이 보이는 아래 목록을 숨긴다
        return
    if not (learn or known):
        st.markdown('<div class="pp-empty">아직 담은 단어가 없습니다. 논문을 읽다가 위쪽 막대의 <b>약어·단어·규칙</b>에서 '
                    '단어를 누르면 뜻, 문장과 함께 여기에 담깁니다.</div>', unsafe_allow_html=True)
    else:
        with st.container(key="word_tools", horizontal=True, vertical_alignment="center", gap="medium"):
            label = {W.LEARN: f"배우는 중 {len(learn)}", W.KNOWN: f"아는 단어 {len(known)}"}
            state = st.segmented_control("단어 나누기", list(label), key="word_state", default=W.LEARN, format_func=label.get,
                                         label_visibility="collapsed") or W.LEARN
            find = st.text_input("단어 찾기", key="word_find", placeholder="단어, 뜻, 논문으로 찾기", label_visibility="collapsed",
                                 icon=":material/search:", width=260).strip().lower()
            if learn:
                st.button("복습하기", key="review_start", type="primary", icon=":material/school:", on_click=start_review)
        rows = [(k, w) for k, w in (learn if state == W.LEARN else known)
                if find in f"{w['term']} {w['mean']} {w['title']}".lower()]
        if not rows:
            st.markdown('<div class="pp-empty">여기에 보일 단어가 없습니다.</div>', unsafe_allow_html=True)
        limit = ss.get("words_limit", WORDS_STEP)
        for k, w in rows[:limit]:
            word_row(k, w)
        if len(rows) > limit:
            st.button(f"더 보기 ({len(rows) - limit}개)", key="words_more",
                      on_click=lambda: ss.update(words_limit=limit + WORDS_STEP))
    with st.container(key="word_foot", horizontal=True, vertical_alignment="center", gap="small"):
        with st.popover("직접 담기", icon=":material/add:"), st.form("word_form", clear_on_submit=True, border=False):
            st.text_input("단어", key="word_term")
            st.text_input("뜻", key="word_mean")
            st.form_submit_button("담기", type="primary", on_click=on_word_add)
        if learn or known:
            st.download_button("CSV로 내려받기", W.to_csv(words), file_name="paperpath_words.csv", mime="text/csv", key="words_csv",
                               icon=":material/download:", help="엑셀이나 Anki에서 열 수 있습니다")
            with st.popover("모두 비우기"):
                st.write("담은 단어를 모두 지웁니다. 되돌릴 수 없습니다.")
                st.button("단어장 비우기", key="words_clear", on_click=drop_words, args=([k for k, _ in learn + known],))


def word_row(k: str, w: dict) -> None:
    uid = text_key(k)                      # 위젯 이름에 쓸 짧은 열쇠(단어에 빈칸·기호가 있을 수 있다)
    with st.container(key=f"word_{uid}"):
        c1, c2 = st.columns([4.6, 1.5], vertical_alignment="center")
        c1.markdown(word_html(w), unsafe_allow_html=True)
        with c2.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
            if w["state"] == W.LEARN:
                st.button("아는 단어로", key=f"word_known_{uid}", on_click=set_word, args=(k,), kwargs={"state": W.KNOWN},
                          help="아는 단어로 옮기고 본문에서 점선을 긋지 않습니다")
            else:
                st.button("다시 배우기", key=f"word_learn_{uid}", on_click=set_word, args=(k,), kwargs={"state": W.LEARN})
            with st.popover("고치기"):
                st.session_state[f"word_mean_{uid}"] = w["mean"]
                st.text_area("뜻", key=f"word_mean_{uid}", on_change=on_mean, args=(k, f"word_mean_{uid}"), height=90)
                st.button("단어 지우기", key=f"word_del_{uid}", type="tertiary", icon=":material/delete:", on_click=drop_words,
                          args=([k],))


# ================================================================ 메인

def main() -> None:
    st.set_page_config(page_title="PaperPath — 처음 읽는 영어 논문 도우미", page_icon="📄", layout="wide",
                       initial_sidebar_state="collapsed")
    style, mode = st.empty(), theme_mode()
    style.markdown(css_for(mode), unsafe_allow_html=True)
    init_state()
    browser_sync()
    account_sync()
    if theme_mode() != mode:               # 방금 불러온 설정(다른 PC에서 고른 밝기 등)이 다르면 바로 바꾼다
        style.markdown(css_for(theme_mode()), unsafe_allow_html=True)
    topbar()
    open_dropped_pdf()
    page = st.session_state.page
    if page == PAGES[0]:
        reading_page()
    elif page == PAGES[1]:
        library_page()
    else:
        words_page()
    tip_fit()
    apply_theme(theme_mode())


main()
