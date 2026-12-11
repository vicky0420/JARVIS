"""
JARVIS Teach Mode
Manages reusable workflows in the local Skill Library.
Includes guarded browser replay for recorded navigation links.
"""

PLUGIN = {
    "name": "teach_mode",
    "description": (
        "Manage reusable JARVIS workflows. Actions: save, list, view, "
        "delete, dry_run, replay. Replay initially supports recorded "
        "navigation links on IANA and ICANN domains only."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "Operation: save, list, view, delete, dry_run, or replay."
                )
            },
            "name": {
                "type": "STRING",
                "description": "Name of the saved workflow."
            },
            "description": {
                "type": "STRING",
                "description": "Short explanation of the workflow."
            },
            "steps_json": {
                "type": "STRING",
                "description": "JSON array of workflow steps for save."
            },
            "browser": {
                "type": "STRING",
                "description": "Browser to use; defaults to Edge."
            }
        },
        "required": ["action"]
    }
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    import json
    import sys
    from pathlib import Path
    from urllib.parse import urlparse

    params = parameters or {}
    action = str(params.get("action", "")).strip().lower()
    name = str(params.get("name", "")).strip()
    description = str(params.get("description", "")).strip()

    project_root = Path(__file__).resolve().parent.parent

    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    try:
        from skills.skill_manager import (
            save_skill,
            load_skill,
            list_skills,
            delete_skill,
        )

        if action == "save":
            if not name:
                return "Please provide a workflow name."

            try:
                steps = json.loads(str(params.get("steps_json", "[]")))
            except json.JSONDecodeError as exc:
                return f"Invalid steps_json: {exc}"

            if not isinstance(steps, list):
                return "steps_json must be a JSON array."

            save_skill(name, description, steps)
            return f"Workflow '{name}' saved as a draft. It has not been executed."

        if action == "list":
            skills = list_skills()
            if not skills:
                return "Your Skill Library is empty."

            return "\n".join(
                ["Saved JARVIS workflows:"] + [
                    f"- {s['name']} | Status: {s['status']} | "
                    f"Steps: {s['step_count']} | {s['description']}"
                    for s in skills
                ]
            )

        if action == "view":
            if not name:
                return "Please provide the workflow name."

            skill = load_skill(name)
            return (
                f"Workflow: {skill.get('name', name)}\n"
                f"Description: {skill.get('description', '')}\n"
                f"Status: {skill.get('status', 'draft')}\n"
                f"Steps:\n{json.dumps(skill.get('steps', []), indent=2)}"
            )

        if action == "delete":
            if not name:
                return "Please provide the workflow name."

            return (
                f"Workflow '{name}' deleted."
                if delete_skill(name)
                else f"No saved workflow named '{name}' was found."
            )

        if action not in ("dry_run", "replay"):
            return "Unknown action. Choose save, list, view, delete, dry_run, or replay."

        if not name:
            return "Please provide the workflow name."

        skill = load_skill(name)
        steps = skill.get("steps", [])

        if not isinstance(steps, list) or not steps:
            return "This workflow has no steps to process."

        allowed_hosts = {"iana.org", "www.iana.org", "icann.org", "www.icann.org"}
        validated = []

        # Validate the entire workflow before performing any browser action.
        for index, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                return f"Step {index}: invalid step format."

            if str(step.get("action", "")).lower() != "click":
                return (
                    f"Step {index}: blocked. This version supports recorded "
                    "link clicks only."
                )

            element = step.get("element", {})
            if not isinstance(element, dict) or str(element.get("tag", "")).lower() != "a":
                return f"Step {index}: blocked. The recorded element is not a link."

            text = str(element.get("text", "")).strip()
            page_url = str(step.get("pageUrl", "")).strip()
            target_url = str(step.get("targetUrl", "")).strip()

            if not text or not page_url or not target_url:
                return f"Step {index}: missing link text, page URL, or target URL."

            for value, label in ((page_url, "pageUrl"), (target_url, "targetUrl")):
                parsed = urlparse(value)
                host = (parsed.hostname or "").lower()

                if (
                    parsed.scheme not in ("http", "https")
                    or host not in allowed_hosts
                    or parsed.username
                    or parsed.password
                ):
                    return (
                        f"Step {index}: blocked unsafe {label}: {value}. "
                        "Initial replay is limited to IANA and ICANN websites."
                    )

            validated.append({
                "text": text,
                "page_url": page_url,
                "target_url": target_url,
            })

        if action == "dry_run":
            lines = [
                f"DRY RUN: '{skill.get('name', name)}'",
                f"Validated {len(validated)} steps. Nothing was clicked."
            ]
            for i, step in enumerate(validated, start=1):
                lines.append(
                    f"{i}. Open {step['page_url']} -> click link "
                    f"'{step['text']}' -> expect {step['target_url']}"
                )
            return "\n".join(lines)

        browser = str(params.get("browser", "edge")).strip().lower() or "edge"

        # Reuse the existing JARVIS browser controller and session.
        import actions.browser_control as browser_module
        registry = browser_module._registry
        session = registry.get(browser)

        async def replay_one(item):
            page = await session._get_page()

            # Navigate to the recorded source page before locating the link.
            await page.goto(
                item["page_url"],
                wait_until="domcontentloaded",
                timeout=30000
            )

            # Match the recorded link text AND its expected destination.
            # This disambiguates pages containing multiple links named ICANN.
            expected_target = item["target_url"]
            links = page.locator("a").filter(has_text=item["text"])
            matching = []

            for link_index in range(await links.count()):
                candidate = links.nth(link_index)
                candidate_text = " ".join(
                    (await candidate.inner_text()).split()
                )
                href = await candidate.get_attribute("href") or ""

                try:
                    resolved_href = await page.evaluate(
                        "(href) => new URL(href, location.href).href", href
                    )
                except Exception:
                    continue

                expected_parts = urlparse(expected_target)
                href_parts = urlparse(resolved_href)

                same_destination = (
                    (href_parts.hostname or "").lower().removeprefix("www.")
                    == (expected_parts.hostname or "").lower().removeprefix("www.")
                    and href_parts.path.rstrip("/")
                    == expected_parts.path.rstrip("/")
                    and href_parts.scheme in ("http", "https")
                    and expected_parts.scheme in ("http", "https")
                )

                if (
                    candidate_text == item["text"]
                    and same_destination
                ):
                    matching.append(candidate)

            if len(matching) > 1:
                # Prefer HTTPS when equivalent HTTP/HTTPS links exist.
                secure_matches = []
                for candidate in matching:
                    href = await candidate.get_attribute("href") or ""
                    resolved = await page.evaluate(
                        "(href) => new URL(href, location.href).href", href
                    )
                    if urlparse(resolved).scheme == "https":
                        secure_matches.append(candidate)

                if len(secure_matches) == 1:
                    matching = secure_matches

            if len(matching) != 1:
                raise RuntimeError(
                    f"Expected one unambiguous link named '{item['text']}' "
                    f"pointing to {expected_target}, found {len(matching)}. "
                    "Stopped to avoid clicking the wrong link."
                )

            link = matching[0]

            # Recheck that the selected element is still a link.
            if await link.evaluate("(el) => el.tagName.toLowerCase()") != "a":
                raise RuntimeError("Selected element is not a link.")

            await link.click(timeout=8000)
            try:
                await page.wait_for_load_state(
                    "domcontentloaded", timeout=10000
                )
            except Exception:
                pass

            await page.wait_for_timeout(300)
            actual = page.url
            expected = urlparse(item["target_url"])
            actual_parts = urlparse(actual)

            expected_host = (expected.hostname or "").lower()
            actual_host = (actual_parts.hostname or "").lower()

            # Accept the known IANA RFC 2606 redirect to RFC Editor.
            valid_redirect = (
                expected_host == "www.iana.org"
                and expected.path.rstrip("/") == "/go/rfc2606"
                and actual_host == "www.rfc-editor.org"
                and actual_parts.path.rstrip("/") == "/info/rfc2606"
            )

            exact_destination = (
                actual_host == expected_host
                and actual_parts.path.rstrip("/") == expected.path.rstrip("/")
            )

            if not (exact_destination or valid_redirect):
                raise RuntimeError(
                    f"Navigation verification failed. Expected "
                    f"{item['target_url']}; reached {actual}"
                )

            return actual

        results = [
            f"Replaying '{skill.get('name', name)}' in {browser}..."
        ]

        for index, item in enumerate(validated, start=1):
            try:
                actual_url = session.run(replay_one(item), timeout=45)
                results.append(
                    f"Step {index}/{len(validated)}: OK - {actual_url}"
                )
            except Exception as exc:
                results.append(
                    f"STOPPED at step {index}/{len(validated)}: {exc}"
                )
                results.append("Remaining steps were not executed.")
                return "\n".join(results)

        results.append("Replay completed successfully.")
        return "\n".join(results)

    except FileNotFoundError as exc:
        return str(exc)
    except Exception as exc:
        return f"Teach Mode error: {exc}"




