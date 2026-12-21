"""Build the agent's task (the first user message) from the structured spec.

The spec says WHAT the system is (requirements, components, diagrams).
This module adds HOW to build it here: the target platform, the project layout,
and how to verify the result. The JSON goes at the end, so the fixed instructions
form a stable prefix (good for DeepSeek's context cache).
"""
import json

TARGET_PROFILE = """\
TARGET PLATFORM (chosen by the project owner; it replaces the document's web/microservice stack):
- A desktop application in Python 3.10+ using only the standard library: tkinter for the UI and
  sqlite3 for storage. pytest is the only extra dependency (for tests).
- Keep the document's logical architecture: one Python subpackage per component - game
  (GameComponent), questions (QuestionComponent), users (UserComponent), admin (AdminComponent) -
  that talk through small, explicit interfaces, as in the component and sequence diagrams."""

BEHAVIOUR = """\
REQUIRED BEHAVIOUR (from the diagrams):
- Screens: intro (short animated title on a tkinter Canvas, replacing the intro movie), main menu,
  help, game, score/ending screen with feedback, admin.
- Play Game (SequenceDiagram1): show a fraction question with multiple-choice options, check the
  answer, show the result, update the score.
- Game states exactly as in StateDiagram: Playing, Paused (pause/resume) and GameOver. Invalid
  transitions raise an error. Follow ActivityDiagram: play -> game over? -> calculate score ->
  display score.
- View Score and View Help for the end user.
- The UI must respect the state machine: while Paused, disable answering and ending the game
  (resume first). Show correct-answer feedback in green and wrong-answer feedback in red.
- Admin: Update Questions (add, edit, delete), protected by an admin PIN stored as a salted hash
  (security, ASR-2). Questions are kept in SQLite (data durability, ASR-1). Ship at least 10 seed
  questions suitable for grade 6 (equivalent fractions, simplifying, comparing, adding).
- Classes Game, Question, User and Admin with the attributes and methods of ClassDiagram."""

LAYOUT = """\
PROJECT LAYOUT (create these top-level items):
  main.py            entry point: `python main.py` opens the game window
  space_fractions/   the package (component subpackages + a ui subpackage)
  tests/             pytest tests for all non-UI logic: models, state machine, scoring, answer
                     checking, question repository (use a temporary database), admin PIN.
                     Plus tests/test_ui_smoke.py: create the app with a temporary database and a
                     withdrawn window, show every screen once, then destroy it - without calling
                     mainloop(). Skip it (pytest.skip) if tkinter cannot open a display.
  requirements.txt   pytest>=8 only (no exact pin)
  README.md          how to run and test; component-to-module mapping; traceability table
                     (requirement or use case -> module -> test); section "Deviations from the
                     specification" (document's stack vs chosen, with reasons); section
                     "Specification issues" (each consistency issue below and how you handled it)
  Dockerfile         runs the test suite (optional, keep it short)
The full specification is included at the end of this message (also saved as docs/spec.json):
do not read or rewrite that file."""

RULES = """\
RULES
- UI code imports the logic, never the other way round. Tests must not need a display.
- Never run main.py or anything that opens a window. Verify with `python -m pytest -q` and fix
  failures until all tests pass.
- Screens that schedule after() callbacks must cancel them when the screen is closed.
- When you call finish, the harness verifies the project itself: it runs the tests AND starts
  main.py for a few seconds. If the app crashes or prints a traceback, finish is rejected and
  you get the error to fix.
- Write each file completely in a single write_file call (no placeholders). Use edit_file for fixes.
- When everything passes, call finish with a short summary."""


def compact_spec(spec: dict) -> dict:
    """Drop parts the agent does not need (raw PlantUML source, analysis notes) to save tokens."""
    slim = {k: v for k, v in spec.items() if k not in ("analysis_plan", "meta")}
    slim["diagrams"] = [{k: v for k, v in d.items() if k != "source"} for d in spec["diagrams"]]
    return slim


def build_task(spec: dict) -> str:
    system = spec.get("meta", {}).get("system", "the system")
    header = (f"Generate a complete, working software project for {system}: "
              f"{spec['overview'].get('description', '')}")
    spec_json = json.dumps(compact_spec(spec), ensure_ascii=False, separators=(",", ":"))
    return "\n\n".join([header, TARGET_PROFILE, BEHAVIOUR, LAYOUT, RULES,
                        "SPECIFICATION (JSON):\n" + spec_json])


FOLLOW_UP = """\
FOLLOW-UP TASK. This workspace contains a project generated earlier for {system} (the
specification is in docs/spec.json, the overview in README.md). A reviewer tested it and asks
for these changes:

{instructions}

How to work:
- Start with list_dir, then read only the files you need. Make focused changes with edit_file;
  do not regenerate or restructure the project.
- Keep the tests and README.md consistent with your changes. Add or update tests where the
  change can be tested without a display.
- Platform rules are unchanged: Python standard library (tkinter, sqlite3), pytest only.
  Never run main.py; verify with `python -m pytest -q`.
- When you call finish, the harness runs the tests and starts main.py for a few seconds; if
  that fails, finish is rejected and you get the error to fix."""


def build_followup_task(instructions: str, system: str = "Space Fractions") -> str:
    return FOLLOW_UP.format(system=system, instructions=instructions.strip())
