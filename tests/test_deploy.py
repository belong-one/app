"""The hosted VM's files (deploy/, README "Run it online"; TRUST.md #81): the accounts' database and key live outside
anything a deploy replaces, the key in a root-only file made once, and a server that can't open its accounts stops
instead of restarting in a loop."""
from __future__ import annotations

import unittest
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


class DeployFiles(unittest.TestCase):
    def test_service_reads_the_root_only_file_and_stops_on_78(self):
        service = (DEPLOY / "belong.service").read_text()
        lines = {line.strip() for line in service.splitlines()}
        self.assertIn("EnvironmentFile=/etc/belong/env", lines)  # no leading "-": without it the service won't start
        self.assertIn("RestartPreventExitStatus=78", lines)
        self.assertIn("Environment=BELONG_BEHIND_PROXY=1", lines)
        self.assertIn("Environment=BELONG_HOSTED=1", lines)  # Secure cookies and the account key's check
        self.assertNotIn("Environment=BELONG_REQUIRE_PASSWORD=1", lines)  # the old name: honored one more release only
        self.assertNotIn("BELONG_PASSWORD", (DEPLOY / "setup.sh").read_text())  # no demo password any more
        docker = (DEPLOY.parent / "Dockerfile").read_text()
        self.assertIn("BELONG_HOSTED=1", docker)
        self.assertNotIn("BELONG_REQUIRE_PASSWORD", docker)
        self.assertIn("ReadWritePaths=/opt/belong /var/lib/belong", lines)

    def test_setup_makes_the_key_once_and_keeps_the_database_apart(self):
        setup = (DEPLOY / "setup.sh").read_text()
        self.assertNotIn("cryptography", setup)  # signing in is Google only: no passkey signatures to check
        self.assertIn("install -d -m 700 -o belong -g belong /var/lib/belong", setup)
        self.assertIn("if [ ! -f /etc/belong/env ]; then", setup)  # never replaced once made
        self.assertIn("BELONG_DB=/var/lib/belong/belong.db", setup)
        self.assertIn("chmod 600 /etc/belong/env", setup)
        self.assertIn("chown root:root /etc/belong/env", setup)
        for script in ("setup.sh", "belong-update"):
            text = (DEPLOY / script).read_text()
            self.assertNotIn("/var/lib/belong/", text.replace("BELONG_DB=/var/lib/belong/belong.db", ""))
            self.assertNotIn("rm -rf /etc/belong", text)


if __name__ == "__main__":
    unittest.main()
