"""Create, verify, and prune encrypted U-CERT backups (for systemd timers & ops)."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.audit.backup_service import create_encrypted_portal_backup


class Command(BaseCommand):
    help = "Create and verify an AES-256-GCM encrypted U-CERT portal backup."

    def add_arguments(self, parser):
        parser.add_argument("--retain-days", type=int, default=14, help="Delete backups older than N days (0 disables).")

    def handle(self, *args, **options):
        retain_days = int(options["retain_days"])
        res = create_encrypted_portal_backup(retain_days=retain_days if retain_days > 0 else None)
        self.stdout.write(json.dumps(res))
