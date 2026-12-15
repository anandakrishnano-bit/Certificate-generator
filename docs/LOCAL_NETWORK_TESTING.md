# Local-Network (LAN) Testing Guide

Verify the complete U-CERT stack privately on your local Wi-Fi/Ethernet network **before** enabling any public Quick Tunnel.

---

## 1. Pre-Flight Check on Toshiba Server
Run from SSH or console on the Toshiba:
```bash
hostname -I
ucert-ctl status
ucert-ctl health
```
Confirm:
- All four core services show `active (running)`: `unicert-web`, `unicert-worker`, `postgresql`, `nginx`.
- `ucert-ctl health` returns `"status": "ok"`, `"ready": true`, `"database": "ok"`, `"worker": "ok"`.
- `unicert-quick-tunnel` is **inactive** (`systemctl is-active unicert-quick-tunnel` prints `inactive`).

Verify socket isolation (`5432`, `8000`, `8080` bound only to `127.0.0.1`):
```bash
ss -tulnp | grep -E ':(22|80|443|5432|8000|8080)\s'
```

---

## 2. Connecting from Devices on the Same Wi-Fi / LAN
1. Open a browser on your Lenovo PC or phone connected to the same router:
   - IP URL: `https://<TOSHIBA_LAN_IP>/`
   - mDNS URL (when supported by client OS): `https://home-server.local/`
2. **Self-Signed Certificate Warning (Expected on Private LAN):**
   Because local LAN testing uses no paid domain, Nginx serves a self-signed LAN certificate (`/etc/ssl/unicert/home-server.crt`). Accept the browser warning (`Advanced -> Proceed`) for LAN testing.
3. **Wi-Fi IP Changes:** Because the server connects over Wi-Fi, its DHCP IP may change after router reboots. Check `hostname -I` or use `https://home-server.local/`. Also ensure any new LAN IP is included in `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, and `CSRF_TRUSTED_ORIGINS` inside `/etc/unicert/unicert.env` (then `sudo systemctl restart unicert-web`).

---

## 3. End-to-End Functional Verification Checklist (Synthetic Data Only)

> **Data Rule:** Use **synthetic test data only**. Never upload live student rosters or real institutional Excel workbooks into the 6-month testing instance.

1. **Administrator Portal (`/admin`):**
   - Sign in using your Administrator credentials.
   - Open **Master Excel Database** and upload a synthetic `.xlsx` file (e.g., dummy register numbers, dummy names, dummy `Batch` & `Graduation Year` columns). Verify custom field discovery.
   - Open **Data Retention & Deletion** and verify Portal Configuration (set test Institution Name/Code), view Master Student Records, and run a **Dry-Run Preview** to confirm dependency protection works.
   - Open **PDF Templates**, upload a synthetic PDF template containing `{{STUDENT_NAME}}`, `{{REGISTER_NUMBER}}`, `{{DEPARTMENT}}`, `{{CERTIFICATE_NUMBER}}`, and run **Load From Live Master Record** + **Short Layout Stress** / **Long Name Stress** live PNG previews.
   - Open **Certificate Types & Events** and create a synthetic Event and Certificate Type linked to your template.
   - Create a synthetic **Faculty** account under **User & Permission Management** and grant `View`, `Approve`, `Reject`, `Generate`.
   - Open **Home Server Ops** (accessible over LAN!) and verify real CPU, RAM, swap, disk, network, active services, and live redacted logs load cleanly.
2. **Student Portal (`/student`):**
   - Sign in using a synthetic student's exact **Register Number** and **Full Name** from your imported Master Excel.
   - Confirm dashboard details match Master Data accurately.
   - Submit a synthetic certificate request (with an optional small PDF/PNG attachment <= 5 MB).
3. **Faculty Portal (`/faculty`):**
   - Sign in as the synthetic Faculty account.
   - Open the pending request, inspect the **7-Section Verification Viewer**, confirm official DB vs. student answer matching, and click **Approve** (and **Generate** if faculty generation is enabled).
4. **PDF Download & Inspection:**
   - Return to `/student` (or `/admin`), download the generated PDF, and confirm Borders/Graphics are preserved, zero `{{...}}` placeholders remain, and long names auto-scale cleanly inside their box.
5. **Reboot Survival Check:**
   ```bash
   sudo reboot
   ```
   Wait 60–90 seconds, reconnect via SSH, and verify `ucert-ctl health` returns `"ready": true` automatically without touching a manual terminal.
