import React from "react";

export type PaginationSlot = number | "...";

/**
 * Build the classic DataTables 7-slot page sequence with ellipsis boundaries:
 * e.g. [1, 2, 3, 4, 5, "...", 17], [1, "...", 7, 8, 9, "...", 17], [1, "...", 13, 14, 15, 16, 17].
 */
export function getPaginationItems(currentPage: number, totalPages: number): PaginationSlot[] {
  const safeTotal = Math.max(1, Math.floor(totalPages));
  const safeCurrent = Math.min(Math.max(1, Math.floor(currentPage)), safeTotal);

  if (safeTotal <= 7) {
    return Array.from({ length: safeTotal }, (_, i) => i + 1);
  }
  if (safeCurrent <= 4) {
    return [1, 2, 3, 4, 5, "...", safeTotal];
  }
  if (safeCurrent >= safeTotal - 3) {
    return [1, "...", safeTotal - 4, safeTotal - 3, safeTotal - 2, safeTotal - 1, safeTotal];
  }
  return [1, "...", safeCurrent - 1, safeCurrent, safeCurrent + 1, "...", safeTotal];
}

interface PaginationControlsProps {
  currentPage: number;
  totalItems: number;
  pageSize: number;
  onPageChange: (nextPage: number) => void;
  disabled?: boolean;
  className?: string;
}

export const PaginationControls: React.FC<PaginationControlsProps> = ({
  currentPage,
  totalItems,
  pageSize,
  onPageChange,
  disabled = false,
  className = "",
}) => {
  const safeSize = Math.max(1, pageSize);
  const totalPages = Math.max(1, Math.ceil(totalItems / safeSize));
  const safePage = Math.min(Math.max(1, currentPage), totalPages);
  const startEntry = totalItems === 0 ? 0 : (safePage - 1) * safeSize + 1;
  const endEntry = Math.min(safePage * safeSize, totalItems);
  const slots = getPaginationItems(safePage, totalPages);

  return (
    <div className={`cms-pagination ${className}`.trim()}>
      <div>
        Showing {startEntry} to {endEntry} of {totalItems} entries
      </div>
      <nav className="cms-page-btns" aria-label="Table pagination">
        <button
          type="button"
          className="cms-page-btn"
          disabled={disabled || safePage <= 1}
          onClick={() => onPageChange(Math.max(1, safePage - 1))}
        >
          Previous
        </button>
        {slots.map((slot, idx) =>
          slot === "..." ? (
            <button
              key={`ellipsis-${idx}`}
              type="button"
              className="cms-page-btn cms-page-ellipsis"
              disabled
              aria-hidden="true"
              tabIndex={-1}
            >
              ...
            </button>
          ) : (
            <button
              key={`page-${slot}`}
              type="button"
              className={`cms-page-btn ${slot === safePage ? "active" : ""}`}
              aria-current={slot === safePage ? "page" : undefined}
              disabled={disabled}
              onClick={() => {
                if (slot !== safePage) onPageChange(slot);
              }}
            >
              {slot}
            </button>
          )
        )}
        <button
          type="button"
          className="cms-page-btn"
          disabled={disabled || safePage >= totalPages}
          onClick={() => onPageChange(Math.min(totalPages, safePage + 1))}
        >
          Next
        </button>
      </nav>
    </div>
  );
};
