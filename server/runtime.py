"""Application lifecycle and request middleware."""

import asyncio
import json
import secrets
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, Request

from core import (COOKIE_SECURE, DATABASE_URL, GUEST_COOKIE, GUEST_LIFETIME,
                  PRIMARY_ADMIN_ID, PRIMARY_ADMIN_NAME, empty_content,
                  empty_folders, guest_id)

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=10)
    app.state.rooms = {}
    app.state.locks = {}
    app.state.room_lock = asyncio.Lock()
    app.state.folder_sockets = set()
    async with app.state.pool.acquire() as connection:
        await connection.execute("""CREATE TABLE IF NOT EXISTS boards (
          id text PRIMARY KEY, name text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(), revision bigint NOT NULL DEFAULT 0,
          content jsonb NOT NULL, owner_id text,
          allow_editing boolean NOT NULL DEFAULT true)""")
        await connection.execute("ALTER TABLE boards ADD COLUMN IF NOT EXISTS owner_id text")
        await connection.execute("ALTER TABLE boards ADD COLUMN IF NOT EXISTS allow_editing boolean NOT NULL DEFAULT true")
        await connection.execute("""CREATE TABLE IF NOT EXISTS app_users (
          id text PRIMARY KEY, identity_provider text NOT NULL, external_subject text UNIQUE,
          display_name text NOT NULL, role text NOT NULL CHECK (role IN ('guest', 'admin', 'primary_admin')),
          created_at timestamptz NOT NULL DEFAULT now())""")
        await connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_primary_admin
          ON app_users (role) WHERE role = 'primary_admin'""")
        await connection.execute("""INSERT INTO app_users (id, identity_provider, display_name, role)
          VALUES ($1, 'demo', $2, 'primary_admin') ON CONFLICT (id) DO NOTHING""",
          PRIMARY_ADMIN_ID, PRIMARY_ADMIN_NAME)
        await connection.execute("""CREATE TABLE IF NOT EXISTS board_user_state (
          owner_id text NOT NULL, board_id text NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
          last_opened_at timestamptz, favorite boolean NOT NULL DEFAULT false,
          PRIMARY KEY (owner_id, board_id))""")
        await connection.execute("""CREATE TABLE IF NOT EXISTS board_participants (
          board_id text NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
          profile_id text NOT NULL, name text NOT NULL, color text NOT NULL,
          role text NOT NULL CHECK (role IN ('guest', 'admin')),
          last_seen_at timestamptz NOT NULL DEFAULT now(),
          public_id uuid NOT NULL DEFAULT gen_random_uuid(),
          edit_override boolean,
          PRIMARY KEY (board_id, profile_id))""")
        await connection.execute("ALTER TABLE board_participants ADD COLUMN IF NOT EXISTS public_id uuid NOT NULL DEFAULT gen_random_uuid()")
        await connection.execute("ALTER TABLE board_participants ADD COLUMN IF NOT EXISTS edit_override boolean")
        await connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS board_participants_public_id_idx ON board_participants (board_id, public_id)")
        await connection.execute("CREATE TABLE IF NOT EXISTS app_meta (key text PRIMARY KEY)")
        await connection.execute("""CREATE TABLE IF NOT EXISTS public_folder_state (
          id integer PRIMARY KEY CHECK (id = 1), content jsonb NOT NULL)""")
        await connection.execute("INSERT INTO public_folder_state (id, content) VALUES (1, $1::jsonb) ON CONFLICT DO NOTHING",
                                 json.dumps(empty_folders()))
        seeded = await connection.fetchval("SELECT key FROM app_meta WHERE key = 'initial_boards_seeded'")
        if not seeded:
            for board_id, name in (("id1", "Шаблон"), ("id2", "Шаблон 2")):
                await connection.execute("""INSERT INTO boards (id, name, content)
                  VALUES ($1, $2, $3::jsonb) ON CONFLICT (id) DO NOTHING""",
                  board_id, name, json.dumps(empty_content()))
            await connection.execute("INSERT INTO app_meta (key) VALUES ('initial_boards_seeded')")
    yield
    await app.state.pool.close()


app = FastAPI(title="Доска API", lifespan=lifespan)


@app.middleware("http")
async def identify_guest(request: Request, call_next):
    token = guest_id(request.cookies.get(GUEST_COOKIE))
    request.state.guest_id = token or secrets.token_urlsafe(32)
    response = await call_next(request)
    if token is None:
        response.set_cookie(GUEST_COOKIE, request.state.guest_id, max_age=GUEST_LIFETIME,
                            httponly=True, secure=COOKIE_SECURE, samesite="strict")
    return response


@app.get("/api/health")
async def health():
    async with app.state.pool.acquire() as connection:
        await connection.fetchval("SELECT 1")
    return {"ok": True}
