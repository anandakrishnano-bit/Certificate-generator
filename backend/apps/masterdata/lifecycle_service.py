"""Administrator master-data retention, dependency verification, archival, and controlled deletion service."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.db import connection, transaction
from django.db.models import Count, Q, QuerySet
from django.db.models.functions import Lower
from django.utils import timezone

from apps.accounts.models import User, UserRole, UserSession
from apps.audit.models import AuditLog
from apps.audit.services import record_audit
from apps.certificates.models import CertificateRequest, IssuedCertificate, RequestStatus
from apps.masterdata.models import (
    MasterDataRetentionPolicy,
    PortalConfiguration,
    StudentMasterRecord,
)

ACTIVE_PENDING_STATUSES = {
    RequestStatus.SUBMITTED,
    RequestStatus.UNDER_REVIEW,
    RequestStatus.ADDITIONAL_INFO_REQUIRED,
    RequestStatus.FACULTY_APPROVED,
    RequestStatus.PENDING_ADMIN_APPROVAL,
    RequestStatus.ADMIN_APPROVED,
    RequestStatus.APPROVED,
    RequestStatus.GENERATION_PENDING,
}


def get_retention_policy() -> MasterDataRetentionPolicy:
    policy = MasterDataRetentionPolicy.objects.order_by("updated_at").first()
    if policy is None:
        policy = MasterDataRetentionPolicy.objects.create()
    return policy


def get_portal_configuration() -> PortalConfiguration:
    cfg = PortalConfiguration.objects.order_by("updated_at").first()
    if cfg is None:
        cfg = PortalConfiguration.objects.create()
    return cfg


def get_master_record_facets() -> dict[str, Any]:
    """Derive available batches, graduation years, departments, and status counts strictly from DB rows."""
    policy = get_retention_policy()
    batches = list(
        StudentMasterRecord.objects.exclude(batch_label="")
        .values_list("batch_label", flat=True)
        .distinct()
        .order_by("batch_label")
    )
    grad_years = list(
        StudentMasterRecord.objects.filter(graduation_year__isnull=False)
        .values_list("graduation_year", flat=True)
        .distinct()
        .order_by("-graduation_year")
    )
    departments = list(
        StudentMasterRecord.objects.exclude(department="")
        .values_list("department", flat=True)
        .distinct()
        .order_by("department")
    )
    total = StudentMasterRecord.objects.count()
    archived = StudentMasterRecord.objects.filter(is_archived=True).count()
    cutoff_year = date.today().year - int(policy.retention_years or 0)
    retention_eligible = StudentMasterRecord.objects.filter(
        graduation_year__isnull=False, graduation_year__lte=cutoff_year
    ).count()

    return {
        "batches": batches,
        "graduation_years": grad_years,
        "departments": departments,
        "counts": {
            "total": total,
            "active": total - archived,
            "archived": archived,
            "retention_eligible": retention_eligible,
        },
        "retention_years": policy.retention_years,
    }


def filter_master_records(qs: QuerySet[StudentMasterRecord], filters: dict[str, Any]) -> QuerySet[StudentMasterRecord]:
    status_filter = str(filters.get("status", "all")).strip().lower()
    if status_filter == "active":
        qs = qs.filter(is_archived=False)
    elif status_filter == "archived":
        qs = qs.filter(is_archived=True)

    batch = str(filters.get("batch", "")).strip()
    if batch:
        qs = qs.filter(batch_label__iexact=batch)

    grad_year = filters.get("graduation_year")
    if grad_year not in (None, "", "all"):
        if str(grad_year).strip().lower() == "none":
            qs = qs.filter(graduation_year__isnull=True)
        else:
            qs = qs.filter(graduation_year=int(grad_year))

    department = str(filters.get("department", "")).strip()
    if department:
        qs = qs.filter(department__iexact=department)

    reg_nos = [str(r).strip() for r in (filters.get("registration_numbers") or []) if str(r).strip()]
    if reg_nos:
        reg_q = Q()
        for rn in reg_nos:
            reg_q |= Q(registration_number__iexact=rn)
        qs = qs.filter(reg_q)

    student_ids = [str(sid).strip() for sid in (filters.get("student_ids") or []) if str(sid).strip()]
    if student_ids:
        qs = qs.filter(id__in=student_ids)

    q_text = str(filters.get("q", "")).strip()
    if q_text:
        qs = qs.filter(
            Q(registration_number__icontains=q_text)
            | Q(full_name__icontains=q_text)
            | Q(department__icontains=q_text)
            | Q(email__icontains=q_text)
            | Q(batch_label__icontains=q_text)
        )

    return qs


def _prefetch_dependency_maps(records: list[StudentMasterRecord]) -> dict[str, dict[Any, Any]]:
    regs = [r.registration_number for r in records if r.registration_number]
    if not regs:
        return {"user_by_reg": {}, "req_counts": {}, "pending_counts": {}, "cert_counts": {}, "audit_counts": {}}
    regs_lower = [r.casefold() for r in regs]
    users = list(
        User.objects.annotate(_reg_l=Lower("registration_number"))
        .filter(_reg_l__in=regs_lower, role=UserRole.STUDENT)
        .only("id", "registration_number")
    )
    user_by_reg = {u.registration_number.casefold(): u for u in users}
    uids = [u.id for u in users]
    req_counts: dict[Any, int] = {}
    pending_counts: dict[Any, int] = {}
    cert_counts: dict[Any, int] = {}
    if uids:
        for row in (
            CertificateRequest.objects.filter(student_id__in=uids)
            .values("student_id")
            .annotate(
                total=Count("id"),
                pending=Count("id", filter=Q(status__in=ACTIVE_PENDING_STATUSES)),
            )
        ):
            req_counts[row["student_id"]] = row["total"]
            pending_counts[row["student_id"]] = row["pending"]
        for row in (
            IssuedCertificate.objects.filter(student_id__in=uids)
            .values("student_id")
            .annotate(total=Count("id"))
        ):
            cert_counts[row["student_id"]] = row["total"]
    audit_counts: dict[str, int] = {}
    for row in (
        AuditLog.objects.annotate(_act_l=Lower("actor_identifier"))
        .filter(_act_l__in=regs_lower)
        .values("_act_l")
        .annotate(total=Count("id"))
    ):
        audit_counts[row["_act_l"]] = row["total"]
    return {
        "user_by_reg": user_by_reg,
        "req_counts": req_counts,
        "pending_counts": pending_counts,
        "cert_counts": cert_counts,
        "audit_counts": audit_counts,
    }


def check_record_dependencies(
    rec: StudentMasterRecord,
    policy: MasterDataRetentionPolicy,
    *,
    prefetched: dict[str, dict[Any, Any]] | None = None,
) -> dict[str, Any]:
    """Inspect all linked institutional workflows, certificates, retention rules, and audit logs."""
    reg_key = (rec.registration_number or "").casefold()
    if prefetched is not None:
        user = prefetched["user_by_reg"].get(reg_key)
        audit_refs = prefetched["audit_counts"].get(reg_key, 0)
        total_reqs = prefetched["req_counts"].get(user.id, 0) if user else 0
        pending_reqs = prefetched["pending_counts"].get(user.id, 0) if user else 0
        issued_certs = prefetched["cert_counts"].get(user.id, 0) if user else 0
    else:
        user = User.objects.filter(registration_number__iexact=rec.registration_number, role=UserRole.STUDENT).first()
        pending_reqs = 0
        total_reqs = 0
        issued_certs = 0
        audit_refs = AuditLog.objects.filter(actor_identifier__iexact=rec.registration_number).count()
        if user:
            req_qs = CertificateRequest.objects.filter(student=user)
            total_reqs = req_qs.count()
            pending_reqs = req_qs.filter(status__in=ACTIVE_PENDING_STATUSES).count()
            issued_certs = IssuedCertificate.objects.filter(student=user).count()

    current_year = date.today().year
    retention_unlock_year: int | None = None
    within_retention = False
    if rec.graduation_year is not None and policy.retention_years > 0:
        retention_unlock_year = int(rec.graduation_year) + int(policy.retention_years)
        within_retention = current_year < retention_unlock_year

    archive_blockers: list[str] = []
    if rec.is_archived:
        archive_blockers.append("Record is already archived.")
    elif pending_reqs > 0:
        archive_blockers.append(f"{pending_reqs} pending/active certificate request(s) must finish or close first.")

    restore_blockers: list[str] = []
    if not rec.is_archived:
        restore_blockers.append("Record is currently active (not archived).")

    delete_blockers: list[str] = []
    if policy.block_delete_with_pending_requests and pending_reqs > 0:
        delete_blockers.append(f"Has {pending_reqs} pending/in-flight certificate request(s).")
    if total_reqs > 0:
        delete_blockers.append(f"Has {total_reqs} historical certificate request(s) — archive instead to preserve audit/approval history.")
    if policy.block_delete_with_issued_certificates and issued_certs > 0:
        delete_blockers.append(f"Has {issued_certs} issued certificate(s) — archive instead to prevent broken certificate verification references.")
    if within_retention and retention_unlock_year is not None:
        delete_blockers.append(f"Retained until {retention_unlock_year} under the {policy.retention_years}-year retention policy (eligible to archive now).")
    if policy.archive_before_delete and not rec.is_archived:
        delete_blockers.append("Retention policy requires archiving the record before permanent deletion.")

    return {
        "has_student_account": user is not None,
        "pending_requests": pending_reqs,
        "total_requests": total_reqs,
        "issued_certificates": issued_certs,
        "audit_references": audit_refs,
        "retention_unlock_year": retention_unlock_year,
        "within_retention": within_retention,
        "archive_blockers": archive_blockers,
        "restore_blockers": restore_blockers,
        "delete_blockers": delete_blockers,
        "can_archive": len(archive_blockers) == 0,
        "can_restore": len(restore_blockers) == 0,
        "can_permanent_delete": len(delete_blockers) == 0,
    }


def serialize_master_record(
    rec: StudentMasterRecord,
    policy: MasterDataRetentionPolicy | None = None,
    include_dependencies: bool = False,
) -> dict[str, Any]:
    pol = policy or get_retention_policy()
    payload: dict[str, Any] = {
        "id": str(rec.id),
        "registration_number": rec.registration_number,
        "full_name": rec.full_name,
        "department": rec.department,
        "email": rec.email,
        "batch_label": rec.batch_label,
        "graduation_year": rec.graduation_year,
        "is_valid": rec.is_valid,
        "is_archived": rec.is_archived,
        "archived_at": rec.archived_at.isoformat() if rec.archived_at else None,
        "archived_by": rec.archived_by.username if rec.archived_by else None,
        "archive_reason": rec.archive_reason,
        "workbook_id": str(rec.workbook_id) if rec.workbook_id else None,
        "workbook_filename": rec.workbook.original_filename if rec.workbook else "",
        "updated_at": rec.updated_at.isoformat(),
    }
    if include_dependencies:
        payload["dependencies"] = check_record_dependencies(rec, pol)
    return payload


def preview_lifecycle_operation(
    filters: dict[str, Any],
    operation: str,
    policy: MasterDataRetentionPolicy | None = None,
) -> dict[str, Any]:
    """Compute a dry-run preview showing exact affected records, dependencies, and blockers."""
    op = str(operation or "archive").strip().lower()
    if op not in ("archive", "restore", "permanent_delete"):
        raise ValueError(f"Unsupported lifecycle operation '{op}'. Expected archive, restore, or permanent_delete.")

    pol = policy or get_retention_policy()
    qs = filter_master_records(
        StudentMasterRecord.objects.select_related("workbook", "archived_by").all(),
        filters,
    )
    matched = list(qs[:1000])
    matched_count = qs.count()

    eligible_records: list[dict[str, Any]] = []
    blocked_records: list[dict[str, Any]] = []
    block_counts = {
        "pending_requests": 0,
        "issued_or_historical": 0,
        "retention_period": 0,
        "archive_required": 0,
        "state_mismatch": 0,
    }

    prefetched = _prefetch_dependency_maps(matched)
    for rec in matched:
        deps = check_record_dependencies(rec, pol, prefetched=prefetched)
        if op == "archive":
            reasons = deps["archive_blockers"]
            eligible = deps["can_archive"]
        elif op == "restore":
            reasons = deps["restore_blockers"]
            eligible = deps["can_restore"]
        else:
            reasons = deps["delete_blockers"]
            eligible = deps["can_permanent_delete"]

        row_info = {
            "id": str(rec.id),
            "registration_number": rec.registration_number,
            "full_name": rec.full_name,
            "department": rec.department,
            "batch_label": rec.batch_label,
            "graduation_year": rec.graduation_year,
            "is_archived": rec.is_archived,
            "eligible": eligible,
            "block_reasons": reasons,
            "dependencies": {
                "pending_requests": deps["pending_requests"],
                "total_requests": deps["total_requests"],
                "issued_certificates": deps["issued_certificates"],
                "audit_references": deps["audit_references"],
                "retention_unlock_year": deps["retention_unlock_year"],
            },
        }
        if eligible:
            eligible_records.append(row_info)
        else:
            blocked_records.append(row_info)
            if deps["pending_requests"] > 0:
                block_counts["pending_requests"] += 1
            if deps["issued_certificates"] > 0 or deps["total_requests"] > 0:
                block_counts["issued_or_historical"] += 1
            if deps["within_retention"]:
                block_counts["retention_period"] += 1
            if op == "permanent_delete" and pol.archive_before_delete and not rec.is_archived:
                block_counts["archive_required"] += 1
            if op in ("archive", "restore") and not deps["pending_requests"]:
                block_counts["state_mismatch"] += 1

    return {
        "operation": op,
        "dry_run": True,
        "workbook_untouched": True,
        "policy": {
            "retention_years": pol.retention_years,
            "archive_before_delete": pol.archive_before_delete,
            "block_delete_with_pending_requests": pol.block_delete_with_pending_requests,
            "block_delete_with_issued_certificates": pol.block_delete_with_issued_certificates,
        },
        "summary": {
            "matched_count": matched_count,
            "inspected_count": len(matched),
            "eligible_count": len(eligible_records),
            "blocked_count": len(blocked_records),
            "blockers": block_counts,
        },
        "eligible_records": eligible_records[:250],
        "blocked_records": blocked_records[:250],
    }


def execute_lifecycle_operation(
    *,
    filters: dict[str, Any],
    operation: str,
    actor: User | None,
    reason: str,
    dry_run: bool = False,
    expected_eligible_count: int | None = None,
    request=None,
) -> dict[str, Any]:
    """Execute archive, restore, or dependency-checked permanent deletion transactionally with audit logs."""
    op = str(operation or "").strip().lower()
    if op not in ("archive", "restore", "permanent_delete"):
        raise ValueError(f"Unsupported lifecycle operation '{op}'.")

    clean_reason = str(reason or "").strip()
    if not dry_run and not clean_reason:
        raise ValueError("An administrative reason is required for master data lifecycle changes.")

    pol = get_retention_policy()
    if dry_run:
        return preview_lifecycle_operation(filters, op, pol)

    has_any_filter = any([
        str(filters.get("batch", "")).strip(),
        filters.get("graduation_year") not in (None, "", "all"),
        str(filters.get("department", "")).strip(),
        bool(filters.get("registration_numbers")),
        bool(filters.get("student_ids")),
        str(filters.get("q", "")).strip(),
    ])
    if not has_any_filter:
        raise ValueError("Select at least one batch, graduation year, department, search filter, or register number before modifying master records.")

    affected_regs: list[str] = []
    skipped_regs: list[dict[str, Any]] = []

    with transaction.atomic():
        qs = filter_master_records(StudentMasterRecord.objects.all(), filters)
        if connection.features.has_select_for_update:
            qs = qs.select_for_update()
        candidates = list(qs)
        prefetched = _prefetch_dependency_maps(candidates)

        eligible_recs: list[StudentMasterRecord] = []
        for rec in candidates:
            deps = check_record_dependencies(rec, pol, prefetched=prefetched)
            if op == "archive":
                ok, reasons = deps["can_archive"], deps["archive_blockers"]
            elif op == "restore":
                ok, reasons = deps["can_restore"], deps["restore_blockers"]
            else:
                ok, reasons = deps["can_permanent_delete"], deps["delete_blockers"]

            if ok:
                eligible_recs.append(rec)
            else:
                skipped_regs.append({
                    "registration_number": rec.registration_number,
                    "reasons": reasons,
                })

        if expected_eligible_count is not None and int(expected_eligible_count) != len(eligible_recs):
            raise ValueError(
                f"Confirmation count mismatch: expected {expected_eligible_count} eligible record(s), found {len(eligible_recs)}. Run preview again."
            )

        now = timezone.now()
        if op == "archive":
            for rec in eligible_recs:
                rec.is_archived = True
                rec.archived_at = now
                rec.archived_by = actor
                rec.archive_reason = clean_reason[:255]
                rec.save(update_fields=["is_archived", "archived_at", "archived_by", "archive_reason", "updated_at"])
                affected_regs.append(rec.registration_number)
                if pol.auto_deactivate_archived_students:
                    stu = User.objects.filter(registration_number__iexact=rec.registration_number, role=UserRole.STUDENT).first()
                    if stu:
                        stu.is_active = False
                        stu.save(update_fields=["is_active"])
                        UserSession.objects.filter(user=stu, is_revoked=False).update(is_revoked=True)

        elif op == "restore":
            for rec in eligible_recs:
                rec.is_archived = False
                rec.archived_at = None
                rec.archived_by = None
                rec.archive_reason = ""
                rec.save(update_fields=["is_archived", "archived_at", "archived_by", "archive_reason", "updated_at"])
                affected_regs.append(rec.registration_number)
                if pol.auto_deactivate_archived_students:
                    stu = User.objects.filter(
                        registration_number__iexact=rec.registration_number,
                        role=UserRole.STUDENT,
                        is_deleted=False,
                        is_suspended=False,
                    ).first()
                    if stu and not stu.is_active:
                        stu.is_active = True
                        stu.save(update_fields=["is_active"])

        elif op == "permanent_delete":
            for rec in eligible_recs:
                reg_no = rec.registration_number
                stu = User.objects.filter(registration_number__iexact=reg_no, role=UserRole.STUDENT).first()
                if stu:
                    # Only delete unused student shell user if there are truly zero historical references
                    has_refs = (
                        CertificateRequest.objects.filter(student=stu).exists()
                        or IssuedCertificate.objects.filter(student=stu).exists()
                    )
                    if not has_refs:
                        UserSession.objects.filter(user=stu).delete()
                        stu.delete()
                rec.delete()
                affected_regs.append(reg_no)

        audit_entry = record_audit(
            action=f"master_data_{op}",
            request=request,
            actor=actor,
            actor_identifier=actor.username if actor else "cli-admin",
            target_type="StudentMasterRecord",
            target_id=f"count:{len(affected_regs)}",
            success=True,
            details={
                "operation": op,
                "reason": clean_reason,
                "filters": {
                    k: v for k, v in filters.items() if v not in (None, "", [])
                },
                "affected_count": len(affected_regs),
                "skipped_count": len(skipped_regs),
                "affected_registration_numbers": affected_regs[:200],
                "workbook_untouched": True,
            },
        )

    return {
        "operation": op,
        "dry_run": False,
        "workbook_untouched": True,
        "affected_count": len(affected_regs),
        "skipped_count": len(skipped_regs),
        "affected_registration_numbers": affected_regs[:250],
        "skipped_records": skipped_regs[:100],
        "audit_log_id": str(audit_entry.id),
    }
