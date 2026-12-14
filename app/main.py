"""FastAPI aplikace: HTTP stránky, chybové stránky, úlohy na pozadí a WebSocket endpoint.

Herní a lobby logika je v handlers.py (zprávy), game_flow.py (průběh hry)
a game_logic.py (pravidla)."""
import asyncio
import html
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config, connections, state
from .game_logic import GameError
from .handlers import CLOSE, HANDLERS, ClientError, Conn
from .security import SecurityHeadersMiddleware

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("exploding_kittens")

STATIC_DIR = Path(__file__).parent / "static"


# ---------------------------------------------------------------------------
# Stránky (název a verze se dosazují jednou při startu)
# ---------------------------------------------------------------------------
def _load_version() -> str:
    try:
        data = json.loads((STATIC_DIR / "version.json").read_text(encoding="utf-8"))
        return str(data.get("version", ""))
    except Exception:
        return ""  # chybějící nebo poškozený soubor nesmí shodit aplikaci


APP_VERSION = _load_version()


def _render_page(admin: bool = False) -> str:
    """Hlavní stránka; /super_power je tatáž stránka v admin režimu."""
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    name = html.escape(config.APP_NAME)
    version = html.escape(APP_VERSION)
    admin_script = f'<script src="/static/super_power.js?v={version}"></script>' if admin else ""
    return (page
            .replace("{{PAGE_TITLE}}", f"Super Power — {name}" if admin else name)
            .replace("{{BODY_CLASS}}", "admin-page" if admin else "")
            .replace("{{ADMIN_SCRIPT}}", admin_script)
            .replace("{{APP_NAME}}", name)
            .replace("{{APP_VERSION}}", version))


PAGES = {"index": _render_page(admin=False), "super_power": _render_page(admin=True)}

ERROR_TEXTS = {
    404: ("Stránka nenalezena", "Tahle stránka neexistuje. Možná ji spolklo výbušné koťátko."),
    405: ("Akci nelze provést", "Tuhle akci tato adresa nepodporuje."),
    500: ("Něco se pokazilo", "Na serveru nastala chyba. Zkus to prosím za chvíli znovu."),
}


def _error_response(request: Request, status: int):
    title, text = ERROR_TEXTS.get(status, ("Chyba", "Požadavek se nepodařilo zpracovat."))
    if "text/html" not in request.headers.get("accept", ""):
        return PlainTextResponse(f"{status} {title}", status_code=status)
    name = html.escape(config.APP_NAME)
    version = html.escape(APP_VERSION)
    page = f"""<!DOCTYPE html>
<html lang="cs" data-theme="light">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
    <title>{title} — {name}</title>
    <link rel="icon" type="image/x-icon" href="/static/images/favicon.ico?v={version}">
    <link rel="stylesheet" href="/static/style.css?v={version}">
</head>
<body>
    <div class="container">
        <header><h1>{name}</h1></header>
        <div class="screen">
            <div class="box login-box error-page">
                <h2>{status} · {title}</h2>
                <p>{text}</p>
                <a class="btn-primary" href="/">Zpět do hry</a>
            </div>
        </div>
    </div>
</body>
</html>"""
    return HTMLResponse(page, status_code=status)


# ---------------------------------------------------------------------------
# Aplikace
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    tasks = [asyncio.create_task(coro()) for coro in (
        connections.cleanup_lobbies, connections.periodic_cleanup,
        connections.monitor_heartbeats, connections.game_ticker)]
    logger.info("Server started (version=%s, log_level=%s)", APP_VERSION or "?", config.LOG_LEVEL)
    if not config.ADMIN_PASSWORD:
        logger.warning("ADMIN_PASSWORD není nastaveno - admin režim Super Power je vypnutý")
    if "*" in config.ALLOWED_ORIGINS:
        logger.warning("ALLOWED_ORIGINS='*' - WebSocket přijme připojení z libovolného webu; "
                       "v produkci nastavte konkrétní doménu")
    yield
    for task in tasks:
        task.cancel()
    logger.info("Server stopped")


app = FastAPI(title=config.APP_NAME, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    # Aplikace nepoužívá cookies ani credentials
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    return _error_response(request, exc.status_code)


@app.exception_handler(Exception)
async def server_error_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return _error_response(request, 500)


# HEAD kvůli dohledovým službám (uptime monitoring)
@app.api_route("/", methods=["GET", "HEAD"])
async def get_index():
    return HTMLResponse(PAGES["index"])


@app.api_route("/super_power", methods=["GET", "HEAD"])
async def get_super_power():
    return HTMLResponse(PAGES["super_power"])


@app.api_route("/health", methods=["GET", "HEAD"])
async def health_check():
    return JSONResponse({
        "status": "ok",
        "version": APP_VERSION,
        "lobbies": len(state.lobbies),
        "players": len(state.player_registry),
        "connections": len(state.connected_clients),
    })


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------
def _client_ip(ws: WebSocket) -> str:
    return ws.client.host if ws.client else "unknown"


def _origin_allowed(ws: WebSocket) -> bool:
    if "*" in config.ALLOWED_ORIGINS:
        return True
    return ws.headers.get("origin", "") in config.ALLOWED_ORIGINS


async def _receive(conn: Conn, auth_deadline: float):
    """Další zpráva. Nepřihlášené spojení musí do WS_AUTH_TIMEOUT poslat
    přihlášení, jinak se zavře (nesmí jen držet slot)."""
    if conn.player_id:
        return await conn.ws.receive_text()
    remaining = auth_deadline - time.monotonic()
    if remaining <= 0:
        raise asyncio.TimeoutError
    return await asyncio.wait_for(conn.ws.receive_text(), timeout=remaining)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    ip = _client_ip(websocket)
    await websocket.accept()

    if not _origin_allowed(websocket):
        logger.warning("Rejected WS: disallowed origin (ip=%s)", ip)
        await websocket.close(code=4003)
        return
    if state.ip_connections[ip] >= config.MAX_CONNECTIONS_PER_IP:
        logger.warning("Rejected WS: connection limit for %s", ip)
        await websocket.close(code=4029)
        return

    state.ip_connections[ip] += 1
    conn = Conn(ws=websocket, ip=ip)
    auth_deadline = time.monotonic() + config.WS_AUTH_TIMEOUT
    logger.info("WS connected (ip=%s, active=%d)", ip, state.ip_connections[ip])

    try:
        while True:
            try:
                raw = await _receive(conn, auth_deadline)
            except asyncio.TimeoutError:
                logger.info("WS closed: not authenticated within %ss (ip=%s)", config.WS_AUTH_TIMEOUT, ip)
                await websocket.close(code=4008)
                break

            if conn.player_id:
                state.player_last_activity[conn.player_id] = time.time()
            if len(raw) > config.MAX_WS_MESSAGE_SIZE:
                await websocket.send_json({"type": "error", "message": "Zpráva je příliš velká"})
                continue
            if not state.rate_limiter.is_allowed(ip):
                await websocket.send_json({"type": "error", "message": "Příliš mnoho zpráv, zpomal"})
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = None
            if not isinstance(data, dict) or not isinstance(data.get("type"), str):
                await websocket.send_json({"type": "error", "message": "Neplatný formát zprávy"})
                continue

            msg_type = data["type"]
            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            handler = HANDLERS.get(msg_type)
            if not handler:
                await websocket.send_json({"type": "error", "message": "Neznámý typ zprávy"})
                continue
            logger.debug("WS msg=%s player=%s ip=%s", msg_type, conn.player_id, ip)
            try:
                if await handler(conn, data) is CLOSE:
                    break
            except ClientError as e:
                error = {"type": "error", "message": str(e)}
                if e.code:
                    error["code"] = e.code
                await websocket.send_json(error)
            except GameError as e:
                await websocket.send_json({"type": "error", "message": str(e)})

    except WebSocketDisconnect:
        logger.info("WS disconnected: player=%s ip=%s", conn.player_id, ip)
    except Exception as e:
        logger.error("WS error: player=%s ip=%s error=%s", conn.player_id, ip, e, exc_info=True)
    finally:
        state.ip_connections[ip] = max(0, state.ip_connections[ip] - 1)
        pid = conn.player_id
        if pid:
            current_ws = state.connected_clients.get(pid)
            if current_ws is websocket:
                try:
                    await connections.handle_connection_lost(pid)
                except Exception as err:
                    logger.error("Error in handle_connection_lost: %s", err, exc_info=True)
            elif current_ws is None:
                # Hráč se mezitím nepřipojil jinde - heartbeat nepotřebujeme
                state.player_last_activity.pop(pid, None)
