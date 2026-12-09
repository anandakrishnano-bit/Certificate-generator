import React from "react";

export const SisTopProgress: React.FC<{ active: boolean }> = ({ active }) => {
  if (!active) return null;
  return (
    <div className="sis-top-progress" role="progressbar" aria-label="Loading">
      <div className="sis-top-progress-bar" />
    </div>
  );
};

export const SisInlineSpinner: React.FC<{ label?: string }> = ({ label }) => (
  <span className="sis-inline-loader">
    <span className="sis-spinner" aria-hidden="true" />
    {label && <span>{label}</span>}
  </span>
);

export const SisSkeletonTable: React.FC<{ rows?: number; cols?: number }> = ({
  rows = 5,
  cols = 5,
}) => (
  <div className="sis-skeleton-wrap" aria-busy="true" aria-label="Loading table">
    {Array.from({ length: rows }).map((_, r) => (
      <div key={r} className="sis-skeleton-row">
        {Array.from({ length: cols }).map((__, c) => (
          <div key={c} className="sis-skeleton-cell" />
        ))}
      </div>
    ))}
  </div>
);

export const SisProgressBar: React.FC<{
  processed: number;
  total: number;
  label?: string;
}> = ({ processed, total, label }) => {
  const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : 0;
  return (
    <div className="sis-progress-wrap">
      {label && (
        <div className="d-flex justify-content-between small mb-1">
          <span>{label}</span>
          <span>
            {processed} / {total} ({pct}%)
          </span>
        </div>
      )}
      <div className="sis-progress-track">
        <div className="sis-progress-fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
};
