import { useCallback, useEffect, useState } from "react";
import type { Bootstrap } from "../api/client";
import {
  addGraphEdge,
  addGraphNode,
  changeGraphEdge,
  deleteGraphEdge,
  deleteGraphNode,
  fetchGraphNode,
  fetchGraphPage,
  renameGraphNode,
  type GraphEdge,
  type GraphNodeDetail,
  type GraphPage,
} from "../api/client";
import { GraphView } from "../components/GraphView";
import { activeFacts, normalizeFacts, ORIGIN_LABELS, proposals } from "../state/memory";
import { useLanguage } from "../state/language";


export function MemoryScreen({ bootstrap }: { bootstrap: Bootstrap & { demo?: { deployment_mode?: string } } }) {
  const canEdit = bootstrap.demo?.deployment_mode === "private";
  const { t } = useLanguage();
  const facts = normalizeFacts(bootstrap.profile ?? []);
  const waiting = proposals(facts);
  const active = activeFacts(facts);

  const [page, setPage] = useState<GraphPage | null>(null);
  const [graphError, setGraphError] = useState("");
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [detail, setDetail] = useState<GraphNodeDetail | null>(null);
  const [detailError, setDetailError] = useState("");
  const [editError, setEditError] = useState("");
  const [editNote, setEditNote] = useState("");
  const [newNodeName, setNewNodeName] = useState("");
  const [newNodeKind, setNewNodeKind] = useState("");
  const [renameTo, setRenameTo] = useState("");
  const [edgeSubject, setEdgeSubject] = useState("");
  const [edgeRelation, setEdgeRelation] = useState("");
  const [edgeObject, setEdgeObject] = useState("");

  const refreshPage = useCallback(async () => {
    try {
      setPage(await fetchGraphPage({ limit: 50 }));
      setGraphError("");
    } catch (error) {
      setGraphError(t("ui.memory.load_failed2", "Gagal memuat. Coba lagi."));
    }
  }, []);

  useEffect(() => {
    void refreshPage();
  }, [refreshPage]);

  const selectNode = useCallback(async (name: string) => {
    setSelectedName(name);
    setRenameTo(name);
    try {
      setDetail(await fetchGraphNode(name));
      setDetailError("");
    } catch (error) {
      setDetail(null);
      setDetailError(t("ui.memory.load_failed2", "Gagal memuat. Coba lagi."));
    }
  }, []);

  const afterEdit = useCallback(
    async (note: string) => {
      setEditNote(note);
      setEditError("");
      await refreshPage();
      if (selectedName) await selectNode(selectedName);
    },
    [refreshPage, selectNode, selectedName],
  );

  const runEdit = useCallback(
    async (work: () => Promise<unknown>, note: string) => {
      try {
        await work();
        await afterEdit(note);
      } catch (error) {
        setEditError(t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."));
        setEditNote("");
      }
    },
    [afterEdit],
  );

  const correctFact = (edge: GraphEdge, newObject: string) =>
    runEdit(
      () =>
        changeGraphEdge({
          subject: edge.subject,
          relation: edge.relation,
          object: edge.object,
          new_object: newObject,
          operation: "correct_fact",
        }),
      t("ui.memory.saved_change", "Tersimpan."),
    );

  return (
    <div>
      <h1>{t("ui.nav.memory2", "Memori")}</h1>
      <h2>{t("ui.memory.profile", "Profil")}</h2>
      {active.length === 0 ? (
        <p className="muted">{t("ui.memory.empty_profile", "Belum ada fakta profil. Puspa belajar dari percakapanmu.")}</p>
      ) : (
        active.map((f, i) => (
          <div key={`${f.key}-${i}`} className="card">
            <strong>{f.key}</strong>
            {f.value ? <span>: {f.value}</span> : null}
            <p className="muted">
              {t(`ui.memory.origin_${f.origin === "user_stated" ? "user" : f.origin === "user_confirmed" ? "confirmed" : f.origin}`, ORIGIN_LABELS[f.origin])}
              {f.status !== "unknown" ? ` · ${f.status}` : ""}
            </p>
          </div>
        ))
      )}

      <h2>{t("ui.memory.proposals", "Usulan")}</h2>
<p className="muted">{t("ui.memory.proposals_note", "Usulan Puspa menunggu izinmu.")}</p>
      {waiting.length === 0 ? (
        <p className="muted">{t("ui.memory.no_proposals", "Tidak ada Usulan menunggu.")}</p>
      ) : (
        waiting.map((f, i) => (
          <div key={`${f.key}-${i}`} className="card">
            <strong>{f.key}</strong>
            {f.value ? <span>: {f.value}</span> : null}
            <p className="muted">{t("ui.memory.inferred", "Disimpulkan — menunggu konfirmasi.")}</p>
          </div>
        ))
      )}

      <details className="card">
        <summary><strong>{t("ui.memory.graph_more", "Peta ingatan (lanjutan)")}</strong></summary>
      <h2>{t("ui.memory.graph", "Peta pengetahuan")}</h2>
<p className="muted">{t("ui.memory.graph_note", "Yang Puspa ingat.")}</p>
      {graphError ? <p role="alert">{graphError}</p> : null}
      {editError ? <p role="alert">{editError}</p> : null}
      {editNote ? <p>{editNote}</p> : null}
      {page ? (
        <>
          <p className="muted">
            {t("ui.memory.counts", "{nodes} hal, {edges} hubungan", { nodes: page.total_nodes, edges: page.total_edges })}
            {page.total_nodes > page.nodes.length
              ? ` — ${t("ui.memory.showing_first", "menampilkan {count} pertama", { count: page.nodes.length })}`
              : ""}
          </p>
          <GraphView
            nodes={page.nodes}
            edges={page.edges}
            selectedName={selectedName}
            onSelect={(name) => void selectNode(name)}
          />
        </>
      ) : (
        <p className="muted">{t("ui.memory.loading_graph", "Memuat graf…")}</p>
      )}

      {detailError ? <p role="alert">{detailError}</p> : null}
      {detail ? (
        <div className="card">
          <h3>{detail.name}</h3>
          <p className="muted">
            {detail.kind ? `${t("ui.memory.kind", "Jenis: {kind}", { kind: detail.kind })} · ` : ""}
            {t("ui.memory.fact_count", "{count} fakta", { count: detail.fact_count })}
            {detail.is_code_node ? ` · ${t("ui.memory.read_only", "hanya bisa dibaca")}` : ""}
          </p>
          <h4>{t("ui.memory.facts", "Fakta")}</h4>
          {detail.facts.length === 0 ? (
            <p className="muted">{t("ui.memory.empty_node", "Belum ada fakta untuk simpul ini.")}</p>
          ) : (
            <ul>
              {detail.facts.map((fact) => (
                <li key={`${fact.subject}|${fact.relation}|${fact.object}`}>
                  {fact.subject} — {fact.relation} — {fact.object}
                  {canEdit && !detail.is_code_node ? (
                    <>
                      {" "}
                      <label>
                        {t("ui.memory.correct_to", "Ubah jadi")}{" "}
                        <input
                          type="text"
                          defaultValue={fact.object}
                          aria-label={t("ui.memory.correct_label", "Ubah {subject} {relation} {object}", { subject: fact.subject, relation: fact.relation, object: fact.object })}
                          onKeyDown={(event) => {
                            if (event.key !== "Enter") return;
                            const value = (
                              event.target as HTMLInputElement
                            ).value.trim();
                            if (value && value !== fact.object) void correctFact(fact, value);
                          }}
                        />
                      </label>{" "}
                      <button
                        type="button"
                        onClick={() =>
                          void runEdit(
                            () =>
                              deleteGraphEdge({
                                subject: fact.subject,
                                relation: fact.relation,
                                object: fact.object,
                              }),
                            t("ui.memory.saved_change", "Tersimpan."),
                          )
                        }
                      >
                        {t("ui.memory.delete_link", "Hapus hubungan")}
                      </button>
                    </>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <h4>{t("ui.memory.sources", "Sumber")}</h4>
          {detail.provenance.length === 0 ? (
            <p className="muted">{t("ui.memory.no_sources", "Tidak ada sumber tercatat.")}</p>
          ) : (
            <ul>
              {detail.provenance.map((source) => (
                <li key={source.passage_id}>
                  <code>{source.passage_id}</code>: {source.text}
                </li>
              ))}
            </ul>
          )}
          {canEdit && !detail.is_code_node ? (
            <>
              <h4>{t("ui.memory.rename_node", "Ubah nama simpul")}</h4>
              <label>
                {t("ui.memory.new_name", "Nama baru")}{" "}
                <input
                  type="text"
                  value={renameTo}
                  onChange={(event) => setRenameTo(event.target.value)}
                />
              </label>{" "}
              <button
                type="button"
                onClick={() =>
                  void runEdit(
                    () => renameGraphNode(detail.name, renameTo.trim()),
                    t("ui.memory.saved_change", "Tersimpan."),
                  )
                }
              >
                {t("ui.memory.rename", "Ubah nama")}
              </button>{" "}
              <button
                type="button"
                onClick={() =>
                  void runEdit(
                    () => deleteGraphNode(detail.name),
                    t("ui.memory.saved_change", "Tersimpan."),
                  )
                }
              >
                {t("ui.memory.delete_item", "Hapus ini")}
              </button>
            </>
          ) : null}
        </div>
      ) : null}

      {canEdit ? (<>
      <h3>{t("ui.memory.add_node", "Tambah simpul")}</h3>
      <label>
        {t("ui.memory.name", "Nama")}{" "}
        <input
          type="text"
          value={newNodeName}
          onChange={(event) => setNewNodeName(event.target.value)}
        />
      </label>{" "}
      <label>
        {t("ui.memory.kind_label", "Jenis")}{" "}
        <input
          type="text"
          value={newNodeKind}
          onChange={(event) => setNewNodeKind(event.target.value)}
        />
      </label>{" "}
      <button
        type="button"
        onClick={() =>
          void runEdit(
            () =>
              addGraphNode({
                name: newNodeName.trim(),
                kind: newNodeKind.trim() || null,
              }),
            t("ui.memory.saved_change", "Tersimpan."),
          )
        }
      >{t("ui.memory.add_node", "Tambah simpul")}</button>

      <h3>{t("ui.memory.add_edge", "Tambah sisi")}</h3>
      <label>
        {t("ui.memory.subject", "Dari")}{" "}
        <input
          type="text"
          value={edgeSubject}
          onChange={(event) => setEdgeSubject(event.target.value)}
        />
      </label>{" "}
      <label>
        {t("ui.memory.relation", "Hubungan")}{" "}
        <input
          type="text"
          value={edgeRelation}
          onChange={(event) => setEdgeRelation(event.target.value)}
        />
      </label>{" "}
      <label>
        {t("ui.memory.object", "Ke")}{" "}
        <input
          type="text"
          value={edgeObject}
          onChange={(event) => setEdgeObject(event.target.value)}
        />
      </label>{" "}
      <button
        type="button"
        onClick={() =>
          void runEdit(
            () =>
              addGraphEdge({
                subject: edgeSubject.trim(),
                relation: edgeRelation.trim(),
                object: edgeObject.trim(),
              }),
            t("ui.memory.saved_change", "Tersimpan."),
          )
        }
      >{t("ui.memory.add_edge", "Tambah sisi")}</button>
      </>) : null}
      </details>

      <h2>{t("ui.memory.export_delete", "Ekspor dan hapus")}</h2>
<p className="muted">{t("ui.memory.export_note", "Unduh dan hapus data: belum tersedia di sini.")}</p>
    </div>
  );
}
