"""Querschnittliche Betriebslogik: Audit-Protokoll, strukturiertes Log, Identitaet.

Dieses Modul uebertraegt das WITT-Betriebsmuster aus dem Schwester-Projekt
proalpha-mcp (dort in shared/db.py) auf den Proxmox-Server - jedoch OHNE Datenbank/
ODBC-Teile, da Proxmox ueber seine HTTPS-API angesprochen wird.

Es stellt bereit:
  - audit()            -> schreibt je Werkzeugaufruf eine Zeile in die Audit-Datei
  - observed()         -> Decorator, der Laufzeit misst und ein JSON-Log je Aufruf erzeugt
  - current_identity() -> best-effort-Ermittlung des aufrufenden Benutzers (nur Metadaten)
  - read_only_hints()  -> Standard-Annotationen fuer lesende Werkzeuge (Client-Hinweis)
  - public_error()     -> einheitliche, nicht-durchgereichte Fehlerantwort

Wichtig (DSGVO/Governance): Protokolliert werden nur METADATEN - Zeitstempel,
Werkzeugname, Identitaet, Aufrufparameter (mit maskierten Geheimnissen), Status und
Laufzeit. Niemals Ergebnisdaten, Tokens oder Kennwoerter.
"""
from __future__ import annotations

import functools
import inspect
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone

# Diese Helfer liefert FastMCP zur Laufzeit innerhalb eines Werkzeugaufrufs.
from fastmcp.server.dependencies import get_http_request, get_access_token

# --- Protokollierung einrichten (einmalig beim Import) ---------------------

# Normales Text-Log (Diagnose).
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("proxmox_mcp")

# Schluesselnamen, deren WERTE im Audit maskiert werden (Geheimnis-Verdacht).
SECRET_HINTS = ("pwd", "pass", "secret", "token", "key", "command")

# Audit-Datei: separater Logger, schreibt NUR in die Audit-Datei (nie ins Text-Log).
# Zielpfad ueber AUDIT_LOG_PATH konfigurierbar (fuer den Container-Volume-Mount);
# Standard: audit.log neben dem Projekt (Host-/Entwicklerbetrieb).
audit_logger = logging.getLogger("proxmox_mcp.audit")
if not audit_logger.handlers:
    _audit_path = os.getenv("AUDIT_LOG_PATH") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "audit.log",
    )
    try:
        _ah = logging.FileHandler(_audit_path)
        _ah.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        audit_logger.addHandler(_ah)
        audit_logger.setLevel(logging.INFO)
        audit_logger.propagate = False
    except OSError:
        # Falls der Pfad nicht beschreibbar ist, nicht den Serverstart verhindern.
        logger.warning("Audit-Datei %s nicht beschreibbar - Audit deaktiviert.", _audit_path)

# Strukturiertes Log: ein JSON-Objekt je Werkzeugaufruf auf stdout (fuer Docker/Log-Sammler).
structured_logger = logging.getLogger("proxmox_mcp.structured")
if not structured_logger.handlers:
    _stream = logging.StreamHandler(sys.stdout)
    _stream.setFormatter(logging.Formatter("%(message)s"))  # reine JSON-Zeile
    structured_logger.addHandler(_stream)
    structured_logger.setLevel(logging.INFO)
    structured_logger.propagate = False


# --- Identitaet -------------------------------------------------------------

def current_identity() -> str:
    """Best-effort-Identitaet des Aufrufers (nur Metadaten, keine Auswertung).

    Reihenfolge: OAuth-Token-Subjekt/Client, dann bekannte Identitaets-Header
    (Azure/Copilot-Studio-typisch). Ist nichts ermittelbar -> "unbekannt".
    Tokens/Kennwoerter werden nie gelesen oder protokolliert.
    """
    try:
        tok = get_access_token()
        if tok is not None:
            for c in (getattr(tok, "subject", None), getattr(tok, "client_id", None)):
                if c:
                    return str(c)
    except Exception:
        pass
    try:
        req = get_http_request()
        for hname in ("x-ms-client-principal-name", "x-ms-client-principal-id",
                      "x-forwarded-user", "x-forwarded-email", "x-authenticated-user"):
            v = req.headers.get(hname)
            if v:
                return v
    except Exception:
        pass
    return "unbekannt"


# --- Audit + strukturiertes Log --------------------------------------------

def _mask_params(params: dict) -> dict:
    """Maskiert Werte, deren Schluesselname auf ein Geheimnis/sensiblen Inhalt hindeutet.

    Beim Proxmox-Server ist u. a. der Parameter 'command' (auszufuehrender Shell-Befehl)
    bewusst als sensibel eingestuft und wird maskiert.
    """
    return {k: ("***" if any(s in k.lower() for s in SECRET_HINTS) else v)
            for k, v in (params or {}).items()}


def audit(tool_name: str, params: dict, identity: str) -> None:
    """Schreibt eine Audit-Zeile: Zeitstempel (vom Handler), Werkzeug, Identitaet, Parameter."""
    try:
        audit_logger.info("tool=%s identity=%s params=%s", tool_name, identity, _mask_params(params))
    except Exception:
        logger.warning("Audit-Protokollierung fehlgeschlagen fuer %s", tool_name)


# Fehlerarten, die eine ABGELEHNTE (nicht: unerwartete) Anfrage kennzeichnen -> Log-Level WARN.
_REJECTED_ERROR_TYPES = ("PermissionError", "ValueError")


def _emit_structured(tool_name, params, identity, request_id, status, duration_ms, error_type):
    """Schreibt genau einen JSON-Logeintrag je Werkzeugaufruf auf stdout.

    Log-Level: INFO bei Erfolg, WARN bei abgelehnten Anfragen (Validierung/Berechtigung),
    ERROR bei unerwarteten Fehlern. Nur Metadaten, keine Nutzdaten.
    """
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id,
        "user": identity,
        "tool": tool_name,
        "parameters": _mask_params(params),
        "status": status,
        "duration_ms": duration_ms,
    }
    if error_type:
        entry["error_type"] = error_type
    line = json.dumps(entry, ensure_ascii=False, default=str)
    if status == "ok":
        structured_logger.info(line)
    elif error_type in _REJECTED_ERROR_TYPES:
        structured_logger.warning(line)
    else:
        structured_logger.error(line)


def _collect_params(func, args, kwargs) -> dict:
    """Bindet die Aufrufargumente an die Funktionssignatur (fuer das Protokoll)."""
    try:
        sig = inspect.signature(func)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        params = dict(bound.arguments)
        # 'self' bei Methoden nicht protokollieren.
        params.pop("self", None)
        return params
    except TypeError:
        return dict(kwargs)


def observed(tool_name: str):
    """Decorator fuer MCP-Werkzeuge: Audit-Zeile + strukturierter JSON-Logeintrag je Aufruf.

    Unterstuetzt sowohl synchrone als auch asynchrone Werkzeuge (Proxmox hat beides,
    z. B. ist execute_command async). Auf die Werkzeug-Definition wird der Decorator
    UNTER @mcp.tool(...) gelegt, damit FastMCP die Original-Signatur sieht.
    """
    def decorator(func):
        is_async = inspect.iscoroutinefunction(func)

        if is_async:
            @functools.wraps(func)
            async def awrapper(*args, **kwargs):
                params = _collect_params(func, args, kwargs)
                identity = current_identity()
                request_id = uuid.uuid4().hex
                start = time.monotonic()
                audit(tool_name, params, identity)
                try:
                    result = await func(*args, **kwargs)
                except Exception as ex:
                    duration_ms = round((time.monotonic() - start) * 1000, 1)
                    _emit_structured(tool_name, params, identity, request_id, "error",
                                     duration_ms, type(ex).__name__)
                    raise
                duration_ms = round((time.monotonic() - start) * 1000, 1)
                _emit_structured(tool_name, params, identity, request_id, "ok", duration_ms, None)
                return result
            return awrapper

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            params = _collect_params(func, args, kwargs)
            identity = current_identity()
            request_id = uuid.uuid4().hex
            start = time.monotonic()
            audit(tool_name, params, identity)
            try:
                result = func(*args, **kwargs)
            except Exception as ex:
                duration_ms = round((time.monotonic() - start) * 1000, 1)
                _emit_structured(tool_name, params, identity, request_id, "error",
                                 duration_ms, type(ex).__name__)
                raise
            duration_ms = round((time.monotonic() - start) * 1000, 1)
            _emit_structured(tool_name, params, identity, request_id, "ok", duration_ms, None)
            return result
        return wrapper
    return decorator


# --- Annotationen + Fehlerantwort ------------------------------------------

def read_only_hints(title: str) -> dict:
    """Standard-Annotationen fuer LESENDE Werkzeuge.

    Annotationen sind Hinweise fuer den Client, KEINE Sicherheitsgarantie.
    Die eigentliche Schreib-Absicherung erfolgt ueber den Proxmox-API-Token
    (nur mit PVEAuditor-Rolle vergeben) und die Deaktivierung schreibender Werkzeuge.
    """
    return {"title": title, "readOnlyHint": True, "destructiveHint": False,
            "idempotentHint": True, "openWorldHint": False}


def write_hints(title: str) -> dict:
    """Annotationen fuer ein potenziell veraenderndes Werkzeug (z. B. VM-Befehlsausfuehrung)."""
    return {"title": title, "readOnlyHint": False, "destructiveHint": True,
            "idempotentHint": False, "openWorldHint": True}


def public_error(ex: Exception) -> dict:
    """Einheitliche Fehlerantwort - reicht keine rohen Ausnahmen/Interna nach aussen."""
    logger.exception("MCP-Werkzeug fehlgeschlagen: %s", type(ex).__name__)
    msg = str(ex) if isinstance(ex, (ValueError, PermissionError, RuntimeError)) \
        else "Die Proxmox-Abfrage ist fehlgeschlagen. Details stehen im Serverprotokoll."
    return {"status": "ERROR", "error_type": type(ex).__name__, "message": msg}
