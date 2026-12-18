/**
 * ChatWidget (P-14): the four interactive widgets that render
 * inside a chat message — calculator, form, comparison,
 * and diagram. The widget payload is declarative
 * JSON (see `puspa/pwa/chat_widgets.py`): the component only
 * renders what the payload describes, and holds the widget's
 * state (input values, the picked diagram node, the sort
 * column) locally.
 *
 * - Calculator: number/slider inputs plus a formula; the
 *   result updates live, evaluated by the safe evaluator in
 *   `state/chatWidgets.ts` (the server's
 *   `/api/chat/widgets/compute` is the authoritative check).
 * - Form: fields the user fills in; submitting validates the
 *   answers server-side and posts them as a chat message.
 * - Comparison: rows against named columns; numeric columns
 *   sort, and the cheapest row in each numeric column is
 *   highlighted.
 * - Diagram: an acyclic flow; tapping a node shows its detail.
 */
import { useState } from "react";
import {
  submitWidgetForm,
  type ChatMessage,
  type ChatWidget,
} from "../api/client";
import { evaluateFormula, formatWidgetValue } from "../state/chatWidgets";
import { translate as t, useLanguage } from "../state/language";

export interface ChatWidgetProps {
  widget: ChatWidget;
  onNewMessage?: (message: ChatMessage) => void;
}

function CalculatorWidgetView({
  widget,
}: {
  widget: Extract<ChatWidget, { kind: "calculator" }>;
}) {
  const [values, setValues] = useState<Record<string, number>>(() =>
    Object.fromEntries(widget.inputs.map((input) => [input.id, input.value])),
  );
  let result: number | null = null;
  let error: string | null = null;
  try {
    result = evaluateFormula(widget.formula, values);
  } catch (err) {
    error = err instanceof Error ? err.message : t("ui.widget.formula_error", "Rumus tidak bisa dihitung.");
  }

  return (
    <article className="card chat-card chat-widget-calculator" data-testid="chat-widget-calculator">
      <strong>{widget.title}</strong>
      {widget.inputs.map((input) => (
        <label key={input.id}>
          {input.label}
          {input.input_kind === "slider" ? (
            <span>
              <input
                type="range"
                aria-label={input.label}
                min={input.min}
                max={input.max}
                step={input.step}
                value={values[input.id]}
                onChange={(e) =>
                  setValues((prev) => ({ ...prev, [input.id]: Number(e.target.value) }))
                }
              />{" "}
              {values[input.id]}
            </span>
          ) : (
            <input
              type="number"
              aria-label={input.label}
              min={input.min}
              max={input.max}
              step={input.step}
              value={values[input.id]}
              onChange={(e) =>
                setValues((prev) => ({ ...prev, [input.id]: Number(e.target.value) }))
              }
            />
          )}
        </label>
      ))}
      <p>
        {widget.result_label}:{" "}
        <strong>
          {result === null ? "—" : formatWidgetValue(result, widget.value_format)}
        </strong>
      </p>
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : null}
    </article>
  );
}

type FormAnswers = Record<string, string | number | boolean | null>;

function FormWidgetView({
  widget,
  onNewMessage,
}: {
  widget: Extract<ChatWidget, { kind: "form" }>;
  onNewMessage?: (message: ChatMessage) => void;
}) {
  const [answers, setAnswers] = useState<FormAnswers>(() =>
    Object.fromEntries(widget.fields.map((field) => [field.id, null])),
  );
  const [submitted, setSubmitted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function setAnswer(id: string, value: string | number | boolean | null) {
    setAnswers((prev) => ({ ...prev, [id]: value }));
  }

  async function onSubmit() {
    if (busy || submitted) return;
    setBusy(true);
    setError(null);
    try {
      const message = await submitWidgetForm(widget, answers);
      setSubmitted(true);
      onNewMessage?.(message);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("ui.widget.form_error", "Gagal mengirim formulir."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card chat-card chat-widget-form" data-testid="chat-widget-form">
      <strong>{widget.title}</strong>
      {widget.fields.map((field) => {
        const answer = answers[field.id];
        return (
          <label key={field.id}>
            {field.label}
            {field.required ? " *" : ""}
            {field.field_kind === "text" ? (
              <input
                type="text"
                aria-label={field.label}
                placeholder={field.placeholder}
                value={typeof answer === "string" ? answer : ""}
                disabled={submitted}
                onChange={(e) => setAnswer(field.id, e.target.value)}
              />
            ) : null}
            {field.field_kind === "number" ? (
              <input
                type="number"
                aria-label={field.label}
                placeholder={field.placeholder}
                value={typeof answer === "number" ? answer : ""}
                disabled={submitted}
                onChange={(e) =>
                  setAnswer(field.id, e.target.value === "" ? null : Number(e.target.value))
                }
              />
            ) : null}
            {field.field_kind === "select" ? (
              <select
                aria-label={field.label}
                value={typeof answer === "string" ? answer : ""}
                disabled={submitted}
                onChange={(e) => setAnswer(field.id, e.target.value || null)}
              >
                <option value="">{t("ui.widget.choose", "Pilih…")}</option>
                {field.options?.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : null}
            {field.field_kind === "checkbox" ? (
              <input
                type="checkbox"
                aria-label={field.label}
                checked={answer === true}
                disabled={submitted}
                onChange={(e) => setAnswer(field.id, e.target.checked)}
              />
            ) : null}
          </label>
        );
      })}
      <div className="approval-actions">
        <button type="button" disabled={busy || submitted} onClick={() => void onSubmit()}>
          {submitted ? "Terkirim" : busy ? "Mengirim…" : widget.submit_label}
        </button>
      </div>
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : null}
    </article>
  );
}

function formatCellValue(value: unknown): string {
  if (typeof value === "number") return value.toLocaleString("id-ID");
  return String(value);
}

function ComparisonWidgetView({
  widget,
}: {
  widget: Extract<ChatWidget, { kind: "comparison" }>;
}) {
  const [sortColumn, setSortColumn] = useState<string | null>(null);
  const [sortAsc, setSortAsc] = useState(true);

  const cheapestByColumn = new Map<string, string>();
  for (const column of widget.columns) {
    if (!column.numeric) continue;
    let best: string | null = null;
    let bestValue = Number.POSITIVE_INFINITY;
    for (const row of widget.rows) {
      const value = row.values[column.id];
      if (typeof value === "number" && value < bestValue) {
        bestValue = value;
        best = row.id;
      }
    }
    if (best !== null) cheapestByColumn.set(column.id, best);
  }

  const rows = [...widget.rows];
  if (sortColumn !== null) {
    rows.sort((a, b) => {
      const av = a.values[sortColumn];
      const bv = b.values[sortColumn];
      if (typeof av === "number" && typeof bv === "number") {
        return sortAsc ? av - bv : bv - av;
      }
      return sortAsc
        ? String(av).localeCompare(String(bv))
        : String(bv).localeCompare(String(av));
    });
  }

  function onSort(columnId: string) {
    if (sortColumn === columnId) {
      setSortAsc((prev) => !prev);
    } else {
      setSortColumn(columnId);
      setSortAsc(true);
    }
  }

  return (
    <article
      className="card chat-card chat-widget-comparison"
      data-testid="chat-widget-comparison"
    >
      <strong>{widget.title}</strong>
      <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th />
            {widget.columns.map((column) => (
              <th key={column.id}>
                {column.numeric ? (
                  <button type="button" onClick={() => onSort(column.id)}>
                    {column.label}
                    {sortColumn === column.id ? (sortAsc ? " ↑" : " ↓") : ""}
                  </button>
                ) : (
                  column.label
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <th scope="row">{row.label}</th>
              {widget.columns.map((column) => (
                <td key={column.id}>
                  {formatCellValue(row.values[column.id])}
                  {cheapestByColumn.get(column.id) === row.id ? " ★ Termurah" : ""}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </article>
  );
}

function DiagramWidgetView({
  widget,
}: {
  widget: Extract<ChatWidget, { kind: "diagram" }>;
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = widget.nodes.find((node) => node.id === selectedId) ?? null;
  const outgoing = new Map<string, string[]>();
  for (const edge of widget.edges) {
    outgoing.set(edge.from, [...(outgoing.get(edge.from) ?? []), edge.to]);
  }
  const labelById = new Map(widget.nodes.map((node) => [node.id, node.label]));

  return (
    <article className="card chat-card chat-widget-diagram" data-testid="chat-widget-diagram">
      <strong>{widget.title}</strong>
      <div className="diagram-flow">
        {widget.nodes.map((node, nodeIndex) => (
          <span key={node.id} className="md-diagram-step">
            {nodeIndex > 0 ? (
              <span className="md-diagram-arrow" aria-hidden="true">↓</span>
            ) : null}
            <button
              type="button"
              className="diagram-node"
              aria-pressed={selectedId === node.id}
              onClick={() => setSelectedId(node.id)}
            >
              {node.label}
            </button>
            {(outgoing.get(node.id) ?? []).length > 1 ? (
              <span className="muted">
                ke {(outgoing.get(node.id) ?? []).map((id) => labelById.get(id)).join(", ")}
              </span>
            ) : null}
          </span>
        ))}
      </div>
      {selected ? (
        <p data-testid="diagram-detail">
          <strong>{selected.label}:</strong> {selected.detail ?? t("ui.widget.no_detail", "Tidak ada detail.")}
        </p>
      ) : (
        <p className="muted">{t("ui.widget.tap_step", "Ketuk satu langkah untuk melihat detailnya.")}</p>
      )}
    </article>
  );
}

export function ChatWidget({ widget, onNewMessage }: ChatWidgetProps) {
  useLanguage();
  switch (widget.kind) {
    case "calculator":
      return <CalculatorWidgetView widget={widget} />;
    case "form":
      return <FormWidgetView widget={widget} onNewMessage={onNewMessage} />;
    case "comparison":
      return <ComparisonWidgetView widget={widget} />;
    case "diagram":
      return <DiagramWidgetView widget={widget} />;
    default:
      return null;
  }
}
