import React, { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest, promptAndReauthenticate } from "../api/client";

interface BatteryDeviceInfo {
  name: string;
  present: boolean;
  status: string;
  status_label: string;
  percentage: number | null;
  technology: string | null;
  manufacturer: string | null;
  model_name: string | null;
  health_percent: number | null;
  health_status: string;
  design_capacity_wh: number | null;
  full_charge_capacity_wh: number | null;
  current_energy_wh: number | null;
  power_rate_w: number | null;
  cycle_count: number | null;
  estimated_runtime_minutes: number | null;
  estimated_charge_minutes: number | null;
  estimate_method: string;
}

interface PowerSupplyTelemetry {
  enabled: boolean;
  supported: boolean;
  power_mode: string;
  ac_connected: boolean | null;
  battery_percent: number | null;
  status: string;
  status_label: string;
  estimated_runtime_minutes: number | null;
  estimated_charge_minutes: number | null;
  estimate_method: string;
  health_percent: number | null;
  health_status: string;
  design_capacity_wh: number | null;
  full_charge_capacity_wh: number | null;
  current_energy_wh: number | null;
  power_rate_w: number | null;
  cycle_count: number | null;
  batteries: BatteryDeviceInfo[];
  adapters: Array<{ name: string; type: string; online: boolean | null }>;
  low_battery_warning?: {
    active: boolean;
    level: string;
    threshold: number | null;
    newly_triggered_threshold: number | null;
    latched_thresholds: number[];
    message: string;
  };
  updated_at: string;
}

interface TelemetryData {
  host: { hostname: string; ip_addresses: string[]; os: string; uptime_seconds: number };
  cpu: { cores: number; usage_percent: number; load_1m: number; load_5m: number; load_15m: number; temperature_c: number | null };
  memory: { total_mb: number; used_mb: number; available_mb: number; used_percent: number; swap_total_mb: number; swap_used_mb: number };
  disk: { root_total_gb: number; root_used_gb: number; root_free_gb: number; root_used_percent: number; data_free_gb: number; smart_health: string };
  network: { interfaces: string[]; rx_mb_total: number; tx_mb_total: number; rx_kbps: number; tx_kbps: number };
  power_supply?: PowerSupplyTelemetry;
  services: Record<string, string>;
  processes: Array<{ pid: number; command: string; cpu_percent: number; mem_percent: number; rss_mb: number }>;
  recent_reboots: string[];
}

interface LogEntry {
  level: string;
  message: string;
}

const BAT_ALERTS_OPT_KEY = "cms_ops_bat_alerts_enabled";
const BAT_ALERTS_LATCH_KEY = "cms_ops_bat_alert_latch";

const formatDurationMinutes = (mins: number | null | undefined): string => {
  if (mins === null || mins === undefined || mins < 0) return "Unavailable";
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
};

const formatTelemetryClock = (iso: string | undefined): string => {
  if (!iso) return "Unavailable";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "Unavailable";
  return dt.toLocaleTimeString();
};

const formatUptime = (sec: number): string => {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return `${d}d ${h}h ${m}m`;
};

const Sparkline: React.FC<{ values: number[]; color: string; label: string }> = ({ values, color, label }) => {
  const pts = values.length > 1
    ? values
        .map((v, i) => {
          const x = (i / Math.max(1, values.length - 1)) * 160;
          const y = 36 - (Math.min(100, Math.max(0, v)) / 100) * 32;
          return `${x.toFixed(1)},${y.toFixed(1)}`;
        })
        .join(" ")
    : "0,36 160,36";
  return (
    <div>
      <div className="d-flex justify-content-between small mb-1">
        <span>{label}</span>
        <strong>{values.length ? `${values[values.length - 1].toFixed(1)}%` : "-"}</strong>
      </div>
      <svg width="100%" height="38" viewBox="0 0 160 38" preserveAspectRatio="none">
        <polyline fill="none" stroke={color} strokeWidth="2.2" points={pts} />
      </svg>
    </div>
  );
};

export const ServerOpsPanel: React.FC = () => {
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [telemetry, setTelemetry] = useState<TelemetryData | null>(null);
  const [appServices, setAppServices] = useState<any>(null);
  const [sysMetrics, setSysMetrics] = useState<any>(null);
  const [lanRestricted, setLanRestricted] = useState(false);
  const [cpuHist, setCpuHist] = useState<number[]>([]);
  const [ramHist, setRamHist] = useState<number[]>([]);
  const [health, setHealth] = useState<any>(null);
  const [incidents, setIncidents] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [logSource, setLogSource] = useState("app");
  const [logLevel, setLogLevel] = useState("ALL");
  const [logQuery, setLogQuery] = useState("");
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [statusMsg, setStatusMsg] = useState("");
  const [confirmHostAction, setConfirmHostAction] = useState<string | null>(null);
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [errMsg, setErrMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [batteryAlertsEnabled, setBatteryAlertsEnabled] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(BAT_ALERTS_OPT_KEY) !== "false";
    } catch {
      return true;
    }
  });
  const firedThresholdsRef = useRef<number[]>(
    (() => {
      try {
        const parsed = JSON.parse(window.localStorage.getItem(BAT_ALERTS_LATCH_KEY) || "[]");
        return Array.isArray(parsed) ? parsed.filter((x) => x === 25 || x === 10) : [];
      } catch {
        return [];
      }
    })()
  );
  const [dismissedThresholds, setDismissedThresholds] = useState<number[]>([]);
  const [batteryNotice, setBatteryNotice] = useState<{ threshold: number; message: string; at: string } | null>(null);
  const lanBlockedRef = useRef(false);

  const toggleBatteryAlerts = () => {
    setBatteryAlertsEnabled((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(BAT_ALERTS_OPT_KEY, next ? "true" : "false");
      } catch {
        // ignore storage restrictions
      }
      if (!next) {
        setBatteryNotice(null);
      }
      return next;
    });
  };

  const fetchAll = useCallback(async (forceAll = false) => {
    setErrMsg("");
    if (forceAll) {
      lanBlockedRef.current = false;
    }
    const skipLan = lanBlockedRef.current && !forceAll;
    const reqOpts = { silentBackground: !forceAll };
    const [telR, lgR, appSvcR, metR, hlR, incR, jbR] = await Promise.allSettled([
      skipLan
        ? Promise.reject(Object.assign(new Error("LAN telemetry skipped"), { status: 403 }))
        : apiRequest<TelemetryData>("/api/admin/server-ops/telemetry/", reqOpts),
      skipLan
        ? Promise.reject(Object.assign(new Error("LAN logs skipped"), { status: 403 }))
        : apiRequest<{ entries: LogEntry[] }>(
            `/api/admin/server-ops/logs/?source=${encodeURIComponent(logSource)}&level=${encodeURIComponent(logLevel)}&q=${encodeURIComponent(logQuery)}&lines=100`,
            reqOpts
          ),
      apiRequest<any>("/api/admin/app-services/", reqOpts),
      apiRequest<any>("/api/admin/system-metrics/", reqOpts),
      apiRequest<any>("/api/health/", reqOpts),
      apiRequest<{ results: any[] }>("/api/admin/server-ops/incidents/", reqOpts),
      apiRequest<{ results: any[] }>("/api/admin/jobs/", reqOpts),
    ]);

    if (telR.status === "fulfilled") {
      lanBlockedRef.current = false;
      setTelemetry(telR.value);
      setLanRestricted(false);
      setCpuHist((prev) => [...prev.slice(-29), telR.value.cpu.usage_percent]);
      setRamHist((prev) => [...prev.slice(-29), telR.value.memory.used_percent]);

      const ps = telR.value.power_supply;
      if (ps?.enabled && ps?.supported) {
        const pct = ps.battery_percent;
        const acOn = ps.ac_connected === true;
        // Clear latches cleanly once AC returns or battery recharges past hysteresis margins
        if (acOn || (pct !== null && pct > 30)) {
          if (firedThresholdsRef.current.length > 0) {
            firedThresholdsRef.current = [];
            try {
              window.localStorage.setItem(BAT_ALERTS_LATCH_KEY, "[]");
            } catch {
              // ignore
            }
          }
          setDismissedThresholds([]);
          setBatteryNotice(null);
        } else if (batteryAlertsEnabled && ps.low_battery_warning?.active && ps.low_battery_warning.threshold) {
          const thr = ps.low_battery_warning.threshold;
          if (!firedThresholdsRef.current.includes(thr)) {
            const next =
              thr === 10
                ? Array.from(new Set([...firedThresholdsRef.current, 25, 10]))
                : Array.from(new Set([...firedThresholdsRef.current, thr]));
            firedThresholdsRef.current = next;
            try {
              window.localStorage.setItem(BAT_ALERTS_LATCH_KEY, JSON.stringify(next));
            } catch {
              // ignore
            }
            setBatteryNotice({
              threshold: thr,
              message: ps.low_battery_warning?.message || `Battery at or below ${thr}%.`,
              at: formatTelemetryClock(ps.updated_at),
            });
            if (typeof Notification !== "undefined" && Notification.permission === "granted") {
              try {
                new Notification(`CMS Home Server: ${thr}% Battery Warning`, {
                  body: ps.low_battery_warning?.message || `Battery at ${pct ?? thr}% on battery power.`,
                });
              } catch {
                // ignore notification errors on constrained browsers
              }
            }
          }
        }
      }
    } else {
      if ((telR.reason as any)?.status === 403) {
        lanBlockedRef.current = true;
      }
      setTelemetry(null);
      setLanRestricted(true);
    }

    if (lgR.status === "fulfilled") setLogs(lgR.value.entries || []);
    if (appSvcR.status === "fulfilled") setAppServices(appSvcR.value);
    if (metR.status === "fulfilled") setSysMetrics(metR.value);
    if (hlR.status === "fulfilled") setHealth(hlR.value);
    if (incR.status === "fulfilled") setIncidents(incR.value.results || []);
    if (jbR.status === "fulfilled") setJobs(jbR.value.results || []);

    if (hlR.status === "rejected" && appSvcR.status === "rejected") {
      setErrMsg("Failed to reach server monitoring endpoints.");
    }
  }, [batteryAlertsEnabled, logSource, logLevel, logQuery]);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  useEffect(() => {
    if (!autoRefresh) return;
    const id = window.setInterval(fetchAll, 4000);
    return () => window.clearInterval(id);
  }, [autoRefresh, fetchAll]);

  const runControl = async (action: string, isCritical = false) => {
    setErrMsg("");
    setStatusMsg("");
    let confirm = "";
    const useOnlineEndpoint = lanRestricted && !isCritical && ["start_worker", "restart_worker", "restart_web"].includes(action);
    if (isCritical && confirmPhrase !== "CONFIRM") {
      setConfirmHostAction(action);
      setConfirmPhrase("");
      return;
    }
    try {
      const ok = await promptAndReauthenticate(`execute server control '${action}'`, true);
      if (!ok) return;
    } catch (e: any) {
      setErrMsg(e?.message || "Re-authentication failed.");
      return;
    }
    if (isCritical) confirm = "CONFIRM";
    setConfirmHostAction(null);
    setConfirmPhrase("");
    setBusy(true);
    try {
      const endpoint = useOnlineEndpoint ? "/api/admin/app-services/" : "/api/admin/server-ops/control/";
      const res = await apiRequest<{ ok: boolean; detail: string }>(endpoint, {
        method: "POST",
        body: JSON.stringify({ action, confirm }),
      });
      setStatusMsg(res.detail);
      window.setTimeout(fetchAll, 1000);
    } catch (e: any) {
      setErrMsg(e?.message || "Control command failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="cms-box">
        <div className="cms-box-header">
          <div>
            <span>Home Server Operations &amp; Live Telemetry</span>
            <div className="small fw-normal opacity-90">
              {telemetry ? `${telemetry.host.hostname} (${telemetry.host.ip_addresses.join(", ") || "LAN"}) • ${telemetry.host.os} • Uptime ${formatUptime(telemetry.host.uptime_seconds)}` : "Connecting..."}
            </div>
          </div>
          <div className="d-flex flex-wrap gap-2">
            <button
              type="button"
              className="btn btn-sm btn-light cms-btn"
              onClick={() => setAutoRefresh((v) => !v)}
            >
              {autoRefresh ? "Auto-Refresh: ON (4s)" : "Auto-Refresh: PAUSED"}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-outline-light cms-btn"
              onClick={() => fetchAll(true)}
              disabled={busy}
            >
              Refresh Now
            </button>
          </div>
        </div>
        <div className="cms-box-body">
          {statusMsg && <div className="alert alert-success py-2 rounded-0">{statusMsg}</div>}
          {errMsg && <div className="alert alert-danger py-2 rounded-0">{errMsg}</div>}
          {lanRestricted && (
            <div className="alert alert-info py-2 small rounded-0">
              <strong>Online Application Monitoring Active:</strong> Host hardware CPU telemetry, SSH logs, and machine shutdown/reboot remain restricted to Private LAN for security. Application services, workers, incidents, and job recovery operate online over HTTPS.
            </div>
          )}

          {appServices && !telemetry && (
            <div className="p-2 border rounded-0 bg-white mb-3">
              <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                <strong>Online Application Services &amp; Worker Health</strong>
                <span className={`badge ${health?.ready ? "bg-success" : "bg-warning text-dark"}`}>
                  Health: {health?.status || "checking"} • Active Workers: {appServices.active_workers ?? 0} • Disk Free: {appServices.disk?.free_gb ?? "-"} GB
                </span>
              </div>
              <div className="d-flex flex-wrap gap-2 mb-2">
                {Object.entries(appServices.services || {}).map(([svc, state]: [string, any]) => (
                  <span key={svc} className={`badge ${state === "active" ? "bg-success" : "bg-secondary"}`}>
                    {svc}: {String(state)}
                  </span>
                ))}
                {sysMetrics && (
                  <span className="badge bg-info text-dark">
                    Requests Tracked: {sysMetrics.total_requests ?? 0} • Errors (5xx): {sysMetrics.server_errors ?? 0}
                  </span>
                )}
              </div>
              <div className="d-flex flex-wrap gap-2">
                <button type="button" className="btn btn-sm cms-btn btn-outline-success" disabled={busy} onClick={() => runControl("start_worker")}>Start Worker</button>
                <button type="button" className="btn btn-sm cms-btn btn-outline-primary" disabled={busy} onClick={() => runControl("restart_worker")}>Restart Worker</button>
                <button type="button" className="btn btn-sm cms-btn cms-btn-primary" disabled={busy} onClick={() => runControl("restart_web")}>Restart App Service</button>
              </div>
            </div>
          )}

          {telemetry && (
            <>
              <div className="row g-2 mb-3">
                <div className="col-12 col-md-6 col-xl-3">
                  <div className="cms-kpi-card h-100">
                    <Sparkline values={cpuHist} color="#3c8dbc" label={`CPU (${telemetry.cpu.cores} cores)`} />
                    <div className="small text-muted">
                      Load: {telemetry.cpu.load_1m} / {telemetry.cpu.load_5m} / {telemetry.cpu.load_15m}
                      {telemetry.cpu.temperature_c !== null ? ` • Temp: ${telemetry.cpu.temperature_c}°C` : ""}
                    </div>
                  </div>
                </div>
                <div className="col-12 col-md-6 col-xl-3">
                  <div className="cms-kpi-card ok h-100">
                    <Sparkline values={ramHist} color="#00a65a" label="Memory (RAM)" />
                    <div className="small text-muted">
                      {telemetry.memory.used_mb} / {telemetry.memory.total_mb} MB (Avail {telemetry.memory.available_mb} MB) • Swap {telemetry.memory.swap_used_mb}/{telemetry.memory.swap_total_mb} MB
                    </div>
                  </div>
                </div>
                <div className="col-12 col-md-6 col-xl-3">
                  <div className="cms-kpi-card h-100">
                    <div className="cms-kpi-label">Storage &amp; SMART Health</div>
                    <div className="fs-5 fw-bold text-dark">{telemetry.disk.root_used_gb} / {telemetry.disk.root_total_gb} GB ({telemetry.disk.root_used_percent}%)</div>
                    <div className="small text-muted">Free: {telemetry.disk.root_free_gb} GB • SMART: {telemetry.disk.smart_health}</div>
                  </div>
                </div>
                <div className="col-12 col-md-6 col-xl-3">
                  <div className="cms-kpi-card h-100">
                    <div className="cms-kpi-label">Network ({telemetry.network.interfaces.join(", ") || "eth/wlan"})</div>
                    <div className="fs-6 fw-bold text-dark">↓ {telemetry.network.rx_kbps} KB/s &nbsp;|&nbsp; ↑ {telemetry.network.tx_kbps} KB/s</div>
                    <div className="small text-muted">Total RX: {telemetry.network.rx_mb_total} MB • TX: {telemetry.network.tx_mb_total} MB</div>
                  </div>
                </div>
              </div>

              {telemetry.power_supply?.enabled && (
                <div
                  className="p-2 bg-white border mb-3"
                  data-testid="power-supply-panel"
                  style={{
                    borderRadius: "2px",
                    borderTop: telemetry.power_supply.supported
                      ? telemetry.power_supply.low_battery_warning?.threshold === 10 && batteryAlertsEnabled
                        ? "3px solid var(--cms-red)"
                        : telemetry.power_supply.power_mode === "battery"
                        ? "3px solid var(--cms-amber)"
                        : "3px solid var(--cms-header-blue)"
                      : undefined,
                  }}
                >
              {!telemetry.power_supply.supported ? (
                <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 small">
                  <div>
                    <strong>Laptop Power &amp; Battery (Home Server)</strong>
                    <span className="ms-2 opacity-75">
                      Unavailable on this host (no Linux /sys/class/power_supply battery or AC interface detected).
                    </span>
                  </div>
                  <span className="opacity-75">Updated: {formatTelemetryClock(telemetry.power_supply.updated_at)}</span>
                </div>
              ) : (
                <>
                  <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                    <div className="d-flex flex-wrap align-items-center gap-2">
                      <strong>Laptop Power &amp; Battery</strong>
                      <span
                        className={`badge ${
                          telemetry.power_supply.power_mode === "ac"
                            ? "bg-success"
                            : telemetry.power_supply.power_mode === "battery"
                            ? "bg-warning text-dark"
                            : "bg-secondary"
                        }`}
                      >
                        {telemetry.power_supply.power_mode === "ac"
                          ? "AC POWERED (Adapter Connected)"
                          : telemetry.power_supply.power_mode === "battery"
                          ? "ON BATTERY (AC Disconnected)"
                          : "POWER SOURCE UNKNOWN"}
                      </span>
                      {telemetry.power_supply.batteries[0] && (
                        <span className="small opacity-75">
                          {telemetry.power_supply.batteries[0].name}
                          {telemetry.power_supply.batteries[0].model_name
                            ? ` • ${telemetry.power_supply.batteries[0].model_name}`
                            : ""}
                          {telemetry.power_supply.batteries[0].technology
                            ? ` • ${telemetry.power_supply.batteries[0].technology}`
                            : ""}
                        </span>
                      )}
                    </div>
                    <div className="d-flex flex-wrap align-items-center gap-2 small">
                      <button
                        type="button"
                        className={`btn btn-sm py-0 ${
                          batteryAlertsEnabled ? "btn-outline-warning" : "btn-outline-secondary"
                        }`}
                        onClick={toggleBatteryAlerts}
                        title="Toggle optional low-battery warnings at 25% and 10% (never auto-shuts down server)"
                      >
                        {batteryAlertsEnabled ? "Low-Battery Alerts (25% / 10%): ON" : "Low-Battery Alerts: OFF"}
                      </button>
                      <span className="opacity-75">
                        Updated: {formatTelemetryClock(telemetry.power_supply.updated_at)}
                      </span>
                    </div>
                  </div>

                  {batteryAlertsEnabled &&
                    telemetry.power_supply.low_battery_warning?.active &&
                    telemetry.power_supply.low_battery_warning.threshold &&
                    !dismissedThresholds.includes(telemetry.power_supply.low_battery_warning.threshold) && (
                      <div
                        className={`alert py-1 px-2 mb-2 d-flex flex-wrap justify-content-between align-items-center gap-2 small ${
                          telemetry.power_supply.low_battery_warning.threshold <= 10
                            ? "alert-danger"
                            : "alert-warning"
                        }`}
                        role="alert"
                      >
                        <div>
                          <strong>
                            {telemetry.power_supply.low_battery_warning.threshold <= 10
                              ? "CRITICAL (<=10%)"
                              : "WARNING (<=25%)"}
                            :
                          </strong>{" "}
                          {telemetry.power_supply.low_battery_warning.message}
                          {batteryNotice ? ` (Triggered at ${batteryNotice.at})` : ""}
                        </div>
                        <button
                          type="button"
                          className="btn btn-sm btn-outline-dark py-0"
                          onClick={() => {
                            const thr = telemetry.power_supply?.low_battery_warning?.threshold;
                            if (thr) setDismissedThresholds((prev) => (prev.includes(thr) ? prev : [...prev, thr]));
                          }}
                        >
                          Dismiss
                        </button>
                      </div>
                    )}

                  <div className="row g-2 small">
                    <div className="col-12 col-sm-6 col-xl-3">
                      <div className="opacity-75">Battery Charge &amp; State</div>
                      <div className="fw-bold fs-6">
                        {telemetry.power_supply.battery_percent !== null
                          ? `${telemetry.power_supply.battery_percent}%`
                          : "Unavailable"}{" "}
                        <span className="fw-normal small">({telemetry.power_supply.status_label})</span>
                      </div>
                      {telemetry.power_supply.battery_percent !== null && (
                        <div className="cms-progress-track mt-1" aria-label="Battery charge bar">
                          <div
                            className="cms-progress-fill"
                            style={{
                              width: `${Math.max(2, Math.min(100, telemetry.power_supply.battery_percent))}%`,
                              backgroundColor:
                                telemetry.power_supply.battery_percent <= 10
                                  ? "var(--cms-red)"
                                  : telemetry.power_supply.battery_percent <= 25
                                  ? "var(--cms-amber)"
                                  : telemetry.power_supply.power_mode === "ac"
                                  ? "var(--cms-header-blue)"
                                  : "var(--cms-green)",
                            }}
                          />
                        </div>
                      )}
                    </div>

                    <div className="col-12 col-sm-6 col-xl-3">
                      <div className="opacity-75">
                        {telemetry.power_supply.status === "charging"
                          ? "Est. Time to Full"
                          : telemetry.power_supply.status === "discharging"
                          ? "Est. Battery Runtime"
                          : "Time Estimate"}
                      </div>
                      <div className="fw-bold fs-6">
                        {telemetry.power_supply.status === "charging"
                          ? formatDurationMinutes(telemetry.power_supply.estimated_charge_minutes)
                          : telemetry.power_supply.status === "discharging"
                          ? formatDurationMinutes(telemetry.power_supply.estimated_runtime_minutes)
                          : telemetry.power_supply.status === "full"
                          ? "Full (On AC)"
                          : "Unavailable"}
                      </div>
                      <div className="opacity-75">
                        {telemetry.power_supply.power_rate_w !== null
                          ? `Rate: ${telemetry.power_supply.power_rate_w} W (${
                              telemetry.power_supply.estimate_method === "rate_derived"
                                ? "rate-derived"
                                : "live telemetry"
                            })`
                          : "Power rate unavailable"}
                      </div>
                    </div>

                    <div className="col-12 col-sm-6 col-xl-3">
                      <div className="opacity-75">Battery Health &amp; Capacity</div>
                      <div className="fw-bold fs-6">
                        {telemetry.power_supply.health_percent !== null
                          ? `${telemetry.power_supply.health_percent}%`
                          : "Unavailable"}{" "}
                        {telemetry.power_supply.health_percent !== null && (
                          <span className="fw-normal small">({telemetry.power_supply.health_status})</span>
                        )}
                      </div>
                      <div className="opacity-75">
                        Full:{" "}
                        {telemetry.power_supply.full_charge_capacity_wh !== null
                          ? `${telemetry.power_supply.full_charge_capacity_wh} Wh`
                          : "N/A"}{" "}
                        / Design:{" "}
                        {telemetry.power_supply.design_capacity_wh !== null
                          ? `${telemetry.power_supply.design_capacity_wh} Wh`
                          : "N/A"}
                      </div>
                    </div>

                    <div className="col-12 col-sm-6 col-xl-3">
                      <div className="opacity-75">AC Adapter &amp; Current Energy</div>
                      <div className="fw-bold fs-6">
                        {telemetry.power_supply.ac_connected === true
                          ? "Connected"
                          : telemetry.power_supply.ac_connected === false
                          ? "Disconnected"
                          : "Unavailable"}
                      </div>
                      <div className="opacity-75">
                        {telemetry.power_supply.adapters.length
                          ? telemetry.power_supply.adapters
                              .map((a) => `${a.name}: ${a.online === true ? "Online" : a.online === false ? "Offline" : "N/A"}`)
                              .join(", ")
                          : "No AC node"}
                        {telemetry.power_supply.current_energy_wh !== null
                          ? ` • ${telemetry.power_supply.current_energy_wh} Wh`
                          : ""}
                      </div>
                    </div>
                  </div>
                </>
              )}
            </div>
          )}

          <div className="p-2 bg-white border mb-3" style={{ borderRadius: "2px" }}>
            <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
              <strong>Services &amp; Safe Controls</strong>
              <span className={`badge ${health?.ready ? "bg-success" : "bg-warning text-dark"}`}>
                Health: {health?.status || "checking"} • Worker: {health?.worker || "-"} • Queue: {health?.queued_jobs ?? 0}
              </span>
            </div>
            <div className="d-flex flex-wrap gap-2 mb-2">
              {Object.entries(telemetry.services).map(([svc, state]) => (
                <span key={svc} className={`badge ${state === "active" ? "bg-success" : "bg-danger"}`}>
                  {svc}: {state}
                </span>
              ))}
            </div>
            <div className="d-flex flex-wrap gap-2">
              <button type="button" className="btn btn-sm cms-btn btn-outline-success" disabled={busy} onClick={() => runControl("start_worker")}>Start Worker</button>
              <button type="button" className="btn btn-sm cms-btn btn-outline-warning text-dark" disabled={busy} onClick={() => runControl("stop_worker")}>Stop Worker</button>
              <button type="button" className="btn btn-sm cms-btn btn-outline-primary" disabled={busy} onClick={() => runControl("restart_worker")}>Restart Worker</button>
              <button type="button" className="btn btn-sm cms-btn cms-btn-primary" disabled={busy} onClick={() => runControl("restart_web")}>Restart App (Gunicorn)</button>
              <button type="button" className="btn btn-sm cms-btn btn-outline-secondary" disabled={busy} onClick={() => runControl("reload_nginx")}>Reload Nginx</button>
              <button type="button" className="btn btn-sm cms-btn btn-outline-danger" disabled={busy} onClick={() => { setConfirmHostAction("reboot"); setConfirmPhrase(""); }}>Reboot Server</button>
              <button type="button" className="btn btn-sm cms-btn cms-btn-danger" disabled={busy} onClick={() => { setConfirmHostAction("poweroff"); setConfirmPhrase(""); }}>Shut Down</button>
            </div>
            {confirmHostAction && (
              <div className="mt-2 p-2 border border-danger bg-light small">
                <div className="fw-semibold mb-1">
                  Confirm critical action (<code>{confirmHostAction}</code>) — type <code>CONFIRM</code> to continue:
                </div>
                <div className="d-flex flex-wrap gap-2 align-items-center">
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    style={{ maxWidth: 200 }}
                    placeholder="Type CONFIRM"
                    value={confirmPhrase}
                    onChange={(e) => setConfirmPhrase(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-sm cms-btn cms-btn-danger"
                    disabled={busy || confirmPhrase !== "CONFIRM"}
                    onClick={() => runControl(confirmHostAction, true)}
                  >
                    Proceed &amp; Verify Identity
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary cms-btn"
                    onClick={() => { setConfirmHostAction(null); setConfirmPhrase(""); }}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="row g-2 mb-3">
            <div className="col-12 col-lg-7">
              <div className="cms-box h-100 mb-0">
                <div className="cms-box-header">
                  <span>Top Running Processes</span>
                </div>
                <div className="cms-box-body p-0">
                  <div className="table-responsive">
                    <table className="cms-data-table mb-0">
                      <thead><tr><th>PID</th><th>Command</th><th>CPU%</th><th>MEM%</th><th>RSS MB</th></tr></thead>
                      <tbody>
                        {telemetry.processes.map((p) => (
                          <tr key={p.pid}><td>{p.pid}</td><td><code>{p.command}</code></td><td>{p.cpu_percent}</td><td>{p.mem_percent}</td><td>{p.rss_mb}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
            <div className="col-12 col-lg-5">
              <div className="cms-box h-100 mb-0">
                <div className="cms-box-header">
                  <span>Recent Reboots &amp; Events</span>
                </div>
                <div className="cms-box-body">
                  <ul className="list-unstyled small mb-0">
                    {telemetry.recent_reboots.length ? telemetry.recent_reboots.map((r, i) => <li key={i} className="mb-1"><code>{r}</code></li>) : <li className="text-muted">No reboot history available.</li>}
                  </ul>
                </div>
              </div>
            </div>
          </div>
        </>
      )}

          <div className="row g-2 mb-3">
            <div className="col-12 col-lg-6">
              <div className="cms-box h-100 mb-0">
                <div className="cms-box-header">
                  <span>Active Incidents &amp; History ({incidents.filter((i) => i.status === "OPEN").length} open)</span>
                </div>
                <div className="cms-box-body p-0">
                  <div className="table-responsive" style={{ maxHeight: 210, overflowY: "auto" }}>
                    <table className="cms-data-table mb-0">
                      <thead><tr><th>Severity</th><th>Component</th><th>Title / Ref</th><th>Status</th><th></th></tr></thead>
                      <tbody>
                        {incidents.length ? incidents.slice(0, 15).map((inc) => (
                          <tr key={inc.id}>
                            <td><span className={`badge ${inc.severity === "CRITICAL" || inc.severity === "ERROR" ? "bg-danger" : "bg-warning text-dark"}`}>{inc.severity}</span></td>
                            <td><code>{inc.component}</code></td>
                            <td className="small">{inc.title}{inc.correlation_id ? ` [${inc.correlation_id}]` : ""}</td>
                            <td><span className={`badge ${inc.status === "OPEN" ? "bg-warning text-dark" : "bg-success"}`}>{inc.status}</span></td>
                            <td>
                              {inc.status === "OPEN" && (
                                <button
                                  type="button"
                                  className="btn btn-sm cms-btn btn-outline-success py-0"
                                  disabled={busy}
                                  onClick={async () => {
                                    await apiRequest(`/api/admin/server-ops/incidents/${inc.id}/resolve/`, { method: "POST", body: JSON.stringify({ note: "Resolved via Server Ops Dashboard" }) });
                                    fetchAll();
                                  }}
                                >
                                  Resolve
                                </button>
                              )}
                            </td>
                          </tr>
                        )) : <tr><td colSpan={5} className="text-muted">No recorded incidents.</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
            <div className="col-12 col-lg-6">
              <div className="cms-box h-100 mb-0">
                <div className="cms-box-header">
                  <span>Background Jobs &amp; Failed Job Recovery</span>
                </div>
                <div className="cms-box-body p-0">
                  <div className="table-responsive" style={{ maxHeight: 210, overflowY: "auto" }}>
                    <table className="cms-data-table mb-0">
                      <thead><tr><th>Type</th><th>Status</th><th>Progress</th><th>Attempts</th><th></th></tr></thead>
                      <tbody>
                        {jobs.length ? jobs.slice(0, 15).map((j) => (
                          <tr key={j.id}>
                            <td className="small"><code>{j.job_type}</code></td>
                            <td><span className={`badge ${j.status === "COMPLETED" ? "bg-success" : j.status === "FAILED" ? "bg-danger" : "bg-info text-dark"}`}>{j.status}</span></td>
                            <td className="small">{j.processed_items}/{j.total_items}</td>
                            <td className="small">{j.attempts}/{j.max_attempts}</td>
                            <td>
                              {(j.status === "FAILED" || j.status === "CANCELLED") && (
                                <button
                                  type="button"
                                  className="btn btn-sm cms-btn btn-outline-warning text-dark py-0"
                                  disabled={busy}
                                  onClick={async () => {
                                    await apiRequest(`/api/admin/jobs/${j.id}/retry/`, { method: "POST" });
                                    setStatusMsg(`Re-queued background job ${j.id}.`);
                                    fetchAll();
                                  }}
                                >
                                  Retry Job
                                </button>
                              )}
                            </td>
                          </tr>
                        )) : <tr><td colSpan={5} className="text-muted">No background jobs recorded.</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div className="cms-box mb-0">
            <div className="cms-box-header">
              <span>Live Redacted Logs</span>
            </div>
            <div className="cms-box-body">
              <div className="d-flex flex-wrap gap-2 align-items-center mb-2">
                <select className="form-select form-select-sm w-auto" value={logSource} onChange={(e) => setLogSource(e.target.value)}>
                  <option value="app">Application (CMS)</option>
                  <option value="sys">System (journald)</option>
                  <option value="ssh">SSH &amp; Auth</option>
                  <option value="nginx">Nginx Access &amp; Error</option>
                  <option value="db">PostgreSQL Database</option>
                </select>
                <select className="form-select form-select-sm w-auto" value={logLevel} onChange={(e) => setLogLevel(e.target.value)}>
                  <option value="ALL">All Levels</option>
                  <option value="ERROR">ERROR</option>
                  <option value="WARN">WARN</option>
                  <option value="INFO">INFO</option>
                </select>
                <input
                  type="search"
                  className="form-control form-control-sm w-auto flex-grow-1"
                  placeholder="Search logs..."
                  value={logQuery}
                  onChange={(e) => setLogQuery(e.target.value)}
                />
              </div>
              <div className="p-2 border bg-white font-monospace small" style={{ maxHeight: 280, overflowY: "auto", borderRadius: "2px" }}>
                {logs.length ? logs.map((entry, idx) => (
                  <div key={idx} className={entry.level === "ERROR" ? "text-danger" : entry.level === "WARN" ? "text-warning-emphasis" : "text-dark"}>
                    {entry.message}
                  </div>
                )) : <div className="text-muted">No matching log lines.</div>}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
