"""PDF 속 수식 되살리기.

- 문장 속 수식: 글자를 '글자 상자의 아랫변'이 아니라 **기준선**(글자가 놓인 선)으로 묶는다. 기호(∈, ×, ℱ)와 첨자는 상자의
  아랫변이 본문과 달라 옆줄로 새어 나가 버려지곤 했다(``2.8 × 10⁴`` → ``2.8 × 10``). 첨자는 바로 왼쪽 글자에
  ``x_{i}``·``10^{4}`` 모양으로 붙이고, 화면에서는 sub·sup 태그로 그린다(``to_html``).
- 따로 한 줄을 차지하는 수식: 분수·합 기호가 위아래로 쌓여 글자로 펼치면 다시 깨지므로, 그 자리를 그림으로 잘라 낸다.
AI는 쓰지 않는다.
"""

import base64
import html
import io
import re
import unicodedata
from dataclasses import dataclass
from statistics import median

from src import patterns as P

EQ_MARK = "\x1a"          # 줄 수식 자리 표시: EQ_MARK + 번호 + EQ_MARK 한 줄(src/sections.py가 문장 사이 위치로 바꾼다)
EQ_LINE = re.compile(EQ_MARK + r"(\d+)" + EQ_MARK)
EQ_DPI = 220
MAX_EQUATIONS = 120       # 한 논문에서 그림으로 만들 수식 수

BASE_TOL = 1.0            # 같은 줄로 볼 기준선 차이(pt). 첨자는 1.5pt 이상 어긋난다
SMALLER = 1.12            # 첨자는 본문 글자보다 이만큼 이상 작다
ATTACH_GAP = 1.8          # 첨자가 앞 글자 끝에서 떨어질 수 있는 거리(pt)
SEG_GAP = 9.0             # 이보다 넓은 빈칸은 다른 단·칸으로 본다(낱말 사이는 보통 2~5pt)
ACCENTS = {"˜": "\u0303", "~": "\u0303", "ˆ": "\u0302", "^": "\u0302", "¯": "\u0304", "˙": "\u0307", "¨": "\u0308", "´": "\u0301", "`": "\u0300"}
INNER_ACCENT = re.compile(r"([A-Za-z])([ˆ˜¯˙])")
BIG = set("√∑∏∫⋃⋂∮")       # 기준선이 글자 위쪽에 있는 큰 기호: 아래 줄에 속한다
TEX_CID = [("CMSY", "(cid:48)", "′")] + [("CMEX", f"(cid:{n})", s) for n, s in ((80, "∑"), (88, "∑"), (81, "∏"), (89, "∏"), (82, "∫"), (90, "∫"))]
NOTE_WORD = re.compile(r"(?:[A-Za-z]{3,}|[.,;:”\"'])[.,;:)\]”\"']*$")     # 뒤에 붙은 작은 숫자가 각주·인용 번호인 낱말
NOTE_NUM = re.compile(r"[\d,\-–∗*†‡§¶\s]+")
MATH_FONT = re.compile(r"CMMI|CMSY|CMEX|CMBSY|CMMIB|MSBM|MSAM|Math|MTMI|MTSY|MTEX|MTEXTRA|Symbol|tx(?:sy|mi|ex)|NewTXMI|EUFM|EUSM|rsfs|STIX", re.I)


def _is_math(w: dict) -> bool:
    return any(MATH_FONT.search(c.get("fontname", "")) or 0x1D400 <= ord(c["text"][:1] or " ") <= 0x1D7FF for c in w["chars"])


def baseline(w: dict) -> float | None:
    """낱말 첫 글자의 기준선(아래로 갈수록 커지게 부호를 뒤집음)."""
    c = (w.get("chars") or [{}])[0]
    return -c["matrix"][5] if c.get("matrix") else None


def _join_words(ws: list[dict]) -> str:
    out = ""
    for i, w in enumerate(ws):
        out += (" " if i and w["x0"] - ws[i - 1]["x1"] > 0.8 else "") + _render(w)
    return out


def _wrap(ch: str, parts: list[dict]) -> str:
    inner = _join_words(sorted(parts, key=lambda w: w["x0"]))
    return f"{ch}{{{inner}}}" if inner else ""


def _render(w: dict) -> str:
    return w["text"] + _wrap("_", w.get("_sub", [])) + _wrap("^", w.get("_sup", []))


def _accents(words: list[dict]) -> list[dict]:
    """따로 떨어진 악센트(ˆ, ˜)를 바로 아래 글자에 얹는다: ``ˆ`` + ``y`` → ``ŷ``. 얹을 글자가 없으면 뺀다."""
    for w in words:                        # 같은 낱말 안에 풀려 있는 악센트: 'sˆ' → 'ŝ'
        w["text"] = INNER_ACCENT.sub(lambda m: unicodedata.normalize("NFC", m.group(1) + ACCENTS[m.group(2)]), w["text"])
    marks = [w for w in words if w["text"] in ACCENTS and w["text"] not in "~^"]
    if not marks:
        return words
    rest = [w for w in words if not any(w is m for m in marks)]
    for m in marks:
        mid, best = (m["x0"] + m["x1"]) / 2, None
        for w in rest:
            if not (w["x0"] - 3 <= mid <= w["x1"] + 3 and -3 <= w["_b"] - m["_b"] <= 9) or len(w["text"]) != len(w["chars"]):
                continue
            for i, c in enumerate(w["chars"]):
                off = abs((c["x0"] + c["x1"]) / 2 - mid) + abs(w["_b"] - m["_b"]) / 4
                if c["text"].isalpha() and off < 3.5 and (best is None or off < best[0]):
                    best = (off, w, i)
        if best:
            best[1].setdefault("_acc", []).append((best[2], ACCENTS[m["text"]]))
    for w in rest:
        for i, a in sorted(w.pop("_acc", []), reverse=True):
            w["text"] = unicodedata.normalize("NFC", w["text"][:i + 1] + a + w["text"][i + 1:])
    return rest


def _attach(rows: list[list[dict]]) -> None:
    """작은 글자 줄부터, 바로 왼쪽의 더 큰 글자에 첨자로 붙인다(첨자의 첨자도 안쪽부터 차례로)."""
    for r in sorted(rows, key=lambda r: median(w["size"] for w in r)):
        r.sort(key=lambda w: w["x0"])
        runs: list[list[dict]] = []
        for w in r:                        # 붙어 있는 작은 글자들은 한 덩어리로
            if runs and w["x0"] - runs[-1][-1]["x1"] <= 2.2 and abs(w["size"] - runs[-1][0]["size"]) < 0.6:
                runs[-1].append(w)
            else:
                runs.append([w])
        for run in sorted(runs, key=lambda run: run[0]["size"]):      # 첨자의 첨자(x_{T_{x}})부터
            w, best = run[0], None
            for q in rows:
                if not q or not -6 <= q[0]["_b"] - w["_b"] <= 9:
                    continue
                for v in q:
                    d = v["_b"] - w["_b"]     # 양수면 위첨자
                    if (v["size"] < w["size"] * SMALLER or abs(d) < 0.4 or v["text"] in BIG
                            or not -0.35 * v["size"] <= d <= 0.62 * v["size"]):
                        continue
                    gap = min((w["x0"] - v[k] for k in ("_end", "x1")), key=abs)
                    if -2.5 <= gap <= (3.2 if _is_math(v) else ATTACH_GAP) and (best is None or (abs(gap) + abs(d) / 4) < best[0]):
                        best = (abs(gap) + abs(d) / 4, v, d)
            if not best:
                continue
            _, v, d = best
            for x in run:
                r[:] = [y for y in r if y is not x]
            if d > 0 and (NOTE_WORD.search(v["text"]) or v["text"].endswith(")") and not _is_math(v)) and NOTE_NUM.fullmatch(_join_words(run)):
                continue                   # 각주·인용 번호는 지금처럼 본문에서 뺀다
            v.setdefault("_sup" if d > 0 else "_sub", []).extend(run)
            v["x1"] = max(v["x1"], run[-1]["x1"])


def _place(rows: list[list[dict]]) -> None:
    """남은 조각을 제 줄에 끼운다: 루트·합 기호는 바로 아래 줄에, 위아래로 놓인 작은 조각 둘은 문장 속 분수로."""
    main = [r for r in rows if sum(len(w["text"]) for w in r) >= 25]
    for r in rows:
        for w in [w for w in r if w["text"] in BIG]:
            q = min((q for q in rows if q and q is not r and 0 < q[0]["_b"] - w["_b"] <= 13
                     and any(abs(v["x0"] - w["x1"]) <= 3 for v in q)), key=lambda q: q[0]["_b"] - w["_b"], default=None)
            if q is not None:
                r[:] = [y for y in r if y is not w]
                w["_b"] = q[0]["_b"]
                q.append(w)
                q.sort(key=lambda v: v["x0"])
    small = [r for r in rows if r and not any(r is m for m in main) and sum(len(w["text"]) for w in r) <= 40]
    for q in main:
        size = median(w["size"] for w in q)
        for up in small:
            for u in [w for w in up if 1.5 <= q[0]["_b"] - w["_b"] <= 0.8 * size and w["size"] < size * 0.95]:
                low = next(((r, v) for r in small if r is not up for v in r if 1.5 <= v["_b"] - q[0]["_b"] <= 0.8 * size
                            and min(u["x1"], v["x1"]) - max(u["x0"], v["x0"]) > 0), None)
                if low is None:
                    continue
                r, v = low
                x0, x1 = min(u["x0"], v["x0"]), max(u["x1"], v["x1"])
                if any(min(w["x1"], x1) - max(w["x0"], x0) > 1 for w in q) or not any(0 <= x0 - w["x1"] <= 9 or 0 <= w["x0"] - x1 <= 9 for w in q):
                    continue               # 그 자리에 본문 글자가 있거나 바로 옆에 글자가 없으면 문장 속 분수가 아니다
                denom = [w for w in r if w["x0"] < x1 + 1 and w["x1"] > x0 - 6]
                q.append({**u, "text": f"{_render(u)}/{_join_words(denom)}", "x0": x0, "x1": max(x1, denom[-1]["x1"]),
                          "size": size, "_b": q[0]["_b"], "_sub": [], "_sup": []})
                q.sort(key=lambda w: w["x0"])
                up[:] = [w for w in up if w is not u]
                r[:] = [w for w in r if not any(w is y for y in denom)]


def _fill(rows: list[list[dict]]) -> None:
    """기준선이 1~3pt 어긋난 낱말(글 속 작은 이름표 ``WIMP``·``Desktop``)을, 빈칸이 있는 바로 그 본문 줄에 넣는다."""
    rows = [r for r in rows if r]

    mid = (min(r[0]["x0"] for r in rows) + max(r[-1]["x1"] for r in rows)) / 2 if rows else 0

    def weight(b: float, side: bool) -> int:       # 같은 단에서 이 높이에 놓인 본문의 양
        return sum(len(v["text"]) for q in rows if abs(q[0]["_b"] - b) <= 0.3 and (q[0]["x0"] > mid) == side for v in q)

    moves = []
    for r in rows:
        if sum(len(w["text"]) for w in r) > 40:
            continue
        x = r[0]["x0"] > mid
        close = [q for q in rows if q is not r and abs(q[0]["_b"] - r[0]["_b"]) <= 3 and (q[0]["x0"] > mid) == x]
        if not close:
            continue
        main = max((q[0]["_b"] for q in close), key=lambda b: weight(b, x))
        if abs(main - r[0]["_b"]) <= 0.3 or weight(main, x) < max(20, weight(r[0]["_b"], x) + 1):
            continue
        line = [v for q in close for v in q]
        a, b = r[0], r[-1]
        touches = any(0 <= a["x0"] - v["x1"] <= 7 or 0 <= v["x0"] - b["x1"] <= 7 for v in line)
        if touches and not any(min(v["x1"], b["x1"]) - max(v["x0"], a["x0"]) > 0.5 for v in line):
            moves.append((r, main))
    for r, main in moves:
        for w in r:
            w["_b"] = main


def _tex_symbols(w: dict) -> dict:
    """글자 정보가 없어 '(cid:48)'로 나온 TeX 기호 글꼴의 프라임·합·곱·적분 기호를 되살린다."""
    if "(cid:" not in w["text"]:
        return w
    chars = [{**c, "text": next((s for font, code, s in TEX_CID if code == c["text"] and font in c.get("fontname", "")), c["text"])}
             for c in w["chars"]]
    return {**w, "chars": chars, "text": "".join(c["text"] for c in chars)}


def _split_root(w: dict) -> list[dict]:
    """루트 기호와 분자가 한 낱말로 잡힌 것('√1')을 나눈다."""
    if not (w["text"].startswith("√") and len(w["chars"]) == len(w["text"]) > 1):
        return [w]
    a, b = w["chars"][:1], w["chars"][1:]
    return [{**w, "text": "√", "chars": a, "x1": a[0]["x1"]},
            {**w, "text": w["text"][1:], "chars": b, "x0": b[0]["x0"]}]


def _by_baseline(words: list[dict]) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["_b"], w["x0"])):
        if rows and w["_b"] - rows[-1][0]["_b"] <= BASE_TOL:
            rows[-1].append(w)
        else:
            rows.append([w])
    return rows


def group_rows(words: list[dict]) -> list[list[dict]] | None:
    """낱말들을 기준선으로 줄마다 묶는다(위에서 아래로). 기준선을 모르는 낱말이 있으면 None."""
    if any(baseline(w) is None for w in words):
        return None
    words = [_tex_symbols(w) for w in words]
    words = [{**w, "_b": baseline(w), "_end": w["x1"]} for word in words for w in _split_root(word)]
    words = _accents(words)
    segs: list[list[dict]] = []
    for r in _by_baseline(words):          # 옆 단의 줄과 높이가 같을 수 있어, 넓은 빈칸에서 나눈 조각으로 다룬다
        r.sort(key=lambda w: w["x0"])
        for i, w in enumerate(r):
            if i and w["x0"] - r[i - 1]["x1"] <= SEG_GAP:
                segs[-1].append(w)
            else:
                segs.append([w])
    _attach(segs)
    _place(segs)
    _fill(segs)
    out = _by_baseline([w for r in segs for w in r])
    for r in out:
        r.sort(key=lambda w: w["x0"])
        for w in r:
            w["text"] = _render(w)
    return out


# ---------------------------------------------------------------- 따로 한 줄을 차지하는 수식

@dataclass
class Equation:
    id: int
    page: int                                   # 1부터
    png: bytes                                  # 투명 바탕에 검은 글자(화면에서 글자색을 입힌다)
    em: float                                   # 본문 글자 크기를 1로 본 너비
    label: str = ""                             # 수식 번호 '(1)'


RELATION = re.compile(r"[=≈≤≥∼≃∝∈≜]")
EQ_NUMBER = re.compile(r"\(([A-Z]?\.?\d{1,3}(?:\.\d{1,2})?[a-z]?)\)")
PROSE = re.compile(r"[a-z]{3,}")
NOT_PROSE = {"log", "exp", "max", "min", "softmax", "where", "for", "and", "otherwise", "with", "sin", "cos", "tanh", "argmax",
             "argmin", "arg", "lim", "sup", "inf", "det", "such", "that", "sigmoid", "relu", "concat"}


def _prose(ws: list[dict]) -> int:
    """수식이 아닌 보통 낱말 수. '이름(' 꼴(softmax(, Attention()은 함수 이름으로 본다."""
    n = 0
    for w, nxt in zip(ws, ws[1:] + [None]):
        t = "".join(c["text"] for c in w["chars"])
        word = t.strip(".,;:()[]{}").lower()
        func = "(" in t or (nxt is not None and nxt["text"].startswith("(") and nxt["x0"] - w["x1"] < 2)
        n += bool(PROSE.fullmatch(word)) and word not in NOT_PROSE and not func and not _is_math(w)
    return n


def _number_at(ws: list[dict]) -> dict | None:
    """줄 오른쪽 끝에 떨어져 있는 수식 번호 '(3)'."""
    if len(ws) >= 2 and EQ_NUMBER.fullmatch(ws[-1]["text"]) and ws[-1]["x0"] - ws[-2]["x1"] >= 9:
        return ws[-1]
    return None


def find_rows(rows: list[tuple], body: float) -> list[tuple[int, int]]:
    """줄 수식이 차지한 줄 범위 [(시작, 끝)]. rows는 읽는 순서의 줄(pdf_text._line, 마지막 칸이 낱말들)."""
    def ws(i):
        return rows[i][8]

    lefts: dict[bool, list[float]] = {}
    mid = max((w["x1"] for r in rows for w in r[8]), default=0) / 2
    for r in rows:
        if len(r[2].split()) >= 6 and abs(r[1] - body) < 0.8:
            lefts.setdefault(r[5] > mid - 12, []).append(r[5])
    left = {side: median(xs) for side, xs in lefts.items()}

    def seed(i: int) -> bool:
        row = ws(i)
        math = [w for w in row if _is_math(w)]
        if (median(w["size"] for w in row) < body - 1.6 or not RELATION.search(rows[i][2])
                or sum(ch.isalnum() for ch in rows[i][2]) < 3):
            return False
        prose, number = _prose(row), _number_at(row)
        edge = left.get(rows[i][5] > mid - 12)
        sentence = prose >= 2 and edge is not None and rows[i][5] < edge + 7       # 문장이 이어진 줄 끝에 놓인 수식은 글로 둔다
        if number is not None and prose <= 3 and prose * 2 <= len(row) and not sentence:
            return True
        return bool(math) and prose == 0 and len(row) >= 2 and edge is not None and rows[i][5] >= edge + 7

    def near(i: int, j: int) -> bool:
        return 0 <= rows[j][0] - rows[i][0] <= 2.3 * body

    def piece(i: int) -> bool:
        """수식에 딸린 줄(분자·분모·합의 범위): 보통 낱말이 거의 없고 짧다."""
        row = ws(i)
        size = sum(len(w["chars"]) for w in row)
        plain = all(re.fullmatch(r"[A-Za-z]{2,}[.,:]?", w["text"]) for w in row)      # 'and', 'where'는 수식 사이의 글
        return _prose(row) == 0 and size <= 70 and not plain and (any(_is_math(w) for w in row) or size <= 12)

    out: list[tuple[int, int]] = []
    i = 0
    while i < len(rows):
        if not seed(i):
            i += 1
            continue
        a = b = i
        floor = out[-1][1] + 1 if out else 0
        while a - 1 >= floor and near(a - 1, a) and rows[a][0] - rows[a - 1][0] <= 1.5 * body and piece(a - 1):
            a -= 1
        while b + 1 < len(rows) and near(b, b + 1) and (seed(b + 1) or (piece(b + 1) and rows[b + 1][0] - rows[b][0] <= 1.7 * body)):
            b += 1
        if out and out[-1][1] == a - 1 and near(a - 1, a):
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
        i = b + 1
    return out


def _drop_edges(ink, small: int):
    """위아래 가장자리에 걸린 낮은 띠(윗줄의 꼬리 'g', 아랫줄의 머리)를 지운다. 수식과는 빈 줄로 떨어져 있다."""
    w, h = ink.size
    filled = [ink.crop((0, y, w, y + 1)).getbbox() is not None for y in range(h)]
    for order in (range(h), range(h - 1, -1, -1)):
        band = 0
        for y in order:
            if not filled[y]:
                break
            band += 1
        if 0 < band < small and band < h:
            ys = list(order)[:band]
            ink.paste(0, (0, min(ys), w, max(ys) + 1))
    return ink


def crop(page_image, scale: float, page, rows: list[tuple], a: int, b: int, body: float, eq_id: int, pn: int) -> Equation | None:
    """a~b째 줄의 수식을 쪽 그림에서 잘라 여백을 떼고, 바탕이 투명한 작은 그림으로 만든다."""
    from PIL import Image, ImageChops

    cluster = [w for r in rows[a:b + 1] for w in r[8]]
    for r in rows[a:b + 1]:                      # 글 옆 그림의 글자('⊕')가 같은 높이에 걸린 것은 뺀다
        for k in range(1, len(r[8])):
            tail = r[8][k:]
            if (tail[0]["x0"] - r[8][k - 1]["x1"] > 60 and _number_at(r[8]) is None
                    and not any(RELATION.search(w["text"]) for w in tail)):
                cluster = [w for w in cluster if not any(w is t for t in tail)]
                break
    x0, x1 = min(w["x0"] for w in cluster), max(w["x1"] for w in cluster)
    size = body
    lines = [r[0] for r in rows[a:b + 1]]
    off = median(w["bottom"] - w["_b"] for r in rows for w in r[8])      # 기준선 → 쪽 위에서 잰 좌표
    top, bottom = min(lines) + off - 2.4 * size, max(lines) + off + 1.7 * size
    others = [r for i, r in enumerate(rows) if not a <= i <= b and r[8][0]["x0"] < x1 - 10 and r[8][-1]["x1"] > x0 + 10
              and (_prose(r[8]) or RELATION.search(r[2]))]       # 위아래 글줄까지만 자른다(그림 속 글자는 세지 않음)
    above = [r[0] for r in others if r[0] < min(lines)]
    below = [r[0] for r in others if r[0] > max(lines)]
    if above:
        top = max(top, max(above) + off + 0.12 * size)
    if below:
        bottom = min(bottom, min(below) + off - 0.98 * size)
    numbers = [n for n in (_number_at(r[8]) for r in rows[a:b + 1]) if n is not None]
    label = ""
    if len(numbers) == 1:                        # 번호가 하나면 그림에서 빼고 글자로 둔다(그림이 쓸데없이 넓어지지 않게)
        label = numbers[0]["text"]
        rest = [w for w in cluster if w is not numbers[0]]
        x1 = max(w["x1"] for w in rest)
    box = (max(0, x0 - 8), max(0, top), min(float(page.width), x1 + (8 if not label else min(8, numbers[0]["x0"] - x1 - 1))),
           min(float(page.height), bottom))
    if box[2] - box[0] < 8 or box[3] - box[1] < 4:
        return None
    im = page_image.crop(tuple(round(v * scale) for v in box)).convert("L")
    ink = ImageChops.invert(im).point(lambda v: 0 if v < 28 else v)
    ink = _drop_edges(ink, round(0.8 * body * scale))
    bounds = ink.getbbox()
    if not bounds:
        return None
    ink = ink.crop(bounds).point(lambda v: min(255, round(v / 17) * 17))      # 16단계면 충분하고 파일이 작다
    out = Image.new("LA", ink.size, 0)
    out.putalpha(ink)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return Equation(eq_id, pn + 1, buf.getvalue(), round(ink.width / scale / body, 2), label)


# ---------------------------------------------------------------- 화면 표시·저장

MAX_SAVED = 150_000       # 저장 문서 하나에 담는 수식 그림의 최대 크기(base64 글자 수). 시험 논문은 최대 3만 자쯤


def to_dict(equations: list[Equation], used: set[int]) -> dict[str, list]:
    """본문에 놓인 수식만 {번호: [그림(base64), 너비(em), 수식 번호]}로. 화면 상태와 저장 문서가 같은 모양을 쓴다."""
    return {str(e.id): [base64.b64encode(e.png).decode("ascii"), e.em, e.label] for e in equations if e.id in used}


def saved_dict(eqs: dict[str, list]) -> dict[str, list]:
    """저장 문서에 담을 수식 그림. 너무 크면 담지 않는다(PDF를 다시 넣으면 보인다)."""
    return eqs if sum(len(v[0]) for v in eqs.values()) <= MAX_SAVED else {}


def after_sentence(sentences, marks) -> dict[int, list[int]]:
    """수식 위치 [[글 안의 위치, 번호]] → {바로 앞 문장 번호: [수식 번호]}. 글 맨 앞의 수식은 첫 문장 뒤에 둔다."""
    out: dict[int, list[int]] = {}
    for at, n in marks:
        i = max((s.idx for s in sentences if s.start < at), default=0)
        out.setdefault(i, []).append(n)
    return out

def to_html(text: str) -> str:
    """글자를 HTML로: 특수 문자를 바꾸고 ``_{…}``·``^{…}``를 아래·위 첨자로 그린다."""
    def tag(m) -> str:
        name = "sub" if m.group(1) == "_" else "sup"
        return f"<{name}>{P.SCRIPT.sub(tag, m.group(2))}</{name}>"
    return P.SCRIPT.sub(tag, html.escape(text, quote=True))


def to_plain(text: str) -> str:
    """첨자 표시를 뺀 글자(툴팁처럼 태그를 쓸 수 없는 곳)."""
    return P.SCRIPT.sub(lambda m: to_plain(m.group(2)), text)
