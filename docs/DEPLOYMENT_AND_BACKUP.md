# Deployment, Backup & Disaster Recovery Procedures

## 1. What Must Be Backed Up
1. **PostgreSQL Database (`unicert_test`):** Users, faculty permissions, master student records (`StudentMasterRecord`), retention policies, requests, approvals, background job status, and hash-chained `AuditLog`s.
2. **Private Encrypted Storage (`PRIVATE_STORAGE_ROOT=/var/lib/unicert/private_storage`):**
   - `workbooks/*.bin.enc` (encrypted Master Excel files)
   - `templates/*.pdf` (uploaded certificate templates)
   - `issued/*.pdf.enc` (encrypted issued certificates)
   - `attachments/*.bin.enc` (AES-256-GCM encrypted student uploaded documents; run `manage.py migrate_legacy_attachments --dry-run` first if upgrading older plaintext `.bin` blobs)
   - `audit_chain/audit_mirror.jsonl` (external tamper-evident log mirror)
3. **Secrets & Config (Stored Separately from Backups!):** `/etc/unicert/unicert.env` containing `DJANGO_SECRET_KEY`, `MASTER_KEY_ENCRYPTION_KEY_B64`, and `DATABASE_URL` password. **Never** store raw `.env` secrets inside unencrypted backup drives alongside `.ucbak` archives without separate protection.

---

## 2. Automated & Manual Encrypted Backups (`manage.py backup_portal`)
- **Automated Schedule:** `unicert-backup.timer` runs daily at `02:30` (`Persistent=true`, catches up after missed reboots) and retains `14` days of archives in `/var/lib/unicert/private_storage/backups/`.
- **Trigger Manual Encrypted Backup:**
  ```bash
  ucert-ctl backup
  # Or via Administrator Portal -> Audit Logs -> Create Encrypted Backup
  ```
- Archives (`unicert_backup_YYYYMMDD_HHMMSS.ucbak`) contain a PostgreSQL dump/snapshot and private files compressed and encrypted using AES-256-GCM + SHA-256 verification.

### Off-Laptop Backup (₹0 Zero-Cost Options)
Backups on the same HDD do **not** survive drive failure or theft:
1. **USB Drive Rotation (Recommended ₹0):** Mount an encrypted external USB drive (e.g., `/mnt/backup-usb`) and copy `/var/lib/unicert/private_storage/backups/*.ucbak` weekly.
2. **Pull to Lenovo Dev Laptop via SSH (`scp`):** Run periodically from your Lenovo PC:
   ```powershell
   scp -i "$HOME\.ssh\id_ed25519" <UBUNTU_USER>@<TOSHIBA_IP>:/var/lib/unicert/private_storage/backups/*.ucbak .\unicert_offsite_backups\
   ```

---

## 3. Verification & Clean Restoration (`manage.py restore_portal`)

### Test Restore Safely Without Overwriting Live DB
Extract and verify to a scratch folder first:
```bash
sudo -u unicert bash -c '
  set -a; . /etc/unicert/unicert.env; set +a
  export DJANGO_SETTINGS_MODULE=config.settings.production
  /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py restore_portal \
    /var/lib/unicert/private_storage/backups/unicert_backup_YYYYMMDD_HHMMSS.ucbak \
    --target-storage-root /tmp/restore_verify_test
'
rm -rf /tmp/restore_verify_test
```

### Full Recovery on Fresh Ubuntu Install or After HDD Replacement
1. Reinstall Ubuntu Server 24.04 LTS, clone repo to `/opt/unicert`, and run `sudo bash deploy/home_server/setup_home_server.sh`.
2. Restore your original `MASTER_KEY_ENCRYPTION_KEY_B64` into `/etc/unicert/unicert.env` (required to decrypt `.cdwb.enc`, `.pdf.enc`, and `.ucbak`).
3. Stop application services cleanly before restoring database:
   ```bash
   sudo systemctl stop unicert-web unicert-worker
   ```
4. Restore storage & PostgreSQL database:
   ```bash
   sudo -u unicert bash -c '
     set -a; . /etc/unicert/unicert.env; set +a
     export DJANGO_SETTINGS_MODULE=config.settings.production
     /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py restore_portal \
       /path/to/unicert_backup_YYYYMMDD_HHMMSS.ucbak \
       --target-storage-root /var/lib/unicert/private_storage --restore-db
   '
   ```
5. Run pending migrations, start services, and run end-to-end verification:
   ```bash
   sudo systemctl start unicert-web unicert-worker
   ucert-ctl health
   # Confirm audit chain integrity via UI (Audit Logs -> Verify Audit Hash Chain)
   ```
