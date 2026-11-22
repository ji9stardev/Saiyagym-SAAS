"""Inspección heurística local; imprime ubicaciones, nunca valores detectados.

Uso: python scripts/auditar_secretos.py [--historial]
No sustituye un escáner de secretos dedicado ni verifica credenciales en proveedores.
"""
import argparse
import ast
import re
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PATRONES = {
    "clave_privada": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "aws_access_key": re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "token_proveedor": re.compile(rb"\b(?:ghp_|github_pat_|sk_live_|sk-proj-|APP_USR-)[A-Za-z0-9_-]{25,}\b"),
    "url_con_password": re.compile(rb"\b(?:postgres(?:ql)?|mysql|redis|amqps?)://[^\s:@/]+:[^\s@/]+@"),
}
NOMBRES = re.compile(r"(?:secret_key|access_token|api_key|db_password|email_host_password|webhook_secret)$", re.I)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=RAIZ)


def inspeccionar(nombre, datos):
    hallazgos = set()
    for tipo, patron in PATRONES.items():
        for coincidencia in patron.finditer(datos):
            hallazgos.add((nombre, datos[:coincidencia.start()].count(b"\n") + 1, tipo))
    if nombre.endswith(".py") and "/migrations/" not in nombre and not Path(nombre).name.startswith("test"):
        try:
            arbol = ast.parse(datos.decode("utf-8-sig"))
        except (SyntaxError, UnicodeDecodeError):
            return hallazgos
        for nodo in ast.walk(arbol):
            if not isinstance(nodo, ast.Assign) or not isinstance(nodo.value, ast.Constant):
                continue
            if not isinstance(nodo.value.value, str) or not nodo.value.value:
                continue
            if any(isinstance(t, ast.Name) and NOMBRES.search(t.id) for t in nodo.targets):
                hallazgos.add((nombre, nodo.lineno, "credencial_literal"))
    return hallazgos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historial", action="store_true")
    opciones = parser.parse_args()
    hallazgos = set()
    archivos = git("ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0")
    for nombre in set(filter(None, archivos)):
        if Path(nombre).name == ".env":
            hallazgos.add((nombre, 0, "env_versionado"))
            continue
        archivo = RAIZ / nombre
        if archivo.is_file() and archivo.stat().st_size <= 2_000_000:
            hallazgos.update(inspeccionar(nombre, archivo.read_bytes()))
    if opciones.historial:
        for linea in git("rev-list", "--objects", "--all").decode().splitlines():
            objeto, _, nombre = linea.partition(" ")
            if not nombre or git("cat-file", "-t", objeto).strip() != b"blob":
                continue
            if Path(nombre).name == ".env":
                hallazgos.add((f"historial:{objeto[:8]}:{nombre}", 0, "env_versionado"))
                continue
            if int(git("cat-file", "-s", objeto)) <= 2_000_000:
                resultados = inspeccionar(nombre, git("cat-file", "blob", objeto))
                hallazgos.update((f"historial:{objeto[:8]}:{n}", linea, tipo) for n, linea, tipo in resultados)
    for nombre, linea, tipo in sorted(hallazgos):
        print(f"{nombre}:{linea}: {tipo}")
    print(f"Candidatos detectados: {len(hallazgos)}. Los valores no se muestran.")
    return bool(hallazgos)


if __name__ == "__main__":
    raise SystemExit(main())
