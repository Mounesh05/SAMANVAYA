import React from 'react';

const isEmptyCell = (value) => value === null || value === undefined || value === false || value === '';
// Short values (IDs, names like DEMO-MOUNESH, dates, timestamps) stay on one line.
const isToken = (value) => typeof value === 'string' && (value.length <= 19 || (value.length <= 32 && !/\s/.test(value)));

export function Table({
  columns = [], // [ { key, header, render, width, align } ]
  data = [],
  keyExtractor = (item, idx) => item.id || item.employee_id || item.run_id || idx,
  onRowClick = null,
  emptyMessage = 'No records available',
  className = '',
}) {
  const rows = data.map((item, idx) => columns.map((col) => (col.render ? col.render(item, idx) : item[col.key])));
  // A column whose every cell is empty for this viewer (e.g. Actions without permission) is not shown.
  const visible = columns
    .map((col, i) => ({ col, i }))
    .filter(({ i }) => rows.length === 0 || rows.some((cells) => !isEmptyCell(cells[i])));

  return (
    <div className={`table-container ${className}`}>
      <table className="work-table">
        <thead>
          <tr>
            {visible.map(({ col }) => (
              <th
                key={col.key || col.header}
                scope="col"
                style={{ width: col.width, textAlign: col.align }}
              >
                {col.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.length === 0 ? (
            <tr>
              <td
                colSpan={visible.length}
                className="work-table-empty"
              >
                {emptyMessage}
              </td>
            </tr>
          ) : (
            data.map((item, idx) => {
              const rowKey = keyExtractor(item, idx);
              return (
                <tr
                  key={rowKey}
                  className={onRowClick ? 'work-table-interactive' : undefined}
                  tabIndex={onRowClick ? 0 : undefined}
                  onClick={onRowClick ? () => onRowClick(item) : undefined}
                  onKeyDown={onRowClick ? (event) => {
                    if (event.target !== event.currentTarget || !['Enter', ' '].includes(event.key)) return;
                    event.preventDefault();
                    onRowClick(item);
                  } : undefined}
                >
                  {visible.map(({ col, i }) => (
                    <td
                      key={col.key || col.header}
                      className={isToken(rows[idx][i]) ? 'work-table-token' : undefined}
                      style={{ textAlign: col.align }}
                    >
                      {rows[idx][i]}
                    </td>
                  ))}
                </tr>
              );
            })
          )}
        </tbody>
      </table>
    </div>
  );
}
