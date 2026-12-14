import React, { useMemo, useState } from "react";

export interface ColumnDef<T> {
  key: string;
  header: string;
  render: (row: T) => React.ReactNode;
  searchText?: (row: T) => string;
}

interface DataTableProps<T> {
  title: string;
  rows: T[];
  columns: ColumnDef<T>[];
  rowKey: (row: T) => string;
  headerActions?: React.ReactNode;
  emptyText?: string;
}

export function DataTable<T>({
  title,
  rows,
  columns,
  rowKey,
  headerActions,
  emptyText = "No records found.",
}: DataTableProps<T>) {
  const [search, setSearch] = useState("");
  const [pageSize, setPageSize] = useState(10);
  const [page, setPage] = useState(1);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((r) =>
      columns.some((col) => {
        if (col.searchText) return col.searchText(r).toLowerCase().includes(q);
        const val = (r as Record<string, unknown>)[col.key];
        return val !== undefined && String(val).toLowerCase().includes(q);
      })
    );
  }, [rows, search, columns]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const startIdx = (safePage - 1) * pageSize;
  const pageRows = filtered.slice(startIdx, startIdx + pageSize);

  return (
    <div className="ucert-box">
      <div className="ucert-box-header">
        <span>{title}</span>
        {headerActions && <div>{headerActions}</div>}
      </div>
      <div className="ucert-box-body">
        <div className="ucert-table-controls">
          <div className="d-flex align-items-center gap-2">
            <span>Show</span>
            <select
              className="form-select form-select-sm"
              style={{ width: 84 }}
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
            >
              <option value={10}>10</option>
              <option value={25}>25</option>
              <option value={50}>50</option>
            </select>
            <span>entries</span>
          </div>

          <div className="d-flex align-items-center gap-2 flex-grow-1 justify-content-sm-end" style={{ minWidth: 0 }}>
            <span>Search:</span>
            <input
              type="text"
              className="form-control form-control-sm"
              style={{ width: "100%", maxWidth: 220 }}
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
            />
          </div>
        </div>

        <div className="table-responsive">
          <table className="ucert-data-table">
            <thead>
              <tr>
                {columns.map((c) => (
                  <th key={c.key}>{c.header}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {pageRows.length === 0 ? (
                <tr>
                  <td colSpan={columns.length} className="text-center text-muted py-3">
                    {emptyText}
                  </td>
                </tr>
              ) : (
                pageRows.map((row) => (
                  <tr key={rowKey(row)}>
                    {columns.map((c) => (
                      <td key={c.key}>{c.render(row)}</td>
                    ))}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="ucert-pagination">
          <div>
            Showing {filtered.length === 0 ? 0 : startIdx + 1} to{" "}
            {Math.min(startIdx + pageSize, filtered.length)} of {filtered.length} entries
          </div>
          <div className="ucert-page-btns">
            <button
              type="button"
              className="ucert-page-btn"
              disabled={safePage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              Previous
            </button>
            <button type="button" className="ucert-page-btn active">
              {safePage}
            </button>
            <button
              type="button"
              className="ucert-page-btn"
              disabled={safePage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              Next
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
