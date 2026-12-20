"""논문 PDF의 표·그림을 이미지로 잘라 낸다. 어디를 자를지는 floats.locate가 정한다(캡션 정규식 + 글자·선·이미지 위치).

- 행·열 구조를 정확히 뽑는 것은 AI 논문 표(세로선 없이 가로선만 쓰는 형식)에서 불안정하다(7편 실측).
  그래서 원본 그대로인 이미지를 기본으로 보여 주고, 칸이 깔끔하게 나뉜 표만 '표로 보기'를 함께 준다.
- 캡션은 있는데 영역을 못 찾으면 그 쪽 전체 이미지를 보여 준다(잘못 자르는 것보다 낫다).
- 옆으로 눕힌 쪽(가로로 긴 표)은 쪽 전체를 바로 세워서 보여 준다.
"""

import io
import re
from dataclasses import dataclass, field

from src import floats as FL
from src import patterns as P
from src.pdf_text import MAX_PAGES

RESOLUTION = 220          # 잘라 낸 표 이미지 해상도(dpi). 화면에는 VIEW_DPI 기준 크기로 보여 고해상도 화면에서도 선명하다
FIG_RESOLUTION = 200      # 그림 해상도(dpi): 110이면 막대그래프 숫자가 뭉개졌다
PAGE_RESOLUTION = 130     # 영역을 못 찾아 쪽 전체를 보여 줄 때
VIEW_DPI = 144            # 화면 표시 크기: 인쇄 크기(96dpi 기준)의 1.5배. 이미지 픽셀이 이보다 많아 선명하게 줄여 보인다
MAX_FLOATS = 40           # 표·그림 각각 이만큼까지
TRIM_PAD = 8              # 흰 여백을 잘라 낸 뒤 남기는 테두리(픽셀)
MAX_RANGE = 12            # 'Figures 1-3'처럼 범위로 쓴 번호를 풀 때 최대 개수


@dataclass
class TableInfo:
    num: int | str                              # 3, 부록은 'A1'
    caption: str
    page: int                                   # 1부터
    png: bytes = b""                            # 이미지(표는 PNG, 그림은 JPEG)
    whole_page: bool = False                    # 영역을 못 찾아 쪽 전체를 보여 주는지
    grid: list[list[str]] = field(default_factory=list)   # 칸이 깔끔하게 나뉜 표만
    kind: str = "table"                         # table / figure
    width: int = 0                              # 이미지 픽셀 크기(화면에서 비율 맞추기)
    height: int = 0
    mime: str = "image/png"
    dpi: int = RESOLUTION                       # 이미지를 만든 해상도(화면 표시 크기 계산)

    @property
    def view_width(self) -> int:
        """화면에 보여 줄 기본 너비(px): 인쇄 크기의 1.5배. 이미지는 이보다 픽셀이 많아 줄여 보이므로 흐리지 않다."""
        return round((self.width or 600) * VIEW_DPI / (self.dpi or RESOLUTION))

    @property
    def label(self) -> str:
        return f"{'Table' if self.kind == 'table' else 'Figure'} {self.num}"


def _info(num, caption, pn, img, **kw) -> TableInfo:
    """이미지와 크기를 담는다. 그림은 사진이 섞여 있어 JPEG로 줄인다."""
    buf = io.BytesIO()
    if kw.get("kind") == "figure":
        img.convert("RGB").save(buf, format="JPEG", quality=82, optimize=True)
        mime = "image/jpeg"
    else:
        img.save(buf, format="PNG", optimize=True)
        mime = "image/png"
    return TableInfo(num, caption, pn + 1, buf.getvalue(), width=img.width, height=img.height, mime=mime, **kw)


def _trim(img):
    """둘레의 흰 여백을 잘라 낸다(바탕이 흰색이 아니면 그대로)."""
    ink = img.convert("L").point(lambda v: 255 if v < 246 else 0).getbbox()
    if not ink or ink[2] - ink[0] < 20 or ink[3] - ink[1] < 12:
        return img
    return img.crop((max(0, ink[0] - TRIM_PAD), max(0, ink[1] - TRIM_PAD),
                     min(img.width, ink[2] + TRIM_PAD), min(img.height, ink[3] + TRIM_PAD)))


def _grid(region) -> list[list[str]]:
    """칸이 깔끔하게 나뉘면 행 목록, 아니면 빈 목록(이미지만 보여 준다)."""
    try:
        rows = region.extract_table({"vertical_strategy": "text", "horizontal_strategy": "text"}) or []
    except Exception:
        return []
    rows = [[(c or "").strip() for c in r] for r in rows if any((c or "").strip() for c in r)]
    if len(rows) < 2 or len(rows[0]) < 2:
        return []
    filled = sum(1 for r in rows for c in r if c) / sum(len(r) for r in rows)
    return rows if filled >= 0.6 else []


def _turned(page) -> int:
    """옆으로 눕힌 쪽이면 바로 세울 각도(시계 반대 방향), 아니면 0."""
    side = [c for c in page.chars if not c["upright"] and c["text"].strip()]
    if len(side) < 200 or len(side) < 0.6 * len(page.chars):
        return 0
    up = sum(c["matrix"][1] > 0 for c in side)
    return -90 if up > len(side) / 2 else 90


def _turned_captions(page, pn: int, angle: int) -> list[FL.Caption]:
    """눕힌 쪽의 캡션(영역 없이 쪽 전체로 보여 준다): 눕힌 글자를 줄로 모아 정규식으로 찾는다."""
    rows: dict[int, list] = {}
    for c in page.chars:
        if not c["upright"]:
            rows.setdefault(round(c["x1" if angle < 0 else "x0"] / 3), []).append(c)
    out = []
    for row in rows.values():
        row.sort(key=lambda c: -c["top"] if angle < 0 else c["top"])
        text, last = "", None
        for c in row:
            gap = 0 if last is None else (last["top"] - c["bottom"] if angle < 0 else c["top"] - last["bottom"])
            text += (" " if gap > 0.15 * c["size"] and not text.endswith(" ") else "") + c["text"]
            last = c
        text = " ".join(text.split())
        m = P.FLOAT_CAPTION.match(text)
        if m and m["sep"]:
            out.append(FL.Caption(0, 0, 0, 0, "table" if m["kind"][0] in "Tt" else "figure", FL.number(m["num"]), text, pn))
    return out


def find_floats(data: bytes, on_page=None) -> tuple[list[TableInfo], list[TableInfo]]:
    """PDF의 (표 목록, 그림 목록). 쪽을 한 번만 읽어 둘을 함께 찾는다(쪽 읽기가 가장 오래 걸린다)."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages, turned = [], {}
        total = min(len(pdf.pages), MAX_PAGES)
        sideways: list[FL.Caption] = []
        for n, page in enumerate(pdf.pages[:MAX_PAGES]):
            if on_page:                    # 진행 표시용
                on_page(n + 1, total)
            angle = _turned(page)
            if angle:
                turned[n] = angle
                sideways += _turned_captions(page, n, angle)
            pages.append(FL.Page(n, float(page.width), float(page.height), FL.segments(page), FL.arts(page)))
            has_table = any(P.FLOAT_CAPTION.match(g.text) and g.text[0] in "Tt" for g in pages[-1].segs)
            chars = page.chars if has_table else []
            page.flush_cache()
            if chars:                      # '표로 보기'는 글자만 있으면 된다: 그림이 많은 쪽을 다시 읽지 않게 글자만 남긴다
                page._objects = {"char": chars}
        caps = FL.locate(pages)
        have = {(c.kind, c.num) for c in caps if c.box}
        caps = [c for c in caps if c.box or (c.kind, c.num) not in {(s.kind, s.num) for s in sideways}]
        for c in sideways:
            if (c.kind, c.num) not in have:
                have.add((c.kind, c.num))
                caps.append(c)
        out: dict[str, list[TableInfo]] = {"table": [], "figure": []}
        shots: dict[tuple[int, int], object] = {}                  # 같은 쪽은 한 번만 그린다

        def shot(pn: int, dpi: int):
            if (pn, dpi) not in shots:
                shots.clear()
                shots[pn, dpi] = pdf.pages[pn].to_image(resolution=dpi).original
            return shots[pn, dpi]

        for c in sorted(caps, key=lambda c: (c.page, c.kind)):
            page = pdf.pages[c.page]
            if c.box:
                dpi = RESOLUTION if c.kind == "table" else FIG_RESOLUTION
                img, k, b = shot(c.page, dpi), dpi / 72, c.box
                crop = img.crop((int(b.x0 * k), int(b.top * k), int(b.x1 * k) + 1, int(b.bottom * k) + 1))
                grid = []
                if c.kind == "table":
                    ox, oy = page.bbox[0], page.bbox[1]
                    grid = _grid(page.crop((b.x0 + ox, b.top + oy, b.x1 + ox, b.bottom + oy), strict=False))
                out[c.kind].append(_info(c.num, c.text, c.page, _trim(crop), kind=c.kind, dpi=dpi, grid=grid))
            else:
                img = shot(c.page, PAGE_RESOLUTION)
                if c.page in turned:
                    img = img.rotate(turned[c.page], expand=True)
                out[c.kind].append(_info(c.num, c.text, c.page, img, kind=c.kind, dpi=PAGE_RESOLUTION, whole_page=True))
    return tuple(sorted(out[k], key=lambda t: FL.order(t.num))[:MAX_FLOATS] for k in ("table", "figure"))   # type: ignore[return-value]


def find_tables(data: bytes, on_page=None) -> list[TableInfo]:
    return find_floats(data, on_page)[0]


def find_figures(data: bytes, on_page=None) -> list[TableInfo]:
    return find_floats(data, on_page)[1]


def mention_nums(phrase: str) -> list[int | str]:
    """'Tables 2 and 4' → [2, 4], 'Figures 1–3' → [1, 2, 3], 'TABLE IV' → [4], 'Table A.1' → ['A1']."""
    out: list[int | str] = []
    span = False
    for m in P.MENTION_TOKEN.finditer(phrase[re.match(r"[A-Za-z]*\.?\s*", phrase).end():]):   # type: ignore[union-attr]
        if m["to"]:
            span = True
            continue
        n = FL.number(m["num"])
        if span and out and isinstance(n, int) and isinstance(out[-1], int) and 0 < n - out[-1] <= MAX_RANGE:
            out += range(out[-1] + 1, n)
        span = False
        if n not in out:
            out.append(n)
    return out


def mentioned(text: str, pattern: re.Pattern = P.TABLE_MENTION) -> list[int | str]:
    """글에서 언급한 번호(처음 나온 순서): ``Table 3``, ``Tables 2 and 4``, ``Tab. 5``. 그림은 FIGURE_MENTION."""
    return list(dict.fromkeys(n for m in pattern.finditer(text) for n in mention_nums(m.group(0))))


def mention_keys(phrase: str) -> list[tuple[str, int | str]]:
    """표시된 말이 가리키는 표·그림: 'Figures 1 and 4' → [('figure', 1), ('figure', 4)]."""
    return [(kind, n) for kind, pat in (("table", P.TABLE_MENTION), ("figure", P.FIGURE_MENTION)) for n in mentioned(phrase, pat)]


def first_mentions(text: str, sentences) -> dict[tuple[str, int | str], int]:
    """(table|figure, 번호) → 처음 언급한 문장 번호. 표·그림을 그 문장 바로 아래에 끼우는 자리."""
    out: dict[tuple[str, int | str], int] = {}
    for kind, pat in (("table", P.TABLE_MENTION), ("figure", P.FIGURE_MENTION)):
        for m in pat.finditer(text):
            idx = next((s.idx for s in sentences if s.start <= m.start() < s.end), None)
            if idx is None:
                continue
            for n in mention_nums(m.group(0)):
                out.setdefault((kind, n), idx)
    return out
