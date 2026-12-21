"""Tests for the spec preprocessor, run on the real Task 1 input files."""
import json
from pathlib import Path

import pytest

from preprocess.build_spec import build_spec, to_json
from preprocess.markdown_parser import parse_markdown
from preprocess.plantuml_parser import parse_diagram

INPUTS = Path(__file__).resolve().parent.parent / "inputs"


@pytest.fixture(scope="module")
def spec():
    return build_spec((INPUTS / "Architecture_Documentation.md").read_text(encoding="utf-8"),
                      (INPUTS / "Architecture_View.md").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- generic parsers
def test_markdown_tree_tables_and_code():
    md = "# A. Top\nintro\n| Col | X |\n| --- | --- |\n| 1 | 2 |\n## Sub\n* a\n* b\n```sql\nSELECT 1;\n```\n"
    root = parse_markdown(md)
    top = root["sections"][0]
    assert top["title"] == "A. Top"
    assert top["blocks"][1] == {"type": "table", "rows": [{"Col": "1", "X": "2"}]}
    sub = top["sections"][0]
    assert sub["blocks"][0]["items"] == ["a", "b"]
    assert sub["blocks"][1] == {"type": "code", "lang": "sql", "code": "SELECT 1;"}


def test_plantuml_transition_vs_message():
    d = parse_diagram("@startuml S\nstate A\nstate B\nA --> B : go()\n@enduml")
    assert d["transitions"] == [{"from": "A", "to": "B", "trigger": "go()"}]
    d = parse_diagram("@startuml Q\nparticipant U\nparticipant G\nU->>G: play()\n@enduml")
    assert d["messages"] == [{"from": "U", "to": "G", "text": "play()"}]


def test_unknown_lines_are_reported_not_lost():
    assert parse_diagram("@startuml X\nskinparam foo bar\n@enduml")["unparsed"] == ["skinparam foo bar"]


# ---------------------------------------------------------------- real Task 1 inputs
def test_all_diagrams_parsed_completely(spec):
    kinds = [d["kind"] for d in spec["diagrams"]]
    assert len(spec["diagrams"]) == 13          # 11 kinds; sequence and collaboration have 2 each
    assert len(set(kinds)) == 11
    assert not any("unparsed" in d for d in spec["diagrams"])


def test_use_cases_classes_states(spec):
    by_id = {d["id"]: d for d in spec["diagrams"]}
    assert [u["id"] for u in by_id["UseCaseDiagram"]["use_cases"]] == \
        ["PlayGame", "ViewScore", "UpdateQuestions", "ViewHelp"]
    game = next(c for c in by_id["ClassDiagram"]["classes"] if c["name"] == "Game")
    assert [m["name"] for m in game["methods"]] == ["play", "viewScore"]
    assert by_id["StateDiagram"]["states"] == ["Playing", "Paused", "GameOver"]
    assert {"from": "Paused", "to": "Playing", "trigger": "resume()"} in by_id["StateDiagram"]["transitions"]
    assert len(by_id["SequenceDiagram1"]["messages"]) == 8
    assert by_id["ActivityDiagram"]["flow"][0] == "start" and by_id["ActivityDiagram"]["flow"][-1] == "stop"


def test_requirements_and_components(spec):
    assert [r["id"] for r in spec["requirements"]] == ["FR-1", "NFR-1", "ASR-1"]
    assert spec["requirements"][2]["artifacts"] == ["sql/question_ddl.sql"]
    assert [c["name"] for c in spec["components"]] == ["GameComponent", "QuestionComponent", "UserComponent"]
    game = spec["components"][0]
    assert len(game["technology_options"]) == 12 and game["recommended_stack"][0] == "Node.js 18"
    assert {i["lang"] for i in game["interfaces"]} == {"yml", "proto"}
    assert "CREATE TABLE games" in game["data_schema"][0]
    assert spec["overview"]["properties"]["Chosen architectural style"] == "Microservices"
    assert [a["id"] for a in spec["assumptions"]] == ["A1", "A2"]
    assert "sql/game_ddl.sql" in spec["deliverables"]


def test_consistency_issues_found(spec):
    messages = " ".join(i["message"] for i in spec["consistency_issues"])
    assert "ASR-2" in messages                        # used but not traced
    assert "sql/question_ddl.sql" in messages         # artifact name mismatch
    assert "AdminComponent" in messages               # in diagram, not in documentation
    assert "View Help" in messages                    # use case without requirement
    assert "0.01%" in messages                        # SLO vs error budget


def test_output_is_valid_json(spec):
    assert json.loads(to_json(spec))["meta"]["system"] == "Space Fractions"
