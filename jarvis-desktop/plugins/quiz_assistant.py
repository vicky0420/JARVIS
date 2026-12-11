
"""
JARVIS Quiz Assistant
Reads text from JARVIS's managed browser session
or accepts a manually supplied practice question.
"""

PLUGIN = {
    "name": "quiz_assistant",
    "description": (
        "Use this tool to read the current page text from JARVIS's managed "
        "browser session for a practice quiz, or analyze a supplied practice "
        "question. Use mode='read_page' to read the page and mode='analyze' "
        "to prepare a supplied question for analysis."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {
                "type": "STRING",
                "description": "Use read_page or analyze."
            },
            "question": {
                "type": "STRING",
                "description": "The practice quiz question, if supplied."
            },
            "options": {
                "type": "STRING",
                "description": "The answer choices, if supplied."
            },
            "browser": {
                "type": "STRING",
                "description": "Optional browser name: chrome or edge."
            }
        },
        "required": ["mode"]
    }
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    import importlib.util
    from pathlib import Path

    mode = str(parameters.get("mode", "analyze")).strip().lower()
    question = str(parameters.get("question", "")).strip()
    options = str(parameters.get("options", "")).strip()
    browser = str(parameters.get("browser", "")).strip().lower()

    if mode == "read_page":
        try:
            project_root = Path(__file__).resolve().parent.parent
            controller_path = project_root / "actions" / "browser_control.py"

            
            import sys

            module = sys.modules.get("actions.browser_control")

            if module is None:
                return (
                    "Browser controller module not found. "
                    "Please check how JARVIS loads browser actions."
                )

            registry = module._registry

            if not registry.has(browser or None):
                return (
                    "No managed browser session is active. "
                    "Open the practice quiz using JARVIS's browser controls first."
                )

            session = registry.get(browser or None)
            page_text = session.run(session.get_text())


            if not page_text or not str(page_text).strip():
                return "I could not find readable text on the current page."

            result = (
                "Text extracted from the current managed browser page:\n\n"
                + str(page_text)[:12000]
                + "\n\nUse this text to identify the practice question and its "
                "answer options. Ask me to clarify if multiple questions appear."
            )

        except Exception as exc:
            return (
                "I could not read the browser page. "
                "Please check that JARVIS's browser session is running. "
                f"Details: {exc}"
            )

    elif mode == "analyze":
        if not question:
            return "Sir, please provide the practice quiz question first."

        result = (
            "Practice question:\n" + question
            + "\n\nAnswer choices:\n"
            + (options if options else "No choices provided.")
            + "\n\nAnalyze the question, identify the most likely answer, "
            "and explain the reasoning. If the information is insufficient, "
            "ask for clarification rather than guessing."
        )

    else:
        return "Unknown mode. Please use read_page or analyze."

    if player:
        try:
            player.write_log("JARVIS: Quiz assistant completed its request.")
        except Exception:
            pass

    return result
