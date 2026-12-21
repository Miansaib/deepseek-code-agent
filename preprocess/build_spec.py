"""Build one structured JSON spec from the two architecture inputs.

    Architecture_Documentation.md ─┐
                                   ├─► spec.json  (input for the code agent)
    Architecture_View.md ──────────┘

Why deterministic code instead of asking the LLM to "read the markdown"?
  * It costs nothing, and gives the same JSON every time (reproducible).
  * It is checkable: tests prove that every requirement and diagram was captured.
  * It finds inconsistencies in the specification BEFORE any code is generated.
"""
import json
import re
from datetime import datetime, timezone

from .markdown_parser import blocks_of, find_section, parse_markdown, text_of, walk
from .plantuml_parser import parse_views

REQ_ID = re.compile(r"\b(FR|NFR|ASR)-\d+\b")
KV_LINE = re.compile(r"^([A-Z][\w /&-]{2,40}):\s+(.+)$")


def _split_list(cell: str):
    return [c.strip() for c in re.split(r"[,;]", cell) if c.strip()]


def _kv_pairs(section):
    """'Chosen architectural style: Microservices' -> {'Chosen architectural style': 'Microservices'}"""
    pairs = {}
    for b in blocks_of(section, "paragraph", deep=False):
        for line in b["lines"]:
            m = KV_LINE.match(line)
            if m:
                pairs[m.group(1).strip()] = m.group(2).strip()
    return pairs


def _tables(section, deep=True):
    return [b["rows"] for b in blocks_of(section, "table", deep)]


# ---------------------------------------------------------------- documentation
def extract_requirements(doc):
    trace = find_section(doc, r"^B\.|traceability")
    reqs = []
    for rows in _tables(trace):
        for row in rows:
            rid = row.get("Requirement ID", "").strip()
            if not REQ_ID.fullmatch(rid):
                continue
            reqs.append({
                "id": rid,
                "type": rid.split("-")[0],
                "text": row.get("Short Text", ""),
                "diagrams": _split_list(row.get("Diagram(s)", "")),
                "components": _split_list(row.get("Component(s)", "")),
                "artifacts": _split_list(row.get("Artifact filename(s)", "")),
                "rationale": row.get("Rationale", ""),
            })
    return reqs


def extract_components(doc):
    overview = find_section(doc, r"^C\.|architecture overview")
    comps = []
    for b in blocks_of(overview, "list"):
        for item in b["items"]:
            name, sep, desc = item.partition(":")
            if sep and re.fullmatch(r"\w+", name.strip()):
                comps.append({"name": name.strip(), "responsibility": desc.strip()})
    # Add the detailed design of each component (section D has one subsection per component).
    design = find_section(doc, r"^D\.|detailed technical design")
    for comp in comps:
        sec = next((s for s in walk(design) if s["title"] == comp["name"]), None) if design else None
        if not sec:
            continue
        options = []
        for b in blocks_of(find_section(sec, "technology options"), "list"):
            for item in b["items"]:
                m = re.match(r"^(.+?):\s*(.+?)\s*\(Justification:\s*(.+)\)$", item)
                if m:
                    options.append({"category": m.group(1), "choice": m.group(2),
                                    "justification": m.group(3)})
        comp["technology_options"] = options
        comp["recommended_stack"] = [i for b in blocks_of(find_section(sec, "recommended default stack"), "list")
                                     for i in b["items"]]
        comp["interfaces"] = [{"lang": b["lang"], "code": b["code"]}
                              for b in blocks_of(find_section(sec, "interface design"), "code")]
        comp["data_schema"] = [b["code"] for b in blocks_of(find_section(sec, "data model"), "code")]
        comp["caching_consistency"] = [i for b in blocks_of(find_section(sec, "caching"), "list")
                                       for i in b["items"]]
    return comps


def extract_overview(doc):
    summary = find_section(doc, r"^A\.|executive summary")
    paragraphs = [b["text"] for b in blocks_of(summary, "paragraph", deep=False)
                  if not KV_LINE.match(b["lines"][0]) and not b["text"].endswith(":")]
    tables = _tables(summary)
    return {
        "description": paragraphs[0] if paragraphs else "",
        "properties": _kv_pairs(summary),
        "risks": tables[0] if tables else [],
        "qa_coverage": tables[1] if len(tables) > 1 else [],
    }


def extract_assumptions(doc):
    sec = find_section(doc, r"open questions|assumptions")
    assumptions = []
    for b in blocks_of(sec, "paragraph"):
        for m in re.finditer(r"\b(A\d+):\s*(.+?)(?=\s+A\d+:|$)", b["text"]):
            assumptions.append({"id": m.group(1), "text": m.group(2).strip()})
    questions = [i for b in blocks_of(find_section(doc, r"unresolved"), "list") for i in b["items"]]
    return assumptions, questions


def extract_deliverables(doc):
    sec = find_section(doc, r"^L\.|deliverables")
    files = []
    for b in blocks_of(sec, "code"):
        if b["lang"] in ("markdown", "md", "text", ""):
            files += [ln.strip() for ln in b["code"].splitlines() if ln.strip()]
    return files


def section_texts(doc):
    """Sections E-K as compact text, so the agent still sees ops/security/testing notes."""
    out = {}
    for sec in doc["sections"]:
        m = re.match(r"^([E-K])\.\s*(.+)$", sec["title"])
        if m:
            key = re.sub(r"\W+", "_", m.group(2).lower()).strip("_")
            out[key] = {"text": text_of(sec),
                        "tables": _tables(sec),
                        "code": [{"lang": b["lang"], "code": b["code"]} for b in blocks_of(sec, "code")]}
    return out


# ---------------------------------------------------------------- consistency checks
def check_consistency(spec, doc_text):
    """Find gaps and contradictions in the input specification (warnings, not errors)."""
    issues = []

    def issue(kind, message):
        issues.append({"check": kind, "message": message})

    reqs = spec["requirements"]
    traced = {r["id"] for r in reqs}
    for rid in sorted(set(m.group(0) for m in REQ_ID.finditer(doc_text)) - traced):
        issue("traceability", f"{rid} is mentioned in the document but has no row in the traceability matrix.")

    diagram_ids = {d["id"] for d in spec["diagrams"]}
    for r in reqs:
        for name in r["diagrams"]:
            if name not in diagram_ids:
                issue("traceability", f"{r['id']} refers to diagram '{name}', which does not exist in the views.")

    deliverables = set(spec["deliverables"])
    for r in reqs:
        for art in r["artifacts"]:
            if deliverables and art not in deliverables:
                issue("artifacts", f"{r['id']} names artifact '{art}', which is not in the deliverables list "
                                   f"({', '.join(sorted(deliverables))}).")

    doc_components = {c["name"] for c in spec["components"]}
    view_components = {a for d in spec["diagrams"] if d["kind"] == "Component" for a in d.get("artifacts", [])}
    for name in sorted(view_components - doc_components):
        issue("components", f"'{name}' appears in the component diagram but is not described in the documentation.")
    for name in sorted(doc_components - view_components):
        if view_components:
            issue("components", f"'{name}' is described in the documentation but missing from the component diagram.")

    use_cases = [uc for d in spec["diagrams"] for uc in d.get("use_cases", [])]
    covered = " ".join(r["text"].lower() for r in reqs)
    for uc in use_cases:
        if uc["label"].lower() not in covered:
            issue("traceability", f"Use case '{uc['label']}' has no matching requirement in the traceability matrix.")

    for comp in spec["components"]:
        if "technology_options" not in comp:
            issue("design", f"Component '{comp['name']}' has no detailed design section (stack, API, schema).")

    slo = re.search(r"SLO:\s*([\d.]+)%", doc_text)
    budget = re.search(r"Error budget:\s*([\d.]+)%", doc_text)
    if slo and budget and abs((100 - float(slo.group(1))) - float(budget.group(1))) > 1e-9:
        issue("sre", f"SLO {slo.group(1)}% implies an error budget of {100 - float(slo.group(1)):.2f}%, "
                     f"but the document states {budget.group(1)}%.")

    for name, sec in spec["sections"].items():
        for rows in sec["tables"]:
            if rows and all(all(not v for k, v in row.items() if k != list(row)[0]) for row in rows):
                issue("completeness", f"A table in section '{name}' has only empty cells.")
    return issues


# ---------------------------------------------------------------- main entry
def build_spec(doc_text: str, views_text: str, doc_name="Architecture_Documentation.md",
               views_name="Architecture_View.md") -> dict:
    doc = parse_markdown(doc_text)
    assumptions, questions = extract_assumptions(doc)
    preamble = text_of({"blocks": doc["blocks"], "sections": []})
    spec = {
        "meta": {
            "system": "Space Fractions",
            "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sources": [doc_name, views_name],
            "generator": "preprocess/build_spec.py (deterministic, no LLM)",
        },
        "analysis_plan": preamble,
        "overview": extract_overview(doc),
        "requirements": extract_requirements(doc),
        "components": extract_components(doc),
        "diagrams": parse_views(views_text),
        "sections": section_texts(doc),
        "assumptions": assumptions,
        "open_questions": questions,
        "deliverables": extract_deliverables(doc),
    }
    spec["consistency_issues"] = check_consistency(spec, doc_text)
    return spec


def summary(spec: dict) -> str:
    kinds = {}
    for d in spec["diagrams"]:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    lines = [
        f"requirements: {len(spec['requirements'])} ({', '.join(r['id'] for r in spec['requirements'])})",
        f"components:   {len(spec['components'])} ({', '.join(c['name'] for c in spec['components'])})",
        f"diagrams:     {len(spec['diagrams'])} blocks, {len(kinds)} kinds "
        f"({', '.join(f'{k} x{v}' if v > 1 else k for k, v in kinds.items())})",
        f"deliverables: {len(spec['deliverables'])} files",
        f"issues found: {len(spec['consistency_issues'])}",
    ]
    lines += [f"  - [{i['check']}] {i['message']}" for i in spec["consistency_issues"]]
    return "\n".join(lines)


def to_json(spec: dict) -> str:
    return json.dumps(spec, indent=2, ensure_ascii=False)
