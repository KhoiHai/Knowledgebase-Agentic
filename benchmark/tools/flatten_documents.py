"""One-off datatest migration: rewrite voucher PDFs as "full tables".

The SSOT pipeline assumes for now that a PDF / DOCX is SQL-related only when its content is one
complete table (every row carries all its values). Some datatest vouchers keep part of each row's
values outside the table:

    form       'Số hóa đơn: AP25100004' / 'Số phiếu: PN0003' printed above the line items
    prose      'Hôm nay, ngày 03 tháng 11 năm 2025, tại Kho Cần Thơ, ... theo đơn số AP25110154 ...'
    grouped    a 'bảng kê': one small table per invoice under 'Hóa đơn AP... · date · Kho · NV'

This tool reads such a PDF, moves those values into columns of the table, checks that the line
totals equal the total printed on the voucher, and writes the PDF again as a title plus one ruled
table. Values are copied as printed, so the answers of the benchmark stay valid. A file whose
totals do not match is left untouched and reported.

    python tools/flatten_documents.py datatest/business_18/data --dry-run
    python tools/flatten_documents.py datatest/business_18/data datatest/business_19/data ...
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pymupdf

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
TOTAL_LABELS = ("Cộng", "Cộng tiền hàng", "Tổng cộng")


class Mismatch(Exception):
    pass


def _money(s: str) -> int:
    return int(s.replace(".", "").replace(",", "").strip())


def _lines(page: pymupdf.Page) -> list[tuple[str, pymupdf.Rect]]:
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = " ".join("".join(s["text"] for s in line["spans"]).split())
            if text:
                out.append((text, pymupdf.Rect(line["bbox"])))
    return out


def _split_total(rows: list[list[str]], amount_col: int) -> tuple[list[list[str]], int | None]:
    """Line rows, and the total printed in the 'Cộng ...' row if there is one."""
    body, total = [], None
    for r in rows:
        if any(c.strip() in TOTAL_LABELS for c in r if c):
            total = _money(r[amount_col])
        else:
            body.append(r)
    return body, total


def _check(body: list[list[str]], amount_col: int, total: int | None, where: str) -> None:
    got = sum(_money(r[amount_col]) for r in body)
    if total is None or got != total:
        raise Mismatch(f"{where}: lines sum to {got}, voucher prints {total}")


def _table(page: pymupdf.Page, index: int = 0) -> tuple[list[str], list[list[str]], pymupdf.Rect]:
    tables = page.find_tables().tables
    t = tables[index]
    cells = [[(c or "").strip() for c in row] for row in t.extract()]
    return cells[0], cells[1:], pymupdf.Rect(t.bbox)


def _form_fields(page: pymupdf.Page, above: float) -> dict[str, str]:
    """'Label:' lines above the table, each with the value printed to its right."""
    lines = [(t, r) for t, r in _lines(page) if r.y1 <= above]
    fields = {}
    for text, rect in lines:
        if text.endswith(":"):
            mid = (rect.y0 + rect.y1) / 2
            right = sorted((r.x0, t) for t, r in lines if r.x0 >= rect.x1 - 1 and r.y0 <= mid <= r.y1
                           and not t.endswith(":"))
            if right:
                fields[text[:-1]] = right[0][1]
        elif ":" in text:
            label, value = text.split(":", 1)
            fields[label.strip()] = value.strip()
    return fields


def _code_name(value: str) -> tuple[str, str]:
    """'DL018 - Phan Hữu Hải' / 'Lê Thị Dung (DL001)' / 'Lê Hữu Khoa (mã DL007)' -> (code, name)."""
    if m := re.fullmatch(r"([A-Z]+\d+)\s*-\s*(.+)", value):
        return m[1], m[2]
    if m := re.fullmatch(r"(.+?)\s*\((?:mã\s+)?([A-Z]+\d+)\)", value):
        return m[2], m[1]
    raise Mismatch(f"cannot split code and name in {value!r}")


# One reader per voucher layout -> (title, header, rows)
def read_invoice_form(doc: pymupdf.Document) -> tuple[str, list[str], list[list[str]]]:
    page = doc[0]
    header, rows, box = _table(page)
    body, total = _split_total(rows, len(header) - 1)
    _check(body, len(header) - 1, total, "invoice")
    f = _form_fields(page, box.y0)
    code, name = _code_name(f["Khách hàng"])
    ctx = [f["Số hóa đơn"], f["Ngày"], f["Kho xuất"], f["NV kinh doanh"], code, name]
    return (f"HÓA ĐƠN BÁN HÀNG {f['Số hóa đơn']}",
            ["Số hóa đơn", "Ngày", "Kho xuất", "NV kinh doanh", "Mã khách hàng", "Khách hàng"] + header,
            [ctx + r for r in body])


_PROSE = re.compile(
    r"ngày (\d{1,2}) tháng (\d{1,2}) năm (\d{4}), tại (Kho [^,]+), .*? xuất bán cho đại lý (.+?) \(mã ([A-Z]+\d+)\) "
    r"theo đơn số ([A-Z]+\d+) do nhân viên (.+?) phụ trách")
_PROSE_TOTAL = re.compile(r"Tổng giá trị hàng hóa: ([\d.]+) đồng")


def read_dispatch_prose(doc: pymupdf.Document) -> tuple[str, list[str], list[list[str]]]:
    page = doc[0]
    text = " ".join(page.get_text().split())
    m = _PROSE.search(text)
    t = _PROSE_TOTAL.search(text)
    if not m or not t:
        raise Mismatch("dispatch note sentence not recognised")
    header, rows, _ = _table(page)
    body, _ = _split_total(rows, len(header) - 1)
    _check(body, len(header) - 1, _money(t[1]), "dispatch note")
    d, mo, y, kho, agent, agent_code, order, staff = m.groups()
    ctx = [order, f"{int(d):02d}/{int(mo):02d}/{y}", kho, staff, agent_code, agent]
    return (f"PHIẾU XUẤT KHO KIÊM GIAO HÀNG {order}",
            ["Đơn số", "Ngày", "Kho", "Nhân viên", "Mã đại lý", "Đại lý"] + header,
            [ctx + r for r in body])


_GROUP = re.compile(r"Hóa đơn ([A-Z]+\d+) · (\d{4}-\d{2}-\d{2}) · (Kho [^·]+?) · NV (.+)")


def read_grouped_list(doc: pymupdf.Document) -> tuple[str, list[str], list[list[str]]]:
    """One table per invoice; an invoice cut by a page break continues in the first table of the
    next page (header repeated, no group line). An invoice is closed by its 'Cộng' row."""
    title, header, out = None, None, []
    group: dict[str, str] = {}          # group lines read for the invoice being collected
    body: list[list[str]] = []          # its line rows so far
    carry: list[str] = []               # lines under the last table of the previous page
    for page in doc:
        lines = _lines(page)
        if title is None:
            title = lines[0][0]
        prev_bottom = 0.0
        for t in page.find_tables().tables:
            box = pymupdf.Rect(t.bbox)
            above = carry + [x for x, r in lines if prev_bottom <= r.y0 and r.y1 <= box.y0 + 1]
            carry, prev_bottom = [], box.y1
            new_group = {}
            for text in above:
                if m := _GROUP.fullmatch(text):
                    new_group = {"inv": m[1], "date": m[2], "kho": m[3].strip(), "nv": m[4].strip()}
                elif text.startswith("Khách hàng:"):
                    new_group["kh"] = text.split(":", 1)[1].strip()
            if new_group:
                if body:
                    raise Mismatch(f"invoice {group.get('inv')} has no 'Cộng' row")
                group = new_group
            elif not body:
                raise Mismatch(f"page {page.number + 1}: table without its invoice group line")
            cells = [[(c or "").strip() for c in row] for row in t.extract()]
            h, rows = cells[0], cells[1:]
            header = header or h
            if h != header or {"inv", "kh"} - group.keys():
                raise Mismatch(f"page {page.number + 1}: unexpected table {h}")
            part, total = _split_total(rows, len(h) - 1)
            body += part
            if total is not None:                              # invoice complete
                _check(body, len(h) - 1, total, f"invoice {group['inv']}")
                code, name = _code_name(group["kh"])
                out += [[group["inv"], group["date"], group["kho"], group["nv"], code, name] + r for r in body]
                group, body = {}, []
        carry = [x for x, r in lines if r.y0 >= prev_bottom]
    if body:
        raise Mismatch(f"invoice {group.get('inv')} has no 'Cộng' row")
    return title, ["Hóa đơn", "Ngày", "Kho", "NV", "Mã khách hàng", "Khách hàng"] + header, out


def read_receipt_form(doc: pymupdf.Document) -> tuple[str, list[str], list[list[str]]]:
    page = doc[0]
    header, rows, box = _table(page)
    # 'Tổng cộng' row: quantity total in 'Số lượng', amount total in the last column
    body, total = _split_total(rows, len(header) - 1)
    _check(body, len(header) - 1, total, "receipt")
    f = _form_fields(page, box.y0)
    ctx = [f["Số phiếu"], f["Ngày nhập"], f["Nhà cung cấp"]]
    return (f"PHIẾU NHẬP KHO {f['Số phiếu']} — {f['Đơn vị nhận']}",
            ["Số phiếu", "Ngày nhập", "Nhà cung cấp"] + header, [ctx + r for r in body])


READERS = {
    "HÓA ĐƠN BÁN HÀNG": read_invoice_form,
    "PHIẾU XUẤT KHO KIÊM GIAO HÀNG": read_dispatch_prose,
    "BẢNG KÊ HÓA ĐƠN BÁN HÀNG": read_grouped_list,
    "PHIẾU NHẬP KHO": read_receipt_form,
}


def reader_for(doc: pymupdf.Document):
    first = _lines(doc[0])[0][0]
    return next((fn for prefix, fn in READERS.items() if first.startswith(prefix)), None)


# Writing: a title and one ruled table, header repeated on every page
PAGE = pymupdf.paper_rect("a4-l")
MARGIN, SIZE, ROW_H, PAD = 28, 7.5, 13, 3


def write_table_pdf(path: Path, title: str, header: list[str], rows: list[list[str]]) -> None:
    regular, bold = pymupdf.Font(fontfile=FONT), pymupdf.Font(fontfile=FONT_BOLD)
    widths = [max(bold.text_length(h, SIZE), *(regular.text_length(r[j], SIZE) for r in rows)) + 2 * PAD
              for j, h in enumerate(header)]
    scale = min(1.0, (PAGE.width - 2 * MARGIN) / sum(widths))
    widths = [w * scale for w in widths]
    numeric = [all(re.fullmatch(r"[\d.,]+", r[j]) for r in rows) for j in range(len(header))]

    doc = pymupdf.open()
    page, y = None, 0.0

    def new_page():
        nonlocal page, y
        page = doc.new_page(width=PAGE.width, height=PAGE.height)
        page.insert_font(fontname="dv", fontfile=FONT)
        page.insert_font(fontname="dvb", fontfile=FONT_BOLD)
        y = MARGIN
        if doc.page_count == 1:
            page.insert_text((MARGIN, y + 12), title, fontname="dvb", fontsize=12)
            y += 28
        draw_row(header, "dvb", bold, True)

    def draw_row(cells, fontname, font, is_header):
        nonlocal y
        x = MARGIN
        for j, (text, w) in enumerate(zip(cells, widths)):
            page.draw_rect(pymupdf.Rect(x, y, x + w, y + ROW_H), color=(0, 0, 0), width=0.5)
            tx = x + w - PAD - font.text_length(text, SIZE) if numeric[j] and not is_header else x + PAD
            page.insert_text((tx, y + ROW_H - 3.5), text, fontname=fontname, fontsize=SIZE)
            x += w
        y += ROW_H

    new_page()
    for r in rows:
        if y + ROW_H > PAGE.height - MARGIN:
            new_page()
        draw_row(r, "dv", regular, False)
    doc.set_metadata({"title": title, "producer": "benchmark/tools/flatten_documents.py"})
    tmp = path.with_suffix(".tmp.pdf")
    doc.save(tmp, garbage=3, deflate=True)
    doc.close()
    tmp.replace(path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="read and check only, write nothing")
    ap.add_argument("--expected", type=Path, help="write the extracted rows here (JSON) for verification")
    args = ap.parse_args()

    expected, done, failed = {}, 0, []
    for root in args.roots:
        for path in sorted(root.rglob("*.pdf")):
            with pymupdf.open(path) as doc:
                reader = reader_for(doc)
                if reader is None:
                    continue
                try:
                    title, header, rows = reader(doc)
                except (Mismatch, KeyError, IndexError) as exc:
                    failed.append(f"{path}: {exc!r}")
                    continue
            expected[str(path)] = {"title": title, "header": header, "rows": rows}
            if not args.dry_run:
                write_table_pdf(path, title, header, rows)
            done += 1
            print(f"{reader.__name__:20} {len(rows):4} rows  {path}")
    if args.expected:
        args.expected.write_text(json.dumps(expected, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{done} file(s) {'checked' if args.dry_run else 'rewritten'}, {len(failed)} left untouched")
    for f in failed:
        print("  !!", f)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
