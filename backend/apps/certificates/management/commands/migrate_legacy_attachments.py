"""Idempotently encrypt pre-audit plaintext RequestAttachment blobs at rest with AES-256-GCM."""

from __future__ import annotations

import hashlib
import json

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope
from apps.accounts.storage_backend import private_storage
from apps.audit.services import record_audit
from apps.certificates.models import RequestAttachment


class Command(BaseCommand):
    help = "Encrypt legacy unencrypted RequestAttachment files in storage using AES-256-GCM envelopes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report legacy plaintext attachments without modifying storage or database rows.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options["dry_run"])
        legacy_qs = RequestAttachment.objects.exclude(storage_name__endswith=".enc").order_by("uploaded_at")
        scanned = 0
        migrated = 0
        missing = 0
        skipped = 0

        for att in legacy_qs:
            scanned += 1
            old_rel = f"attachments/{att.storage_name}"
            try:
                raw = private_storage.get_bytes(old_rel)
            except FileNotFoundError:
                missing += 1
                continue

            aad = f"attachment:{att.id}".encode("utf-8")
            already_encrypted = False
            try:
                decrypt_envelope(raw, expected_aad=aad)
                already_encrypted = True
            except Exception:
                already_encrypted = False

            if already_encrypted:
                new_sname = f"{att.id}.bin.enc"
                if not dry_run:
                    private_storage.put_bytes(f"attachments/{new_sname}", raw)
                    with transaction.atomic():
                        RequestAttachment.objects.filter(id=att.id).update(storage_name=new_sname)
                    private_storage.delete_bytes(old_rel)
                skipped += 1
                continue

            digest_before = hashlib.sha256(raw).hexdigest()
            if dry_run:
                migrated += 1
                continue

            enc_blob = encrypt_envelope(raw, aad=aad)
            round_trip = decrypt_envelope(enc_blob, expected_aad=aad)
            if hashlib.sha256(round_trip).hexdigest() != digest_before:
                raise RuntimeError(f"Integrity verification failed after encrypting attachment {att.id}.")

            new_sname = f"{att.id}.bin.enc"
            private_storage.put_bytes(f"attachments/{new_sname}", enc_blob)
            with transaction.atomic():
                RequestAttachment.objects.filter(id=att.id).update(storage_name=new_sname)
            private_storage.delete_bytes(old_rel)
            migrated += 1

        if not dry_run and migrated > 0:
            record_audit(
                action="legacy_attachments_migrated",
                target_type="RequestAttachment",
                details={"scanned": scanned, "migrated": migrated, "missing": missing, "skipped": skipped},
            )

        self.stdout.write(
            json.dumps(
                {
                    "dry_run": dry_run,
                    "scanned": scanned,
                    "migrated": migrated,
                    "already_encrypted": skipped,
                    "missing": missing,
                }
            )
        )
