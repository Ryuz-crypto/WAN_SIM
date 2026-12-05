from __future__ import annotations

import argparse
import base64
import getpass
import os
import re
import subprocess
import sys
import tempfile
import warnings
from contextlib import suppress
from pathlib import Path


REPO_URL = "https://github.com/Ryuz-crypto/WAN_SIM.git"
TOKEN_PATH = Path("/var/lib/wansim-installer/github-token")
RELEASE_PATTERN = r"^v(?:[2-9]|[1-9][0-9]+)\.[0-9]+\.[0-9]+(?:-(stable|prestable|beta\.[0-9]+|rc\.[0-9]+))?$"


class GitHubUpdateError(RuntimeError):
    pass


class GitHubUpdates:
    # Selecciona la ubicación de la credencial de GitHub.
    def __init__(self, token_path: Path = TOKEN_PATH):
        self.token_path = token_path

    # Indica si existe el archivo de credenciales para las actualizaciones.
    def configured(self) -> bool:
        return self.token_path.is_file()

    # Lee el token guardado o devuelve texto vacío cuando aún no se ha configurado.
    def _read_token(self) -> str:
        try:
            return self.token_path.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return ""
        except (OSError, ValueError):
            raise GitHubUpdateError("No se pudo leer el token de GitHub.") from None

    # Valida y guarda la credencial de actualización.
    def set_token(self, token: object) -> None:
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{8,512}", token):
            raise GitHubUpdateError("El formato del token de GitHub no es válido.")
        self._git(["ls-remote", "--exit-code", REPO_URL, "HEAD"], token=token)
        pending = None
        try:
            self.token_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="ascii", dir=self.token_path.parent, delete=False,
            ) as staging:
                pending = Path(staging.name)
                staging.write(token + "\n")
            pending.replace(self.token_path)
        except OSError:
            if pending is not None:
                with suppress(OSError):
                    pending.unlink(missing_ok=True)
            raise GitHubUpdateError("No se pudo guardar el token de GitHub.") from None

    # Retira la credencial de actualización almacenada.
    def clear_token(self) -> None:
        try:
            self.token_path.unlink(missing_ok=True)
        except OSError:
            raise GitHubUpdateError("No se pudo eliminar el token de GitHub.") from None

    # Consulta las etiquetas de versión del repositorio.
    def tags(self) -> str:
        return self._git(["ls-remote", "--tags", "--refs", REPO_URL], token=self._read_token())

    # Descarga la revisión solicitada al directorio de destino.
    def download(self, release: str, destination: Path) -> None:
        if not re.fullmatch(RELEASE_PATTERN, release):
            raise GitHubUpdateError("Etiqueta de versión no permitida.")
        ref = f"refs/tags/{release}"
        self._git(["init", "--quiet", str(destination)])
        self._git(
            ["-C", str(destination), "fetch", "--quiet", "--no-tags", "--depth=1", REPO_URL, f"{ref}:{ref}"],
            token=self._read_token(), timeout=180,
        )
        self._git(["-C", str(destination), "checkout", "--quiet", "--detach", f"{ref}^{{commit}}"])

    # Ejecuta Git con las credenciales y opciones del actualizador.
    @staticmethod
    def _git(args: list[str], *, token: str = "", timeout: int = 25) -> str:
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("GIT_TRACE") and key not in {"GIT_CURL_VERBOSE", "WANSIM_GITHUB_AUTHORIZATION"}}
        env["GIT_TERMINAL_PROMPT"] = "0"
        cmd = ["git"]
        if token:
            env.pop("GIT_SSL_NO_VERIFY", None)
            env["GIT_ASKPASS"] = "/bin/false"
            encoded = base64.b64encode(f"x-access-token:{token}".encode("ascii")).decode("ascii")
            env["WANSIM_GITHUB_AUTHORIZATION"] = f"Authorization: Basic {encoded}"
            scope = f"http.{REPO_URL}"
            header = f"{scope}.extraHeader"
            cmd.extend(["-c", "credential.helper=", "-c", f"{scope}.followRedirects=false", "-c", f"{scope}.sslVerify=true",
                        "-c", f"{header}=", f"--config-env={header}=WANSIM_GITHUB_AUTHORIZATION"])
        try:
            result = subprocess.run(cmd + args, env=env, text=True, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            raise GitHubUpdateError("Git no pudo completar la operación. Comprueba la instalación de Git y la conectividad.") from None
        if result.returncode:
            if REPO_URL not in args:
                raise GitHubUpdateError("No se pudo preparar la descarga de la etiqueta solicitada.")
            if token:
                raise GitHubUpdateError("GitHub no permitió la operación. Verifica que la etiqueta exista y que el token tenga acceso de lectura a WAN_SIM.")
            raise GitHubUpdateError("No se pudo acceder a WAN_SIM o a la etiqueta solicitada. Si el repositorio es privado, configura un token de GitHub.")
        return result.stdout


# Despacha los subcomandos de credenciales y acceso al repositorio de actualizaciones.
def main() -> int:
    parser = argparse.ArgumentParser(description="Acceso al repositorio oficial de WAN_SIM.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set")
    commands.add_parser("clear")
    commands.add_parser("status")
    download = commands.add_parser("download")
    download.add_argument("release")
    download.add_argument("destination", type=Path)
    args = parser.parse_args()
    updates = GitHubUpdates()
    try:
        if args.command == "set":
            if not sys.stdin.isatty():
                raise GitHubUpdateError("Configura el token desde una terminal interactiva.")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    token = getpass.getpass("Token de GitHub: ")
            except (OSError, EOFError, getpass.GetPassWarning):
                raise GitHubUpdateError("No se pudo leer el token desde la terminal.") from None
            updates.set_token(token)
            print("Token de GitHub validado y guardado.")
        elif args.command == "clear":
            updates.clear_token()
            print("Token de GitHub eliminado.")
        elif args.command == "status":
            print("Token de GitHub configurado." if updates.configured() else "Token de GitHub sin configurar.")
        else:
            updates.download(args.release, args.destination)
    except GitHubUpdateError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
