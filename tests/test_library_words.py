"""내 서재·내 단어장(네트워크 없음)."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from src import saved as SV
from src import words as W

APP = str(Path(__file__).resolve().parents[1] / "app.py")
LIB, WORDS = "내 서재", "내 단어장"


def pdf(title, n=3):
    secs = [{"title": "Abstract", "text": f"We propose {title}. It helps."}]
    secs += [{"title": f"{i} Part", "text": f"Part {i} of {title} uses a softmax and a heuristic."} for i in range(1, n)]
    return SV.doc_record("pdf", title, secs)


def start(docs=(), words=None):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.session_state["browser_docs"] = {d["id"]: d for d in docs}
    if words is not None:
        at.session_state["prefs"] = {"words": words}
    return at.run()


def go(at, page):
    at.radio(key="page").set_value(page).run()
    assert not at.exception, at.exception
    return at


def text(at):
    return "\n".join(m.value for m in at.markdown if not m.value.lstrip().startswith("<style"))


def widget(at, key):
    return next(g for g in at.get("button_group") if g.key == key)


# ---------------------------------------------------------------- 단어장 저장 형식

def test_merge_keeps_the_later_change_and_deletions():
    a = W.put({}, "softmax", now=1, state=W.LEARN, mean="뜻", sent="Uses softmax.")
    b = W.remove(a, list(a), now=5)
    assert W.alive(W.merge(a, b)) == [] and W.alive(W.merge(b, a)) == []          # 지운 단어가 되살아나지 않는다
    c = W.put(b, "softmax", now=9, state=W.LEARN)
    assert [w["term"] for _, w in W.alive(W.merge(b, c))] == ["softmax"]          # 지운 뒤 다시 담으면 보인다


def test_put_keeps_meaning_and_clean_drops_broken():
    a = W.put({}, "Rerankers", now=1, state=W.LEARN, mean="순위를 다시 매기는 모델")
    a = W.put(a, "reranker", now=2, mean="")                                      # 같은 단어(단수), 빈 뜻은 덮지 않는다
    assert len(a) == 1 and next(iter(a.values()))["mean"] == "순위를 다시 매기는 모델"
    assert W.clean({"x": {"term": "x"}, "y": "bad", "z": {"term": "z", "ts": 1, "state": "?"}})["z"]["state"] == W.LEARN
    assert W.clean(None) == {} and len(W.clean({"x": {"term": "x"}})) == 0


def test_words_travel_in_the_result_file():
    words = W.put({}, "softmax", now=1, state=W.LEARN)
    assert W.clean(SV.words_from_file(SV.to_file({}, "", {}, words))) == words
    assert SV.words_from_file(b"not json") == {} and SV.words_from_file(b"{}") == {}


# ---------------------------------------------------------------- 내 서재

def test_library_shelves_search_and_open():
    docs = [pdf("Alpha Paper"), pdf("Beta Paper"), {**pdf("Gamma Paper"), "shelf": "done"}]
    at = go(start(docs), LIB)
    assert all(d["title"] in text(at) for d in docs) and "다 읽음 1편" in text(at)
    at.text_input(key="lib_find").set_value("beta").run()
    assert "Beta Paper" in text(at) and "Alpha Paper" not in text(at)
    at.text_input(key="lib_find").set_value("").run()
    widget(at, f"doc_shelf_{docs[0]['id']}").set_value("later").run()
    assert at.session_state["browser_docs"][docs[0]["id"]]["shelf"] == "later"
    widget(at, "lib_shelf").set_value("later").run()
    assert "Alpha Paper" in text(at) and "Beta Paper" not in text(at)
    at.button(key=f"doc_open_{docs[0]['id']}").click().run()                       # 열면 읽기 화면으로, '읽는 중'으로
    assert not at.exception, at.exception
    assert at.session_state["page"] == "논문 읽기" and at.session_state["input_text"].startswith("We propose Alpha")
    assert at.session_state["browser_docs"][docs[0]["id"]]["shelf"] == "reading"


def test_home_shows_only_recent_papers_not_done():
    docs = [{**pdf(f"Paper {i}"), "ts": 100 + i} for i in range(5)]
    docs[4]["shelf"] = "done"
    at = start(docs)
    opens = [b.key for b in at.button if (b.key or "").startswith("doc_open_")]
    assert opens == [f"doc_open_{docs[i]['id']}" for i in (3, 2, 1)]
    at.button(key="to_library").click().run()
    assert at.session_state["page"] == LIB


def test_reading_place_is_shown_on_the_card():
    d = {**pdf("Alpha Paper"), "last": {"page": "본문", "body": 1, "label": "본문 › 2 Part"}}
    assert "3/3절 · 본문 › 2 Part" in text(go(start([d]), LIB))


# ---------------------------------------------------------------- 내 단어장

def test_pick_learn_and_known_words_change_the_reading_page():
    at = start([d := pdf("Alpha Paper")])
    at.button(key=f"doc_open_{d['id']}").click().run()
    at.button(key="stop_next").click().run()
    assert 'class="pp-m jargon"' in text(at)
    widget(at, "pick_table").set_value(["softmax"]).run()
    assert not at.exception, at.exception
    (k, w), = W.alive(at.session_state["prefs"]["words"])
    assert w["term"] == "softmax" and "uses a softmax" in w["sent"] and w["title"] == "Alpha Paper"
    assert widget(at, "pick_bar").value == ["softmax"]                              # 두 곳의 담기 칸이 같은 상태
    go(at, WORDS)
    assert "배우는 단어 1개" in text(at)
    next(b for b in at.button if (b.key or "").startswith("word_known_")).click().run()
    assert "아는 단어 1개" in text(at)
    go(at, "논문 읽기")
    marks = text(at).count('class="pp-m jargon"')
    assert marks == 1 and "softmax" not in widget(at, "pick_table").options         # heuristic만 점선이 남는다


def test_typed_word_gets_its_sentence():
    at = start([d := pdf("Alpha Paper")])
    at.button(key=f"doc_open_{d['id']}").click().run()
    at.text_input(key="pick_table_new").set_value("helps").run()
    (_, w), = W.alive(at.session_state["prefs"]["words"])
    assert w["sent"] == "It helps." and at.text_input(key="pick_table_new").value == ""


def test_review_hides_meaning_first():
    words = W.put(W.put({}, "softmax", now=1, state=W.LEARN, mean="뜻 하나"), "entailment", now=2, state=W.LEARN, mean="뜻 둘")
    at = go(start(words=words), WORDS)
    at.button(key="review_start").click().run()
    card = next(m.value for m in at.markdown if "1 / 2" in m.value)
    assert "softmax" in card and "뜻 하나" not in text(at) and "뜻 둘" not in text(at)      # 아래 목록에도 뜻이 보이지 않는다
    at.button(key="review_show").click().run()
    assert "뜻 하나" in next(m.value for m in at.markdown if "1 / 2" in m.value)
    at.button(key="review_known").click().run()
    at.button(key="review_show").click().run()
    at.button(key="review_again").click().run()
    assert "2개를 모두 보았습니다" in text(at) and "1개를 아는 단어로" in text(at)
    assert len(W.alive(at.session_state["prefs"]["words"], W.KNOWN)) == 1


def test_delete_and_clear_words():
    words = W.put(W.put({}, "softmax", now=1, state=W.LEARN), "entailment", now=2, state=W.LEARN)
    at = go(start(words=words), WORDS)
    next(b for b in at.button if (b.key or "").startswith("word_del_")).click().run()
    assert len(W.alive(at.session_state["prefs"]["words"])) == 1
    at.button(key="words_clear").click().run()
    assert W.alive(at.session_state["prefs"]["words"]) == [] and "아직 담은 단어가 없습니다" in text(at)


@pytest.fixture
def alice(monkeypatch):
    monkeypatch.setenv("PAPERPATH_TEST_STORE", "1")
    monkeypatch.setenv("PAPERPATH_TEST_USER", "alice")
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def test_words_follow_the_account_and_can_be_wiped(alice):
    at = go(start(), WORDS)
    at.session_state["word_term"] = "softmax"
    at.run()
    next(b for b in at.button if b.label == "담기").click().run()
    at.run()
    other = go(AppTest.from_file(APP, default_timeout=60).run(), WORDS)            # 다른 PC
    assert "softmax" in text(other)
    go(other, LIB)
    other.button(key="account_clear").click().run()
    other.run()
    third = go(AppTest.from_file(APP, default_timeout=60).run(), WORDS)
    assert "softmax" not in text(third)                                              # 계정에서 지운 단어장은 다시 올라가지 않는다
