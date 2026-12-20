"""출력본: 논문 전체를 문장마다 한영으로 담은 인쇄용 HTML 한 장(그림까지 파일 안에 들어 있어 그대로 열고 인쇄한다).

표·그림은 화면과 같은 규칙으로 처음 언급한 문장 바로 아래에 넣는다. 화면(Streamlit)과 상관없는 순수 함수만 둔다.
"""

import base64
import html
from dataclasses import dataclass, field

from src.formulas import to_html
from src.sections import Paper, paper_pages
from src.tables import first_mentions

ENLARGE = 1.2             # 표·그림은 원래 인쇄 크기보다 조금 크게(종이 폭을 넘으면 폭에 맞춤)

CSS = """
@page { size:A4; margin:15mm 15mm 16mm; @bottom-center { content:counter(page) " / " counter(pages); font:8.5pt sans-serif; color:#66727e; } }
:root { color-scheme:light; }
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; }
body { margin:0 auto; max-width:180mm; background:#fff; color:#1f2a35; font:10pt/1.5 Pretendard, "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans KR", sans-serif; }
@media screen { body { padding:24px 16px 48px; } }
h1, h2, h3, .en { font-family:"Source Serif 4", Georgia, "Times New Roman", serif; }
h1 { font-size:18pt; line-height:1.3; margin:0 0 2mm; }
h2 { font-size:14pt; line-height:1.35; margin:8mm 0 3mm; padding-bottom:1.5mm; border-bottom:1px solid #b9c3cd; }
h3 { font-size:11.5pt; line-height:1.4; margin:5mm 0 2mm; }
h1, h2, h3 { break-after:avoid; overflow-wrap:anywhere; }
.meta { color:#5a6672; font-size:8.5pt; margin:0 0 2mm; }
.pair { display:grid; grid-template-columns:8mm minmax(0,1fr); margin:0 0 2.8mm; break-inside:avoid; overflow-wrap:anywhere; }
.no { color:#7a8692; font-size:8pt; line-height:1.9; }
.en { font-size:10.5pt; line-height:1.45; }
.ko { margin-top:.8mm; word-break:keep-all; color:#34404c; }
.para { margin:0 0 4mm 8mm; }
sub, sup { font-size:.72em; line-height:0; }
.eq { display:flex; align-items:center; justify-content:space-between; gap:6mm; margin:0 0 3.4mm 8mm; break-inside:avoid; }
.eq img { max-width:calc(100% - 14mm); height:auto; }
.eq-no { color:#48545f; font-size:9.5pt; }
figure { margin:2mm 0 5mm; break-inside:avoid; text-align:center; }
figcaption { text-align:left; font-size:8.5pt; line-height:1.45; color:#48545f; margin-bottom:1.5mm; overflow-wrap:anywhere; }
figure img { max-width:100%; max-height:215mm; object-fit:contain; }
"""


@dataclass
class Part:
    """함께 번역한 글 하나(초록, 본문 절 하나, 결론 묶음)."""
    sentences: list                                      # src.extract.Sentence
    text: str = ""
    heads: dict[int, list[tuple[int, str]]] = field(default_factory=dict)   # 문장 번호 → [(제목 단계 2|3, 제목)]
    ko: list[str] | None = None                          # 문장마다 짝이 맞은 번역
    paragraph: str | None = None                         # 짝을 맞추지 못해 한 덩어리로 받은 번역
    eqs: dict[int, list[int]] = field(default_factory=dict)                 # 문장 번호 → 바로 뒤에 놓을 줄 수식 번호

    @property
    def translated(self) -> bool:
        return self.ko is not None or self.paragraph is not None


def groups(paper: Paper) -> list[tuple[str, list[tuple[int, int, str]], list[list[int]]]]:
    """읽는 순서대로 (글, [(제목 단계, 글 안의 시작 위치, 제목)], [[줄 수식 위치, 번호]]). 글은 번역할 때 보내는 단위와 같다."""
    out = []
    for page, ids in paper_pages(paper).items():
        for group in ([[i] for i in ids] if page == "본문" else [ids]):
            text, heads, eqs = "", [], []
            for i in group:
                s = paper.sections[i]
                text += "\n\n" if text else ""
                heads.append((2, len(text), s.title))
                heads += [(3, len(text) + at, name) for name, at in zip(s.subheads, s.sub_at) if at >= 0]
                eqs += [[len(text) + at, n] for at, n in s.eq_at]
                text += s.text
            out.append((text, heads, eqs))
    return out


def place_heads(sentences, heads) -> dict[int, list[tuple[int, str]]]:
    """제목마다 바로 다음에 오는 문장 번호를 찾는다."""
    out: dict[int, list[tuple[int, str]]] = {}
    for level, at, name in heads:
        i = next((s.idx for s in sentences if s.end > at), None)
        if i is not None and name:
            out.setdefault(i, []).append((level, name))
    return out


def _esc(s: str) -> str:
    return html.escape(s, quote=True)


def _figure(t) -> str:
    inches = (t.width or 600) / (t.dpi or 220) * ENLARGE
    note = " · 영역을 찾지 못해 쪽 전체를 넣었습니다" if t.whole_page else ""
    caption = t.caption if t.caption.lower().startswith(("tab", "fig")) else f"{t.label}. {t.caption}"
    return (f'<figure><figcaption>{_esc(caption)} (원문 {t.page}쪽{note})</figcaption>'
            f'<img style="width:{inches:.2f}in" alt="{_esc(t.label)}" '
            f'src="data:{t.mime};base64,{base64.b64encode(t.png).decode("ascii")}"></figure>')


def _equation(eq) -> str:
    png, em, label = eq
    number = f'<span class="eq-no">{_esc(label)}</span>' if label else ""
    return (f'<div class="eq"><img style="width:{em * 10.5:.0f}pt" alt="{_esc(f"수식 {label}".strip())}" '
            f'src="data:image/png;base64,{png}">{number}</div>')


def build(title: str, parts: list[Part], floats=(), equations: dict[str, list] | None = None) -> str:
    """인쇄용 HTML. floats: 넣을 표·그림(TableInfo). 논문 전체에서 처음 언급한 자리에 한 번씩만 넣는다."""
    pool = {(t.kind, t.num): t for t in floats if t.png}
    body = []
    for part in parts:
        at: dict[int, list] = {}
        for key, i in first_mentions(part.text, part.sentences).items():
            if key in pool:
                at.setdefault(i, []).append(pool.pop(key))
        for s in part.sentences:
            body += [f"<h{level}>{_esc(name)}</h{level}>" for level, name in part.heads.get(s.idx, [])]
            if s.idx == 0 and not part.translated:
                body.append('<p class="meta">아직 번역하지 않아 영어만 넣었습니다.</p>')
            ko = part.ko[s.idx] if part.ko and s.idx < len(part.ko) else ""
            body.append(f'<div class="pair"><div class="no">{s.idx + 1}</div><div><div class="en" lang="en">{to_html(s.text)}</div>'
                        + (f'<div class="ko">{to_html(ko)}</div>' if ko else "") + "</div></div>")
            body += [_equation(equations[str(n)]) for n in part.eqs.get(s.idx, []) if str(n) in (equations or {})]
            body += [_figure(t) for t in at.get(s.idx, [])]
        if part.ko is None and part.paragraph:
            body.append(f'<p class="meta">문장 짝을 맞추지 못해 번역을 한꺼번에 넣었습니다.</p><p class="ko para">{to_html(part.paragraph)}</p>')
    if pool:
        what = "·".join(w for k, w in (("table", "표"), ("figure", "그림")) if any(key[0] == k for key in pool))
        body.append(f"<h2>본문에서 언급한 문장을 찾지 못한 {what}</h2>")
        body += [_figure(t) for t in pool.values()]
    note = '<p class="meta">한국어는 AI 번역이며 참고용입니다. PaperPath로 만들었습니다.</p>' if any(p.translated for p in parts) else ""
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(title)}</title>'
            f'<style>{CSS}</style></head><body><h1>{_esc(title)}</h1>{note}{"".join(body)}</body></html>')
