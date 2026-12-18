"""Recognize implementation patterns. Emit only controlled labels and line numbers."""

import io
import re
import tokenize
from pathlib import PurePosixPath


EXTENSIONS = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".sql"}
IGNORED = {
    "node_modules", "vendor", "third_party", "third-party", "dist", "build", "target", "coverage", "generated",
    "migrations", "venv", "env", "fixtures", "snapshots", "data", "dumps", "backups", "private", "secrets",
    "credentials", "keys", "config", "settings", "logs", "out", "staticfiles", "site-packages", "__pycache__",
}
SENSITIVE = re.compile(
    r"(?:^|[_.-])(?:secret[s]?|password[s]?|tokens?|credentials?|private|api[_-]?key|settings|"
    r"config|local|prod|generated|min|bundle|lock|dump|backup|seed|personal|pii|contacts?)(?:[_.-]|$)"
    r"|(?:gh[pousr]_|github_pat_|sk-|akia)[a-z0-9_-]{12,}|[a-z0-9]{36,}|\d{9,}", re.I,
)
GENERATED = re.compile(r"auto[- ]?generated|generated (?:by|file|code)|do not edit|@generated|code generated", re.I)


def safe_path(path):
    if not isinstance(path, str) or not path or len(path) > 300:
        return False
    return all(
        re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,99}", part)
        and part.lower() not in IGNORED and not SENSITIVE.search(part)
        for part in path.split("/")
    )


def eligible(path):
    return safe_path(path) and PurePosixPath(path).suffix.lower() in EXTENSIONS and not path.endswith(".d.ts")


# Labels describe the repository, never a person's skills, seniority or role.
PYTHON = {
    "django_models": ("Django", "Modelos de datos de Django", r"^class \w+\s*\([^)]*\bmodels\.Model\b"),
    "django_forms": ("Django", "Formularios de Django", r"^class \w+\s*\([^)]*\bforms\.(?:Model)?Form\b"),
    "django_routes": ("Django", "Definición de rutas de Django", r"^(?:re_)?path\s*\("),
    "drf": ("Django REST Framework", "Vistas y serializadores de API",
            r"^class \w+\s*\([^)]*\b(?:ModelSerializer|APIView|ModelViewSet|GenericViewSet|ViewSet)\b"),
    "fastapi": ("FastAPI", "Operaciones de una API con FastAPI", r"^@\w+\.(?:get|post|put|delete|patch)\s*\("),
    "flask": ("Flask", "Rutas de una aplicación Flask", r"^@\w+\.(?:route|get|post|put|delete|patch)\s*\("),
    "python_tests": ("Python", "Pruebas automatizadas con Python", r"^(?:async )?def test_\w+\s*\("),
    "http": ("HTTP", "Peticiones a servicios externos", r"\b(?:requests|httpx)\.(?:get|post|put|patch|delete|request)\s*\("),
    "async": ("Python", "Funciones asíncronas", r"^async def \w+\s*\("),
    "transactions": ("Django", "Transacciones de base de datos", r"^(?:@|with )transaction\.atomic\b"),
    "python_validation": ("Python", "Validación de datos", r"\braise (?:\w+\.)?ValidationError\s*\("),
}
SCRIPT = {
    "react": ("React", "Estado y efectos en componentes", r"\b(?:useState|useEffect|useReducer)\s*(?:<\w+>)?\("),
    "express": ("Express", "Rutas de un servidor Express", r"\b(?:app|router)\.(?:get|post|put|patch|delete)\s*\("),
    "fetch": ("HTTP", "Peticiones HTTP desde JavaScript o TypeScript", r"\b(?:fetch|axios\.(?:get|post|put|patch|delete))\s*\("),
    "js_tests": ("Pruebas automatizadas", "Casos de prueba en JavaScript o TypeScript", r"^(?:it|test)\s*\("),
}
JAVA = {
    "spring": ("Spring", "Controladores HTTP de Spring", r"^@(?:RestController|GetMapping|PostMapping|RequestMapping)\b"),
    "java_tests": ("JUnit", "Pruebas automatizadas en Java", r"^@Test\b"),
}
SQL = {
    "schema": ("SQL", "Definición de tablas e índices", r"(?i)^create\s+(?:unique\s+)?(?:table|index)\b"),
    "joins": ("SQL", "Consultas que combinan tablas", r"(?i)\bjoin\s+[\w.]+(?:\s+\w+)?\s+on\b"),
}
RULES = PYTHON | SCRIPT | JAVA | SQL
QUESTIONS = {
    "django_models": "¿Qué entidades relacionaste y qué regla de negocio debía respetar el modelo?",
    "django_forms": "¿Qué datos comprobaste y cómo trataste una entrada incorrecta?",
    "python_validation": "¿Qué situación rechazaste y cómo comunicaste el error?",
    "transactions": "¿Qué operaciones necesitaban completarse juntas y qué ocurría si una fallaba?",
    "http": "¿Qué datos intercambiaste con el servicio y qué hiciste si la petición fallaba?",
    "fetch": "¿Qué datos solicitaste y cómo se mostraban los errores en la interfaz?",
    "async": "¿Qué operación necesitaba esperar y cómo organizaste esa espera?",
    "schema": "¿Qué datos modelaste y qué restricciones o índices decidiste añadir?",
    "joins": "¿Qué tablas combinaste y a qué pregunta respondía el resultado?",
    "react": "¿Qué estado del componente gestionaste y cuándo debía actualizarse?",
}


def question_for(rule):
    if rule.endswith("_tests"):
        return "¿Qué comportamiento comprobaste y qué resultado debía producir la prueba?"
    return QUESTIONS.get(rule, "¿Qué operación implementaste, qué datos recibía y qué respuesta debía devolver?")


FRAMEWORKS = {
    "django_routes": r"\bdjango\.urls\b", "transactions": r"\bdjango\.db\b", "fastapi": r"\bfastapi\b",
    "flask": r"\bflask\b", "express": r"\bexpress\b", "react": r"\breact\b",
    "spring": r"\borg\.springframework\b", "java_tests": r"\bjunit\b",
}


def python_lines(text):
    """Ignore strings and comments, including multiline docstrings, without running a parser or imports."""
    lines = text.split("\n")
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type not in (tokenize.STRING, tokenize.COMMENT):
            continue
        first, column = token.start
        last, end = token.end
        for line in range(first - 1, last):
            start = column if line == first - 1 else 0
            stop = end if line == last - 1 else len(lines[line])
            lines[line] = lines[line][:start] + " " * (stop - start) + lines[line][stop:]
    return lines


def signals(path, text):
    if "\x00" in text or GENERATED.search(text[:2048]) or any(len(line) > 2000 for line in text.splitlines()):
        return {}
    suffix = PurePosixPath(path).suffix.lower()
    rules = {".py": PYTHON, ".sql": SQL, ".java": JAVA}.get(suffix, SCRIPT)
    if rules is PYTHON:
        try:
            lines = python_lines(text)
        except (tokenize.TokenError, SyntaxError, IndexError):
            return {}
        imports = "\n".join(line for line in lines if line.lstrip().startswith(("from ", "import ")))
    else:
        code = re.sub(r"/\*.*?\*/", lambda hit: "\n" * hit[0].count("\n"), text, flags=re.S)
        imports = "\n".join(line for line in code.splitlines() if re.search(r"^\s*import |=\s*require\(", line))
        lines = re.sub(r"""'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|//[^\n]*|--[^\n]*""", "", code).splitlines()
    result = {}
    for key, (_, _, pattern) in rules.items():
        if key in FRAMEWORKS and not re.search(FRAMEWORKS[key], imports):
            continue
        for number, line in enumerate(lines, 1):
            if re.search(pattern, line.strip()):
                result[key] = number
                break
    return result
