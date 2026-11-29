"""Obsidian note paths and updates for the Local REST API plugin (integrations FR-12, DD-7).

A tool using the Obsidian connection names a note with a `note_path` parameter. The path is
vault-relative: it keeps its `/` separators, may not be absolute or contain `..`, and gets `.md`
when it does not end in `.md` already. In the URL each segment is percent-encoded on its own, so
the slashes stay path separators while spaces, `#` or `?` in a note's name cannot change the
request.
"""

import json
import re
from urllib.parse import quote

NOTE_PATH = "note_path"
MAX_PATH = 500


class InvalidNotePath(ValueError):
    """The message is safe to show and tells the caller what to change."""


def normalise_note_path(value: str) -> str:
    """The vault-relative path to send (unencoded), `.md` added when missing."""
    path = value.strip()
    if not path:
        raise InvalidNotePath("note_path is empty: give the note's path in the vault, e.g. FAQ.md.")
    if len(path) > MAX_PATH:
        raise InvalidNotePath(f"note_path is longer than {MAX_PATH} characters.")
    if ".." in path:
        raise InvalidNotePath("note_path may not contain '..'; give a path inside the vault.")
    if path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", path) or "\\" in path:
        raise InvalidNotePath(
            "note_path must be relative to the vault, with / between folders (e.g. Notes/FAQ.md)."
        )
    if any(seg in ("", ".") for seg in path.split("/")):
        raise InvalidNotePath("note_path has an empty folder name; check its slashes.")
    if "\x00" in path or any(ord(c) < 32 for c in path):
        raise InvalidNotePath("note_path may not contain control characters.")
    if not path.lower().endswith(".md"):
        path += ".md"
    return path


def encode_note_path(path: str) -> str:
    """Percent-encode each segment of a (normalised) note path, keeping the slashes."""
    return "/".join(quote(segment, safe="") for segment in path.split("/"))


MARKDOWN = "text/markdown; charset=utf-8"
UPDATE_MODES = ("append", "under_heading", "replace")


class InvalidUpdate(ValueError):
    """The message is safe to show."""


def obsidian_update(rendered: str) -> tuple[str, dict[str, str], bytes]:
    """`body_format: "obsidian_update"`: (method, headers, body) for the Local REST API.

    The rendered body is {"mode", "content", "heading"}:
    - "append": POST /vault/{path} adds the text to the end of the note;
    - "under_heading": PATCH with `Operation: append`, `Target-Type: heading`, `Target: <heading>`
      (URL-encoded, as the plugin expects) adds it at the end of that section;
    - "replace": PUT /vault/{path} replaces the whole note.
    """
    try:
        data = json.loads(rendered)
    except json.JSONDecodeError as e:
        raise InvalidUpdate("The update is not valid JSON.") from e
    if not isinstance(data, dict):
        raise InvalidUpdate("The update must be a JSON object with mode and content.")
    mode, content = data.get("mode"), data.get("content")
    heading = str(data.get("heading") or "").strip()
    if mode not in UPDATE_MODES:
        raise InvalidUpdate(f"mode must be one of {', '.join(UPDATE_MODES)}.")
    if not isinstance(content, str):
        raise InvalidUpdate("content must be text.")
    if mode == "append":
        return "POST", {"Content-Type": MARKDOWN}, ("\n" + content.strip("\n") + "\n").encode()
    if mode == "under_heading":
        if not heading:
            raise InvalidUpdate('mode "under_heading" needs the heading to add the text under.')
        headers = {
            "Content-Type": MARKDOWN,
            "Operation": "append",
            "Target-Type": "heading",
            "Target": quote(heading, safe=""),
        }
        return "PATCH", headers, (content.strip("\n") + "\n").encode()
    return "PUT", {"Content-Type": MARKDOWN}, content.encode()
