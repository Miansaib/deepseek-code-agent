"""Extract the elements of PlantUML diagrams (use case, class, state, sequence, ...).

This is not a full PlantUML parser. It recognises the statements used in
Architecture_View.md, keeps every diagram's original source, and reports any
line it did not understand, so nothing is silently lost.
"""
import re

from .markdown_parser import parse_markdown, walk

# list item "UseCase — Scenario View: Use Case Diagram" -> kind "UseCase"
KIND_ITEM = re.compile(r"^([A-Za-z]+)\s*[—–-]\s*(.*)$")

ID = r"[A-Za-z_][\w]*"
P = {
    "start": re.compile(rf"^@startuml\s*({ID})?"),
    "actor": re.compile(rf'^actor\s+({ID})(?:\s+as\s+"([^"]+)")?'),
    "usecase": re.compile(r'^usecase\s+"([^"]+)"\s+as\s+\((\w+)\)'),
    "class_open": re.compile(rf"^class\s+({ID})\s*\{{\s*$"),
    "class_single": re.compile(rf"^class\s+({ID})\s*$"),
    "member": re.compile(r"^([+\-#~])\s*(.+)$"),
    "state": re.compile(rf"^state\s+({ID})"),
    "participant": re.compile(rf"^participant\s+({ID})"),
    "package_open": re.compile(rf"^package\s+({ID})\s*\{{"),
    "container_open": re.compile(r"^rectangle\s+(\w+)\s*\{"),
    "artifact": re.compile(rf"^artifact\s+({ID})"),
    "node": re.compile(rf"^node\s+({ID})"),
    "transition": re.compile(rf"^(\[\*\]|{ID})\s*-->\s*(\[\*\]|{ID})\s*(?::\s*(.+))?$"),
    "message": re.compile(rf"^({ID})\s*->>?\s*({ID})\s*:\s*(.+)$"),
    "relation": re.compile(rf"^\(?({ID})\)?\s*(--\*|\*--|--o|o--|-->|<--|--|\.\.>|<\|--|--\|>)\s*\(?({ID})\)?$"),
    "action": re.compile(r"^:(.+);$"),
    "if": re.compile(r"^if\s*\((.+)\)\s*then\s*\((.+)\)"),
    "note": re.compile(r"^note\s+\w+(?:\s+of\s+\w+)?\s*:\s*(.+)$"),
}
IGNORED = {"left to right direction", "}", "@enduml"}
FLOW_KEYWORDS = ("start", "stop", "endif", "else")  # activity diagram control flow


def parse_member(text: str, visibility: str):
    """'- score: int' -> attribute ; '+ play(): void' -> method."""
    m = re.match(r"^(\w+)\s*\((.*?)\)\s*(?::\s*(.+))?$", text)
    if m:
        return "methods", {"name": m.group(1), "params": m.group(2), "returns": m.group(3) or "void",
                           "visibility": visibility}
    name, _, typ = text.partition(":")
    return "attributes", {"name": name.strip(), "type": typ.strip(), "visibility": visibility}


def parse_diagram(source: str) -> dict:
    d = {"name": None, "unparsed": []}
    lists = {}

    def add(key, value):
        lists.setdefault(key, []).append(value)

    open_class = None   # class whose { ... } body we are inside
    open_group = None   # package / rectangle we are inside
    for raw in source.splitlines():
        line = raw.strip()
        if not line:
            continue
        if open_class is not None:
            if line == "}":
                open_class = None
                continue
            m = P["member"].match(line)
            if m:
                key, member = parse_member(m.group(2).strip(), m.group(1))
                open_class.setdefault(key, []).append(member)
            else:
                d["unparsed"].append(line)
            continue
        if line == "}" and open_group is not None:
            open_group = None
            continue
        if line in IGNORED or line.startswith("@enduml"):
            continue
        if line.split(" ")[0] in FLOW_KEYWORDS:
            add("flow", line)   # keep the order: start, if, else, endif, stop
            continue

        m = P["start"].match(line)
        if m:
            d["name"] = m.group(1)
            continue
        m = P["actor"].match(line)
        if m:
            add("actors", {"id": m.group(1), "label": m.group(2) or m.group(1)})
            continue
        m = P["usecase"].match(line)
        if m:
            add("use_cases", {"id": m.group(2), "label": m.group(1), "boundary": open_group})
            continue
        m = P["class_open"].match(line)
        if m:
            open_class = {"name": m.group(1), "attributes": [], "methods": []}
            add("classes", open_class)
            continue
        m = P["class_single"].match(line)
        if m:
            add("classes", {"name": m.group(1), "package": open_group})
            continue
        m = P["package_open"].match(line)
        if m:
            open_group = m.group(1)
            add("packages", m.group(1))
            continue
        m = P["container_open"].match(line)
        if m:
            open_group = m.group(1)
            add("boundaries", m.group(1))
            continue
        for key in ("state", "participant", "artifact", "node"):
            m = P[key].match(line)
            if m:
                add({"state": "states", "participant": "participants",
                     "artifact": "artifacts", "node": "nodes"}[key], m.group(1))
                break
        else:
            m = P["message"].match(line)
            if m:
                add("messages", {"from": m.group(1), "to": m.group(2), "text": m.group(3).strip()})
                continue
            m = P["transition"].match(line)
            if m and (m.group(3) or "[*]" in line or lists.get("states")):
                add("transitions", {"from": m.group(1), "to": m.group(2), "trigger": m.group(3)})
                continue
            m = P["relation"].match(line)
            if m:
                add("relations", {"from": m.group(1), "type": m.group(2), "to": m.group(3)})
                continue
            m = P["action"].match(line)
            if m:
                add("actions", m.group(1).strip())
                add("flow", f"action: {m.group(1).strip()}")
                continue
            m = P["if"].match(line)
            if m:
                add("decisions", {"condition": m.group(1), "then": m.group(2)})
                add("flow", line)
                continue
            m = P["note"].match(line)
            if m:
                add("notes", m.group(1).strip())
                continue
            d["unparsed"].append(line)

    d.update(lists)
    if not d["unparsed"]:
        del d["unparsed"]
    return d


def parse_views(text: str):
    """Return one dict per ```plantuml block, with its view and diagram kind."""
    root = parse_markdown(text)
    diagrams = []
    for section in walk(root):
        kind, title = None, None
        for block in section["blocks"]:
            if block["type"] == "list":
                # A line like "1. UseCase — Scenario View: Use Case Diagram" is a numbered
                # list item; it names the kind of the diagram blocks that follow it.
                m = KIND_ITEM.match(block["items"][-1])
                if m:
                    kind, title = m.group(1), m.group(2).strip()
            elif block["type"] == "code" and block["lang"] == "plantuml":
                parsed = parse_diagram(block["code"])
                diagrams.append({
                    "id": parsed.pop("name"),
                    "view": section["title"],
                    "kind": kind,
                    "title": title,
                    **parsed,
                    "source": block["code"],
                })
    return diagrams
