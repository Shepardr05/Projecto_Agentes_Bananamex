"""
auth.py -- Roles (usuario | admin), login, permisos por herramienta y auditoria.

  usuario : consulta datos SIN campos personales y la base de conocimiento.
  admin   : ademas, reglas de calidad, perfilado, muestras (enmascaradas) y auditoria.

El agente hace login y le pasa el rol a cada servidor MCP (STEWARD_USER / STEWARD_ROLE).
Cada servidor vuelve a validar el permiso (@guarded) y la base de datos aplica su propio
limite con un rol de Postgres distinto por perfil (ver scripts/load_db.py).

Crear usuarios:  python src/auth.py add NOMBRE usuario|admin
"""
from __future__ import annotations

import functools
import getpass
import hashlib
import hmac
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USERS_FILE = ROOT / "users.json"
ROLES = ("usuario", "admin")
ADMIN_ONLY = ("describe_table", "data_quality_profile", "run_governance_checks", "get_audit_log")
PII_COLUMNS = ("fec_nac", "genero_cte")  # clasificacion "Restringida" en el catalogo


@dataclass(frozen=True)
class User:
    name: str
    role: str


def can(role: str, tool: str) -> bool:
    """El nombre puede venir con prefijo de servidor (postgres_describe_table)."""
    return role == "admin" or not tool.endswith(ADMIN_ONLY)


# --- usuarios y login -------------------------------------------------------------------

def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def _load_users() -> dict:
    return json.loads(USERS_FILE.read_text(encoding="utf-8")) if USERS_FILE.exists() else {}


def add_user(name: str, role: str, password: str) -> None:
    if role not in ROLES:
        raise SystemExit(f"Rol invalido '{role}'. Usa: {', '.join(ROLES)}")
    users, salt = _load_users(), os.urandom(16)
    users[name] = {"role": role, "salt": salt.hex(), "hash": _hash(password, salt)}
    USERS_FILE.write_text(json.dumps(users, indent=2), encoding="utf-8")


def login(name: str, password: str) -> User | None:
    rec = _load_users().get(name)
    if rec and hmac.compare_digest(rec["hash"], _hash(password, bytes.fromhex(rec["salt"]))):
        return User(name, rec["role"])
    return None


def login_from_argv(argv: list[str]) -> User:
    """Quita '--user NOMBRE' de argv y hace login (contrasena: STEWARD_PASSWORD o prompt)."""
    if "--user" in argv:
        i = argv.index("--user")
        name = argv[i + 1]
        del argv[i : i + 2]
    else:
        name = input("Usuario: ").strip()
    user = login(name, os.getenv("STEWARD_PASSWORD") or getpass.getpass("Contrasena: "))
    if user is None:
        raise SystemExit("Usuario o contrasena incorrectos (crea usuarios con: python src/auth.py add NOMBRE rol).")
    return user


# --- identidad dentro de un servidor MCP --------------------------------------------------

def current() -> User:
    """Quien esta usando ESTE servidor MCP. Sin rol valido -> 'usuario' (minimo privilegio)."""
    role = os.getenv("STEWARD_ROLE", "usuario")
    return User(os.getenv("STEWARD_USER", "desconocido"), role if role in ROLES else "usuario")


# --- auditoria ----------------------------------------------------------------------------

def audit_path() -> Path:
    return Path(os.getenv("STEWARD_AUDIT_FILE") or ROOT / "logs" / "audit.jsonl")


def audit(user: User, tool: str, args: dict, allowed: bool) -> None:
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "user": user.name, "role": user.role,
           "tool": tool, "allowed": allowed, "args": json.dumps(args, ensure_ascii=False, default=str)[:500]}
    try:
        path = audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:  # la auditoria no debe tumbar la herramienta; stdout es del protocolo MCP
        print(f"[auditoria] no se pudo escribir: {exc}", file=sys.stderr)


def read_audit(limit: int = 20) -> str:
    path = audit_path()
    if not path.exists():
        return "(sin registros de auditoria)"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()[-max(1, limit):]]
    head = "| ts | usuario | rol | herramienta | permitido | argumentos |\n|---|---|---|---|---|---|"
    return head + "\n" + "\n".join(
        f"| {r['ts']} | {r['user']} | {r['role']} | {r['tool']} | {'si' if r['allowed'] else 'NO'} | "
        f"{r['args'].replace('|', '/')} |" for r in rows)


def guarded(fn):
    """Decorador de tools MCP: valida el rol, audita y niega con un mensaje que el LLM entiende.
    Se pone DEBAJO de @mcp.tool()."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        user = current()
        allowed = can(user.role, fn.__name__)
        audit(user, fn.__name__, kwargs, allowed)
        if not allowed:
            return (f"ACCESO DENEGADO: '{fn.__name__}' requiere rol admin (tu rol: {user.role}). "
                    "Explica al usuario que no tiene permiso para eso; no intentes otra via.")
        return fn(*args, **kwargs)
    return wrapper


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "add":
        add_user(sys.argv[2], sys.argv[3], getpass.getpass("Contrasena: "))
        print(f"Usuario '{sys.argv[2]}' guardado con rol '{sys.argv[3]}' en {USERS_FILE.name}")
    else:
        print("Uso: python src/auth.py add NOMBRE usuario|admin")
