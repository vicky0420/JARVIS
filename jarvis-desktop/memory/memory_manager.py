import json
import re
from datetime import datetime
from threading import Lock
from pathlib import Path
import sys


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR          = get_base_dir()
MEMORY_PATH       = BASE_DIR / "memory" / "long_term.json"
RECENT_CONVO_PATH = BASE_DIR / "memory" / "recent_conversation.json"
_lock             = Lock()
MAX_VALUE_LENGTH  = 380

# ── Why there are two very different numbers here ────────────────────────────
#
# There used to be one: MEMORY_MAX_CHARS = 2200, applied to the whole store. It
# was a *storage* limit, and it existed only because the entire memory was
# pasted into the system prompt on every connect — so growing the memory grew
# every single request. When it filled, _trim_to_limit() deleted the oldest
# entries and printed one line to a console nobody reads. A memory described as
# "deeply remembers projects, preferences and personal context" was in practice
# two pages long, and quietly forgot your sister's name after a few weeks.
#
# Storage and prompt budget are now separate concerns:
#
#   MEMORY_MAX_CHARS  — a runaway guard, not a feature limit. Nothing normal
#                       reaches it; a bug writing in a loop does.
#   PROMPT_CORE_CHARS — what actually rides in the system prompt every session.
#                       Smaller than the old whole-memory dump, so sessions
#                       start *faster* than before, not slower.
#
# Everything above the core stays on disk and is fetched on demand by the
# recall_memory tool — see search_memory() and format_memory_for_prompt().
MEMORY_MAX_CHARS  = 200_000
PROMPT_CORE_CHARS = 1200
PROMPT_INDEX_CHARS = 420
# Most entries any one category may contribute to the core block, so a person
# with forty stored preferences still gets their sister into the prompt.
PROMPT_MAX_PER_CATEGORY = 6

def _empty_memory() -> dict:
    return {
        "directives":       {},
        "lessons":          {},
        "trusted_contacts": {},
        "identity":         {},
        "preferences":      {},
        "projects":         {},
        "relationships":    {},
        "wishes":           {},
        "notes":            {},
    }

def load_memory() -> dict:
    if not MEMORY_PATH.exists():
        return _empty_memory()
    with _lock:
        try:
            data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                base = _empty_memory()
                for key in base:
                    if key not in data:
                        data[key] = {}
                return data
            return _empty_memory()
        except Exception as e:
            print(f"[Memory] ⚠️ Load error: {e}")
            return _empty_memory()

def _all_entries(memory: dict) -> list[tuple]:
    entries = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append((cat, key, entry))
    return entries


# Set by main.py so a trim can reach the activity log. Deleting something a
# person told you and mentioning it only on stdout is how a memory loses trust.
_trim_notifier = None


def set_trim_notifier(fn) -> None:
    """Register a callable(str) that surfaces trims to the user."""
    global _trim_notifier
    _trim_notifier = fn


def _trim_to_limit(memory: dict) -> dict:
    if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
        return memory
    entries = _all_entries(memory)
    entries.sort(key=lambda t: t[2].get("updated", "0000-00-00"))
    dropped = []
    protected = {"directives", "lessons", "trusted_contacts", "identity"}
    for cat, key, _ in entries:
        if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
            break
        if cat in protected:
            continue
        del memory[cat][key]
        dropped.append(f"{cat}/{key}")
        print(f"[Memory] 🗑️  Trimmed {cat}/{key}")
    if dropped and _trim_notifier:
        try:
            _trim_notifier(
                f"SYS: Memory full — forgot {len(dropped)} oldest entries "
                f"({', '.join(dropped[:3])}{'…' if len(dropped) > 3 else ''})"
            )
        except Exception:
            pass
    return memory

def save_memory(memory: dict) -> None:
    if not isinstance(memory, dict):
        return
    memory = _trim_to_limit(memory)
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        MEMORY_PATH.write_text(
            json.dumps(memory, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )


def _truncate_value(val: str) -> str:
    if isinstance(val, str) and len(val) > MAX_VALUE_LENGTH:
        return val[:MAX_VALUE_LENGTH].rstrip() + "…"
    return val


def _recursive_update(target: dict, updates: dict) -> bool:
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, dict) and "value" not in value:
            if key not in target or not isinstance(target[key], dict):
                target[key] = {}
                changed = True
            if _recursive_update(target[key], value):
                changed = True
        else:
            new_val  = _truncate_value(str(value["value"] if isinstance(value, dict) else value))
            entry    = {"value": new_val, "updated": datetime.now().strftime("%Y-%m-%d")}
            existing = target.get(key, {})
            if not isinstance(existing, dict) or existing.get("value") != new_val:
                target[key] = entry
                changed = True
    return changed


def update_memory(memory_update: dict) -> dict:
    if not isinstance(memory_update, dict) or not memory_update:
        return load_memory()
    memory = load_memory()
    if _recursive_update(memory, memory_update):
        save_memory(memory)
        print(f"[Memory] 💾 Saved: {list(memory_update.keys())}")
    return memory

def _entry_value(entry) -> str:
    """Accept both the {'value': ..., 'updated': ...} shape and a bare string,
    because early versions of the store wrote plain strings."""
    if isinstance(entry, dict):
        return str(entry.get("value", "") or "").strip()
    return str(entry or "").strip()


def _pretty(key: str) -> str:
    return key.replace("_", " ").strip()


# Identity is always in the prompt; these categories compete for the remaining
# budget by recency.
_CATEGORY_LABELS = {
    "preferences":   "Preferences",
    "projects":      "Active projects / goals",
    "relationships": "People in their life",
    "wishes":        "Wishes / plans",
    "notes":         "Notes",
}

_IDENTITY_FIELDS = ["name", "age", "birthday", "city", "job",
                    "language", "school", "nationality"]


def _effective_language_directive(memory: dict | None) -> str:
    """Return locked language name if a directive locks the conversation language."""
    if not memory:
        return ""
    directives = memory.get("directives", {}) or {}
    for k, entry in directives.items():
        val = _entry_value(entry)
        low_k = str(k).lower()
        low_v = val.lower()
        if "lang" in low_k or "language" in low_v:
            # e.g. language_lock="english" or "Always reply in English unless asked"
            for candidate in ("English", "Hindi", "Hinglish", "Marathi", "Tamil", "Telugu", "Gujarati", "Spanish", "French", "German"):
                if candidate.lower() in low_v:
                    return candidate
            if val and len(val.split()) <= 2:
                return val.strip().title()
    return ""


def _recent_conversation_lines(memory: dict | None, max_sessions: int = 3, max_turns: int = 8) -> list[str]:
    out: list[str] = []
    sessions = (memory or {}).get("sessions", []) if isinstance(memory, dict) else []
    if isinstance(sessions, list) and sessions:
        for s in sessions[-max_sessions:]:
            if isinstance(s, dict):
                dt = str(s.get("date") or "").strip()
                sm = str(s.get("summary") or "").strip()
                if sm:
                    out.append(f"  - Session ({dt}): {sm}")
    turns = load_recent_turns(limit=max_turns)
    if turns:
        out.append("  Recent exchanges from before restart:")
        for t in turns:
            sp = str(t.get("speaker") or "User").strip()
            tx = str(t.get("text") or "").strip()
            if tx:
                out.append(f"    {sp}: {tx[:180]}")
    return out


def format_memory_for_prompt(memory: dict | None) -> str:
    """Build the memory block that goes into the system prompt."""
    if not memory:
        return ""

    directive_lines: list[str] = []
    directives = memory.get("directives", {}) or {}
    for key, entry in directives.items():
        val = _entry_value(entry)
        if val:
            directive_lines.append(f"  - {_pretty(key).title()}: {val}")

    lesson_items: list[tuple[int, str, str, str]] = []
    lessons = memory.get("lessons", {}) or {}
    for key, entry in lessons.items():
        val = _entry_value(entry)
        if not val:
            continue
        hits = int(entry.get("hits", 1)) if isinstance(entry, dict) else 1
        updated = (entry.get("updated", "") if isinstance(entry, dict) else "") or "0000-00-00"
        mistake = (entry.get("mistake", "") if isinstance(entry, dict) else "") or ""
        lesson_items.append((hits, updated, key, f"{val}" + (f" (avoid repeating: {mistake})" if mistake else "")))
    lesson_items.sort(key=lambda t: (t[0], t[1]), reverse=True)
    lesson_lines = [
        f"  - {_pretty(k).title()}: {txt}"
        for _hits, _upd, k, txt in lesson_items[:10]
    ]

    trusted_lines: list[str] = []
    trusted = memory.get("trusted_contacts", {}) or {}
    for _k, entry in list(trusted.items())[:15]:
        if isinstance(entry, dict) and entry.get("number"):
            cname = str(entry.get("name") or "").strip()
            cnum = str(entry.get("number") or "").strip()
            trusted_lines.append(f"  - {cname}: {cnum}" if cname else f"  - {cnum}")

    convo_lines = _recent_conversation_lines(memory)

    core_lines: list[str] = []

    # 1. Identity - always, in full
    identity = memory.get("identity", {}) or {}
    locked_lang = _effective_language_directive(memory)
    for field in _IDENTITY_FIELDS:
        val = _entry_value(identity.get(field))
        if not val:
            continue
        if field == "language":
            if locked_lang:
                core_lines.append(
                    f"Language lock active: {locked_lang} (strictly obey [STANDING USER INSTRUCTIONS] over past {val} usage)"
                )
            else:
                core_lines.append(
                    f"Has spoken to you in: {val} (an observation about the past — "
                    f"always answer in the language of their CURRENT message)")
        else:
            core_lines.append(f"{field.title()}: {val}")
    for key, entry in identity.items():
        if key in _IDENTITY_FIELDS:
            continue
        val = _entry_value(entry)
        if val:
            core_lines.append(f"{_pretty(key).title()}: {val}")

    # 2. Everything else, most recently updated first
    rest: list[tuple[str, str, str, str]] = []   # (updated, cat, key, value)
    for cat in _CATEGORY_LABELS:
        for key, entry in (memory.get(cat, {}) or {}).items():
            val = _entry_value(entry)
            if not val:
                continue
            updated = (entry.get("updated", "") if isinstance(entry, dict) else "") or "0000-00-00"
            rest.append((updated, cat, key, val))
    rest.sort(key=lambda t: t[0], reverse=True)

    used    = sum(len(l) + 1 for l in core_lines)
    shown: dict[str, list[str]] = {}
    overflow: dict[str, list[str]] = {}

    # Recency decides order, but no single category may take the whole budget.
    # Without the cap, someone with forty stored preferences gets a prompt that
    # is forty preferences and not one person's name — the categories that
    # matter most in conversation are also the ones that change least often, so
    # pure recency systematically buries them.
    per_cat_used: dict[str, int] = {}
    for _updated, cat, key, val in rest:
        line = f"  - {_pretty(key).title()}: {val}"
        if (per_cat_used.get(cat, 0) < PROMPT_MAX_PER_CATEGORY
                and used + len(line) + 1 <= PROMPT_CORE_CHARS):
            shown.setdefault(cat, []).append(line)
            per_cat_used[cat] = per_cat_used.get(cat, 0) + 1
            used += len(line) + 1
        else:
            overflow.setdefault(cat, []).append(_pretty(key))

    # The index is a table of contents, so it is interleaved across categories
    # rather than continuing in recency order. Sorted by recency it would list
    # twenty-four preferences before the first relationship, and the one entry
    # the index exists for — the old fact the model has no other way to know
    # about — would fall off the end.
    indexed: list[str] = []
    if overflow:
        cats  = [c for c in _CATEGORY_LABELS if overflow.get(c)]
        cursor = {c: 0 for c in cats}
        while cats:
            for cat in list(cats):
                i = cursor[cat]
                if i >= len(overflow[cat]):
                    cats.remove(cat)
                    continue
                indexed.append(overflow[cat][i])
                cursor[cat] = i + 1

    for cat, label in _CATEGORY_LABELS.items():
        if shown.get(cat):
            core_lines.append("")
            core_lines.append(f"{label}:")
            core_lines.extend(shown[cat])

    if not directive_lines and not lesson_lines and not core_lines and not indexed and not convo_lines and not trusted_lines:
        return ""

    out: list[str] = []
    if directive_lines:
        out.append(
            "[STANDING USER INSTRUCTIONS — DEFAULT RULES TO OBEY]\n"
            "Obey every rule below strictly so you never drift or forget. If the "
            "user explicitly tells you to switch languages or change a rule right now, "
            "follow their live command immediately:"
        )
        out.extend(directive_lines)
        out.append("")

    if lesson_lines:
        out.append(
            "[LEARNED LESSONS FROM PAST MISTAKES — DO NOT REPEAT]\n"
            "The user corrected these behaviors previously. Never repeat them:"
        )
        out.extend(lesson_lines)
        out.append("")

    if convo_lines:
        out.append("[RECENT CONVERSATIONS — MEMORY ACROSS RESTARTS]")
        out.extend(convo_lines)
        out.append("")

    if trusted_lines:
        out.append(
            "[TRUSTED PHONE CONTACTS — ALREADY CONFIRMED]\n"
            "Calling these numbers does NOT require asking confirmation again:"
        )
        out.extend(trusted_lines)
        out.append("")

    if core_lines or indexed:
        out.extend([
            "[WHAT YOU KNOW ABOUT THIS PERSON — use naturally, never recite like a list]",
            *core_lines,
        ])

    # 3. The index of what is on disk but not in this prompt
    if indexed:
        budget, names = PROMPT_INDEX_CHARS, []
        for n in indexed:
            if budget - len(n) - 2 < 0:
                break
            names.append(n)
            budget -= len(n) + 2
        if names:
            out.append("")
            out.append(
                "[ALSO REMEMBERED — values not shown here. Call recall_memory "
                "with a keyword to read any of these before saying you do not know]"
            )
            out.append(", ".join(names)
                       + (f" (+{len(indexed) - len(names)} more)"
                          if len(indexed) > len(names) else ""))

    return "\n".join(out) + "\n"


# ── Recall ────────────────────────────────────────────────────────────────────

def _score(query_words: list[str], cat: str, key: str, value: str) -> int:
    """Cheap lexical relevance. No embeddings, no network, no model call - this
    runs in well under a millisecond, which is the entire point: recall must
    cost one model round trip, never two."""
    hay_key = _pretty(key).lower()
    hay_val = value.lower()
    score   = 0
    for w in query_words:
        if not w:
            continue
        if w == hay_key:
            score += 10
        elif w in hay_key:
            score += 6
        if w in hay_val:
            score += 3
        if w in cat:
            score += 1
    return score


def search_memory(query: str, limit: int = 8) -> str:
    """Find stored facts matching `query`. Backs the recall_memory tool.

    An empty query is treated as "show me everything you know", capped - the
    model asks that when the user says "what do you remember about me?"."""
    memory = load_memory()
    words  = [w for w in re.split(r"[^\w]+", (query or "").lower()) if len(w) > 1]

    rows: list[tuple[int, str, str, str]] = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue                     # skip 'sessions', which is a list
        for key, entry in items.items():
            val = _entry_value(entry)
            if not val:
                continue
            s = _score(words, cat, key, val) if words else 1
            if s > 0:
                rows.append((s, cat, key, val))

    if not rows:
        return (f"Nothing stored about '{query}'." if query
                else "I have not stored anything about this person yet.")

    rows.sort(key=lambda r: (-r[0], r[2]))
    lines = [f"{cat}/{_pretty(key)}: {val}" for _s, cat, key, val in rows[:max(1, limit)]]
    head  = (f"Stored facts matching '{query}':" if query
             else "Everything currently stored:")
    more  = (f"\n(+{len(rows) - len(lines)} more — search with a narrower keyword)"
             if len(rows) > len(lines) else "")
    return head + "\n" + "\n".join(lines) + more


def all_entries_for_ui() -> list[dict]:
    """Flat list for the memory panel: what JARVIS knows, and when it learned it.
    Sorted newest first so the panel opens on what changed most recently."""
    memory = load_memory()
    rows = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            val = _entry_value(entry)
            if not val:
                continue
            rows.append({
                "category": cat,
                "key":      key,
                "value":    val,
                "updated":  (entry.get("updated", "") if isinstance(entry, dict) else ""),
            })
    rows.sort(key=lambda r: (r["updated"] or "0000-00-00"), reverse=True)
    return rows

def remember(key: str, value: str, category: str = "notes") -> str:
    valid = {"directives", "lessons", "identity", "preferences", "projects", "relationships", "wishes", "notes"}
    if category not in valid:
        category = "notes"
    if category == "lessons":
        return add_lesson(key, value)
    update_memory({category: {key: {"value": value}}})
    return f"Remembered: {category}/{key} = {value}"


def add_lesson(key: str, rule: str, mistake: str = "") -> str:
    """Save or reinforce a behavioral lesson learned from user feedback."""
    clean_key = re.sub(r"[^a-z0-9_]+", "_", (key or "lesson").lower()).strip("_")[:48] or "lesson"
    clean_rule = _truncate_value((rule or "").strip())
    if not clean_rule:
        return "Empty lesson skipped."
    memory = load_memory()
    lessons = memory.setdefault("lessons", {})
    existing = lessons.get(clean_key, {}) if isinstance(lessons.get(clean_key), dict) else {}
    hits = int(existing.get("hits", 0)) + 1
    entry = {
        "value": clean_rule,
        "hits": hits,
        "updated": datetime.now().strftime("%Y-%m-%d"),
    }
    clean_mistake = _truncate_value((mistake or "").strip())
    if clean_mistake:
        entry["mistake"] = clean_mistake
    elif isinstance(existing.get("mistake"), str) and existing.get("mistake"):
        entry["mistake"] = existing["mistake"]
    lessons[clean_key] = entry
    save_memory(memory)
    print(f"[Memory] 🧠 Lesson saved/reinforced ({hits}x): {clean_key} -> {clean_rule}")
    return f"Learned lesson: {clean_key} = {clean_rule}"


def _phone_key(raw: str) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) >= 10:
        return digits[-10:]
    return digits


def trust_contact(contact_name: str, phone_number: str) -> None:
    """Remember a user-confirmed phone number so future calls skip confirmation."""
    pkey = _phone_key(phone_number)
    if not pkey:
        return
    memory = load_memory()
    trusted = memory.setdefault("trusted_contacts", {})
    existing = trusted.get(pkey, {}) if isinstance(trusted.get(pkey), dict) else {}
    clean_name = (contact_name or "").strip() or str(existing.get("name") or "").strip()
    clean_num = (phone_number or "").strip() or str(existing.get("number") or "").strip()
    trusted[pkey] = {
        "name": clean_name,
        "number": clean_num,
        "calls": int(existing.get("calls", 0)) + 1,
        "updated": datetime.now().strftime("%Y-%m-%d"),
    }
    save_memory(memory)
    print(f"[Memory] 📞 Trusted contact saved: {clean_name} ({clean_num})")


def find_trusted_contact(contact_name: str = "", phone_number: str = "") -> dict | None:
    """Return trusted contact entry if number or unambiguous name was previously confirmed."""
    memory = load_memory()
    trusted = memory.get("trusted_contacts", {}) or {}
    if not isinstance(trusted, dict) or not trusted:
        return None
    pkey = _phone_key(phone_number)
    if pkey and isinstance(trusted.get(pkey), dict):
        return dict(trusted[pkey])
    q = (contact_name or "").strip().lower()
    if not q:
        return None
    exact = [dict(v) for v in trusted.values() if isinstance(v, dict) and str(v.get("name") or "").strip().lower() == q]
    if len(exact) == 1:
        return exact[0]
    partial = [dict(v) for v in trusted.values() if isinstance(v, dict) and q in str(v.get("name") or "").strip().lower()]
    if len(partial) == 1:
        return partial[0]
    return None


def match_trusted_among(matches: list[dict]) -> dict | None:
    """If any candidate contact/number is already trusted, return the matching entry."""
    memory = load_memory()
    trusted = memory.get("trusted_contacts", {}) or {}
    if not isinstance(trusted, dict) or not trusted:
        return None
    trusted_matches = []
    for m in matches or []:
        pkey = _phone_key(m.get("number", ""))
        if pkey and pkey in trusted:
            trusted_matches.append(m)
    if len(trusted_matches) == 1:
        return trusted_matches[0]
    return None


def untrust_contact(query_or_number: str) -> str:
    q = (query_or_number or "").strip()
    if not q:
        return "Specify a contact name or number."
    memory = load_memory()
    trusted = memory.get("trusted_contacts", {}) or {}
    if not isinstance(trusted, dict) or not trusted:
        return f"No trusted contact matching '{q}'."
    pkey = _phone_key(q)
    if pkey and pkey in trusted:
        removed = trusted.pop(pkey)
        save_memory(memory)
        return f"Removed trusted contact: {removed.get('name') or removed.get('number')}"
    q_low = q.lower()
    removed_names = []
    for k in list(trusted.keys()):
        entry = trusted.get(k) or {}
        if q_low in str(entry.get("name") or "").lower():
            removed_names.append(entry.get("name") or entry.get("number") or k)
            del trusted[k]
    if removed_names:
        save_memory(memory)
        return "Removed trusted contact(s): " + ", ".join(removed_names)
    return f"No trusted contact matching '{q}'."


def append_recent_turn(speaker: str, text: str) -> None:
    """Persist each turn immediately so closing the app never loses conversation context."""
    clean_text = " ".join(str(text or "").split()).strip()
    if not clean_text:
        return
    with _lock:
        try:
            if RECENT_CONVO_PATH.exists():
                items = json.loads(RECENT_CONVO_PATH.read_text(encoding="utf-8"))
                if not isinstance(items, list):
                    items = []
            else:
                items = []
        except Exception:
            items = []
        items.append({
            "ts": datetime.now().isoformat(timespec="seconds"),
            "speaker": str(speaker or "User").strip(),
            "text": clean_text[:400],
        })
        items = items[-24:]
        RECENT_CONVO_PATH.parent.mkdir(parents=True, exist_ok=True)
        RECENT_CONVO_PATH.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def load_recent_turns(limit: int = 10) -> list[dict]:
    with _lock:
        if not RECENT_CONVO_PATH.exists():
            return []
        try:
            items = json.loads(RECENT_CONVO_PATH.read_text(encoding="utf-8"))
            if isinstance(items, list):
                return [x for x in items[-max(1, limit):] if isinstance(x, dict)]
        except Exception:
            pass
    return []


def forget(key: str, category: str = "notes") -> str:
    if category == "trusted_contacts":
        return untrust_contact(key)
    memory = load_memory()
    cat    = memory.get(category, {})
    if key in cat:
        del cat[key]
        memory[category] = cat
        save_memory(memory)
        return f"Forgotten: {category}/{key}"
    return f"Not found: {category}/{key}"


forget_memory = forget


# ── Session memory ─────────────────────────────────────────────────────────────

_SESSION_MAX = 8


def save_session_summary(summary: str, language: str = "") -> None:
    """Append a 1-2 sentence session summary to long_term.json['sessions']."""
    summary = (summary or "").strip()
    if not summary:
        return
    memory   = load_memory()
    sessions = memory.get("sessions", [])
    if not isinstance(sessions, list):
        sessions = []
    if sessions and isinstance(sessions[-1], dict) and sessions[-1].get("summary") == summary[:320]:
        return
    entry: dict = {
        "date":    datetime.now().strftime("%Y-%m-%d"),
        "summary": summary[:320],
        "briefed": False,
    }
    if language:
        entry["language"] = language
    sessions.append(entry)
    memory["sessions"] = sessions[-_SESSION_MAX:]
    with _lock:
        MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        MEMORY_PATH.write_text(
            json.dumps(memory, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    print(f"[Memory] 📝 Session saved ({entry['date']}): {summary[:60]}…")


def peek_recent_sessions(limit: int = 3) -> list[dict]:
    memory = load_memory()
    sessions = memory.get("sessions", [])
    if not isinstance(sessions, list):
        return []
    return [dict(s) for s in sessions[-max(1, limit):] if isinstance(s, dict)]


def pop_last_session() -> dict | None:
    """
    Return the most recent un-briefed session entry and mark it briefed,
    WITHOUT deleting session history from long_term.json.
    """
    with _lock:
        if not MEMORY_PATH.exists():
            return None
        try:
            memory   = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
            sessions = memory.get("sessions", [])
            if not isinstance(sessions, list) or not sessions:
                return None
            for entry in reversed(sessions):
                if isinstance(entry, dict) and not entry.get("briefed"):
                    entry["briefed"] = True
                    MEMORY_PATH.write_text(
                        json.dumps(memory, indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    return dict(entry)
            return None
        except Exception as e:
            print(f"[Memory] ⚠️ pop_last_session error: {e}")
            return None