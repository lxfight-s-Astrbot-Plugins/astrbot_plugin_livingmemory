/**
 * Diagnostics Page 各 Tab 视图渲染器（Traces / Channels / External API / Usage）。
 */

import { esc } from "./utils.js";
import {
  formatNumber,
  formatTime,
  asArray,
  isPlainObject,
  formatOk,
  routeRows,
} from "./diagnostics-i18n.js";

export class DiagnosticsRenderBase {
  _empty(text) {
    return '<div class="empty-state"><i data-lucide="database" aria-hidden="true"></i><span>' +
      esc(text) + "</span></div>";
  }

  /* ----- traces ----- */

  _renderTraces() {
    const data = this.traces || {};
    const enabled = data.enabled !== false;
    let html = '<div class="diag-toolbar">';
    html += '<label class="diag-field"><span>' + esc(window.t("diag.limit")) + "</span>" +
      '<select class="input input-sm" data-diag-field="trace-limit">' +
      [10, 20, 50].map((value) => '<option value="' + value + '"' +
        (Number(this.traceLimit) === value ? " selected" : "") + ">" + value + "</option>").join("") +
      "</select></label>";
    html += '<label class="diag-field"><span>' + esc(window.t("diag.sessionOptional")) + "</span>" +
      '<input class="input input-sm" type="text" data-diag-field="trace-session" value="' +
      esc(this.traceSession) + '"></label>';
    html += '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="refresh">' +
      esc(window.t("diag.refresh")) + "</button>";
    html += '<span class="diag-status">' +
      esc(window.t(enabled ? "diag.recorderOn" : "diag.recorderOff")) +
      (data.total_records != null ? " · " + esc(window.t("diag.records", data.total_records)) : "") +
      (data.persist_enabled != null
        ? " · " + esc(window.t(data.persist_enabled ? "diag.persistOn" : "diag.persistOff"))
        : "") +
      "</span></div>";
    if (!enabled) return html + this._empty(window.t("diag.tracesDisabled"));
    const traces = asArray(data.traces);
    if (!traces.length) return html + this._empty(window.t("diag.tracesEmpty"));
    html += '<div class="diag-table-wrap"><table class="data-table diag-table"><thead><tr>' +
      ["diag.time", "diag.scope", "diag.cacheHit", "diag.routes", "diag.injected", "diag.duration"]
        .map((key) => "<th>" + esc(window.t(key)) + "</th>").join("") +
      "</tr></thead><tbody>";
    traces.forEach((trace, index) => {
      const id = trace.id != null ? trace.id : trace.trace_id != null ? trace.trace_id : index;
      const routeRowsList = routeRows(trace.routes);
      const routeSummary = routeRowsList.length
        ? routeRowsList.map((route) => route.name + ":" + route.candidates).join(" / ")
        : "--";
      const injectedCount =
        trace.injected_count != null
          ? trace.injected_count
          : typeof trace.injected === "number"
            ? trace.injected
            : asArray(trace.injected).length;
      const injectedChars = trace.injected_chars != null ? trace.injected_chars : "";
      const cache = trace.cache_hit != null ? trace.cache_hit : trace.cache && trace.cache.hit;
      html += '<tr class="diag-row" data-diag-row="trace" data-trace-id="' + esc(String(id)) + '">' +
        "<td>" + esc(formatTime(trace.ts ?? trace.created_at ?? trace.timestamp)) + "</td>" +
        "<td>" + esc(trace.scope || trace.umo || trace.session_id || "--") + "</td>" +
        "<td>" + esc(window.t(cache ? "diag.cacheYes" : "diag.cacheNo")) + "</td>" +
        '<td title="' + esc(routeSummary) + '">' + esc(routeSummary) + "</td>" +
        "<td>" + esc(String(injectedCount)) + (injectedChars !== "" ? " / " + esc(String(injectedChars)) + " chars" : "") + "</td>" +
        "<td>" + esc(String(trace.duration_ms ?? trace.elapsed_ms ?? "--")) + " ms</td></tr>";
    });
    html += "</tbody></table></div>";
    if (this.traceDetail) html += this._renderTraceDetail();
    html += this._renderLineageSearch();
    if (this.lineage) html += this._renderLineage();
    return html;
  }

  _renderTraceDetail() {
    const trace = this.traceDetail || {};
    let html = '<section class="diag-panel"><div class="diag-panel-head"><h3>' +
      esc(window.t("diag.detail")) + "</h3>" +
      '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="trace-close">' +
      esc(window.t("diag.close")) + "</button></div>";
    const rows = routeRows(trace.routes);
    html += "<h4>" + esc(window.t("diag.routes")) + "</h4>";
    if (rows.length) {
      html += '<table class="data-table diag-table"><thead><tr><th>' + esc(window.t("diag.route")) +
        "</th><th>" + esc(window.t("diag.candidates")) + "</th><th>" + esc(window.t("diag.ok")) +
        "</th><th>" + esc(window.t("diag.error")) + "</th><th>" + esc(window.t("diag.duration")) +
        "</th></tr></thead><tbody>" +
        rows.map((route) => "<tr><td>" + esc(route.name) + "</td><td>" + esc(String(route.candidates)) +
          "</td><td>" + formatOk(route.ok) + "</td><td>" + esc(String(route.error)) +
          "</td><td>" + esc(String(route.ms)) + " ms</td></tr>").join("") +
        "</tbody></table>";
    } else {
      html += this._empty(window.t("diag.empty"));
    }
    const filters = trace.filters || {};
    html += "<h4>" + esc(window.t("diag.filters")) + "</h4><div class=\"diag-chips\">";
    if (filters.min_importance != null) {
      html += '<span class="diag-chip">' + esc(window.t("diag.minImportance", filters.min_importance)) + "</span>";
    }
    if (filters.min_similarity != null) {
      html += '<span class="diag-chip">' + esc(window.t("diag.minSimilarity", filters.min_similarity)) + "</span>";
    }
    const rejected = filters.rejected || filters.rejected_reasons || {};
    Object.entries(rejected).forEach(([reason, count]) => {
      html += '<span class="diag-chip">' + esc(reason) + ": " + esc(String(count)) + "</span>";
    });
    html += "</div>";
    const candidates = asArray(trace.candidates || trace.top_candidates).slice(0, 10);
    html += "<h4>" + esc(window.t("diag.topCandidates", 10)) + "</h4>";
    if (candidates.length) {
      html += '<ul class="diag-list">' + candidates.map((candidate) => {
        const memoryId = candidate.memory_id ?? candidate.doc_id ?? candidate.id;
        const score = candidate.score ?? candidate.final_score ?? "--";
        return "<li>#" + esc(String(memoryId)) + ' <span class="diag-muted">' +
          esc(window.t("diag.score")) + " " + esc(String(score)) + "</span>" +
          (memoryId != null
            ? ' <button type="button" class="btn btn-ghost btn-sm" data-diag-action="lineage" data-memory-id="' +
              esc(String(memoryId)) + '">' + esc(window.t("diag.lineage")) + "</button>"
            : "") + "</li>";
      }).join("") + "</ul>";
    } else {
      html += this._empty(window.t("diag.empty"));
    }
    const injected = asArray(trace.injected);
    html += "<h4>" + esc(window.t("diag.injectedList")) + "</h4>";
    if (injected.length) {
      html += '<ul class="diag-list">' + injected.map((item) => {
        const memoryId = typeof item === "object" ? item.memory_id ?? item.doc_id ?? item.id : item;
        return "<li>#" + esc(String(memoryId)) +
          (typeof item === "object" && item.chars != null ? ' <span class="diag-muted">' + esc(String(item.chars)) + " chars</span>" : "") +
          ' <button type="button" class="btn btn-ghost btn-sm" data-diag-action="lineage" data-memory-id="' +
          esc(String(memoryId)) + '">' + esc(window.t("diag.lineage")) + "</button></li>";
      }).join("") + "</ul>";
    } else {
      html += this._empty(window.t("diag.empty"));
    }
    if (trace.agentic != null) {
      html += '<p class="diag-meta">' + esc(window.t("diag.agentic")) + ": " + esc(JSON.stringify(trace.agentic)) + "</p>";
    }
    const budget = trace.budget != null ? trace.budget : trace.budget_truncated;
    if (budget != null) {
      html += '<p class="diag-meta">' + esc(window.t("diag.budget")) + ": " +
        esc(typeof budget === "object" ? JSON.stringify(budget) : String(budget)) + "</p>";
    }
    const notes = Array.isArray(trace.notes) ? trace.notes.join("; ") : trace.notes;
    if (notes) {
      html += '<p class="diag-meta">' + esc(window.t("diag.notes")) + ": " + esc(String(notes)) + "</p>";
    }
    return html + "</section>";
  }

  _renderLineageSearch() {
    return '<div class="diag-lineage-search"><label class="diag-field"><span>' +
      esc(window.t("diag.memoryId")) + "</span>" +
      '<input class="input input-sm" type="text" id="diag-lineage-memory" data-diag-field="lineage-memory" value="' +
      esc(this.lineageMemoryId) + '" placeholder="' + esc(window.t("diag.memoryIdPh")) + '"></label>' +
      '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="lineage-search">' +
      esc(window.t("diag.lineageSearch")) + "</button></div>";
  }

  _renderLineage() {
    const lineage = this.lineage || {};
    const memory = lineage.memory || {};
    let html = '<section class="diag-panel"><div class="diag-panel-head"><h3>' +
      esc(window.t("diag.lineageTitle", lineage.memoryId || memory.id || "--")) + "</h3>" +
      '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="lineage-close">' +
      esc(window.t("diag.close")) + "</button></div>";
    html += "<h4>" + esc(window.t("diag.memoryInfo")) + "</h4><dl class=\"diag-dl\">" +
      "<dt>" + esc(window.t("diag.memoryId")) + "</dt><dd>" + esc(String(memory.id ?? lineage.memoryId ?? "--")) + "</dd>" +
      "<dt>" + esc(window.t("diag.summary")) + "</dt><dd>" + esc(String(memory.summary || memory.text || "--")) + "</dd>" +
      "<dt>" + esc(window.t("diag.importance")) + "</dt><dd>" + esc(String(memory.importance ?? "--")) + "</dd>" +
      "<dt>" + esc(window.t("diag.status")) + "</dt><dd>" + esc(String(memory.status ?? "--")) + "</dd>" +
      "<dt>" + esc(window.t("diag.createdAt")) + "</dt><dd>" + esc(formatTime(memory.created_at ?? memory.create_time)) + "</dd></dl>";
    const sourcesPayload = lineage.sources;
    const sources = Array.isArray(sourcesPayload)
      ? sourcesPayload
      : asArray(sourcesPayload && sourcesPayload.messages);
    const sourceWindow = isPlainObject(sourcesPayload)
      ? sourcesPayload.source_window || sourcesPayload.source_windows
      : null;
    html += "<h4>" + esc(window.t("diag.sources")) + "</h4>";
    if (sources.length) {
      html += '<ul class="diag-list">' + sources.map((source) => {
        const text = source.content || source.text || (source.sender_name ? source.sender_name + ": " : "") + (source.message || "");
        const windowText = source.timestamp ? formatTime(source.timestamp) : (source.window || "");
        return "<li>" + esc(String(text || "--")) +
          (windowText ? ' <span class="diag-muted">' + esc(window.t("diag.window")) + " " + esc(String(windowText)) + "</span>" : "") +
          "</li>";
      }).join("") + "</ul>";
    } else {
      html += this._empty(window.t("diag.empty"));
    }
    if (sourceWindow) {
      html += '<p class="diag-meta">' + esc(window.t("diag.window")) + ": " +
        esc(JSON.stringify(sourceWindow)) + "</p>";
    }
    const supersedesPayload = lineage.supersedes;
    const supersedeChain = isPlainObject(supersedesPayload)
      ? asArray(supersedesPayload.chain)
      : asArray(supersedesPayload);
    const supersededBy = isPlainObject(supersedesPayload) ? supersedesPayload.superseded_by : null;
    const supersedesOf = isPlainObject(supersedesPayload) ? asArray(supersedesPayload.of) : [];
    html += "<h4>" + esc(window.t("diag.supersedes")) + "</h4><p class=\"diag-meta\">" +
      esc(
        supersedeChain.length
          ? supersedeChain.map((item) => (typeof item === "object" ? item.id ?? item : item)).map(String).join(" -> ")
          : supersededBy != null
            ? String(supersededBy)
            : supersedesOf.map((item) => (typeof item === "object" ? item.id ?? JSON.stringify(item) : item)).map(String).join(", ") || "--"
      ) + "</p>";
    const linksPayload = lineage.links;
    let linksText = "--";
    if (Array.isArray(linksPayload)) {
      linksText = linksPayload.map(String).join(", ") || "--";
    } else if (isPlainObject(linksPayload)) {
      const parts = [];
      if (linksPayload.previous_id != null) parts.push("previous:" + linksPayload.previous_id);
      if (linksPayload.parent_memory_id != null) parts.push("parent:" + linksPayload.parent_memory_id);
      const related = asArray(linksPayload.related_ids);
      if (related.length) parts.push("related:" + related.join(", "));
      linksText = parts.join(" · ") || "--";
    }
    html += "<h4>" + esc(window.t("diag.links")) + "</h4><p class=\"diag-meta\">" +
      esc(linksText) + "</p>";
    const graph = lineage.graph || {};
    const nodes = Array.isArray(graph.nodes) ? graph.nodes : asArray(graph.node_ids);
    const edges = Array.isArray(graph.edges) ? graph.edges : asArray(graph.edge_ids);
    html += "<h4>" + esc(window.t("diag.graphSummary")) + "</h4><p class=\"diag-meta\">" +
      esc(window.t("diag.graphCounts",
        graph.node_count ?? nodes.length,
        graph.edge_count ?? edges.length)) + "</p>";
    if (nodes.length) {
      html += '<ul class="diag-list">' + nodes.slice(0, 8).map((node) =>
        "<li>" + esc(typeof node === "object" ? (node.label || node.id || JSON.stringify(node)) : String(node)) + "</li>"
      ).join("") + "</ul>";
    }
    const traces = asArray(lineage.traces);
    html += "<h4>" + esc(window.t("diag.traceHits")) + "</h4>";
    html += traces.length
      ? '<ul class="diag-list">' + traces.slice(0, 10).map((trace) => {
          const id = trace.id ?? trace.trace_id ?? trace;
          return "<li>#" + esc(String(id)) + " " +
            (trace.ts || trace.created_at ? esc(formatTime(trace.ts ?? trace.created_at)) : "") + "</li>";
        }).join("") + "</ul>"
      : this._empty(window.t("diag.empty"));
    html += "</section>";
    return html;
  }

  /* ----- channels ----- */

  _renderChannels() {
    if (this.activeChannel) return this._renderChannelMemories();
    const channels = asArray(this.channels && this.channels.channels);
    if (!channels.length) return this._empty(window.t("diag.channelsEmpty"));
    let html = '<div class="diag-table-wrap"><table class="data-table diag-table"><thead><tr>' +
      ["diag.scope", "diag.platform", "diag.channelId", "diag.memoryCount", "diag.latest"]
        .map((key) => "<th>" + esc(window.t(key)) + "</th>").join("") + "</tr></thead><tbody>";
    channels.forEach((channel, index) => {
      html += '<tr class="diag-row" data-diag-row="channel" data-channel-index="' + index + '">' +
        "<td>" + esc(channel.scope || "--") + "</td>" +
        "<td>" + esc(channel.platform || "--") + "</td>" +
        "<td>" + esc(channel.channel_id || "--") + "</td>" +
        "<td>" + esc(String(channel.memory_count ?? 0)) + "</td>" +
        "<td>" + esc(formatTime(channel.latest_create_time)) + "</td></tr>";
    });
    html += "</tbody></table></div>";
    return html;
  }

  _renderChannelMemories() {
    const channel = this.activeChannel || {};
    const label = channel.scope || channel.channel_id || "--";
    let html = '<div class="diag-panel-head"><h3>' + esc(window.t("diag.channelMemories", label)) + "</h3>" +
      '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="channel-back">' +
      esc(window.t("diag.back")) + "</button></div>";
    const data = this.channelMemories;
    if (!data || !data.items.length) return html + this._empty(window.t("diag.channelMemoriesEmpty"));
    html += '<div class="diag-table-wrap"><table class="data-table diag-table"><thead><tr>' +
      ["diag.memoryId", "diag.preview", "diag.importance", "diag.status", "diag.createdAt"]
        .map((key) => "<th>" + esc(window.t(key)) + "</th>").join("") + "</tr></thead><tbody>";
    data.items.forEach((item) => {
      const metadata = item.metadata || {};
      const preview = String(item.summary || item.text || item.content || "").slice(0, 120);
      const importance = Number(metadata.importance ?? item.importance ?? 0);
      html += "<tr><td>#" + esc(String(item.id ?? item.memory_id ?? "--")) + "</td><td>" +
        esc(preview) + "</td><td>" + esc((importance <= 1 ? importance * 10 : importance).toFixed(1)) +
        "</td><td>" + esc(metadata.status || item.status || "--") + "</td><td>" +
        esc(formatTime(metadata.create_time ?? item.created_at)) + "</td></tr>";
    });
    html += "</tbody></table></div>";
    if (data.items.length < data.total) {
      html += '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="channel-more">' +
        esc(window.t("diag.loadMore")) + "</button>";
    }
    return html;
  }

  /* ----- external API ----- */

  _renderExternal() {
    if (this.external.disabled) {
      const status = this.external.status || {};
      const listen = status.listen_host ? esc(status.listen_host + ":" + status.listen_port) : "";
      return '<section class="diag-panel"><div class="diag-panel-head"><h3>' +
        esc(window.t("diag.externalDisabled")) + "</h3></div>" +
        '<p class="diag-hint">' + esc(window.t("diag.externalDisabledHint")) + "</p>" +
        (listen ? '<p class="diag-hint">' + listen + "</p>" : "") + "</section>";
    }
    let html = "";
    if (this.token) {
      html += '<section class="diag-panel diag-token-panel"><div class="diag-panel-head"><h3>' +
        esc(window.t("diag.tokenTitle")) + "</h3></div>" +
        '<p class="diag-warning">' + esc(window.t("diag.tokenWarning")) + "</p>" +
        '<code class="diag-token">' + esc(this.token) + "</code>" +
        '<div class="diag-actions"><button type="button" class="btn btn-secondary btn-sm" data-diag-action="token-copy">' +
        esc(window.t("diag.tokenCopy")) + "</button>" +
        '<button type="button" class="btn btn-primary btn-sm" data-diag-action="token-dismiss">' +
        esc(window.t("diag.tokenClose")) + "</button></div></section>";
    }
    html += '<section class="diag-panel"><div class="diag-panel-head"><h3>' + esc(window.t("diag.keys")) +
      "</h3></div>";
    const keys = asArray(this.external.keys);
    const { mode } = this.keyForm;
    const organize = mode === "organize";
    const bound = mode === "background" || organize;
    const modes = [];
    if (this.external.status?.plugin_service) modes.push(
      ["plugin", "diag.currentMessage"], ["background", "diag.background"], ["organize", "diag.organize"]
    );
    if (this.external.status?.enabled) modes.push(["read", "diag.httpRead"], ["write", "diag.httpWrite"]);
    if (!keys.length) {
      html += this._empty(window.t("diag.noKeys"));
    } else {
      for (const key of keys) {
        const scopes = asArray(key.scopes);
        const origins = asArray(key.allowed_scopes);
        const personas = asArray(key.allowed_personas);
        const organizer = scopes.includes("plugin:organize");
        const permission = organizer ? "diag.organize" : scopes.includes("plugin:read")
          ? (origins.length ? "diag.background" : "diag.currentMessage")
          : (scopes.includes("write") ? "diag.httpWrite" : "diag.httpRead");
        const limits = [key.rate_limit_per_min];
        if (organizer || scopes.includes("write")) limits.push(key.write_limit_per_min);
        const grantScope = [...personas, ...origins].join(" · ");
        html += '<div class="diag-grant"><div><strong>' + esc(key.name) + '</strong>' +
          '<div class="diag-meta">' + esc(key.key_prefix) + '…</div></div>' +
          '<div>' + esc(window.t(permission)) + '<div class="diag-meta">' + esc(grantScope) + '</div></div>' +
          '<div class="diag-meta">' + esc(window.t("diag.rateLimit")) + ' ' + esc(limits.join("/")) +
          '<br>' + esc(window.t("diag.lastUsed")) + ' ' + esc(formatTime(key.last_used_at)) + '</div>' +
          (key.revoked_at ? '<span class="diag-muted">' + esc(window.t("diag.revoked")) + '</span>' :
            '<button type="button" class="btn btn-secondary btn-sm" data-diag-action="key-revoke" data-key-id="' +
            esc(String(key.id)) + '">' + esc(window.t("diag.revoke")) + '</button>') + '</div>';
      }
    }
    html += "</section>";
    html += '<section class="diag-panel"><div class="diag-panel-head"><h3>' + esc(window.t("diag.createTitle")) +
      "</h3></div>" +
      (organize ? '<p class="diag-hint">' + esc(window.t("diag.organizeHint")) + "</p>" : "") +
      '<div class="diag-form">' +
      '<label class="diag-field"><span>' + esc(window.t("diag.name")) + ' *</span>' +
      '<input class="input input-sm" id="diag-key-name" data-key-field="name" value="' + esc(this.keyForm.name) + '"></label>' +
      '<label class="diag-field"><span>' + esc(window.t("diag.mode")) + "</span>" +
      '<select class="input input-sm" id="diag-key-mode" data-key-field="mode">' +
      modes.map(([value, label]) => '<option value="' + value + '"' + (mode === value ? " selected" : "") + ">" + esc(window.t(label)) + "</option>").join("") + "</select></label>" +
      '<label class="diag-field"><span>' + esc(window.t(bound ? "diag.boundPersona" : "diag.personaWhitelist")) + "</span>" +
      '<input class="input input-sm" id="diag-key-personas" data-key-field="personas" value="' + esc(this.keyForm.personas) +
      '" placeholder="' + esc(bound ? "default" : window.t("diag.personasPh")) + '"></label>' +
      (mode === "plugin" ? "" :
      '<label class="diag-field"><span>' + esc(window.t(bound ? "diag.boundOrigin" : "diag.scopeWhitelist")) + "</span>" +
      '<input class="input input-sm" id="diag-key-scopes" data-key-field="scopes" value="' + esc(this.keyForm.scopes) +
      '" placeholder="' + esc(bound ? "qq:FriendMessage:12345" : window.t("diag.scopesPh")) + '"></label>') +
      '<label class="diag-field"><span>' + esc(window.t("diag.rateLimit")) + "</span>" +
      '<input class="input input-sm" type="number" min="0" id="diag-key-rate" data-key-field="rate" value="' + esc(this.keyForm.rate) + '"></label>' +
      (mode !== "write" && !organize ? "" : '<label class="diag-field"><span>' + esc(window.t("diag.writeLimit")) + "</span>" +
      '<input class="input input-sm" type="number" min="0" id="diag-key-write" data-key-field="write" value="' + esc(this.keyForm.write) + '"></label>') +
      '<button type="button" class="btn btn-primary btn-sm" data-diag-action="key-create"' +
      (this._creatingKey ? " disabled" : "") + ">" +
      esc(window.t(this._creatingKey ? "diag.creating" : organize ? "diag.allowOrganize" : "diag.create")) + "</button></div></section>";
    if (!this.external.status?.enabled) return html;
    html += '<section class="diag-panel"><div class="diag-panel-head"><h3>' + esc(window.t("diag.audit")) +
      "</h3><button type=\"button\" class=\"btn btn-secondary btn-sm\" data-diag-action=\"audit-refresh\">" +
      esc(window.t("diag.refresh")) + "</button></div>";
    const audit = asArray(this.external.audit);
    if (!audit.length) {
      html += this._empty(window.t("diag.auditEmpty"));
    } else {
      html += '<div class="diag-table-wrap"><table class="data-table diag-table"><thead><tr>' +
        ["diag.time", "diag.keyName", "diag.action", "diag.statusCode", "diag.latency", "diag.memoryId"]
          .map((key) => "<th>" + esc(window.t(key)) + "</th>").join("") + "</tr></thead><tbody>";
      audit.slice(0, 50).forEach((record) => {
        html += "<tr><td>" + esc(formatTime(record.ts)) + "</td><td>" +
          esc(record.key_name || record.key_id || "--") + "</td><td>" + esc(record.action || "--") +
          "</td><td>" + esc(String(record.status_code ?? "--")) + "</td><td>" +
          esc(String(record.latency_ms ?? "--")) + "</td><td>" + esc(String(record.memory_id ?? "--")) + "</td></tr>";
      });
      html += "</tbody></table></div>";
    }
    return html + "</section>";
  }

  /* ----- usage ----- */

  _renderUsage() {
    const usage = this.usage && this.usage.usage ? this.usage.usage : this.usage || {};
    const providers = usage.providers && typeof usage.providers === "object" ? usage.providers : {};
    const fallback = asArray(this.usage && this.usage.fallback_provider_ids);
    const timeout = this.usage ? this.usage.timeout_seconds : null;
    const cards = [
      ["diag.usageCalls", usage.calls],
      ["diag.usageInput", usage.input_tokens],
      ["diag.usageOutput", usage.output_tokens],
      ["diag.usageTotal", usage.total_tokens],
      ["diag.usageEstimated", usage.estimated_calls],
      ["diag.usageFallback", usage.fallback_calls],
    ];
    let html = '<div class="diag-cards">' + cards.map(([key, value]) =>
      '<div class="diag-card"><div class="diag-card-label">' + esc(window.t(key)) + "</div>" +
      '<div class="diag-card-value">' + esc(formatNumber(value)) + "</div></div>"
    ).join("") + "</div>";
    html += '<section class="diag-panel"><div class="diag-panel-head"><h3>' + esc(window.t("diag.usageProviders")) +
      "</h3></div>";
    const providerRows = Object.entries(providers).sort((a, b) => Number(b[1]) - Number(a[1]));
    if (!providerRows.length) {
      html += this._empty(window.t("diag.usageEmpty"));
    } else {
      html += '<table class="data-table diag-table"><thead><tr><th>' + esc(window.t("diag.provider")) +
        "</th><th>" + esc(window.t("diag.usageCalls")) + "</th></tr></thead><tbody>" +
        providerRows.map(([name, count]) => "<tr><td>" + esc(name) + "</td><td>" +
          esc(formatNumber(count)) + "</td></tr>").join("") + "</tbody></table>";
    }
    html += "</section>";
    html += '<section class="diag-panel"><div class="diag-panel-head"><h3>' + esc(window.t("diag.usageFallbackChain")) +
      "</h3></div><p class=\"diag-meta\">" +
      (fallback.length ? esc(fallback.join(" → ")) : esc(window.t("diag.usageNoFallback"))) + "</p>" +
      '<p class="diag-meta">' + esc(window.t("diag.usageTimeout")) + ": " +
      esc(timeout != null ? window.t("diag.seconds", timeout) : "--") + "</p></section>";
    return html;
  }
}
