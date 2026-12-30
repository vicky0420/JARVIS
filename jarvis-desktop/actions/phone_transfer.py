"""
Modular helpers for seamless Windows <-> Phone file transfers.

Handles:
1. Reading currently open Windows File Explorer folders & selected files
   via Shell.Application (COM), prioritizing the foreground window.
2. Capturing PC screenshots into the transfer staging directory.
3. Smart file lookup across open File Explorer windows, explicit folder
   hints, and standard user folders (Downloads, Desktop, Documents).
4. Saving clean copies of files uploaded from the phone into
   ~/Downloads/JARVIS Received.
"""

from __future__ import annotations

import mimetypes
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from actions.file_controller_patched import (
    _get_desktop,
    _get_documents,
    _get_downloads,
    _resolve_path,
)

MAX_TRANSFER_BYTES = 150 * 1024 * 1024  # 150 MB safety cap

_DEICTIC_QUERIES = {
    "",
    "this",
    "this file",
    "this one",
    "that file",
    "selected",
    "selected file",
    "current file",
    "file",
    "it",
}

_EXT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "pdf": (".pdf",),
    "pdfs": (".pdf",),
    "doc": (".doc", ".docx", ".odt", ".rtf"),
    "docs": (".doc", ".docx", ".odt", ".rtf"),
    "document": (".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt"),
    "documents": (".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt"),
    "word": (".doc", ".docx"),
    "ppt": (".ppt", ".pptx"),
    "presentation": (".ppt", ".pptx"),
    "slides": (".ppt", ".pptx"),
    "excel": (".xls", ".xlsx", ".csv"),
    "spreadsheet": (".xls", ".xlsx", ".csv"),
    "csv": (".csv",),
    "txt": (".txt",),
    "text": (".txt", ".md", ".log"),
    "image": (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"),
    "photo": (".jpg", ".jpeg", ".png", ".webp", ".heic"),
    "picture": (".png", ".jpg", ".jpeg", ".webp", ".bmp"),
    "screenshot": (".png", ".jpg", ".jpeg"),
    "video": (".mp4", ".mkv", ".mov", ".avi", ".webm"),
    "audio": (".mp3", ".wav", ".m4a", ".ogg", ".flac"),
    "zip": (".zip", ".rar", ".7z"),
    "archive": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "apk": (".apk",),
}

_NOISE_WORDS = {
    "the",
    "a",
    "an",
    "my",
    "this",
    "that",
    "file",
    "send",
    "transfer",
    "share",
    "copy",
    "latest",
    "newest",
    "recent",
    "last",
    "current",
    "open",
    "please",
    "to",
    "phone",
    "mobile",
    "pc",
    "from",
    "here",
    "folder",
}


def format_size(num_bytes: int) -> str:
    size = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def _guess_mime(path: Path, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    mime, _ = mimetypes.guess_type(str(path))
    if mime:
        return mime
    ext = path.suffix.lower()
    fallback = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".csv": "text/csv",
        ".json": "application/json",
        ".zip": "application/zip",
        ".mp4": "video/mp4",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".apk": "application/vnd.android.package-archive",
    }
    return fallback.get(ext, "application/octet-stream")


def get_open_explorer_context() -> dict[str, Any]:
    """
    Inspect open Windows File Explorer windows via COM Shell.Application.
    Prioritizes the foreground window if File Explorer is active.
    """
    folders: list[Path] = []
    selected_files: list[Path] = []
    fg_is_explorer = False

    com_inited = False
    try:
        import pythoncom
        import win32com.client
        import win32gui

        pythoncom.CoInitialize()
        com_inited = True

        fg_hwnd = 0
        try:
            fg_hwnd = int(win32gui.GetForegroundWindow() or 0)
        except Exception:
            fg_hwnd = 0

        shell = win32com.client.Dispatch("Shell.Application")
        windows = shell.Windows()

        fg_entries: list[tuple[Path, list[Path]]] = []
        other_entries: list[tuple[Path, list[Path]]] = []

        count = int(getattr(windows, "Count", 0) or 0)
        for idx in range(count):
            try:
                win = windows.Item(idx)
                if win is None:
                    continue
                full_name = str(getattr(win, "FullName", "") or "").lower()
                if not full_name.endswith("explorer.exe"):
                    continue
                doc = getattr(win, "Document", None)
                if doc is None:
                    continue
                folder = getattr(doc, "Folder", None)
                self_item = getattr(folder, "Self", None) if folder else None
                folder_path_str = str(getattr(self_item, "Path", "") or "").strip()
                if not folder_path_str or folder_path_str.startswith("::"):
                    continue
                folder_path = Path(folder_path_str)
                if not folder_path.is_dir():
                    continue

                sel_paths: list[Path] = []
                try:
                    sel_items = doc.SelectedItems()
                    sel_count = int(getattr(sel_items, "Count", 0) or 0)
                    for s_idx in range(sel_count):
                        item = sel_items.Item(s_idx)
                        p_str = str(getattr(item, "Path", "") or "").strip()
                        if p_str:
                            p = Path(p_str)
                            if p.is_file():
                                sel_paths.append(p)
                except Exception:
                    pass

                try:
                    win_hwnd = int(getattr(win, "HWND", 0) or 0)
                except Exception:
                    win_hwnd = 0

                if fg_hwnd and win_hwnd == fg_hwnd:
                    fg_is_explorer = True
                    fg_entries.append((folder_path, sel_paths))
                else:
                    other_entries.append((folder_path, sel_paths))
            except Exception:
                continue

        seen_folders: set[str] = set()
        seen_files: set[str] = set()
        for folder_path, sel_paths in fg_entries + other_entries:
            f_key = str(folder_path).lower()
            if f_key not in seen_folders:
                seen_folders.add(f_key)
                folders.append(folder_path)
            for sp in sel_paths:
                sp_key = str(sp).lower()
                if sp_key not in seen_files:
                    seen_files.add(sp_key)
                    selected_files.append(sp)
    except Exception:
        pass
    finally:
        if com_inited:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass

    return {
        "foreground_is_explorer": fg_is_explorer,
        "folders": folders,
        "selected_files": selected_files,
    }


def capture_screenshot_file(dest_dir: Path) -> dict[str, Any]:
    """Capture the primary screen via screen_processor._capture_screen and save to dest_dir."""
    from actions.screen_processor import _capture_screen

    img_bytes, mime = _capture_screen()
    ext = ".png" if "png" in (mime or "").lower() else ".jpg"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = dest_dir / f"JARVIS_Screenshot_{stamp}{ext}"
    counter = 1
    while out_path.exists():
        out_path = dest_dir / f"JARVIS_Screenshot_{stamp}_{counter}{ext}"
        counter += 1
    out_path.write_bytes(img_bytes)

    return {
        "ok": True,
        "path": out_path,
        "filename": out_path.name,
        "mime_type": _guess_mime(out_path, mime),
        "size": len(img_bytes),
        "source_label": "PC screenshot",
    }


def _parse_query(raw_query: str) -> tuple[tuple[str, ...], list[str], bool]:
    """Extract desired extensions, content search tokens, and whether 'latest' was requested."""
    q = (raw_query or "").strip().lower()
    wants_latest = any(w in q.split() for w in ("latest", "newest", "recent", "last"))

    exts: list[str] = []
    cleaned = q

    # Check explicit dotted extension like ".pdf" or "report.pdf"
    dot_matches = re.findall(r"(?<![a-z0-9])\.[a-z0-9]{2,5}\b|\.[a-z0-9]{2,5}$", cleaned)
    for m in dot_matches:
        ext = m.lower().strip()
        if ext not in exts:
            exts.append(ext)

    raw_tokens = [t for t in re.split(r"[\s,;\"']+", cleaned) if t]
    tokens: list[str] = []
    for tok in raw_tokens:
        base_tok = tok.lstrip(".")
        if tok.startswith(".") and tok in exts:
            continue
        if base_tok in _EXT_SYNONYMS and (tok in _EXT_SYNONYMS or len(raw_tokens) <= 4):
            for mapped in _EXT_SYNONYMS[base_tok]:
                if mapped not in exts:
                    exts.append(mapped)
            continue
        if base_tok in _NOISE_WORDS:
            continue
        if "." in tok:
            stem_part, _, ext_part = tok.rpartition(".")
            if ext_part and f".{ext_part}" in exts:
                if stem_part and stem_part not in _NOISE_WORDS:
                    tokens.append(stem_part)
                continue
        tokens.append(tok)

    return tuple(exts), tokens, wants_latest


def _score_candidate(path: Path, raw_query: str, exts: tuple[str, ...], tokens: list[str]) -> float:
    name_l = path.name.lower()
    stem_l = path.stem.lower()
    ext_l = path.suffix.lower()
    q_l = raw_query.strip().lower()

    if exts and ext_l not in exts:
        return -1.0

    if q_l and (name_l == q_l or stem_l == q_l):
        return 1000.0

    if not tokens:
        # Pure type match (e.g. "the pdf") -> positive base score; recency breaks ties
        return 50.0 if exts else 20.0

    matched = 0
    score = 0.0
    for tok in tokens:
        if tok == stem_l or tok == name_l:
            matched += 1
            score += 200.0
        elif stem_l.startswith(tok):
            matched += 1
            score += 120.0
        elif tok in stem_l:
            matched += 1
            score += 80.0
        elif tok in name_l:
            matched += 1
            score += 50.0

    if matched == 0:
        return -1.0

    if matched == len(tokens):
        score += 150.0
    else:
        score *= (matched / len(tokens))
    return score


def _collect_files_in_dir(directory: Path, max_depth: int = 1) -> list[Path]:
    results: list[Path] = []
    if not directory.is_dir():
        return results
    try:
        for entry in directory.iterdir():
            if entry.name.startswith("~$") or entry.name.startswith("."):
                continue
            if entry.is_file():
                results.append(entry)
            elif max_depth > 1 and entry.is_dir():
                try:
                    for sub in entry.iterdir():
                        if sub.is_file() and not sub.name.startswith("~$"):
                            results.append(sub)
                except Exception:
                    pass
    except Exception:
        pass
    return results


def _pick_from_pool(
    pool: list[Path],
    raw_query: str,
    exts: tuple[str, ...],
    tokens: list[str],
    wants_latest: bool,
    source_desc: str,
) -> dict[str, Any] | None:
    if not pool:
        return None

    scored: list[tuple[float, float, Path]] = []
    for p in pool:
        if not p.is_file():
            continue
        sc = _score_candidate(p, raw_query, exts, tokens)
        if sc < 0:
            continue
        try:
            mtime = p.stat().st_mtime
        except OSError:
            mtime = 0.0
        scored.append((sc, mtime, p))

    if not scored:
        return None

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    top_sc, _, top_path = scored[0]

    # Disambiguate when multiple files have nearly identical score and user didn't ask for latest
    if len(scored) > 1 and not wants_latest and top_sc < 900.0:
        second_sc = scored[1][0]
        if abs(top_sc - second_sc) < 25.0:
            candidates = [item[2] for item in scored[:5]]
            names = ", ".join(c.name for c in candidates)
            return {
                "ok": False,
                "ambiguous": True,
                "matches": [str(c) for c in candidates],
                "error": (
                    f"Found multiple matching files in {source_desc}: {names}. "
                    "Ask the user which exact filename they want to send."
                ),
            }

    return _validated_file_result(top_path, source_desc)


def _validated_file_result(path: Path, source_label: str) -> dict[str, Any]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        return {"ok": False, "error": f"Could not inspect '{path.name}': {exc}"}

    if size <= 0:
        return {"ok": False, "error": f"'{path.name}' is empty (0 bytes) and cannot be sent."}
    if size > MAX_TRANSFER_BYTES:
        return {
            "ok": False,
            "error": (
                f"'{path.name}' is {format_size(size)}, which is larger than the "
                f"{format_size(MAX_TRANSFER_BYTES)} transfer limit."
            ),
        }

    return {
        "ok": True,
        "path": path,
        "filename": path.name,
        "mime_type": _guess_mime(path),
        "size": size,
        "source_label": source_label,
    }


def resolve_file_for_phone(
    query: str = "",
    folder_hint: str = "",
    source: str = "auto",
    transfers_dir: Path | None = None,
) -> dict[str, Any]:
    """
    Resolve a screenshot or PC file to send to the phone.

    Priority order:
    1. Screenshot capture if source == 'screenshot' (or query asks for a screenshot and no matching file).
    2. Direct existing path if query or folder_hint/query points straight to a file.
    3. Explicitly provided folder_hint.
    4. Active/open Windows File Explorer windows (selected files first, then folder contents).
    5. Standard folders (Downloads, Desktop, Documents).
    """
    q_clean = (query or "").strip()
    q_lower = q_clean.lower()
    src = (source or "auto").strip().lower()

    staging = transfers_dir or (_get_downloads() / "JARVIS Staging")

    if src == "screenshot":
        return capture_screenshot_file(staging)

    # Direct full/relative path check
    if q_clean:
        direct = _resolve_path(q_clean)
        if direct.exists() and direct.is_file():
            return _validated_file_result(direct, str(direct.parent))

    exts, tokens, wants_latest = _parse_query(q_clean)

    # Explicit folder hint
    if folder_hint and folder_hint.strip():
        hint_dir = _resolve_path(folder_hint.strip())
        if hint_dir.is_file():
            return _validated_file_result(hint_dir, str(hint_dir.parent))
        if hint_dir.is_dir():
            pool = _collect_files_in_dir(hint_dir, max_depth=2)
            picked = _pick_from_pool(pool, q_clean, exts, tokens, wants_latest, str(hint_dir))
            if picked:
                return picked
            return {"ok": False, "error": f"No file matching '{q_clean}' found in '{hint_dir}'."}
        return {"ok": False, "error": f"Folder '{folder_hint}' does not exist on this PC."}

    # Check open File Explorer windows
    explorer = get_open_explorer_context()
    selected_files: list[Path] = explorer["selected_files"]
    explorer_folders: list[Path] = explorer["folders"]

    # If user says "send this file" or specifies a query matching selected file(s)
    if selected_files:
        if q_lower in _DEICTIC_QUERIES:
            if len(selected_files) == 1:
                return _validated_file_result(selected_files[0], f"selected in {selected_files[0].parent}")
            names = ", ".join(p.name for p in selected_files[:5])
            return {
                "ok": False,
                "ambiguous": True,
                "matches": [str(p) for p in selected_files[:5]],
                "error": f"Multiple files are selected in File Explorer: {names}. Ask which one to send.",
            }
        picked_sel = _pick_from_pool(
            selected_files,
            q_clean,
            exts,
            tokens,
            wants_latest,
            f"selected in {selected_files[0].parent}",
        )
        if picked_sel:
            return picked_sel

    # Search inside open File Explorer folders in priority order
    for folder in explorer_folders:
        # Top-level first
        top_pool = _collect_files_in_dir(folder, max_depth=1)
        picked = _pick_from_pool(top_pool, q_clean, exts, tokens, wants_latest, str(folder))
        if picked:
            return picked
        # One subfolder deep if nothing in top-level matched
        deep_pool = _collect_files_in_dir(folder, max_depth=2)
        picked_deep = _pick_from_pool(deep_pool, q_clean, exts, tokens, wants_latest, str(folder))
        if picked_deep:
            return picked_deep

    # If the user asked for "screenshot" and no literal file named screenshot was in Explorer, capture live screen
    if src == "auto" and ("screenshot" in q_lower or "screen shot" in q_lower):
        return capture_screenshot_file(staging)

    # Fallback to Downloads -> Desktop -> Documents
    if q_clean and q_lower not in _DEICTIC_QUERIES:
        for std_label, std_dir in (
            ("Downloads", _get_downloads()),
            ("Desktop", _get_desktop()),
            ("Documents", _get_documents()),
        ):
            pool = _collect_files_in_dir(std_dir, max_depth=2)
            picked = _pick_from_pool(pool, q_clean, exts, tokens, wants_latest, std_label)
            if picked:
                return picked

    if explorer_folders:
        return {
            "ok": False,
            "error": (
                f"Could not find a file matching '{q_clean or 'selection'}' in the open File Explorer folder "
                f"({explorer_folders[0]}) or in Downloads/Desktop/Documents."
            ),
        }
    return {
        "ok": False,
        "error": (
            f"No open File Explorer window was detected and no file matching '{q_clean or 'that'}' "
            "was found in Downloads, Desktop, or Documents."
        ),
    }


_LAST_RECEIVED_PC_FILE: Path | None = None


def get_received_dir() -> Path:
    return _get_downloads() / "JARVIS Received"


def record_received_pc_file(path: Path) -> None:
    global _LAST_RECEIVED_PC_FILE
    try:
        p = Path(path)
        if p.exists() and p.is_file():
            _LAST_RECEIVED_PC_FILE = p
    except Exception:
        pass


def get_last_received_pc_file(query: str = "") -> Path | None:
    """Return the most recently received file in Downloads/JARVIS Received (optionally filtered by query)."""
    q = (query or "").strip().lower()
    if not q or q in _DEICTIC_QUERIES or q in {"received", "received file", "latest", "last", "recent"}:
        if _LAST_RECEIVED_PC_FILE and _LAST_RECEIVED_PC_FILE.exists() and _LAST_RECEIVED_PC_FILE.is_file():
            return _LAST_RECEIVED_PC_FILE

    recv_dir = get_received_dir()
    if not recv_dir.is_dir():
        return None
    try:
        files = [p for p in recv_dir.iterdir() if p.is_file() and not p.name.startswith("~$")]
    except Exception:
        return None
    if not files:
        return None

    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    if not q or q in _DEICTIC_QUERIES or q in {"received", "received file", "latest", "last", "recent"}:
        return files[0]

    exts, tokens, wants_latest = _parse_query(q)
    picked = _pick_from_pool(files, q, exts, tokens, wants_latest=True if not tokens else wants_latest, source_desc=str(recv_dir))
    if picked and picked.get("ok"):
        return Path(picked["path"])
    for f in files:
        if q in f.name.lower():
            return f
    return None


def open_pc_file(path: Path, reveal_in_folder: bool = False) -> dict[str, Any]:
    """Open a file with its default Windows viewer, or reveal it in File Explorer."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"File '{p.name}' no longer exists at {p}."}
    try:
        if reveal_in_folder:
            subprocess.Popen(["explorer", "/select,", str(p)])
            return {"ok": True, "path": str(p), "filename": p.name, "mode": "folder"}
        os.startfile(str(p))
        return {"ok": True, "path": str(p), "filename": p.name, "mode": "open"}
    except Exception as exc:
        return {"ok": False, "error": f"Could not open '{p.name}': {exc}"}


def save_copy_to_downloads(uploads_path: Path, preferred_name: str | None = None) -> Path:
    """Copy a file uploaded from the phone into ~/Downloads/JARVIS Received for easy user access."""
    dest_dir = get_received_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    raw_name = Path(preferred_name or uploads_path.name).name
    stem = Path(raw_name).stem or "file"
    suffix = Path(raw_name).suffix
    dest = dest_dir / raw_name
    if dest.exists():
        # Avoid overwriting previous files with the same name
        idx = 1
        while dest.exists():
            dest = dest_dir / f"{stem} ({idx}){suffix}"
            idx += 1
    shutil.copy2(uploads_path, dest)
    record_received_pc_file(dest)
    return dest
