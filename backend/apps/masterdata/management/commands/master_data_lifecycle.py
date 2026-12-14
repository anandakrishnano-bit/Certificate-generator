"""Secure server-side CLI command for Master Data retention, archival, and controlled deletion."""

from __future__ import annotations

import json
import sys

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User, UserRole
from apps.masterdata.lifecycle_service import execute_lifecycle_operation, get_retention_policy


class Command(BaseCommand):
    help = (
        "Preview, archive, restore, or permanently delete eligible StudentMasterRecord rows by "
        "batch, graduation year, department, or registration numbers with dependency checks and dry-run support."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--action",
            choices=["preview", "archive", "restore", "permanent_delete"],
            default="preview",
            help="Operation to perform (default: preview).",
        )
        parser.add_argument("--batch", default="", help="Filter by graduation batch label (e.g. '2022-2026').")
        parser.add_argument("--graduation-year", type=int, default=None, help="Filter by integer graduation year.")
        parser.add_argument("--department", default="", help="Filter by department.")
        parser.add_argument(
            "--reg-nos",
            default="",
            help="Comma-separated list of specific student registration numbers.",
        )
        parser.add_argument("--q", default="", help="Free-text search filter across reg no, name, batch, department.")
        parser.add_argument(
            "--status",
            choices=["all", "active", "archived"],
            default="all",
            help="Record archival state filter (default: all).",
        )
        parser.add_argument("--reason", default="", help="Administrative reason stored in immutable AuditLog.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview affected records and dependency blockers without modifying the database.",
        )
        parser.add_argument(
            "--execute",
            action="store_true",
            help="Actually apply archive/restore/permanent_delete changes after reviewing preview.",
        )
        parser.add_argument(
            "--confirm-count",
            type=int,
            default=None,
            help="Exact expected eligible count from dry-run preview.",
        )
        parser.add_argument(
            "--confirm-permanent",
            default="",
            help="Required elevated confirmation phrase ('PERMANENTLY_DELETE') for --action permanent_delete.",
        )
        parser.add_argument(
            "--actor",
            default="",
            help="Username of initiating Administrator account for audit trail attribution.",
        )
        parser.add_argument("--json", action="store_true", help="Output structured JSON.")

    def handle(self, *args, **options):
        action = options["action"]
        op = "archive" if action == "preview" else action
        dry_run = options["dry_run"] or (action == "preview") or (not options["execute"])

        reg_list = [r.strip() for r in (options["reg_nos"] or "").split(",") if r.strip()]
        filters = {
            "batch": (options["batch"] or "").strip(),
            "graduation_year": options["graduation_year"],
            "department": (options["department"] or "").strip(),
            "registration_numbers": reg_list,
            "q": (options["q"] or "").strip(),
            "status": options["status"],
        }

        if not any([filters["batch"], filters["graduation_year"], filters["department"], reg_list, filters["q"]]):
            raise CommandError(
                "At least one scope filter (--batch, --graduation-year, --department, --reg-nos, or --q) is required."
            )

        actor = None
        if options["actor"]:
            actor = User.objects.filter(username=options["actor"], role=UserRole.ADMIN, is_active=True).first()
            if not actor:
                raise CommandError(f"Active ADMIN user '{options['actor']}' not found.")

        if not dry_run:
            if not (options["reason"] or "").strip():
                raise CommandError("--reason is required when --execute is used.")
            if op == "permanent_delete" and options["confirm_permanent"] != "PERMANENTLY_DELETE":
                raise CommandError(
                    "Permanent deletion requires explicit elevated flag: --confirm-permanent PERMANENTLY_DELETE"
                )

        try:
            result = execute_lifecycle_operation(
                filters=filters,
                operation=op,
                actor=actor,
                reason=options["reason"] or "Dry-run preview",
                dry_run=dry_run,
                expected_eligible_count=options["confirm_count"],
            )
        except Exception as exc:
            raise CommandError(str(exc)) from exc

        if options["json"]:
            self.stdout.write(json.dumps(result, indent=2))
            return

        if result.get("dry_run"):
            s = result["summary"]
            pol = get_retention_policy()
            self.stdout.write(
                self.style.NOTICE(
                    f"[DRY-RUN PREVIEW] operation={op} | retention={pol.retention_years}y | "
                    f"matched={s['matched_count']} | eligible={s['eligible_count']} | blocked={s['blocked_count']} | "
                    f"source_workbook_untouched=True"
                )
            )
            for rec in result["eligible_records"][:25]:
                self.stdout.write(
                    f"  ELIGIBLE: {rec['registration_number']} | {rec['full_name']} | "
                    f"{rec['department']} | batch={rec['batch_label'] or '-'} | grad={rec['graduation_year'] or '-'}"
                )
            for rec in result["blocked_records"][:25]:
                self.stdout.write(
                    self.style.WARNING(
                        f"  BLOCKED:  {rec['registration_number']} | {rec['full_name']} | "
                        f"reasons={'; '.join(rec['block_reasons'])}"
                    )
                )
            self.stdout.write("Pass --execute --reason \"...\" (plus --confirm-count N) to apply eligible changes.")
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"[EXECUTED] operation={result['operation']} | affected={result['affected_count']} | "
                    f"skipped={result['skipped_count']} | audit_log={result['audit_log_id']} | "
                    f"source_workbook_untouched={result['workbook_untouched']}"
                )
            )
