"""Turn a Markdown document into a tree of sections (no LLM, no cost).

Each section is a dict:
    {"title": "...", "level": 1, "blocks": [...], "sections": [...]}
and each block is one of:
    {"type": "paragraph", "text": "...", "lines": ["...", "..."]}
    {"type": "list",      "items": ["...", "..."]}
    {"type": "table",     "rows": [{"Column": "value", ...}, ...]}
    {"type": "code",      "lang": "sql", "code": "..."}
"""
import re

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET = re.compile(r"^\s*(?:[*\-+]|\d+\.)\s+(.*)$")


def _split_row(line: str):
    cells = line.strip().strip("|").split("|")
    return [c.strip() for c in cells]


def _is_separator(line: str) -> bool:
    return bool(re.match(r"^\s*\|?\s*:?-{3,}", line))


def parse_markdown(text: str) -> dict:
    root = {"title": "(document)", "level": 0, "blocks": [], "sections": []}
    stack = [root]                      # path from the root to the current section
    lines = text.splitlines()
    i = 0
    paragraph = []

    def current():
        return stack[-1]

    def flush_paragraph():
        if paragraph:
            current()["blocks"].append({"type": "paragraph", "text": " ".join(paragraph).strip(),
                                        "lines": list(paragraph)})
            paragraph.clear()

    while i < len(lines):
        line = lines[i]

        # fenced code block ```lang ... ```
        if line.strip().startswith("```"):
            flush_paragraph()
            lang = line.strip()[3:].strip().lower()
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            current()["blocks"].append({"type": "code", "lang": lang, "code": "\n".join(code)})
            i += 1
            continue

        m = HEADING.match(line)
        if m:
            flush_paragraph()
            level = len(m.group(1))
            while current()["level"] >= level:
                stack.pop()
            section = {"title": m.group(2).strip(), "level": level, "blocks": [], "sections": []}
            current()["sections"].append(section)
            stack.append(section)
            i += 1
            continue

        # table: header row, separator row, then data rows
        if line.strip().startswith("|") and i + 1 < len(lines) and _is_separator(lines[i + 1]):
            flush_paragraph()
            header = _split_row(line)
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = _split_row(lines[i])
                rows.append({h: (cells[k] if k < len(cells) else "") for k, h in enumerate(header)})
                i += 1
            current()["blocks"].append({"type": "table", "rows": rows})
            continue

        m = BULLET.match(line)
        if m:
            flush_paragraph()
            blocks = current()["blocks"]
            if blocks and blocks[-1]["type"] == "list":
                blocks[-1]["items"].append(m.group(1).strip())
            else:
                blocks.append({"type": "list", "items": [m.group(1).strip()]})
            i += 1
            continue

        if not line.strip():
            flush_paragraph()
        else:
            paragraph.append(line.strip())
        i += 1

    flush_paragraph()
    return root


# ---- small helpers used by the spec builder ----------------------------------
def walk(section):
    """Yield every section in the tree (depth first)."""
    yield section
    for child in section["sections"]:
        yield from walk(child)


def find_section(root, pattern: str):
    """First section whose title matches the regex `pattern` (case-insensitive)."""
    rx = re.compile(pattern, re.I)
    return next((s for s in walk(root) if rx.search(s["title"])), None)


def blocks_of(section, kind: str, deep: bool = True):
    """All blocks of one type in a section (and its subsections if deep)."""
    if section is None:
        return []
    sections = walk(section) if deep else [section]
    return [b for s in sections for b in s["blocks"] if b["type"] == kind]


def text_of(section) -> str:
    """All paragraph and list text of a section, for keyword searches."""
    parts = []
    for b in blocks_of(section, "paragraph"):
        parts.append(b["text"])
    for b in blocks_of(section, "list"):
        parts.extend(b["items"])
    return "\n".join(parts)
