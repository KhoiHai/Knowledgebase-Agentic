"""
Build sections and elements from the body blocks of the whole document, in reading order.

Blocks are joined only at segment boundaries (column end -> next column, page end -> next page); inside a
segment layout/paragraphs.py already decided. A paragraph block B continues element E when E is a paragraph
or list item and one of:
- E ends with a hyphen
- B starts lowercase
- E has no final punctuation and both have the same font size and weight
- the document indents first lines, E's last line is full width and B is not indented
When in doubt, do not join: merging two paragraphs is worse than splitting one.
"""
from __future__ import annotations

from ..layout.paragraphs import HYPHENS, TERMINAL
from ..models import Block, Element, Section, part_of
from ..tables.merge import merge_table
from .headings import flat, heading_levels


def join_soft_hyphens(body: list[Block]) -> None:
    """Rejoin a word split by a soft hyphen at the end of a block ("reso<SHY>" | "nates" -> "resonates")."""
    for prev, nxt in zip(body, body[1:]):
        if getattr(prev, "_soft_end", False) and nxt.text and nxt.type != "table":
            head, _, rest = nxt.text.partition(" ")
            prev.text, nxt.text = prev.text + head, rest


def build_sections(body: list[Block], body_size: float) -> list[Section]:
    paras = [b for b in body if b.type == "paragraph"]
    indent_style = bool(paras) and sum(getattr(b, "_indent_start", False) for b in paras) >= 0.3 * len(paras)
    final = heading_levels(body)

    sections: list[Section] = [Section(id="s0", heading=None, level=0)]
    stack: list[tuple[int, str]] = []
    last_block: Block | None = None
    last_on_page = {}                       # last body block of each page (for tables spilling across pages)
    for b in body:
        last_on_page[b.page] = b.id
    last_ids = set(last_on_page.values())

    n = 0
    for b in body:
        if not b.text and b.type != "table":
            continue
        if b.type == "heading":
            text = flat(b.text)
            level = final[b.id]
            b.heading_level = level
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
            sections.append(Section(id=f"s{len(sections)}", heading=text, level=level,
                                    path=[t for _, t in stack], heading_parts=[part_of(b)]))
            b.heading_path = [t for _, t in stack]
            last_block = b
            continue
        sec = sections[-1]
        b.heading_path = list(sec.path)
        e = sec.elements[-1] if sec.elements else None
        if (e is not None and last_block is not None and last_block.type == "table"
                and merge_table(e, last_block, b, last_ids)):
            pass                             # table continued from the previous page
        elif (e is not None and last_block is not None and last_block.type != "heading"
                and _continues(e, last_block, b, indent_style)):
            sep = "" if e.text.endswith(HYPHENS) else " "
            e.text = e.text + sep + flat(b.text)
            e.parts.append(part_of(b))
        else:
            el = Element(id=f"e{n}", type=b.type, text=flat(b.text) if b.type != "table" else b.text,
                         parts=[part_of(b)], rows=[list(r) for r in b.rows] if b.rows else None)
            if b.type == "table" and getattr(b, "_table", None) is not None:
                # temporary attributes for tables/merge.py and tables/headers.py
                el.__dict__["_cols"] = list(b._table.cols or [])
                el.__dict__["_first_bold"] = b._table.first_bold
                el.__dict__["_spans"] = [list(x) for x in (b._table.spans or [])]
                el.source = b._table.source
                el.__dict__["_header_hint"] = b._table.header_hint
                el.__dict__["_title"] = getattr(b, "_title", None)
            sec.elements.append(el)
            n += 1
        last_block = b
    if not sections[0].elements:
        sections.pop(0)
    return sections


def _continues(e: Element, prev: Block, b: Block, indent_style: bool) -> bool:
    """Does block B continue element E? See the module docstring."""
    if e.type not in ("paragraph", "list_item") or b.type != "paragraph" or prev.type == "table":
        return False
    if getattr(prev, "_seg", None) == getattr(b, "_seg", None):
        return False                     # same segment: paragraphs.py already split them
    end = e.text.rstrip()
    first = b.text.lstrip()[:1]
    same_style = (abs(getattr(prev, "_size", 0) - getattr(b, "_size", 0)) <= 0.6
                  and getattr(prev, "_bold", False) == getattr(b, "_bold", False))
    if end.endswith(HYPHENS):
        return True
    if first.isalpha() and first.islower():
        return True
    if not same_style:
        return False
    core = end.rstrip("”\"’')] ")       # look at the punctuation inside closing quotes / brackets
    if not core.endswith(TERMINAL) and len(end) > 40:     # short label without punctuation: do not join
        return True
    return indent_style and getattr(prev, "_last_full", False) and not getattr(b, "_indent_start", False)
