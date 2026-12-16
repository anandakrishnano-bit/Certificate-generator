import React from "react";

export const CmsTopProgress: React.FC<{ active: boolean }> = ({ active }) => {
  if (!active) return null;
  return (
    <div className="cms-top-progress" role="progressbar" aria-label="Loading">
      <div className="cms-top-progress-bar" />
    </div>
  );
};

export const CmsInlineSpinner: React.FC<{ label?: string }> = ({ label }) => (
  <span className="cms-inline-loader">
    <span className="cms-spinner" aria-hidden="true" />
    {label && <span>{label}</span>}
  </span>
);

export const CmsSkeletonTable: React.FC<{ rows?: number; cols?: number }> = ({
  rows = 5,
  cols = 5,
}) => (
  <div className="cms-skeleton-wrap" aria-busy="true" aria-label="Loading table">
    {Array.from({ length: rows }).map((_, r) => (
      <div key={r} className="cms-skeleton-row">
        {Array.from({ length: cols }).map((__, c) => (
          <div key={c} className="cms-skeleton-cell" />
        ))}
      </div>
    ))}
  </div>
);

export const CmsProgressBar: React.FC<{
  processed: number;
  total: number;
  label?: string;
}> = ({ processed, total, label }) => {
  const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : 0;
  return (
    <div className="cms-progress-wrap">
      {label && (
        <div className="d-flex justify-content-between small mb-1">
          <span>{label}</span>
          <span>
            {processed} / {total} ({pct}%)
          </span>
        </div>
      )}
      <div className="cms-progress-track">
        <div className="cms-progress-fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
};
