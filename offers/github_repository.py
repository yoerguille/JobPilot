"""Read bounded public GitHub snapshots. All requests use one fixed HTTPS origin."""

import base64
import hashlib
import json
import re
import time
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .repository_signals import eligible, safe_path, signals


MAX_FILES = 15
MAX_BYTES = 96 * 1024
MAX_SECONDS = 30
URL = re.compile(r"https://github\.com/([a-z0-9][a-z0-9-]{0,38})/([a-z0-9_][a-z0-9_.-]{0,99})/?", re.I)


class RepositoryError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def canonical_url(value):
    match = URL.fullmatch(value.strip())
    if not match:
        return ""
    owner, repo = match.groups()
    repo = repo.lower().removesuffix(".git")
    return f"https://github.com/{owner.lower()}/{repo}" if repo else ""


def get_json(path, limit, timeout):
    request = Request(f"https://api.github.com/repos/{path}", headers={
        "Accept": "application/vnd.github+json", "User-Agent": "JobPilot-Profile",
    })
    try:
        with build_opener(NoRedirect).open(request, timeout=timeout) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise RepositoryError("La respuesta de GitHub supera el tamaño permitido.")
        return json.loads(data)
    except HTTPError as exc:
        if exc.code in (403, 429):
            raise RepositoryError("GitHub ha limitado el acceso. Vuelve a intentarlo más tarde.") from exc
        if exc.code in (404, 409):
            raise RepositoryError("Comprueba que el repositorio existe, es público y tiene código.") from exc
        raise RepositoryError("GitHub no pudo servir este repositorio. Revisa la URL e inténtalo de nuevo.") from exc
    except (OSError, URLError, HTTPException, ValueError, RecursionError) as exc:
        raise RepositoryError("No se pudo leer GitHub. Inténtalo más tarde.") from exc


def checked_sha(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise RepositoryError("GitHub devolvió una revisión no válida.")
    return value


@dataclass(frozen=True)
class Snapshot:
    url: str
    scope: str
    revision: str
    tree: str

    @property
    def digest(self):
        return hashlib.sha256(f"{self.url}\n{self.revision}\n{self.scope}".encode()).hexdigest()

    @property
    def slug(self):
        return self.url.removeprefix("https://github.com/")


def resolve(url, scope):
    url = canonical_url(url)
    if not url or (scope and not safe_path(scope)):
        raise RepositoryError("El repositorio o la carpeta no son válidos.")
    slug = url.removeprefix("https://github.com/")
    commits = get_json(f"{slug}/commits?per_page=1", 256 * 1024, 8)
    try:
        latest = commits[0]
        return Snapshot(url, scope, checked_sha(latest["sha"]), checked_sha(latest["commit"]["tree"]["sha"]))
    except (IndexError, KeyError, TypeError) as exc:
        raise RepositoryError("No se ha podido identificar la última revisión del repositorio.") from exc


def collect(snapshot):
    deadline = time.monotonic() + MAX_SECONDS
    tree = get_json(f"{snapshot.slug}/git/trees/{snapshot.tree}?recursive=1", 4 * 1024 * 1024, 8)
    if not isinstance(tree, dict) or tree.get("truncated") or not isinstance(tree.get("tree"), list):
        raise RepositoryError("GitHub no ha devuelto el listado completo de archivos del repositorio.")
    files = []
    partial = False
    for entry in tree["tree"]:
        if not isinstance(entry, dict) or entry.get("type") != "blob" or entry.get("mode") not in ("100644", "100755"):
            continue
        path = entry.get("path")
        if not eligible(path) or (snapshot.scope and not path.startswith(snapshot.scope + "/")):
            continue
        size = entry.get("size")
        if not isinstance(size, int) or size <= 0 or size > MAX_BYTES:
            partial = True
            continue
        files.append((path, checked_sha(entry.get("sha")), size))
    if not files:
        raise RepositoryError("No hay archivos compatibles en ese ámbito. Revisa la carpeta y los límites.")
    findings = {}
    reviewed = 0
    for path, sha, size in sorted(files)[:MAX_FILES]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        blob = get_json(f"{snapshot.slug}/git/blobs/{sha}", MAX_BYTES * 2, min(8, remaining))
        if not isinstance(blob, dict) or blob.get("encoding") != "base64" or not isinstance(blob.get("content"), str):
            raise RepositoryError("GitHub no devolvió el archivo solicitado.")
        try:
            raw = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
        except ValueError as exc:
            raise RepositoryError("GitHub devolvió un archivo ilegible.") from exc
        digest = hashlib.sha1(f"blob {size}\0".encode() + raw, usedforsecurity=False).hexdigest()
        if len(raw) != size or digest != sha:
            raise RepositoryError("El archivo recibido no coincide con la revisión seleccionada.")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            continue
        reviewed += 1
        for key, line in signals(path, text).items():
            references = findings.setdefault(key, [])
            if len(references) < 3:
                references.append({"path": path, "line": line})
    if not reviewed:
        raise RepositoryError("No se han podido leer archivos de texto en esa carpeta.")
    return findings, reviewed, partial or reviewed < len(files)
