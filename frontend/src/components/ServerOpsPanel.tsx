import React, { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../api/client";

interface TelemetryData {
  host: { hostname: string; ip_addresses: string[]; os: string; uptime_seconds: number };
  cpu: { cores: number; usage_percent: number; load_1m: number; load_5m: number; load_15m: number; temperature_c: number | null };
  memory: { total_mb: number; used_mb: number; available_mb: number; used_percent: number; swap_total_mb: number; swap_used_mb: number };
  disk: { root_total_gb: number; root_used_gb: number; root_free_gb: number; root_used_percent: number; data_free_gb: number; smart_health: string };
  network: { interfaces: string[]; rx_mb_total: number; tx_mb_total: number; rx_kbps: number; tx_kbps: number };
  services: Record<string, string>;
  processes: Array<{ pid: number; command: string; cpu_percent: number; mem_percent: number; rss_mb: number }>;
  recent_reboots: string[];
}

interface LogEntry {
  level: string;
  message: string;
}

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
  const [dark, setDark] = useState(true);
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
  const [errMsg, setErrMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const fetchAll = useCallback(async () => {
    setErrMsg("");
    const [telR, lgR, appSvcR, metR, hlR, incR, jbR] = await Promise.allSettled([
      apiRequest<TelemetryData>("/api/admin/server-ops/telemetry/"),
      apiRequest<{ entries: LogEntry[] }>(
        `/api/admin/server-ops/logs/?source=${encodeURIComponent(logSource)}&level=${encodeURIComponent(logLevel)}&q=${encodeURIComponent(logQuery)}&lines=100`
      ),
      apiRequest<any>("/api/admin/app-services/"),
      apiRequest<any>("/api/admin/system-metrics/"),
      apiRequest<any>("/api/health/"),
      apiRequest<{ results: any[] }>("/api/admin/server-ops/incidents/"),
      apiRequest<{ results: any[] }>("/api/admin/jobs/"),
    ]);

    if (telR.status === "fulfilled") {
      setTelemetry(telR.value);
      setLanRestricted(false);
      setCpuHist((prev) => [...prev.slice(-29), telR.value.cpu.usage_percent]);
      setRamHist((prev) => [...prev.slice(-29), telR.value.memory.used_percent]);
    } else {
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
  }, [logSource, logLevel, logQuery]);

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
    if (isCritical || useOnlineEndpoint) {
      if (isCritical) {
        const typed = window.prompt(`Type CONFIRM to execute '${action}' on the server:`);
        if (typed !== "CONFIRM") return;
      }
      const pw = window.prompt("Re-authentication required. Enter Admin password:");
      if (!pw) return;
      try {
        await apiRequest("/api/auth/reauthenticate/", { method: "POST", body: JSON.stringify({ password: pw }) });
      } catch (e: any) {
        setErrMsg(e?.message || "Re-authentication failed.");
        return;
      }
      if (isCritical) confirm = "CONFIRM";
    }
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

  const themeClass = dark ? "bg-dark text-light border-secondary" : "bg-light text-dark border";
  const cardBg = dark ? "bg-black bg-opacity-25 border-secondary text-light" : "bg-white border text-dark";

  return (
    <div className={`p-3 rounded ${themeClass}`}>
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
        <div>
          <h5 className="mb-0">Home Server Operations & Live Telemetry</h5>
          <small className="opacity-75">
            {telemetry ? `${telemetry.host.hostname} (${telemetry.host.ip_addresses.join(", ") || "LAN"}) • ${telemetry.host.os} • Uptime ${formatUptime(telemetry.host.uptime_seconds)}` : "Connecting..."}
          </small>
        </div>
        <div className="d-flex flex-wrap gap-2">
          <button type="button" className="btn btn-sm btn-outline-info" onClick={() => setAutoRefresh((v) => !v)}>
            {autoRefresh ? "Auto-Refresh: ON (4s)" : "Auto-Refresh: PAUSED"}
          </button>
          <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => setDark((v) => !v)}>
            {dark ? "Light Theme" : "Dark Theme"}
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={fetchAll} disabled={busy}>
            Refresh Now
          </button>
        </div>
      </div>

      {statusMsg && <div className="alert alert-success py-2">{statusMsg}</div>}
      {errMsg && <div className="alert alert-danger py-2">{errMsg}</div>}
      {lanRestricted && (
        <div className="alert alert-info py-2 small">
          <strong>Online Application Monitoring Active:</strong> Host hardware CPU telemetry, SSH logs, and machine shutdown/reboot remain restricted to Private LAN for security. Application services, workers, incidents, and job recovery operate online over HTTPS.
        </div>
      )}

      {appServices && !telemetry && (
        <div className={`p-2 rounded mb-3 ${cardBg}`}>
          <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
            <strong>Online Application Services & Worker Health</strong>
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
            <button type="button" className="btn btn-sm btn-outline-success" disabled={busy} onClick={() => runControl("start_worker")}>Start Worker</button>
            <button type="button" className="btn btn-sm btn-outline-info" disabled={busy} onClick={() => runControl("restart_worker")}>Restart Worker</button>
            <button type="button" className="btn btn-sm btn-outline-primary" disabled={busy} onClick={() => runControl("restart_web")}>Restart App Service</button>
          </div>
        </div>
      )}

      {telemetry && (
        <>
          <div className="row g-2 mb-3">
            <div className="col-12 col-md-6 col-xl-3">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <Sparkline values={cpuHist} color="#38bdf8" label={`CPU (${telemetry.cpu.cores} cores)`} />
                <div className="small opacity-75">
                  Load: {telemetry.cpu.load_1m} / {telemetry.cpu.load_5m} / {telemetry.cpu.load_15m}
                  {telemetry.cpu.temperature_c !== null ? ` • Temp: ${telemetry.cpu.temperature_c}°C` : ""}
                </div>
              </div>
            </div>
            <div className="col-12 col-md-6 col-xl-3">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <Sparkline values={ramHist} color="#4ade80" label="Memory (RAM)" />
                <div className="small opacity-75">
                  {telemetry.memory.used_mb} / {telemetry.memory.total_mb} MB (Avail {telemetry.memory.available_mb} MB) • Swap {telemetry.memory.swap_used_mb}/{telemetry.memory.swap_total_mb} MB
                </div>
              </div>
            </div>
            <div className="col-12 col-md-6 col-xl-3">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <div className="small">Storage & SMART Health</div>
                <div className="fs-5 fw-bold">{telemetry.disk.root_used_gb} / {telemetry.disk.root_total_gb} GB ({telemetry.disk.root_used_percent}%)</div>
                <div className="small opacity-75">Free: {telemetry.disk.root_free_gb} GB • SMART: {telemetry.disk.smart_health}</div>
              </div>
            </div>
            <div className="col-12 col-md-6 col-xl-3">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <div className="small">Network ({telemetry.network.interfaces.join(", ") || "eth/wlan"})</div>
                <div className="fs-6 fw-bold">↓ {telemetry.network.rx_kbps} KB/s &nbsp;|&nbsp; ↑ {telemetry.network.tx_kbps} KB/s</div>
                <div className="small opacity-75">Total RX: {telemetry.network.rx_mb_total} MB • TX: {telemetry.network.tx_mb_total} MB</div>
              </div>
            </div>
          </div>

          <div className={`p-2 rounded mb-3 ${cardBg}`}>
            <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
              <strong>Services & Safe Controls</strong>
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
              <button type="button" className="btn btn-sm btn-outline-success" disabled={busy} onClick={() => runControl("start_worker")}>Start Worker</button>
              <button type="button" className="btn btn-sm btn-outline-warning" disabled={busy} onClick={() => runControl("stop_worker")}>Stop Worker</button>
              <button type="button" className="btn btn-sm btn-outline-info" disabled={busy} onClick={() => runControl("restart_worker")}>Restart Worker</button>
              <button type="button" className="btn btn-sm btn-outline-primary" disabled={busy} onClick={() => runControl("restart_web")}>Restart App (Gunicorn)</button>
              <button type="button" className="btn btn-sm btn-outline-secondary" disabled={busy} onClick={() => runControl("reload_nginx")}>Reload Nginx</button>
              <button type="button" className="btn btn-sm btn-outline-danger" disabled={busy} onClick={() => runControl("reboot", true)}>Reboot Server</button>
              <button type="button" className="btn btn-sm btn-danger" disabled={busy} onClick={() => runControl("poweroff", true)}>Shut Down</button>
            </div>
          </div>

          <div className="row g-2 mb-3">
            <div className="col-12 col-lg-7">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <strong>Top Running Processes</strong>
                <div className="table-responsive mt-1">
                  <table className={`table table-sm table-striped mb-0 ${dark ? "table-dark" : ""}`}>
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
            <div className="col-12 col-lg-5">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <strong>Recent Reboots & Events</strong>
                <ul className="list-unstyled small mt-2 mb-0">
                  {telemetry.recent_reboots.length ? telemetry.recent_reboots.map((r, i) => <li key={i} className="mb-1"><code>{r}</code></li>) : <li className="opacity-75">No reboot history available.</li>}
                </ul>
              </div>
            </div>
          </div>
        </>
      )}

          <div className="row g-2 mb-3">
            <div className="col-12 col-lg-6">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <div className="d-flex justify-content-between align-items-center mb-1">
                  <strong>Active Incidents & History ({incidents.filter((i) => i.status === "OPEN").length} open)</strong>
                </div>
                <div className="table-responsive" style={{ maxHeight: 210, overflowY: "auto" }}>
                  <table className={`table table-sm table-striped mb-0 ${dark ? "table-dark" : ""}`}>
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
                                className="btn btn-sm btn-outline-success py-0"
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
                      )) : <tr><td colSpan={5} className="opacity-75">No recorded incidents.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
            <div className="col-12 col-lg-6">
              <div className={`p-2 rounded h-100 ${cardBg}`}>
                <strong>Background Jobs & Failed Job Recovery</strong>
                <div className="table-responsive mt-1" style={{ maxHeight: 210, overflowY: "auto" }}>
                  <table className={`table table-sm table-striped mb-0 ${dark ? "table-dark" : ""}`}>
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
                                className="btn btn-sm btn-outline-warning py-0"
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
                      )) : <tr><td colSpan={5} className="opacity-75">No background jobs recorded.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>

          <div className={`p-2 rounded ${cardBg}`}>
        <div className="d-flex flex-wrap gap-2 align-items-center mb-2">
          <strong>Live Redacted Logs</strong>
          <select className="form-select form-select-sm w-auto" value={logSource} onChange={(e) => setLogSource(e.target.value)}>
            <option value="app">Application (U-CERT)</option>
            <option value="sys">System (journald)</option>
            <option value="ssh">SSH & Auth</option>
            <option value="nginx">Nginx Access & Error</option>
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
        <div className="p-2 rounded font-monospace small" style={{ maxHeight: 280, overflowY: "auto", backgroundColor: dark ? "#0b1120" : "#f8fafc" }}>
          {logs.length ? logs.map((entry, idx) => (
            <div key={idx} className={entry.level === "ERROR" ? "text-danger" : entry.level === "WARN" ? "text-warning" : ""}>
              {entry.message}
            </div>
          )) : <div className="opacity-75">No matching log lines.</div>}
        </div>
      </div>
    </div>
  );
};
