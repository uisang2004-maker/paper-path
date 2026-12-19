"""내 단어장: 읽다가 담은 단어의 저장 형식과 합치기(화면과 상관없는 순수 함수).

- 모양: {단어 열쇠(key): {"term", "mean"(뜻), "sent"(나온 문장), "title"(논문), "state": "learn"|"known",
  "ts"(마지막으로 바뀐 때), "seen"(마지막 복습)}}. 지운 단어는 {"gone": True, "ts"}로 남긴다.
- 이 브라우저와 내 계정, 결과 파일에 같은 모양으로 저장한다. 여러 곳의 단어장을 합칠 때는 단어마다 더 나중에 바뀐 쪽을 쓴다
  (지운 표시가 없으면 다른 기기에 남아 있던 단어가 되살아난다).
"""

import csv
import io
import time

from src.glossary import term_key

LEARN, KNOWN = "learn", "known"
MAX_WORDS = 1000               # 브라우저 저장 공간을 지키는 상한. 넘으면 지운 표시, 그다음 오래된 단어부터 뺀다
LIMITS = {"term": 80, "mean": 300, "sent": 400, "title": 200}


def key(term: str) -> str:
    """같은 단어로 볼 열쇠: 복수형·어형을 묶고(reranker·rerankers), 문장 첫머리의 대문자(Rerankers)도 같은 단어로 본다."""
    term = term.strip()
    return term_key(term.lower() if term[:1].isupper() and term[1:].islower() else term)


def clean(words) -> dict[str, dict]:
    """브라우저·파일에서 온 값 검사: 모양이 다르면 빼고, 긴 글은 자른다."""
    out = {}
    for k, w in (words.items() if isinstance(words, dict) else ()):
        if not isinstance(w, dict) or not isinstance(w.get("ts"), (int, float)):
            continue
        if w.get("gone"):
            out[str(k)] = {"gone": True, "ts": w["ts"]}
        elif isinstance(w.get("term"), str) and w["term"].strip():
            out[str(k)] = {**{f: str(w.get(f) or "")[:n] for f, n in LIMITS.items()}, "ts": w["ts"],
                           "state": KNOWN if w.get("state") == KNOWN else LEARN, "seen": float(w.get("seen") or 0)}
    return out


def merge(a: dict, b: dict) -> dict:
    """두 단어장을 합친다: 단어마다 나중에 바뀐 쪽. 같은 때면 a."""
    out = dict(a)
    for k, w in b.items():
        if k not in out or w["ts"] > out[k]["ts"]:
            out[k] = w
    return trim(out)


def trim(words: dict) -> dict:
    if len(words) <= MAX_WORDS:
        return words
    keep = sorted(words, key=lambda k: (not words[k].get("gone"), words[k]["ts"]), reverse=True)[:MAX_WORDS]
    return {k: words[k] for k in keep}


def put(words: dict, term: str, now: float | None = None, **fields) -> dict:
    """단어를 담거나 고친다. 이미 있으면 준 칸만 바꾼다(뜻이 빈칸이면 있던 뜻을 지킨다)."""
    k = key(term)
    old = words.get(k) or {}
    old = {} if old.get("gone") else old
    new = {"term": term.strip(), "state": LEARN, **old, **{f: v for f, v in fields.items() if v or f == "state" or not old.get(f)},
           "ts": now or time.time()}
    return trim(merge(words, clean({k: new}))) if k else words


def remove(words: dict, keys, now: float | None = None) -> dict:
    now = now or time.time()
    return {**words, **{k: {"gone": True, "ts": now} for k in keys if k in words}}


def alive(words: dict, state: str | None = None) -> list[tuple[str, dict]]:
    """화면에 보일 단어 [(열쇠, 단어)], 최근에 담거나 고친 순서."""
    rows = [(k, w) for k, w in words.items() if not w.get("gone") and (state is None or w["state"] == state)]
    return sorted(rows, key=lambda r: -r[1]["ts"])


def review_order(words: dict, n: int = 20) -> list[str]:
    """복습할 단어: 배우는 단어 중 본 지 오래된 것부터 n개."""
    rows = sorted(alive(words, LEARN), key=lambda r: (r[1].get("seen", 0), r[1]["ts"]))
    return [k for k, _ in rows[:n]]


def to_csv(words: dict) -> bytes:
    """엑셀·Anki에서 바로 열 수 있게 UTF-8 BOM을 붙인 CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["단어", "뜻", "나온 문장", "논문", "상태"])
    for _, r in alive(words):
        w.writerow([r["term"], r["mean"], r["sent"], r["title"], "아는 단어" if r["state"] == KNOWN else "배우는 중"])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
