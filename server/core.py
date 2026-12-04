"""Shared configuration, schemas, authorization, and board data operations."""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import quote

import bleach
from bleach.css_sanitizer import CSSSanitizer
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

DATABASE_URL = os.getenv("DATABASE_URL") or (
    f"postgresql://{quote(os.getenv('POSTGRES_USER', 'doska'), safe='')}:"
    f"{quote(os.getenv('POSTGRES_PASSWORD', 'doska-local'), safe='')}@"
    f"{os.getenv('POSTGRES_HOST', 'localhost')}:5432/{quote(os.getenv('POSTGRES_DB', 'doska'), safe='')}")
KINDS = ("texts", "stickers", "tables", "drawings", "images", "arrows")
MAX_MESSAGE_BYTES = 32 * 1024 * 1024
SESSION_SECRET = os.getenv("SESSION_SECRET") or secrets.token_urlsafe(32)
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
SESSION_COOKIE = "surf_session"
SESSION_LIFETIME = 7 * 24 * 60 * 60
GUEST_COOKIE = "surf_guest"
GUEST_LIFETIME = 365 * 24 * 60 * 60
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
PRIMARY_ADMIN_ID = "admin"  # Existing private boards already use this owner ID.
PRIMARY_ADMIN_NAME = "Саламон М."
GOTENBERG_URL = os.getenv("GOTENBERG_URL", "http://gotenberg:3000").rstrip("/")
MAX_OFFICE_BYTES = 10 * 1024 * 1024
MAX_CONVERTED_PDF_BYTES = 32 * 1024 * 1024
OFFICE_TYPES = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
# Same ten accent colors as TEXT_COLORS in the drawing palette. Dark and white are excluded.
PARTICIPANT_COLORS = (
    "#0057FF", "#00C853", "#7C3AED", "#FFC400", "#FF3366",
    "#FF6D00", "#E60023", "#00AFAF", "#D500F9", "#84CC16",
)
HTML_TAGS = ["b", "strong", "i", "em", "u", "s", "strike", "span", "div", "p", "br", "font"]
HTML_ATTRIBUTES = {"span": ["style"], "div": ["style"], "p": ["style"], "font": ["color"]}
CSS = CSSSanitizer(allowed_css_properties=["color", "background-color", "font-size", "font-family",
                                           "font-weight", "font-style", "text-decoration", "text-align"])


def clean_html(value):
    return bleach.clean(value, tags=HTML_TAGS, attributes=HTML_ATTRIBUTES, css_sanitizer=CSS, strip=True)


def clean_items(kind: str, items: list[dict]):
    if kind not in ("texts", "stickers"):
        return items
    return [{**item, "html": clean_html(item["html"])} if isinstance(item.get("html"), str) else item
            for item in items]


def empty_content():
    return {"version": 1, **{kind: [] for kind in KINDS}, "layerOrder": [], "preview": "", "objectMeta": {}}


class BoardCreate(BaseModel):
    name: str = Field(min_length=1, max_length=10)
    scope: str = "public"
    folderId: str | None = None


class BoardRename(BaseModel):
    name: str = Field(min_length=1, max_length=10)


class AdminLogin(BaseModel):
    password: str = ""


class BoardFavorite(BaseModel):
    favorite: bool


class BoardPatch(BaseModel):
    changes: dict[str, list[dict]] = Field(default_factory=dict)
    removed: dict[str, list[str]] = Field(default_factory=dict)
    layerOrder: list[str] | None = None
    preview: str | None = None
    objectMeta: dict[str, dict | None] | None = None


class LegacyImport(BaseModel):
    content: dict


class FolderWrite(BaseModel):
    name: str = Field(min_length=1, max_length=12)
    color: str


class FolderLegacyImport(BaseModel):
    folders: list[dict]
    boardFolders: dict[str, list[str]]


def is_admin(cookie: str | None):
    if not cookie or not SESSION_SECRET:
        return False
    try:
        expiry_text, signature = cookie.split(".", 1)
        expiry = int(expiry_text)
    except (ValueError, TypeError):
        return False
    if expiry < time.time():
        return False
    expected = hmac.new(SESSION_SECRET.encode(), f"admin:v2:{expiry}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def require_admin(request: Request):
    if not is_admin(request.cookies.get(SESSION_COOKIE)):
        raise HTTPException(403, "Administrator access required")


def guest_id(cookie: str | None):
    return cookie if cookie and re.fullmatch(r"[A-Za-z0-9_-]{43}", cookie) else None


def viewer_id(request: Request):
    return f"guest:{request.state.guest_id}"


def profile_name(guest_token: str | None):
    return guest_token[:8] if guest_token else "—"


def board_visible(row, admin: bool, owner_id: str | None = None):
    return row["owner_id"] is None or admin or row["owner_id"] == owner_id


def board_can_edit(row, admin: bool, profile_id: str, edit_override: bool | None = None):
    return admin or row["owner_id"] == profile_id or (
        edit_override if edit_override is not None else row["allow_editing"])


def empty_folders():
    return {"folders": [], "boardFolders": {}}


def check_folder(name: str, color: str):
    name = name.strip()
    if not name or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise HTTPException(422, "Invalid folder")
    return name, color.upper()


def folder_state(row):
    value = row["content"]
    return json.loads(value) if isinstance(value, str) else value


def validate_patch(patch: BoardPatch):
    for kind, items in patch.changes.items():
        if kind not in KINDS or not isinstance(items, list):
            raise HTTPException(422, "Invalid object kind")
        if len(items) > 1000 or any(not isinstance(item.get("id"), str) or not item["id"] or len(item["id"]) > 100 for item in items):
            raise HTTPException(422, "Invalid object")
        if kind in ("texts", "stickers") and any("html" in item and not isinstance(item["html"], str) for item in items):
            raise HTTPException(422, "Invalid HTML")
    for kind, ids in patch.removed.items():
        if kind not in KINDS or not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            raise HTTPException(422, "Invalid removed objects")
    if patch.layerOrder is not None and (len(patch.layerOrder) > 10000 or any(not isinstance(item, str) for item in patch.layerOrder)):
        raise HTTPException(422, "Invalid layer order")


def apply_patch(content: dict, patch: BoardPatch):
    content = {**empty_content(), **content}
    for kind in KINDS:
        removed = set(patch.removed.get(kind, []))
        updates = {item["id"]: item for item in clean_items(kind, patch.changes.get(kind, []))}
        current = [updates.pop(item["id"], item) for item in content[kind] if item.get("id") not in removed]
        content[kind] = current + list(updates.values())
    if patch.layerOrder is not None:
        content["layerOrder"] = patch.layerOrder
    if patch.preview is not None:
        content["preview"] = patch.preview
    if patch.objectMeta:
        metadata = {**content.get("objectMeta", {})}
        for object_id, value in patch.objectMeta.items():
            if value is None:
                metadata.pop(object_id, None)
            else:
                metadata[object_id] = value
        content["objectMeta"] = metadata
    return content


def stamp_object_meta(content: dict, patch: BoardPatch, actor: str, now: str):
    metadata = content.get("objectMeta", {})
    existing_ids = {item["id"] for kind in KINDS for item in content.get(kind, [])}
    removed = {object_id for ids in patch.removed.values() for object_id in ids}
    changed = {item["id"] for items in patch.changes.values() for item in items}
    old_images = {image["id"]: image for image in content.get("images", [])}
    for image in old_images.values():
        existing_ids.update(page["id"] for page in image.get("framePages", []) if "id" in page)
    for image_id in patch.removed.get("images", []):
        removed.update(page["id"] for page in old_images.get(image_id, {}).get("framePages", []) if "id" in page)
    for image in patch.changes.get("images", []):
        old_pages = {page["id"] for page in old_images.get(image["id"], {}).get("framePages", []) if "id" in page}
        new_pages = {page["id"] for page in image.get("framePages", []) if "id" in page}
        removed.update(old_pages - new_pages)
        changed.update(new_pages)
    if patch.layerOrder is not None:
        old_order = content.get("layerOrder", [])
        old_positions = {object_id: index for index, object_id in enumerate(old_order)}
        changed.update(object_id for index, object_id in enumerate(patch.layerOrder)
                       if object_id in existing_ids and old_positions.get(object_id) != index)
    result = {object_id: None for object_id in removed}
    for object_id in changed - removed:
        old = metadata.get(object_id, {})
        result[object_id] = {
            "createdBy": old.get("createdBy", "Неизвестно" if object_id in existing_ids else actor),
            "createdAt": old.get("createdAt", "" if object_id in existing_ids else now),
            "updatedBy": actor, "updatedAt": now,
        }
    patch.objectMeta = result


def actor_label(guest_token: str | None):
    return profile_name(guest_token)


def check_patch_locks(content: dict, patch: BoardPatch, locks: dict[str, str], sender_id: str):
    existing = {item["id"] for kind in KINDS for item in content.get(kind, [])}
    changed = {item["id"] for items in patch.changes.values() for item in items}
    removed = {object_id for ids in patch.removed.values() for object_id in ids}
    affected = (changed | removed) & existing
    if any(locks.get(object_id) not in (None, sender_id) for object_id in affected):
        raise HTTPException(423, "Object is locked by another participant")


def content_of(row):
    value = row["content"]
    return json.loads(value) if isinstance(value, str) else value


def participant_color(members):
    counts = {color: 0 for color in PARTICIPANT_COLORS}
    for member in members:
        if member["color"] in counts:
            counts[member["color"]] += 1
    return min(PARTICIPANT_COLORS, key=lambda color: counts[color])


def participant_color_for_profile(profile_id: str, participants):
    others = [participant for participant in participants if participant["profile_id"] != profile_id]
    current = next((participant["color"] for participant in participants
                    if participant["profile_id"] == profile_id), None)
    if current in PARTICIPANT_COLORS and all(participant["color"] != current for participant in others):
        return current
    return participant_color(others)


def board_summary(row, owner_id=None, favorite=False, last_opened_at=None, admin=False):
    board_owner = row["owner_id"]
    owner_name = None
    if board_owner == PRIMARY_ADMIN_ID:
        owner_name = PRIMARY_ADMIN_NAME
    elif board_owner and board_owner.startswith("guest:"):
        owner_name = profile_name(board_owner.removeprefix("guest:"))
    return {"id": row["id"], "name": row["name"], "createdAt": row["created_at"].isoformat(),
            "updatedAt": row["updated_at"].isoformat(), "preview": content_of(row).get("preview", ""),
            "scope": "mine" if board_owner else "public", "ownerName": owner_name,
            "owned": board_owner == owner_id or (admin and board_owner == PRIMARY_ADMIN_ID),
            "favorite": favorite,
            "lastOpenedAt": last_opened_at.isoformat() if last_opened_at else None}
