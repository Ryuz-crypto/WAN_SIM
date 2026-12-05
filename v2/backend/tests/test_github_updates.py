from __future__ import annotations

import base64
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wansim_v2.github_updates import GitHubUpdateError, GitHubUpdates, REPO_URL


class GitHubUpdatesTests(unittest.TestCase):
    # Prepara las dependencias y el estado inicial de cada caso de prueba.
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.updates = GitHubUpdates(self.root / "installer" / "github-token")

    # Comprueba el uso de la misma credencial y su conservación si falla el reemplazo.
    def test_token_is_shared_by_tag_queries_and_downloads_and_survives_failed_rotation(self):
        token = "fixture_github_pat_read_only"
        denied = "fixture_revoked_token"
        with patch("wansim_v2.github_updates.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout="abc\trefs/tags/v5.0.1\n")
            self.updates.set_token(token)
            self.assertEqual(self.updates.token_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.updates.token_path.parent.stat().st_mode & 0o777, 0o700)
            self.assertIn("v5.0.1", GitHubUpdates(self.updates.token_path).tags())
            self.updates.download("v5.0.1", self.root / "checkout")

            requests = [call for call in run.call_args_list if REPO_URL in call.args[0]]
            self.assertEqual(len(requests), 3)
            for call in requests:
                args = call.args[0]
                self.assertNotIn(token, " ".join(args))
                scope = f"http.{REPO_URL}"
                self.assertIn(f"{scope}.followRedirects=false", args)
                self.assertIn(f"{scope}.sslVerify=true", args)
                self.assertIn(f"--config-env={scope}.extraHeader=WANSIM_GITHUB_AUTHORIZATION", args)
                auth = base64.b64decode(call.kwargs["env"]["WANSIM_GITHUB_AUTHORIZATION"].split()[-1]).decode()
                self.assertEqual(auth, f"x-access-token:{token}")
            self.assertIn("refs/tags/v5.0.1:refs/tags/v5.0.1", requests[-1].args[0])

            run.return_value = subprocess.CompletedProcess([], 128, stderr=f"token={denied}")
            with self.assertRaises(GitHubUpdateError) as failure:
                self.updates.set_token(denied)
            self.assertNotIn(denied, str(failure.exception))
            self.assertEqual(self.updates.token_path.read_text().strip(), token)
            self.updates.clear_token()
            self.assertFalse(self.updates.configured())

    # Consulta etiquetas públicas sin configurar una credencial de GitHub.
    def test_public_tag_queries_never_require_a_token(self):
        with patch("wansim_v2.github_updates.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout="")
            self.updates.tags()
            self.assertEqual(run.call_args.args[0], ["git", "ls-remote", "--tags", "--refs", REPO_URL])
            self.assertNotIn("WANSIM_GITHUB_AUTHORIZATION", run.call_args.kwargs["env"])
