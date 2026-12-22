"""Idempotent initial Administrator provisioning from environment variables (never hardcoded)."""

from __future__ import annotations

import os

from django.core.management.base import BaseCommand

from apps.accounts.models import User, UserRole


class Command(BaseCommand):
    help = "Optionally bootstrap an initial Administrator account from environment variables."

    def handle(self, *args, **options):
        username = os.environ.get("INITIAL_ADMIN_USERNAME", "").strip()
        password = os.environ.get("INITIAL_ADMIN_PASSWORD", "")
        if not username or not password:
            self.stdout.write("INITIAL_ADMIN_USERNAME/PASSWORD not set; skipping admin bootstrap.")
            return
        if User.objects.filter(role=UserRole.ADMIN).exists():
            self.stdout.write("Administrator account already exists; skipping bootstrap.")
            return
        User.objects.create_user(
            username=username,
            password=password,
            role=UserRole.ADMIN,
            full_name="System Administrator",
            must_change_password=True,
        )
        self.stdout.write(f"Bootstrapped initial Administrator '{username}'.")
