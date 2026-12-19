"""논문 전체 번역과 기다리는 화면(가짜 번역기, 네트워크 없음)."""

import re
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src import explain
from src import quota as Q
from src import translate as T

APP = str(Path(__file__).resolve().parents[1] / "app.py")
SECTIONS = [
    {"title": "Abstract", "text": "We introduce a small model. It works well."},
    {"title": "1 Introduction", "text": "Retrieval is hard. We study it in detail."},
    {"title": "2 Method", "text": "Our model has two parts. Each part is small."},
    {"title": "3 Conclusion", "text": "We proposed a model. It is useful."},
]


def ko(texts, key, split):
    return [re.sub(r"<s>", "<s>번역 ", t) for t in texts]


def open_paper(monkeypatch, caller=ko, sections=SECTIONS):
    """가짜 Claude 번역기로 저장된 PDF 문서를 연 화면."""
    from src import saved as SV

    monkeypatch.setattr(T, "pick_engine", lambda c, d: ("claude", "fake-key", caller))
    monkeypatch.setattr(explain, "explain_terms", lambda items, key, client=None: {t: "뜻" for t, _, _ in items})
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    rec = SV.doc_record("pdf", "Test paper", sections)
    at.session_state["browser_docs"] = {rec["id"]: rec}
    at.run()
    at.button(key=f"doc_open_{rec['id']}").click().run()
    assert not at.exception, at.exception
    return at


def done(at) -> int:
    return sum(r.ko is not None for r in at.session_state["translations"].values())


def keys(at) -> set:
    return {b.key for b in at.button}


def test_whole_paper_is_translated_at_once(monkeypatch):
    at = open_paper(monkeypatch)
    assert at.button(key="translate_btn").label == "논문 전체 번역"
    at.button(key="translate_btn").click().run()
    assert not at.exception, at.exception
    assert done(at) == 4 and "translate_rest" not in keys(at)
    at.button(key="stop_next").click().run()                      # 다음 절로 가도 이미 번역돼 있다
    assert "translate_btn" not in keys(at) and "busy_stop" not in keys(at)


def test_one_section_then_the_rest(monkeypatch):
    sent = []

    def count(texts, key, split):
        sent.extend(texts)
        return ko(texts, key, split)

    at = open_paper(monkeypatch, count)
    at.button(key="translate_one").click().run()
    assert done(at) == 1 and len(sent) == 1
    assert at.button(key="translate_rest").label == "남은 3개 절도 번역"
    at.button(key="translate_rest").click().run()
    assert not at.exception, at.exception
    assert done(at) == 4 and len(sent) == 4                       # 이미 번역한 절은 다시 보내지 않는다


def test_failed_section_keeps_the_others(monkeypatch):
    def flaky(texts, key, split):
        if "two parts" in texts[0]:
            raise T.TranslationError("가짜 오류")
        return ko(texts, key, split)

    at = open_paper(monkeypatch, flaky)
    at.button(key="translate_btn").click().run()
    assert not at.exception, at.exception
    assert done(at) == 3
    assert any("1개 절은 번역하지 못했습니다" in w.value and "가짜 오류" in w.value for w in at.warning)
    assert at.session_state["deepl_calls"] <= 3 + 4               # 실패한 호출은 세지 않는다(번역 3 + 단어 풀이 최대 4)


@pytest.fixture
def guest(monkeypatch):
    monkeypatch.setenv("PAPERPATH_TEST_STORE", "1")
    monkeypatch.delenv("PAPERPATH_TEST_USER", raising=False)
    st.cache_resource.clear()
    yield monkeypatch
    st.cache_resource.clear()


def test_limit_translates_only_what_fits(guest):
    long = [dict(s) for s in SECTIONS]
    long[2]["text"] = "Our model has two parts. " * 130             # 약 3,200자: 로그인 안 한 맛보기(3,000자)를 넘는다
    at = open_paper(guest, sections=long)
    at.button(key="translate_btn").click().run()
    assert not at.exception, at.exception
    assert done(at) == 2 and at.session_state["guest_chars"] <= Q.GUEST_CHARS
    assert any("2개 절을 번역했습니다. 남은 2개 절은" in w.value and "로그인" in w.value for w in at.warning)


def test_run_together_reports_and_stops():
    seen = []
    with closing(T.run_together([lambda note, stop, i=i: (note(), i)[1] for i in range(3)])) as news:
        seen = list(news)
    assert sorted(v for k, _, v in seen if k == "done") == [0, 1, 2] and sum(k == "part" for k, _, _ in seen) == 3

    started, stopped = threading.Event(), threading.Event()

    def slow(note, stop):
        started.set()
        if stop.wait(5):
            stopped.set()

    with closing(T.run_together([slow], tick=0.02)) as news:
        assert next(news)[0] == "tick" and started.is_set()
    assert stopped.wait(2)                                         # 받는 쪽이 그만두면 일하는 쪽도 멈춘다


def test_counting_caller_limits_parallel_calls(monkeypatch):
    """여러 절 × 여러 묶음이어도 동시에 나가는 요청은 PARALLEL개까지."""
    now, peak, lock = [0], [0], threading.Lock()

    def slow(texts, key, split):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.02)
        with lock:
            now[0] -= 1
        return ko(texts, key, split)

    long = [dict(s) for s in SECTIONS]
    for s in long:
        s["text"] = s["text"] + " " + "This sentence makes the section long enough. " * 280    # 절마다 4묶음
    at = open_paper(monkeypatch, slow, long)
    at.button(key="translate_btn").click().run()
    assert not at.exception, at.exception
    assert done(at) == 4 and 1 < peak[0] <= T.PARALLEL
