"""Turn agent events into readable text lines (shared by the command line and the GUI)."""


def format_event(kind: str, data: dict) -> str:
    if kind == "start":
        return (f"== Agent start | model {data['model']} | budget for all runs ${data['budget_usd']:.2f}"
                f" | already spent ${data['prior_spent_usd']:.4f}\n   workspace: {data['workspace']}")
    if kind == "spec":
        return f"== Specification converted -> {data['path']}\n{data['summary']}"
    if kind == "llm":
        text = (data["text"] or "").strip().replace("\n", " ")
        lines = [f"\n[step {data['step']}] model -> {data['tool_calls'] or 'text only'}"
                 f"  (call ${data['call_cost']:.4f})"]
        if text:
            lines.append(f"   says: {text[:300]}")
        lines.append(f"   total: {data['total']}")
        return "\n".join(lines)
    if kind == "tool":
        first = data["output"].splitlines()[0] if data["output"] else ""
        return f"   tool {data['name']}({data['args']})\n     -> {first[:200]}"
    if kind == "verify":
        verdict = "PASSED" if data["ok"] else "REJECTED finish"
        return f"   == verification gate: {verdict}\n" + "\n".join("      " + l for l in data["report"].splitlines())
    if kind == "end":
        return f"\n== {data['status'].upper()}: {data['summary']}\n   {data['cost']}"
    return f"{kind}: {data}"
