"""논문 PDF에서 표·그림이 놓인 자리 찾기: 캡션은 정규식, 영역은 글자·선·이미지의 위치로 정한다(AI 없음).

1. 쪽 글자를 '조각'으로 나눈다. 한 줄 안에서도 빈틈이 크면 나눈다(2단, 글이 옆으로 흐르는 그림, 나란한 표).
2. 조각마다 본문 문장인지 본다. 본문 줄은 단 너비를 채우거나, 양 끝이 맞는 줄이 이어진다.
3. ``Table 3:``·``FIG. 2.``·``TABLE IV``로 시작하는 조각을 캡션으로 보고, 이어지는 줄을 붙인다.
4. 캡션의 위·아래 양쪽에서 본문 문장·다른 캡션·소제목을 만날 때까지 선·이미지·글자를 모아 후보 영역을 만든다.
5. 어느 쪽인지 애매하면 그 논문의 다른 캡션이 어느 쪽에 붙는지를 따른다. 두 캡션이 같은 영역을 집지 않게 한다.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

from src import patterns as P
from src.pdf_text import _text

MAX_RULE = 3.0            # 이보다 얇고 긴 그림 요소는 선으로 본다(선을 이미지로 그린 PDF가 있다)
GAP = 46.0                # 같은 표·그림으로 묶을 빈틈(pt)
NEAR = 60.0               # 캡션과 표·그림 사이 최대 빈틈(pt)
PAD = 4.0


@dataclass
class Box:
    x0: float
    top: float
    x1: float
    bottom: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.bottom - self.top

    def join(self, o) -> "Box":
        return Box(min(self.x0, o.x0), min(self.top, o.top), max(self.x1, o.x1), max(self.bottom, o.bottom))


@dataclass
class Seg(Box):
    size: float = 10.0
    text: str = ""
    bold: bool = False
    prose: bool = False
    cap: object = None                  # 이 조각이 든 캡션


@dataclass
class Art(Box):
    rule: bool = False                  # 가로선
    solid: bool = False                 # 이미지나 그림 묶음


@dataclass
class Caption(Box):
    kind: str = "table"
    num: object = 0
    text: str = ""
    page: int = 0                       # 0부터
    size: float = 10.0
    weak: bool = False                  # 본문 문장 가운데의 'Table 6. In this table'일 수 있음
    side: str = ""                      # up / down
    up: Box | None = None               # 캡션 위쪽 후보
    down: Box | None = None
    box: Box | None = None
    span: tuple = (0.0, 0.0)


def lap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def number(s: str):
    """캡션 번호: '3' → 3, 'IV' → 4, 'A1'·'S2' → 그대로(부록)."""
    s = s.strip(".")
    if s.isdigit():
        return int(s)
    if re.fullmatch(r"[IVX]+", s):
        v = [{"I": 1, "V": 5, "X": 10}[c] for c in s]
        return sum(-a if b > a else a for a, b in zip(v, v[1:] + [0]))
    return s.replace(".", "")


def order(num) -> tuple:
    """번호 차례: 본문 1, 2, 3 … 다음에 부록 A1, A2, B1 …"""
    if isinstance(num, int):
        return (0, "", num)
    m = re.match(r"([A-Z]*)(\d*)", num)
    return (1, m[1], int(m[2] or 0))


# ---------------------------------------------------------------- 쪽 읽기

def segments(page) -> list[Seg]:
    words = [w for w in page.extract_words(x_tolerance=1.2, extra_attrs=["size", "upright", "fontname"])
             if w["upright"] and w["x1"] > 0 and w["x0"] < page.width]
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["bottom"], w["x0"])):
        for r in reversed(rows[-4:]):                  # 첨자처럼 조금 어긋난 글자도 같은 줄로
            if abs(r[0]["bottom"] - w["bottom"]) <= 2.5:
                r.append(w)
                break
        else:
            rows.append([w])
    out = _cut_rows(rows, set())
    starts = Counter(round(s.x0) for s in out if s.x0 > 0.4 * page.width)
    gutter = {x + d for x, n in starts.items() if n >= 8 for d in (-1, 0, 1)}     # 오른쪽 단이 시작하는 자리
    return _cut_rows(rows, gutter) if gutter else out


def _cut_rows(rows: list[list[dict]], gutter: set[int]) -> list[Seg]:
    """줄마다 넓은 빈틈에서 나눈다. gutter는 오른쪽 단의 왼쪽 끝(여기서는 조금 좁은 빈틈도 나눈다)."""
    out, beside = [], None                              # beside: 나란한 두 번째 캡션이 시작하는 (x, 줄 위치)
    for r in sorted(rows, key=lambda r: min(w["top"] for w in r)):
        r.sort(key=lambda w: w["x0"])
        size = median(w["size"] for w in r)
        gaps = [b["x0"] - a["x1"] for a, b in zip(r, r[1:])]
        usual = median([g for g in gaps if g > 0.5] or [2.5])
        if not (len(gaps) >= 3 and usual < 11 and max(gaps) <= 1.8 * usual):     # 양쪽 맞춤으로 고르게 벌어진 줄이 아니면
            usual = min(4.0, usual)                                # 표의 줄은 빈틈이 모두 넓다
        cut, cur = max(7.0, size * 0.85), [r[0]]
        for g, w, nxt in zip(gaps, r[1:], r[2:] + [None]):
            pair = w["text"] + " " + (nxt["text"] if nxt else "")
            label = len(cur) <= 3 and P.CAPTION_LABEL.match(_text(cur))      # 'Fig. 1.' 뒤의 넓은 칸은 잇는다
            starts = g > 4 and P.CAPTION_START.match(pair + " ")
            if g > 7 and g >= max(gaps) - 0.5 and round(w["x0"]) in gutter:
                starts = True
            elif starts:
                beside = (w["x0"], w["bottom"])
            elif beside and g > 4 and abs(w["x0"] - beside[0]) < 2 and 0 < w["bottom"] - beside[1] < 1.6 * size:
                starts, beside = True, (beside[0], w["bottom"])
            if (g > cut and g > 2.0 * usual and not (label and g < 26)) or (g > cut and not label and len(r) < 6) or starts:
                out.append(_seg(cur))
                cur = []
            cur.append(w)
        out.append(_seg(cur))
    return sorted(out, key=lambda s: (s.top, s.x0))


def _seg(ws: list[dict]) -> Seg:
    return Seg(ws[0]["x0"], min(w["top"] for w in ws), max(w["x1"] for w in ws), max(w["bottom"] for w in ws),
               median(w["size"] for w in ws), _text(ws), bool(re.search(r"bold|medi|cmbx|black", ws[0]["fontname"], re.I)))


def wordy(s: Seg) -> bool:
    ws = s.text.split()
    return len(ws) >= 4 and len(P.PDF_WORDLIKE.findall(s.text)) / len(ws) >= 0.5


def arts(page, extra=()) -> list[Art]:
    """선·도형·이미지. 흰 바탕·쪽 전체를 덮는 것은 뺀다. 같은 자리의 작은 도형은 격자로 합쳐 수를 줄인다."""
    W, H = float(page.width), float(page.height)
    out, seen = [], set()
    for o in page.images + page.rects + page.curves + page.lines:
        x0, x1 = max(0.0, o["x0"]), min(W, o["x1"])
        top, bottom = max(0.0, o["top"]), min(H, o["bottom"])
        if x1 < x0 or bottom < top or (x1 - x0 > 0.93 * W and bottom - top > 0.5 * H):
            continue
        if o["object_type"] in ("rect", "curve") and o.get("fill") and not o.get("stroke") and _white(o.get("non_stroking_color")):
            continue
        key = (round(x0 / 2), round(top), round(x1 / 2), round(bottom))
        if key in seen:
            continue
        seen.add(key)
        thin = bottom - top <= MAX_RULE
        out.append(Art(x0, top, x1, bottom, rule=thin and x1 - x0 >= 12, solid=o["object_type"] == "image" and not thin))
    out += [Art(*b, solid=True) for b in extra]
    return out


def _white(c) -> bool:
    c = c if isinstance(c, (list, tuple)) else [c]
    if not c or any(not isinstance(v, (int, float)) for v in c):
        return False
    return all(v == 0 for v in c) if len(c) == 4 else all(v >= 0.99 for v in c)


def merge(items: list[Art], near: float = 3.0) -> list[Box]:
    """가까이 붙은 그림 요소를 묶는다."""
    if len(items) > 600:                                            # 점이 수천 개인 산점도: 작은 요소는 6pt 칸으로 먼저 합친다
        cells: dict = {}
        for a in items:
            k = (round(a.x0 / 6), round(a.top / 6)) if a.w < 8 and a.h < 8 else (a.x0, a.top, a.x1, a.bottom)
            b = Box(a.x0, a.top, a.x1, a.bottom)
            cells[k] = cells[k].join(b) if k in cells else b
        items = list(cells.values())
    groups: list[Box] = []
    for a in sorted(items, key=lambda a: a.top):
        g = Box(a.x0, a.top, a.x1, a.bottom)
        rest = []
        for b in groups:
            if b.top - near <= g.bottom and g.top <= b.bottom + near and b.x0 - near <= g.x1 and g.x0 <= b.x1 + near:
                g = g.join(b)
            else:
                rest.append(b)
        groups = rest + [g]
    changed = True
    while changed and len(groups) < 400:
        changed, out = False, []
        for g in groups:
            hit = next((i for i, b in enumerate(out) if b.top - near <= g.bottom and g.top <= b.bottom + near
                        and b.x0 - near <= g.x1 and g.x0 <= b.x1 + near), None)
            if hit is None:
                out.append(g)
            else:
                out[hit], changed = out[hit].join(g), True
        groups = out
    return groups


@dataclass
class Page:
    n: int
    W: float
    H: float
    segs: list
    arts: list
    caps: list = field(default_factory=list)
    two: bool = False


# ---------------------------------------------------------------- 본문·캡션 가르기

def mark_prose(pages: list[Page], body: float) -> None:
    """본문 문장 조각을 표시한다."""
    widths = Counter(round(s.w / 4) for p in pages for s in p.segs
                     if abs(s.size - body) <= 0.6 and wordy(s) and len(s.text) > 30)
    col = max((k for k, n in widths.items() if n >= 0.35 * max(widths.values())), key=lambda k: widths[k], default=60) * 4
    for p in pages:
        good = [s for s in p.segs if s.size >= body - 0.6 and wordy(s)]
        for s in good:
            s.prose = s.w >= 0.93 * col
        for s in p.segs if p.n == 0 else ():                       # 첫 쪽 저자·소속·이메일 줄에서 그림이 끝난다
            s.prose = s.prose or bool(P.AUTHOR_LINE.search(s.text)) and s.size >= body - 1.5
            if s.text in ("{", "}"):                               # {이름, 이름}@학교 의 괄호
                s.prose = True
        # 수식 때문에 여러 조각으로 끊긴 본문 줄: 이어 보면 단 너비를 채운다
        near = sorted((s for s in p.segs if abs(s.size - body) <= 0.6), key=lambda s: (round(s.bottom / 3), s.x0))
        for i, s in enumerate(near):
            line = [s]
            for t in near[i + 1:]:
                if abs(t.bottom - s.bottom) > 2.5 or not 0 <= t.x0 - line[-1].x1 < 16:
                    break
                line.append(t)
            if len(line) > 1 and 0.93 * col <= line[-1].x1 - s.x0 and sum(t.w for t in line if wordy(t)) > 0.5 * col:
                for t in line:
                    t.prose = True
        # 양 끝이 맞는 줄이 세 줄 넘게 이어지면(그림 옆으로 흐르는 좁은 글) 본문
        run: list[Seg] = []
        for s in sorted(good, key=lambda s: (round(s.x0 / 3), s.top)):
            if run and abs(s.x0 - run[-1].x0) <= 2 and abs(s.x1 - run[-1].x1) <= 2 and 0 < s.top - run[-1].top <= 1.7 * body:
                run.append(s)
            else:
                run = [s]
            if len(run) >= 3 and s.w > 90:
                for r in run:
                    r.prose = True
        # 문단의 첫 줄(들여쓰기)·마지막 짧은 줄
        for _ in range(2):
            for s in p.segs:
                if s.prose or abs(s.size - body) > 0.6:
                    continue
                if any(t.prose and abs(t.size - s.size) <= 0.6 and 0 < abs(t.top - s.top) <= 1.45 * body and t.x0 - 3 <= s.x0
                       and s.x1 <= t.x1 + 3 and (abs(s.x0 - t.x0) <= 2 and s.top > t.top or abs(s.x1 - t.x1) <= 2)
                       for t in p.segs):
                    s.prose = True
        left = [s for s in p.segs if s.prose and s.x1 <= p.W / 2 + 6]
        right = [s for s in p.segs if s.prose and s.x0 >= p.W / 2 - 6]
        p.two = col < 0.48 * p.W and (len(left) >= 3 or len(right) >= 3)
        p.none = not any(s.prose for s in p.segs)                  # type: ignore[attr-defined]
    if sum(p.two for p in pages) >= 0.6 * sum(not p.none for p in pages):    # 표만 있는 쪽은 논문의 편집을 따른다
        for p in pages:
            p.two = p.two or (p.none and bool(pages))


def find_captions(p: Page, body: float) -> None:
    for i, s in enumerate(p.segs):
        m = P.FLOAT_CAPTION.match(s.text)
        if not m or s.cap:
            continue
        kind = "table" if m["kind"][0] in "Tt" else "figure"
        if not m["sep"] and not (m["kind"].isupper() or len(s.text) <= len(m[0]) + 1):
            continue                                                # 'Table 2 shows ...' 같은 본문
        lone = len(s.text) <= len(m[0]) + 2                         # 'TABLE IV'만 있고 제목은 다음 줄
        above = [t for t in p.segs if 0 < s.top - t.top <= 1.5 * body and abs(t.x0 - s.x0) < 14 and abs(t.size - s.size) <= 0.4]
        weak = any(t.prose for t in above) and not s.bold
        cap = Caption(s.x0, s.top, s.x1, s.bottom, kind, number(m["num"]), s.text, p.n, s.size, weak)
        s.cap, last, lines = cap, s, [s.text]
        limit = 9.0 if lone else max(4.5, 0.5 * s.size)
        for t in sorted(p.segs, key=lambda t: t.x0):                # 수식 때문에 끊긴 캡션 첫 줄의 나머지를 잇는다
            if (t is not s and not t.cap and abs(t.bottom - s.bottom) <= 6 and abs(t.top - s.top) <= 7 and -1 <= t.x0 - cap.x1 < 16
                    and t.size <= s.size + 0.3 and not P.FLOAT_CAPTION.match(t.text)
                    and not (p.two and cap.x1 <= p.W / 2 <= t.x0 + 4 and t.w > 0.25 * p.W)):
                t.cap, cap.x1 = cap, max(cap.x1, t.x1)
                lines.append(t.text)
        for t in p.segs[i + 1:]:
            if len(lines) > 1 and abs(t.top - last.top) <= 2.5 and cap.x0 - 2 <= t.x0 and t.x1 <= cap.x1 + 2 and not t.cap:
                t.cap = cap                                         # 작은 그림 기호로 끊긴 같은 줄의 나머지
                lines.append(t.text)
                continue
            if t.w < 16 and t.size < s.size - 1.4 and t.top - last.bottom < limit:
                continue                                            # 따로 떨어진 첨자(†, *)
            centered = lone and abs((t.x0 + t.x1) - (cap.x0 + cap.x1)) < 8
            if t.cap or t.top <= last.top + 2 or (lap(t.x0, t.x1, cap.x0 - 2, cap.x1 + 2) < 0.5 * t.w and not centered):
                if t.top - last.top > 3 * s.size:
                    break
                continue
            if t.top - last.bottom > limit or abs(t.size - s.size) > (1.3 if lone and len(lines) == 1 else 0.7):
                break
            if P.FLOAT_CAPTION.match(t.text) and P.FLOAT_CAPTION.match(t.text)["sep"]:
                break
            if not (lone and len(lines) == 1):
                middle = abs((t.x0 + t.x1) - (cap.x0 + cap.x1)) < 6         # 가운데 맞춘 캡션은 아래 줄이 더 넓을 수 있다
                if t.w > 1.06 * cap.w + 8 and len(lines) > 1 and not (middle and wordy(t)):
                    break
                row = [u for u in p.segs if abs(u.top - t.top) < 2.5 and (u is t or u.w >= 16) and lap(u.x0, u.x1, cap.x0 - 2, cap.x1 + 2) > 0]
                row.sort(key=lambda u: u.x0)
                broken = all(v.x0 - u.x1 < 12 for u, v in zip(row, row[1:]))        # 첨자(†) 때문에 끊긴 글줄
                if len(row) > 1 and not broken and not any(wordy(u) and u.w > 0.4 * cap.w for u in row):
                    break                                           # 여러 칸으로 나뉜 줄은 표의 머리글
                if any(a.rule and last.bottom - 1 <= a.top <= t.top + 1 and lap(a.x0, a.x1, cap.x0, cap.x1) > 0.7 * cap.w for a in p.arts):
                    break
                if last.x1 < cap.x1 - 0.25 * cap.w and abs(last.x0 - cap.x0) < 3 and len(lines) > 1 and t.top - last.bottom > 2.5:
                    break                                           # 앞줄이 짧게 끝났고 줄 간격이 벌어지면 새 문단
            t.cap, last = cap, t
            lines.append(t.text)
            cap.x0, cap.x1, cap.bottom = min(cap.x0, t.x0), max(cap.x1, t.x1), max(cap.bottom, t.bottom)
        cap.text = P.DEHYPHEN_SPACE.sub("", " ".join(lines))
        p.caps.append(cap)


# ---------------------------------------------------------------- 후보 영역

def set_span(p: Page, cap: Caption, left: float, right: float) -> None:
    """캡션에 딸린 표·그림이 놓일 수 있는 가로 범위."""
    mid, x0, x1 = p.W / 2, left, right
    def free(a):                                                   # 그림 자리에 본문이 없어야 정말 두 단에 걸친 그림이다
        other = (lambda x: x > mid) if cap.x0 + cap.x1 < 2 * mid else (lambda x: x < mid)
        if sum(s.prose and other((s.x0 + s.x1) / 2) and lap(s.top, s.bottom, a.top, a.bottom) > 3 for s in p.segs) >= 2:
            return False
        return not any(s.prose and a.x0 < (s.x0 + s.x1) / 2 < a.x1 and a.top < (s.top + s.bottom) / 2 < a.bottom for s in p.segs)

    wide = any((a.solid or a.h > 60) and free(a) for a in p.arts if a.x0 < mid - 60 and a.x1 > mid + 60 and a.w < 0.93 * p.W
               and (0 <= cap.top - a.bottom < 20 or 0 <= a.top - cap.bottom < 20)) and not any(
        s.prose and s.top < cap.bottom and s.bottom > cap.top for s in p.segs)
    if wide:
        pass
    elif p.two and cap.x1 <= mid + 4:
        x1 = mid
    elif p.two and cap.x0 >= mid - 4:
        x0 = mid
    for o in p.caps:                                              # 나란히 놓인 다른 캡션
        if o is cap or lap(o.top, o.bottom, cap.top, cap.bottom) <= 0:
            continue
        if o.x0 >= cap.x1 - 1:
            x1 = min(x1, (cap.x1 + o.x0) / 2)
        elif o.x1 <= cap.x0 + 1:
            x0 = max(x0, (cap.x0 + o.x1) / 2)
    for s in p.segs:                                              # 옆으로 흐르는 본문
        if (s.prose or wordy(s) and s.w > 100) and not s.cap and s.top < cap.bottom + 30 and s.bottom > cap.top - 30:
            if s.x0 >= cap.x1 - 1:
                x1 = min(x1, s.x0 - 2)
            elif s.x1 <= cap.x0 + 1:
                x0 = max(x0, s.x1 + 2)
    cap.span = (min(x0, cap.x0), max(x1, cap.x1))


def ruled_text(p: Page, s: Seg) -> bool:
    """본문처럼 보이지만 표 안에 든 글: 같은 폭의 가로선 사이에 있거나 테두리 상자 안에 있다."""
    up = [a for a in p.arts if a.rule and a.top <= s.top + 2 and a.x0 <= s.x0 + 2 and a.x1 >= s.x1 - 2 and a.w > 60]
    dn = [a for a in p.arts if a.rule and a.bottom >= s.bottom - 2 and a.x0 <= s.x0 + 2 and a.x1 >= s.x1 - 2 and a.w > 60]
    for a in sorted(up, key=lambda a: -a.top)[:2]:
        for b in sorted(dn, key=lambda b: b.top)[:2]:
            if abs(a.x0 - b.x0) < 3 and abs(a.x1 - b.x1) < 3 and not any(
                    c.top > a.top and c.bottom < b.top and lap(c.x0, c.x1, a.x0, a.x1) > 0 for c in p.caps):
                return True
    return False


def column_left(p: Page, s: Box, left: float) -> float:
    """이 조각이 든 단의 왼쪽 끝."""
    half = [t.x0 for t in p.segs if t.prose and (not p.two or (t.x0 >= p.W / 2 - 6) == (s.x0 >= p.W / 2 - 6))]
    return min(half, default=left)


def is_heading(p: Page, s: Seg, body: float, left: float) -> bool:
    """표·그림 바로 옆에 있는 절 제목인가: 줄에 혼자 있고 단 왼쪽 끝에서 시작하며, 번호가 있거나 굵거나 크다."""
    if s.size < body - 0.5 or abs(s.x0 - column_left(p, s, left)) > 3:
        return False
    if P.HEADING_NUMBER.match(s.text):                             # '3.1'과 제목이 넓게 떨어져 두 조각이 된 줄
        row = sorted((t for t in p.segs if t is not s and abs(t.top - s.top) < 3 and s.x1 < t.x0), key=lambda t: t.x0)
        return bool(row) and row[0].x0 - s.x1 < 30 and (row[0].bold or row[0].size > body + 0.8 or "." in s.text.strip(".")) and bool(P.HEADING_LINE.match(row[0].text)) \
            and (len(row) == 1 or p.two and row[1].x0 > p.W / 2 - 6)
    if not P.HEADING_LINE.match(s.text):
        return False
    if not (s.bold or s.size > body + 0.8 or P.NUMBERED_HEADING.match(s.text)):
        return False
    side = (lambda t: True) if not p.two else (lambda t: (t.x0 >= p.W / 2 - 6) == (s.x0 >= p.W / 2 - 6))
    return not any(abs(t.top - s.top) < 3 and t is not s and side(t) for t in p.segs)


def footnotes(p: Page, body: float, left: float) -> tuple[list[Art], list[Seg]]:
    """각주 위의 짧은 선과 그 아래 첫 각주 줄."""
    rules, notes = [], []
    for a in p.arts:
        if a.rule and a.top > 0.5 * p.H and 35 < a.w < 0.3 * p.W and abs(a.x0 - column_left(p, a, left)) < 3:
            under = [s for s in p.segs if 0 <= s.top - a.top < 14 and abs(s.x0 - a.x0) < 16 and s.size < body - 0.4]
            if under and not any(b is not a and b.rule and b.top > a.top + 5 and abs(b.x0 - a.x0) < 3 and abs(b.x1 - a.x1) < 3 for b in p.arts):
                rules.append(a)
                notes += under
    return rules, notes


def clip(p: Page, a: Art, way: str, edge: float, x0: float, x1: float) -> Box | None:
    """그림 요소에서 이 캡션 쪽에 놓인 부분. 이미지는 잘리기 전 크기로 읽혀 본문·옆 단까지 넘칠 수 있어 깎는다."""
    if lap(a.x0, a.x1, x0, x1) < 0.5 * a.w and lap(a.x0, a.x1, x0, x1) < 0.9 * (x1 - x0) or a.x1 < x0 or a.x0 > x1:
        return None
    b = Box(max(a.x0, x0), a.top, min(a.x1, x1), a.bottom)
    if a.solid:
        over = [s for s in p.segs if (s.prose or s.cap) and lap(s.x0, s.x1, a.x0, a.x1) > 0.3 * min(s.w, a.w) and a.top <= (s.top + s.bottom) / 2 <= a.bottom]
        if len(over) >= 5 and a.w > x1 - x0 + 40:
            over = [s for s in over if lap(s.x0, s.x1, x0, x1) > 0]
        for s in over:
            if lap(s.x0, s.x1, x0, x1) <= 0:
                continue
            if way == "up" and s.bottom < edge:
                b.top = max(b.top, s.bottom + 1)
            elif way == "down" and s.top > edge:
                b.bottom = min(b.bottom, s.top - 1)
    if way == "up" and b.bottom > edge + 3:
        if edge - b.top < 0.5 * b.h:
            return None
        b.bottom = edge
    elif way == "down" and b.top < edge - 3:
        if b.bottom - edge < 0.5 * b.h:
            return None
        b.top = edge
    return b if b.h >= 0 and b.w >= 0 else None


def candidate(p: Page, cap: Caption, way: str, body: float, left: float) -> Box | None:
    """캡션에서 way 쪽으로 가며 선·이미지·글자를 모은다."""
    x0, x1 = cap.span
    edge = cap.top if way == "up" else cap.bottom
    dist = (lambda b: edge - b.bottom) if way == "up" else (lambda b: b.top - edge)
    foot, notes = footnotes(p, body, left)
    pic = [b for b in (clip(p, a, way, edge, x0, x1) for a in p.arts if a not in foot) if b]
    groups = [g for g in merge(pic) if dist(g) >= -3]
    big = [g for g in groups if g.h > 25 and g.w > 25]
    items = [(dist(g), 1, g) for g in groups]
    stops, texts = [], []
    for s in p.segs:
        if dist(s) < -3 or lap(s.x0, s.x1, x0, x1) <= 0 or s.cap is cap:
            continue
        framed = any(g.x0 - 2 <= s.x0 and s.x1 <= g.x1 + 2 and g.top - 2 <= s.top and s.bottom <= g.bottom + 2 for g in big)
        if s.cap or any(s is n for n in notes):
            stops.append(s)
        elif framed:
            continue                                               # 그림·상자 안의 글자
        elif is_heading(p, s, body, left) or (s.prose and not ruled_text(p, s)):
            stops.append(s)
        elif p.two and x1 - x0 < 0.6 * p.W and (s.x0 < x0 - 10 or s.x1 > x1 + 10) and (wordy(s) or s.size > body + 1):
            stops.append(s)                                        # 두 단에 걸친 글(제목·저자)
        elif lap(s.x0, s.x1, x0, x1) >= 0.5 * s.w:
            texts.append(s)
    stop = min((dist(s) for s in stops), default=1e9)
    items += [(dist(s), 0, s) for s in texts if not any(abs(s.top - t.top) < 4 or abs(s.bottom - t.bottom) < 3 for t in stops)]
    got, kept, reach = None, [], 0.0
    for d, art, b in sorted(items, key=lambda i: i[0]):
        if d >= stop:
            break
        if d - reach > (NEAR if got is None else GAP):
            break
        got = Box(b.x0, b.top, b.x1, b.bottom) if got is None else got.join(b)
        kept.append((d, art, b))
        reach = max(reach, (edge - b.top) if way == "up" else (b.bottom - edge))
    if got is None:
        return None
    return judge(cap, got, kept)


def judge(cap: Caption, got: Box, kept: list) -> Box | None:
    """모은 영역에 표·그림다운 근거가 있는가. kept는 (캡션까지 거리, 그림 요소인가, 상자)."""
    shapes = [b for _, art, b in kept if art]
    area = sum(b.h * b.w for b in shapes if b.h > 8)
    tall = max((b.bottom for b in shapes), default=0) - min((b.top for b in shapes), default=0)
    if cap.kind == "figure":
        ok = area > 900 and tall >= 0.35 * got.h
        loose = got.h >= 40
    else:
        rows = Counter(round(b.top / 3) for _, art, b in kept if not art)
        multi = sum(1 for n in rows.values() if n >= 2)
        rules = sum(1 for b in shapes if b.w > 0.3 * got.w)
        ok = got.h >= 12 and (rules >= 2 or multi >= 2 or area > 900)
        loose = False
    got.parts = [b for _, _, b in kept]                            # type: ignore[attr-defined]
    got.ok = ok                                                    # type: ignore[attr-defined]
    got.gap = max(0.0, min(d for d, _, _ in kept))                 # type: ignore[attr-defined]
    return got if ok or loose else None


def beside(p: Page, cap: Caption) -> Box | None:
    """캡션 옆에 놓인 표·그림(``Figure 2``의 설명이 그림 오른쪽에 있는 배치)."""
    if cap.w > 0.6 * p.W or any(o is not cap and lap(o.top, o.bottom, cap.top - 5, cap.bottom + 5) > 0 for o in p.caps):
        return None
    half = (lambda b: True) if not p.two else (lambda b: (b.x0 >= p.W / 2 - 6) == (cap.x0 >= p.W / 2 - 6))
    for side in ((lambda b: b.x1 <= cap.x0 + 2), (lambda b: b.x0 >= cap.x1 - 2)):
        near = [s for s in p.segs if side(s) and half(s) and not s.cap and lap(s.top, s.bottom, cap.top, cap.bottom) > 0]
        if any(s.prose for s in near):
            continue
        items = [(1, g) for g in merge([a for a in p.arts if side(a) and half(a)])] + [(0, s) for s in p.segs if side(s) and half(s) and not s.prose]
        got = Box(cap.x0, cap.top, cap.x0, cap.bottom)
        kept, rest = [], items
        while True:                                                # 캡션 높이에서 시작해 위아래로 10pt씩 이어 붙인다
            top, bottom = got.top, got.bottom
            add = [(t, b) for t, b in rest if b.top < bottom + 10 and b.bottom > top - 10]
            if not add:
                break
            kept += add
            rest = [i for i in rest if not any(i[1] is b for _, b in add)]
            got = Box(0, min([top] + [b.top for _, b in add]), 0, max([bottom] + [b.bottom for _, b in add]))
        if not kept:
            continue
        box = Box(min(b.x0 for _, b in kept), min(b.top for _, b in kept), max(b.x1 for _, b in kept), max(b.bottom for _, b in kept))
        if any(s.prose and lap(s.x0, s.x1, box.x0, box.x1) > 0 and box.top < s.top < box.bottom for s in p.segs):
            continue
        found = judge(cap, box, [(0, t, b) for t, b in kept])
        if found and found.ok and lap(box.top, box.bottom, cap.top, cap.bottom) > 0.5 * cap.h and box.h > 30:
            return found
    return None


def choose(pages: list[Page]) -> None:
    caps = [c for p in pages for c in p.caps if not c.weak]
    usual = {}
    for kind in ("table", "figure"):
        vote = Counter()
        for c in caps:
            if c.kind == kind and bool(c.up) != bool(c.down):
                vote["up" if c.up else "down"] += 2
            elif c.kind == kind and c.up and c.down and abs(c.up.gap - c.down.gap) > 6:
                vote["up" if c.up.gap < c.down.gap else "down"] += 1
        # 근거가 없으면 관례대로: 그림은 캡션 위, 표는 캡션 아래
        usual[kind] = "up" if vote["up"] > vote["down"] or (kind == "figure" and vote["up"] == vote["down"]) else "down"
    for p in pages:
        for c in p.caps:
            want, other = usual[c.kind], "down" if usual[c.kind] == "up" else "up"
            c.side = want if getattr(c, want) else other
            a, b = getattr(c, want), getattr(c, other)
            if a and b and b.ok and (not a.ok or a.gap > b.gap + 18):
                c.side = other
            c.box = getattr(c, c.side)
            if not c.box or not c.box.ok or c.box.gap > 12:
                at = beside(p, c)
                if at:
                    c.side, c.box = "beside", at
        # 두 캡션이 같은 영역을 집었으면 다른 쪽이 있는 캡션(또는 관례에서 벗어난 쪽)이 물러난다
        for c in p.caps:
            for o in p.caps:
                if c.box and o.box and c.side == "down" and o.side == "up" and c.bottom < o.top and o.box.top < c.box.bottom \
                        and lap(c.box.x0, c.box.x1, o.box.x0, o.box.x1) > 5:
                    share(c, o)
        for c in sorted(p.caps, key=lambda c: (c.weak, c.side != usual[c.kind])):
            for o in p.caps:
                if o is c or not (c.box and o.box):
                    continue
                if lap(c.box.x0, c.box.x1, o.box.x0, o.box.x1) > 5 and lap(c.box.top, c.box.bottom, o.box.top, o.box.bottom) > 5:
                    lose = o if (o.weak, o.side != usual[o.kind], o.box.gap) > (c.weak, c.side != usual[c.kind], c.box.gap) else c
                    alt = None if lose.side == "beside" else lose.down if lose.side == "up" else lose.up
                    lose.side, lose.box = ("down" if lose.side == "up" else "up"), alt


def share(a: Caption, b: Caption) -> None:
    """위 캡션(아래쪽을 봄)과 아래 캡션(위쪽을 봄) 사이에 표와 그림이 함께 있으면 가장 넓은 빈틈에서 나눈다."""
    parts = sorted(a.box.parts + b.box.parts, key=lambda p: p.top)   # type: ignore[union-attr]
    best, low = (0.0, None), parts[0].bottom
    for q in parts[1:]:
        if q.top - low > best[0]:
            best = (q.top - low, (q.top + low) / 2)
        low = max(low, q.bottom)
    if best[0] < 8 or best[1] is None:
        return
    for c, mine in ((a, [q for q in parts if q.bottom <= best[1]]), (b, [q for q in parts if q.top >= best[1]])):
        box = mine[0]
        for q in mine[1:]:
            box = Box.join(box, q)
        new = Box(box.x0, box.top, box.x1, box.bottom)
        new.ok, new.gap, new.parts = True, c.box.gap, mine           # type: ignore[attr-defined,union-attr]
        c.box = new


def furniture(pages: list[Page]) -> None:
    """쪽마다 되풀이되는 머리말·꼬리말(글자와 선)을 뺀다."""
    def key(b, p):
        return (round(b.top / 3), round(b.w / 20) if isinstance(b, Art) else re.sub(r"\d+", "#", b.text)[:24])

    edge = lambda b, p: b.bottom < 0.09 * p.H or b.top > 0.91 * p.H          # noqa: E731
    seen = Counter(k for p in pages for k in {key(b, p) for b in p.segs + p.arts if edge(b, p)})
    for p in pages:
        bad = lambda b: edge(b, p) and (seen[key(b, p)] >= 3 or isinstance(b, Seg) and re.fullmatch(r"\W*\d{1,4}\W*", b.text))  # noqa: E731,B023
        p.segs = [s for s in p.segs if not bad(s)]
        p.arts = [a for a in p.arts if not bad(a)]


def locate(pages: list[Page]) -> list[Caption]:
    """캡션마다 영역을 정한 목록(번호마다 가장 그럴듯한 하나)."""
    furniture(pages)
    sizes = Counter()
    for p in pages:
        for s in p.segs:
            if wordy(s):
                sizes[round(s.size * 2) / 2] += len(s.text)
    body = sizes.most_common(1)[0][0] if sizes else 10.0
    mark_prose(pages, body)
    for p in pages:
        find_captions(p, body)
        for c in p.caps:
            for s in p.segs:
                if s.cap is c:
                    s.prose = False
    xs = [s for p in pages for s in p.segs if s.prose]
    for p in pages:
        here = [s for s in p.segs if s.prose] or xs or p.segs
        left, right = min([s.x0 for s in here] + [c.x0 for c in p.caps]), max([s.x1 for s in here] + [c.x1 for c in p.caps])
        for c in p.caps:
            set_span(p, c, left - 25, right + 25)
        for c in p.caps:
            c.up, c.down = candidate(p, c, "up", body, left), candidate(p, c, "down", body, left)
    choose(pages)
    best: dict = {}
    for p in pages:
        for c in p.caps:
            score = (not c.weak, c.box is not None and c.box.ok, c.box is not None)
            k = (c.kind, c.num)
            if k not in best or score > best[k][0]:
                best[k] = (score, c)
    out = [c for s, c in best.values() if not (c.weak and c.box is None)]
    for c in out:
        if c.box:
            b, pg = c.box, next(p for p in pages if p.n == c.page)
            top, bottom = max(0.0, b.top - PAD), min(pg.H, b.bottom + PAD)
            if c.side != "beside":
                top, bottom = (top, min(bottom, c.top - 0.5)) if c.side == "up" else (max(top, c.bottom + 0.5), bottom)
            c.box = Box(max(0.0, b.x0 - PAD), top, min(pg.W, b.x1 + PAD), bottom)
    return sorted(out, key=lambda c: (c.kind != "table", order(c.num)))
