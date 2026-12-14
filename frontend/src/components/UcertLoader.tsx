import React from "react";

export const UcertTopProgress: React.FC<{ active: boolean }> = ({ active }) => {
  if (!active) return null;
  return (
    <div className="ucert-top-progress" role="progressbar" aria-label="Loading">
      <div className="ucert-top-progress-bar" />
    </div>
  );
};

export const UcertInlineSpinner: React.FC<{ label?: string }> = ({ label }) => (
  <span className="ucert-inline-loader">
    <span className="ucert-spinner" aria-hidden="true" />
    {label && <span>{label}</span>}
  </span>
);

export const UcertSkeletonTable: React.FC<{ rows?: number; cols?: number }> = ({
  rows = 5,
  cols = 5,
}) => (
  <div className="ucert-skeleton-wrap" aria-busy="true" aria-label="Loading table">
    {Array.from({ length: rows }).map((_, r) => (
      <div key={r} className="ucert-skeleton-row">
        {Array.from({ length: cols }).map((__, c) => (
          <div key={c} className="ucert-skeleton-cell" />
        ))}
      </div>
    ))}
  </div>
);

export const UcertProgressBar: React.FC<{
  processed: number;
  total: number;
  label?: string;
}> = ({ processed, total, label }) => {
  const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : 0;
  return (
    <div className="ucert-progress-wrap">
      {label && (
        <div className="d-flex justify-content-between small mb-1">
          <span>{label}</span>
          <span>
            {processed} / {total} ({pct}%)
          </span>
        </div>
      )}
      <div className="ucert-progress-track">
        <div className="ucert-progress-fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
};
