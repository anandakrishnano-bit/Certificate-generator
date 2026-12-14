"""Verify and restore an encrypted U-CERT backup archive."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.audit.backup_service import restore_encrypted_portal_backup


class Command(BaseCommand):
    help = "Verify and restore an encrypted U-CERT .ucbak archive."

    def add_arguments(self, parser):
        parser.add_argument("backup_path", type=str, help="Path to the .ucbak archive.")
        parser.add_argument("--target-storage-root", type=str, default="", help="Target private storage root.")
        parser.add_argument("--target-sqlite", type=str, default="", help="Target SQLite DB path.")
        parser.add_argument("--restore-db", action="store_true", help="Also restore DB contents.")

    def handle(self, *args, **options):
        res = restore_encrypted_portal_backup(
            options["backup_path"],
            target_storage_root=options["target_storage_root"] or None,
            target_sqlite_path=options["target_sqlite"] or None,
            restore_db=bool(options["restore_db"]),
        )
        self.stdout.write(json.dumps(res))
