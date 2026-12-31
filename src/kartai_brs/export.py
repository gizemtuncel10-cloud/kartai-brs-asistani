"""BRS çıktısı: başlıklar ve maddeler Excel'e (şablonun 17 sütunu) ve Word'e yazılır.

İki dosya aynı satır listesinden üretilir; madde numaraları aynıdır. Dayanağı olmayan sütun ve bölüm TBD kalır.
Var olan dosyanın üzerine yazılmaz.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from pathlib import Path

from .outline import Section
from .requirements import APPROVED, PENDING, REJECTED, Requirement

COLUMNS = ["ReqID", "Text", "ExportType", "Feature", "Source", "Safety", "HwSwCommon", "VerMethodLevel", "AccTestCriteria",
           "Rationale", "Status", "Priority", "RiskLvl", "Risk", "KeyParam", "Notes", "Links"]
TBD = "TBD"
MATRIX_SECTION, ARCHITECTURE_SECTION = "10", "3.1"
REFERENCE_SECTIONS = ("1.3.1", "1.3.3")
_WIDTHS = {"ReqID": 11, "Text": 80, "ExportType": 13, "Status": 11, "Notes": 50, "VerMethodLevel": 16, "AccTestCriteria": 16}
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

_T = {
    "title": ("Board Requirements Specification", "Kart Gereksinim Dokümanı"),
    "contents": ("Contents", "İçindekiler"),
    "contents_hint": ("Right-click and choose Update Field for page numbers.",
                      "Sayfa numaraları için sağ tıklayıp Alanı Güncelleştir'i seçin."),
    "waiting": ("Draft: {n} of {total} requirements are not approved yet; they are marked (Draft).",
                "Taslak: {total} gereksinimin {n} tanesi henüz onaylanmadı; bunlar (Taslak) olarak işaretlidir."),
    "draft": ("(Draft)", "(Taslak)"),
    "figure": ("The main blocks, the connectors and the interfaces between them are shown in the figure \"{cap}\". Red arrows are "
               "power entering, leaving or converted on the board. The other lines are signals; a line without an arrow has no stated direction.",
               "Ana bloklar, konnektörler ve aralarındaki arayüzler \"{cap}\" şeklinde gösterilmiştir. Kırmızı oklar karta giren, "
               "karttan çıkan ya da kartta dönüştürülen beslemedir. Öbür çizgiler sinyallerdir; oksuz çizginin yönü belirtilmemiştir."),
    "figure_cap": ("{board} Block Diagram", "{board} Blok Şeması"),
    "refs": ("The documents referenced in the requirements are listed in the table \"{cap}\".",
             "Gereksinimlerde anılan dokümanlar \"{cap}\" tablosunda listelenir."),
    "refs_head": (["Document", "Title / Revision", "Referenced in"], ["Doküman", "Başlık / Revizyon", "Anıldığı madde"]),
    "matrix": ("The verification method and the acceptance test criteria of each requirement are listed in the table \"{cap}\".",
               "Her gereksinimin doğrulama yöntemi ve kabul testi ölçütü \"{cap}\" tablosunda listelenir."),
    "matrix_cap": ("Verification and Acceptance Test Criteria", "Doğrulama ve Kabul Testi Ölçütleri"),
    "matrix_head": (["Requirement", "Section", "Verification Method", "Acceptance Test Criteria"],
                    ["Gereksinim", "Bölüm", "Doğrulama Yöntemi", "Kabul Testi Ölçütü"]),
}


def _t(key: str, lang: str):
    return _T[key][1 if lang == "tr" else 0]


def clean(text) -> str:
    """Excel ve Word dosyasını bozan denetim karakterlerini atar."""
    return _CONTROL.sub("", str(text))


@dataclass
class Figure:
    png: bytes
    width: float                     # çizim birimi; yalnız en boy oranı ve yön seçimi için
    height: float


@dataclass
class Item:
    """Belgedeki bir satır: başlık, madde ya da bilgi metni."""
    kind: str                        # Heading | Requirement | Information
    text: str
    level: int = 0
    req_id: str = ""
    caption: str = ""
    table: list[list[str]] = field(default_factory=list)
    notes: str = ""
    status: str = ""
    figure: Figure | None = None


@dataclass
class Document:
    board: str
    lang: str
    items: list[Item]
    unplaced: list[Requirement]      # başlığı artık belgede olmayan maddeler: yazılmaz, kullanıcıya bildirilir

    @property
    def requirements(self) -> list[Item]:
        return [i for i in self.items if i.kind == "Requirement"]


def _included(outline: list[Section]) -> list[Section]:
    return [s for s in outline if s.include]


def unplaced(outline: list[Section], requirements: list[Requirement]) -> list[Requirement]:
    titles = {s.title for s in _included(outline)}
    return [r for r in requirements if r.status != REJECTED and r.section not in titles]


_STANDARD = re.compile(r"MIL-(?:STD|HDBK|DTL|PRF)-\d+\w*|IEEE \d+(?:\.\d+)*\w*|ARINC[- ]\d+|USB \d\.\d|(?:ISO|IEC)[ -]\d+(?:-\d+)*|SMPTE ST \d+")


def _references(requirements: list[Requirement], numbers: dict[int, str], military: bool) -> list[list[str]]:
    """Maddelerde açıkça anılan standartlar; başlık ve revizyon kullanıcıdan (TBD)."""
    found: dict[str, list[str]] = {}
    for r in requirements:
        if r.status == REJECTED or id(r) not in numbers:
            continue
        for name in dict.fromkeys(_STANDARD.findall(r.text)):
            if name.startswith("MIL-") == military:
                found.setdefault(name, []).append(numbers[id(r)])
    return [[name, TBD, ", ".join(ids[:6]) + (f" (+{len(ids) - 6})" if len(ids) > 6 else "")] for name, ids in sorted(found.items())]


def _notes(r: Requirement) -> str:
    parts = [r.basis, f"Kural: Excel {r.rule[1:]}. satır" if r.rule else "",
             f"Kontrol: {r.flag}" if r.flag and r.status == PENDING else ""]
    return "\n".join(p for p in parts if p)


def build_document(board: str, outline: list[Section], requirements: list[Requirement], lang: str = "en",
                   figure: Figure | None = None) -> Document:
    items: list[Item] = []
    matrix: list[list[str]] = []
    numbers: dict[int, str] = {}                   # çıkarılan madde de numara tüketir: kalanların numarası kaymaz
    for section in _included(outline):
        for r in requirements:
            if r.section == section.title and r.kind == "Requirement":
                numbers[id(r)] = f"BRS-{len(numbers) + 1:03d}"
    for section in _included(outline):
        items.append(Item("Heading", f"{section.number} {section.title}", section.level))
        found = [r for r in requirements if r.section == section.title]
        empty = True
        for r in found:
            req_id = numbers.get(id(r), "")
            if r.status == REJECTED:
                continue
            empty = False
            items.append(Item(r.kind, r.text.strip() or TBD, req_id=req_id, caption=r.caption, table=r.table,
                              notes=_notes(r), status="Approved" if r.status == APPROVED else "Draft"))
            if req_id:
                matrix.append([req_id, f"{section.number} {section.title}", TBD, TBD])
        if section.number == MATRIX_SECTION and matrix:
            cap = _t("matrix_cap", lang)
            items.append(Item("Information", _t("matrix", lang).format(cap=cap), caption=cap,
                              table=[_t("matrix_head", lang), *matrix], status="Draft"))
        elif empty and section.number in REFERENCE_SECTIONS \
                and (rows := _references(requirements, numbers, section.number == "1.3.1")):
            items.append(Item("Information", _t("refs", lang).format(cap=section.title), caption=section.title,
                              table=[_t("refs_head", lang), *rows], notes="Maddelerde geçen standartlar", status="Draft"))
        elif empty and section.source:
            items.append(Item("Information", TBD, status="Draft"))
        if section.number == ARCHITECTURE_SECTION and figure:
            cap = _t("figure_cap", lang).format(board=board)
            items.append(Item("Information", _t("figure", lang).format(cap=cap), caption=cap, notes="Netlist; yönler şematik analizdeki sinyal akışından", status="Draft",
                              figure=figure))
    return Document(board, lang, items, unplaced(outline, requirements))


# --- Excel -------------------------------------------------------------------
def excel_bytes(doc: Document) -> bytes:
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    head_fill, section_fill = PatternFill("solid", fgColor="1F3864"), PatternFill("solid", fgColor="D9E2F3")
    line = Side(style="thin", color="BFBFBF")
    border, wrap = Border(line, line, line, line), Alignment(wrap_text=True, vertical="top")

    def put(ws, row: int, col: int, value: str, *, font=None, fill=None) -> None:
        cell = ws.cell(row, col)
        cell.value = clean(value) or None
        if cell.value is not None:
            cell.data_type = "s"                   # "=" ile başlayan net adı formül sayılmasın
        cell.border, cell.alignment = border, wrap
        if font:
            cell.font = font
        if fill:
            cell.fill = fill

    book = Workbook()
    ws, tables = book.active, book.create_sheet("Tables")
    ws.title = "BRS"
    white = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    bold = Font(name="Calibri", size=11, bold=True)
    for c, name in enumerate(COLUMNS, 1):
        put(ws, 1, c, name, font=white, fill=head_fill)
        ws.column_dimensions[get_column_letter(c)].width = _WIDTHS.get(name, 13)
    at, widths = 1, {}
    for row, item in enumerate(doc.items, 2):
        values = dict.fromkeys(COLUMNS, TBD if item.kind == "Requirement" else "")
        notes = item.notes
        if item.table:
            notes = "\n".join(x for x in (notes, f"Tables!A{at}") if x)
            tables.cell(at, 1, clean(item.caption)).font = bold
            for r, cells in enumerate(item.table, at + 1):
                for c, value in enumerate(cells, 1):
                    header = r == at + 1
                    put(tables, r, c, value, font=white if header else None, fill=head_fill if header else None)
                    widths[c] = min(max(widths.get(c, 12), len(str(value)) + 2), 60)
            at += len(item.table) + 2
        if item.figure:
            sheet = book.create_sheet("Diagram")
            sheet.cell(1, 1, clean(item.caption)).font = bold
            image = Image(BytesIO(item.figure.png))
            image.width, image.height = item.figure.width, item.figure.height
            sheet.add_image(image, "A3")
            notes = f"{notes}\nDiagram!A1"
        values |= {"ReqID": item.req_id, "Text": item.text, "ExportType": item.kind, "Status": item.status, "Notes": notes}
        heading = item.kind == "Heading"
        for c, name in enumerate(COLUMNS, 1):
            put(ws, row, c, values[name], font=bold if heading else None, fill=section_fill if heading else None)
    for c, width in widths.items():
        tables.column_dimensions[get_column_letter(c)].width = width
    if at == 1:
        book.remove(tables)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{len(doc.items) + 1}"
    for sheet in book.worksheets:
        sheet.page_setup.orientation, sheet.page_setup.fitToHeight = "landscape", 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"
    out = BytesIO()
    book.save(out)
    return out.getvalue()


# --- Word --------------------------------------------------------------------
def word_bytes(doc: Document) -> bytes:
    from docx import Document as new_document
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    def element(tag: str, **attrs):
        e = OxmlElement(tag)
        for k, v in attrs.items():
            e.set(qn(f"w:{k}"), v)
        return e

    def field_start(paragraph, code: str) -> None:
        instr = element("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = code
        for e in (element("w:fldChar", fldCharType="begin"), instr, element("w:fldChar", fldCharType="separate")):
            paragraph.add_run()._r.append(e)

    def field_end(paragraph) -> None:
        paragraph.add_run()._r.append(element("w:fldChar", fldCharType="end"))

    def add_text(paragraph, text: str) -> None:
        """TBD kalan yerler sarı işaretlenir."""
        for part in re.split(r"(\bTBD\b)", clean(text)):
            if part:
                run = paragraph.add_run(part)
                if part == TBD:
                    run.font.highlight_color = WD_COLOR_INDEX.YELLOW

    def add_table(rows: list[list[str]]) -> None:
        columns = max(len(r) for r in rows)
        table = word.add_table(len(rows), columns, style="Table Grid")
        last = len(rows) - 1
        for r, (row, values) in enumerate(zip(table.rows, rows)):
            together = r < last and (last <= 14 or r < 2 or r >= last - 2)      # kısa tablo bölünmez, uzun tabloda tek satır kalmaz
            props = row._tr.get_or_add_trPr()
            props.append(element("w:cantSplit"))
            if r == 0:
                props.append(element("w:tblHeader"))
            for cell, value in zip(row.cells, values):
                p = cell.paragraphs[0]
                p.paragraph_format.space_after, p.paragraph_format.keep_with_next = Pt(1), together
                add_text(p, value)
                for run in p.runs:
                    run.font.size, run.font.bold = Pt(9), r == 0
                if r == 0:
                    cell._tc.get_or_add_tcPr().append(element("w:shd", val="clear", color="auto", fill="D9E2F3"))
        gap = word.add_paragraph().paragraph_format              # Word tablodan sonra paragraf ister; boş sayfa açmasın
        gap.space_after, gap.line_spacing = Pt(0), Pt(8)

    def turn_page(landscape: bool) -> None:
        part = word.add_section(WD_SECTION.NEW_PAGE)
        part.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
        part.page_width, part.page_height = (Cm(29.7), Cm(21)) if landscape else (Cm(21), Cm(29.7))

    def add_figure(item: Item) -> None:
        """Geniş şema, açıklamasıyla birlikte yatay sayfaya konur."""
        f = item.figure
        wide = f.width > 1.2 * f.height
        if wide:
            turn_page(True)
            word.sections[-1].left_margin = word.sections[-1].right_margin = Cm(1.4)
        add_text(word.add_paragraph(), item.text)
        room = (26.8, 13) if wide else (16.5, 21)
        width = min(room[0], room[1] * f.width / f.height)
        p = word.add_paragraph()
        p.alignment, p.paragraph_format.keep_with_next = WD_ALIGN_PARAGRAPH.CENTER, True
        p.add_run().add_picture(BytesIO(f.png), width=Cm(width))
        cap = word.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cap.add_run(clean(item.caption)).bold = True
        if wide:
            turn_page(False)
            word.sections[-1].left_margin = word.sections[-1].right_margin = Cm(2.2)

    word = new_document()
    page = word.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2.2)
    page.top_margin = page.bottom_margin = Cm(2.2)
    word.styles["Normal"].font.name, word.styles["Normal"].font.size = "Calibri", Pt(11)
    for name, size in (("Title", 26), ("Heading 1", 15), ("Heading 2", 13), ("Heading 3", 12)):
        style = word.styles[name]
        style.font.size, style.font.color.rgb = Pt(size), RGBColor(0x1F, 0x38, 0x64)
    title = f"{clean(doc.board)} {_t('title', doc.lang)}"
    word.core_properties.title, word.core_properties.author, word.core_properties.comments = title, "", ""
    page.header.paragraphs[0].text = title
    foot = page.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    field_start(foot, "PAGE")
    foot.add_run("1")
    field_end(foot)

    word.add_paragraph(title, style="Title")
    reqs = doc.requirements
    waiting = sum(1 for i in reqs if i.status != "Approved")
    if waiting:
        word.add_paragraph().add_run(_t("waiting", doc.lang).format(n=waiting, total=len(reqs))).italic = True

    # İçindekiler başlıklarla dolu gelir; sayfa numarasını Word alan güncellenince ekler.
    head = word.add_paragraph()
    head.add_run(_t("contents", doc.lang)).bold = True
    head.add_run(f"  {_t('contents_hint', doc.lang)}").italic = True
    headings = [i for i in doc.items if i.kind == "Heading"]
    for n, item in enumerate(headings):
        p = word.add_paragraph()
        p.paragraph_format.left_indent, p.paragraph_format.space_after = Cm(0.6 * (item.level - 1)), Pt(1)
        if n == 0:
            field_start(p, 'TOC \\o "1-3" \\h \\z \\u')
        p.add_run(clean(item.text))
        if n == len(headings) - 1:
            field_end(p)
    first = True
    for item in doc.items:
        if item.kind == "Heading":
            heading = word.add_heading(clean(item.text), min(item.level, 9))
            heading.paragraph_format.page_break_before, first = first or None, False
            continue
        if item.figure:
            add_figure(item)
            continue
        p = word.add_paragraph()
        if item.req_id:
            p.add_run(f"[{item.req_id}] ").bold = True
        add_text(p, item.text)
        if item.req_id and item.status != "Approved":
            p.add_run(f" {_t('draft', doc.lang)}").italic = True
        if item.table:
            p.paragraph_format.keep_with_next = True
            cap = word.add_paragraph()
            cap.paragraph_format.keep_with_next, cap.paragraph_format.space_after = True, Pt(3)
            cap.add_run(clean(item.caption)).bold = True
            add_table(item.table)
    out = BytesIO()
    word.save(out)
    return out.getvalue()


# --- dosya -------------------------------------------------------------------
def _write_new(folder: Path, stem: str, suffix: str, data: bytes) -> Path:
    n = 1
    while True:
        path = folder / f"{stem}{'' if n == 1 else f'_{n}'}{suffix}"
        try:
            with path.open("xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            n += 1


def review_bytes(result, source: str) -> bytes:
    """Gözden geçirme raporu: her madde tek satır, bulguları aynı hücrede (kullanıcı isteği). İncelenen BRS'nin kendisi değişmez."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from .reviewer import SEVERITY
    colors = {"Hata": "F8CBAD", "Uyarı": "FFE699", "Bilgi": "DDEBF7", "Uygun": "E2EFDA"}
    book = Workbook()

    def sheet(ws, title: str, head: list[str], widths: list[int], rows: list[list[str]], color_at: int) -> None:
        ws.title = title
        for r, row in enumerate([head, *rows], 1):
            for c, value in enumerate(row, 1):
                cell = ws.cell(r, c)
                cell.value = clean(value) or None
                if cell.value is not None:
                    cell.data_type = "s"
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if r == 1:
                    cell.font, cell.fill = Font(name="Calibri", size=11, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864")
                elif c == color_at and value in colors:
                    cell.fill = PatternFill("solid", fgColor=colors[value])
        for c, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = width
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(head))}{len(rows) + 1}"
    rows = []
    for r in result.items:
        base = [r.item.id, r.item.section, r.item.text]
        used = ", ".join(q[1:] for q in r.rules)
        if r.findings:
            many = len(r.findings) > 1

            def joined(values, sep=", "):
                return sep.join(dict.fromkeys(v for v in values if v))
            text = "\n".join(f"{n}) {SEVERITY[f.severity]}: {f.problem}" if many else f.problem for n, f in enumerate(r.findings, 1))
            rows.append([*base, SEVERITY[r.severity], joined(f.kind for f in r.findings), text, joined(f.rule[1:] for f in r.findings),
                         joined((result.topics.get(f.rule, "") for f in r.findings), "\n"),
                         joined(b for f in r.findings for b in f.basis.split(", ")), r.suggestion, used])
        if not r.findings:
            rows.append([*base, "Uygun" if r.checked else "Yalnız kod kontrolü", "", "", "", "", "", r.suggestion, used])
    sheet(book.active, "Maddeler", ["Madde No", "Bölüm", "Madde", "Sonuç", "Tür", "Bulgu", "Kural satırı", "Kural konusu", "Dayanak", "Önerilen metin",
                                      "Kontrol edilen Excel satırları"],
          [13, 24, 60, 11, 12, 75, 9, 24, 22, 60, 18], rows, 4)
    sheet(book.create_sheet(), "Belge", ["Sonuç", "Bulgu", "Kural satırı", "Dayanak"], [11, 110, 12, 40],
          [[SEVERITY[f.severity], f.problem, f.rule[1:], f.basis] for f in result.document], 1)
    count = {s: sum(1 for r in result.items if r.severity == s) for s in SEVERITY}
    sheet(book.create_sheet(), "Özet", ["Konu", "Değer"], [40, 60], [
        ["Gözden geçirilen BRS", source], ["Madde", str(len(result.items))], ["Hata bulunan madde", str(count["error"])],
        ["Yalnız uyarı bulunan madde", str(count["warning"])], ["Bulgusuz ya da yalnız bilgi", str(len(result.items) - count["error"] - count["warning"])],
        ["Modelle kontrol edilen madde", str(sum(1 for r in result.items if r.checked))],
        ["Tasarımla uyuşmayan madde", str(sum(1 for r in result.items if r.design == "mismatch"))],
        ["Tamamlanmayan iş", "\n".join(result.failures) or "Yok"]], 0)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def export_review(result, source: str, folder: str | Path, now: datetime | None = None) -> Path:
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Çıktı klasörü bulunamadı: {folder}")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", source).strip(" .")[:80] or "BRS"
    return _write_new(folder, f"{name}_Gozden_Gecirme_{now or datetime.now():%Y-%m-%d_%H%M}", ".xlsx", review_bytes(result, source))


def export(doc: Document, folder: str | Path, excel: bool, word: bool, now: datetime | None = None,
           cancelled: Callable[[], bool] = lambda: False) -> list[Path]:
    """Seçilen biçimleri yazar. İkisi de bellekte hazırlanır; biri üretilemezse hiçbiri yazılmaz."""
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Çıktı klasörü bulunamadı: {folder}")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", doc.board).strip(" .")[:80] or "Kart"
    stem = f"{name}_BRS_{now or datetime.now():%Y-%m-%d_%H%M}"
    files = [(suffix, make(doc)) for wanted, suffix, make in ((excel, ".xlsx", excel_bytes), (word, ".docx", word_bytes))
             if wanted and not cancelled()]
    return [] if cancelled() else [_write_new(folder, stem, suffix, data) for suffix, data in files]
