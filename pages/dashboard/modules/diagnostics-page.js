/**
 * Diagnostics Page - 召回追踪 / 频道记忆 / 外部 API / LLM 用量。
 *
 * 页面为懒加载 chunk：首次进入才 import 并注入 diagnostics.css；所有文案
 * 在本模块内注册（window.lmRegisterMessages），不增加首屏 base bundle。
 */

import { esc, showToast, confirmAction } from "./utils.js";
import {
  registerDiagnosticsMessages,
  ensureDiagnosticsStyles,
  asArray,
  isPlainObject,
} from "./diagnostics-i18n.js";
import { DiagnosticsRenderBase } from "./diagnostics-renderers.js";

export class DiagnosticsPage extends DiagnosticsRenderBase {
  constructor(state, apiClient) {
    super();
    this.state = state;
    this.api = apiClient;
    this.activeTab = "traces";
    this.loaded = { traces: false, channels: false, external: false, usage: false };
    this.loading = false;
    this.error = "";
    this.feedback = "";

    this.traceLimit = 20;
    this.traceSession = "";
    this.traces = null;
    this.activeTraceId = null;
    this.traceDetail = null;
    this.lineage = null;
    this.lineageMemoryId = "";

    this.channels = null;
    this.activeChannel = null;
    this.channelMemories = null;

    this.external = { keys: [], audit: [], disabled: false, status: null };
    this.token = null;
    this.keyForm = { name: "", mode: "read", personas: "", scopes: "", rate: "60", write: "0" };
    this._creatingKey = false;

    this.usage = null;
    this._bound = false;
  }

  /* ================= lifecycle ================= */

  init() {
    if (this._bound) return;
    registerDiagnosticsMessages();
    ensureDiagnosticsStyles();
    const root = this._element("page-diagnostics");
    if (root && typeof root.addEventListener === "function") {
      root.addEventListener("click", (event) => this._onClick(event));
      root.addEventListener("input", (event) => this._onInput(event));
      root.addEventListener("change", (event) => this._onChange(event));
      root.addEventListener("keydown", (event) => this._onKeydown(event));
    }
    this._bound = true;
  }

  async fetch() {
    this.init();
    await this.loadTab(this.activeTab, true);
  }

  async loadTab(tab, force = false) {
    this.activeTab = tab;
    this.render();
    if (this.loaded[tab] && !force) return;
    this.loading = true;
    this.error = "";
    this.render();
    try {
      if (tab === "traces") await this.fetchTraces();
      else if (tab === "channels") await this.fetchChannels();
      else if (tab === "external") await this.fetchExternal();
      else if (tab === "usage") await this.fetchUsage();
      this.loaded[tab] = true;
    } catch (error) {
      this.error = error.message || window.t("diag.loadFailed");
    } finally {
      this.loading = false;
      this.render();
    }
  }

  async activateTab(tab) {
    if (!["traces", "channels", "external", "usage"].includes(tab)) return;
    this.activeTab = tab;
    this.error = "";
    this.render();
    if (!this.loaded[tab]) await this.loadTab(tab);
  }

  async refreshActive() {
    this.loaded[this.activeTab] = false;
    await this.loadTab(this.activeTab, true);
    if (this.activeTab === "traces" && this.activeTraceId != null) {
      await this.openTrace(this.activeTraceId);
    }
  }

  /* ================= traces ================= */

  async fetchTraces() {
    const params = { limit: this.traceLimit };
    if (this.traceSession) params.session_id = this.traceSession;
    const data = await this.api.get("traces", params);
    this.traces = data || {};
  }

  async openTrace(traceId) {
    try {
      const data = await this.api.get(`traces/${traceId}`);
      this.activeTraceId = traceId;
      this.traceDetail = data && data.trace ? data.trace : data;
      this.lineage = null;
      this.render();
    } catch (error) {
      this.feedback = error.message || window.t("diag.loadFailed");
      this.render();
    }
  }

  closeTrace() {
    this.activeTraceId = null;
    this.traceDetail = null;
    this.lineage = null;
    this.render();
  }

  async loadLineage(memoryId) {
    const id = String(memoryId == null ? "" : memoryId).trim();
    if (!id) return;
    this.lineageMemoryId = id;
    try {
      const data = await this.api.get(`memories/${id}/lineage`);
      this.lineage = { memoryId: id, ...(data || {}) };
      this.render();
    } catch (error) {
      this.feedback = error.message || window.t("diag.loadFailed");
      this.render();
    }
  }

  closeLineage() {
    this.lineage = null;
    this.render();
  }

  /* ================= channels ================= */

  async fetchChannels() {
    const data = await this.api.get("channels");
    this.channels = data || {};
  }

  async openChannel(channel) {
    this.activeChannel = channel || {};
    this.channelMemories = null;
    this.render();
    await this.loadChannelMemories(1);
  }

  async loadChannelMemories(pageToLoad) {
    if (!this.activeChannel) return;
    const scope = this.activeChannel.scope || this.activeChannel.channel_id || "";
    const data = await this.api.get("memories", {
      session_id: scope,
      page: pageToLoad,
      page_size: 20,
      status: "all",
    });
    const items = asArray(data && data.items);
    if (pageToLoad === 1 || !this.channelMemories) {
      this.channelMemories = { items, total: data ? data.total : 0, page: 1 };
    } else {
      this.channelMemories = {
        items: this.channelMemories.items.concat(items),
        total: data ? data.total : this.channelMemories.total,
        page: pageToLoad,
      };
    }
    this.render();
  }

  backToChannels() {
    this.activeChannel = null;
    this.channelMemories = null;
    this.render();
  }

  /* ================= external API ================= */

  async fetchExternal() {
    const status = await this.api.get("external/status");
    if (!status || (status.enabled === false && !status.plugin_service)) {
      this.external = { keys: [], audit: [], disabled: true, status: status || null };
      this.loaded.external = true;
      return;
    }
    if (!status.enabled && !["plugin", "background", "organize"].includes(this.keyForm.mode)) this.keyForm.mode = "plugin";
    const [keysData, auditData] = await Promise.all([
      this.api.get("external/keys"),
      status.enabled ? this.api.get("external/audit", { limit: 50 }) : null,
    ]);
    this.external = {
      keys: asArray(keysData && keysData.keys),
      audit: asArray(auditData && auditData.records),
      disabled: false,
      status,
    };
    this.loaded.external = true;
  }

  async createKey(values = null) {
    if (this._creatingKey) return null;
    const form = values || this._readKeyForm();
    if (!form || !String(form.name || "").trim()) {
      this.feedback = window.t("diag.createFailed");
      this.render();
      return null;
    }
    const personas = this._splitList(form.personas);
    const scopes = this._splitList(form.scopes);
    if (form.mode === "organize" && (
      personas.length !== 1 || personas[0].includes("*") ||
      scopes.length !== 1 || !/^[^:*]+:FriendMessage:[^:*]+$/.test(scopes[0])
    )) {
      this.feedback = window.t("diag.organizeRequired");
      this.render();
      return null;
    }
    if (form.mode === "background" && (personas.length !== 1 || scopes.length !== 1)) {
      this.feedback = window.t("diag.originRequired");
      this.render();
      return null;
    }
    this.feedback = "";
    this._creatingKey = true;
    this.render();
    try {
      const body = {
        name: String(form.name).trim(),
        mode: form.mode || "read",
      };
      if (form.mode === "organize") body.scopes = ["plugin:organize"];
      if (personas.length) body.allowed_personas = personas;
      if (scopes.length) body.allowed_scopes = scopes;
      const rate = Number(form.rate);
      if (Number.isFinite(rate) && rate > 0) body.rate_limit_per_min = Math.round(rate);
      const write = Number(form.write);
      if (Number.isFinite(write) && write > 0) body.write_limit_per_min = Math.round(write);
      const data = await this.api.post("external/keys", body);
      this.token = (data && (data.token || data.key)) || "";
      this.keyForm = { name: "", mode: "read", personas: "", scopes: "", rate: "60", write: "0" };
      this._creatingKey = false;
      await this.fetchExternal();
      this.render();
      return this.token;
    } catch (error) {
      this.feedback = error.message || window.t("diag.createFailed");
      this._creatingKey = false;
      this.render();
      return null;
    }
  }

  dismissToken() {
    this.token = null;
    this.render();
  }

  async copyToken() {
    if (!this.token) return;
    try {
      await navigator.clipboard.writeText(this.token);
      this.feedback = window.t("diag.tokenCopied");
    } catch (_error) {
      this.feedback = window.t("diag.copyManually");
    }
    this.render();
  }

  async _confirmRevoke(key) {
    return confirmAction({
      title: window.t("diag.revokeTitle"),
      message: window.t("diag.revokeMessage", key.name || key.id),
      confirmLabel: window.t("diag.revoke"),
      destructive: true,
    });
  }

  async revokeKey(key) {
    const target = typeof key === "object" ? key : { id: key };
    if (!(await this._confirmRevoke(target))) return;
    try {
      /* 宿主插件 iframe bridge 只有 GET/POST，吊销走静态路由 POST 别名。 */
      await this.api.post("external/keys/revoke", { id: target.id });
      this.feedback = window.t("diag.revokedDone");
      await this.fetchExternal();
    } catch (error) {
      this.feedback = error.message || window.t("diag.revokeFailed");
    }
    this.render();
  }

  async refreshAudit() {
    const data = await this.api.get("external/audit", { limit: 50 });
    this.external = { ...this.external, audit: asArray(data && data.records) };
    this.render();
  }

  /* ================= usage ================= */

  async fetchUsage() {
    const data = await this.api.get("usage");
    this.usage = data || {};
  }

  _splitList(value) {
    return String(value || "")
      .split(/[,，\s]+/)
      .map((item) => item.trim())
      .filter(Boolean);
  }

  _readKeyForm() {
    const read = (field) => {
      const element = this._element(`diag-key-${field}`);
      return element ? element.value : "";
    };
    const modeEl = this._element("diag-key-mode");
    return {
      name: read("name"),
      mode: modeEl ? modeEl.value : "read",
      personas: read("personas"),
      scopes: read("scopes"),
      rate: read("rate"),
      write: read("write"),
    };
  }

  _element(id) {
    return document.getElementById(id);
  }

  /* ================= event handling ================= */

  _onClick(event) {
    const target = event.target;
    if (!target || typeof target.closest !== "function") return;
    const actionEl = target.closest("[data-diag-action]");
    if (actionEl) {
      const action = actionEl.dataset.diagAction;
      if (action === "tab") this.activateTab(actionEl.dataset.diagTab);
      else if (action === "refresh") this.refreshActive();
      else if (action === "trace-open") this.openTrace(actionEl.dataset.traceId);
      else if (action === "trace-close") this.closeTrace();
      else if (action === "lineage") this.loadLineage(actionEl.dataset.memoryId);
      else if (action === "lineage-close") this.closeLineage();
      else if (action === "lineage-search") {
        const input = this._element("diag-lineage-memory");
        this.loadLineage(input ? input.value : this.lineageMemoryId);
      } else if (action === "channel-open") {
        const index = Number(actionEl.dataset.channelIndex);
        this.openChannel((this.channels && this.channels.channels && this.channels.channels[index]) || null);
      } else if (action === "channel-back") this.backToChannels();
      else if (action === "channel-more") {
        this.loadChannelMemories((this.channelMemories ? this.channelMemories.page : 1) + 1);
      } else if (action === "key-create") this.createKey();
      else if (action === "key-revoke") {
        const key = (this.external.keys || []).find((item) => String(item.id) === String(actionEl.dataset.keyId));
        this.revokeKey(key || { id: actionEl.dataset.keyId });
      } else if (action === "token-copy") this.copyToken();
      else if (action === "token-dismiss") this.dismissToken();
      else if (action === "audit-refresh") this.refreshAudit();
      else if (action === "feedback-dismiss") {
        this.feedback = "";
        this.render();
      }
      return;
    }
    const row = target.closest("[data-diag-row]");
    if (!row) return;
    if (row.dataset.diagRow === "trace") this.openTrace(row.dataset.traceId);
    else if (row.dataset.diagRow === "channel") {
      this.openChannel((this.channels && this.channels.channels && this.channels.channels[Number(row.dataset.channelIndex)]) || null);
    }
  }

  _onInput(event) {
    const target = event.target;
    if (!target || !target.dataset) return;
    if (target.dataset.diagField === "trace-session") this.traceSession = target.value;
    else if (target.dataset.diagField === "lineage-memory") this.lineageMemoryId = target.value;
    else if (target.dataset.keyField) {
      this.keyForm[target.dataset.keyField] = target.value;
    }
  }

  _onChange(event) {
    const target = event.target;
    if (!target || !target.dataset) return;
    if (target.dataset.keyField === "mode") {
      this.keyForm.mode = target.value;
      this.keyForm.scopes = "";
      this.feedback = "";
      this.render();
    } else if (target.dataset.diagField === "trace-limit") {
      this.traceLimit = Number(target.value) || 20;
      this.loaded.traces = false;
      this.loadTab("traces", true);
    }
  }

  _onKeydown(event) {
    const target = event.target;
    if (!target || !target.dataset || target.dataset.diagRole !== "tab") return;
    const order = ["traces", "channels", "external", "usage"];
    const current = order.indexOf(target.dataset.diagTab);
    if (current === -1) return;
    let next = current;
    if (event.key === "ArrowRight") next = (current + 1) % order.length;
    else if (event.key === "ArrowLeft") next = (current - 1 + order.length) % order.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = order.length - 1;
    else return;
    event.preventDefault();
    this.activateTab(order[next]);
    const nextTab = this._element(`diag-tab-${order[next]}`);
    if (nextTab && typeof nextTab.focus === "function") nextTab.focus();
  }

  /* ================= rendering ================= */

  render() {
    const root = this._element("page-diagnostics");
    if (!root) return;
    const header =
      '<header class="page-header"><div class="page-heading">' +
      '<h1 class="page-title">' + esc(window.t("nav.diagnostics")) + "</h1></div>" +
      '<div class="page-actions"><button type="button" class="btn btn-secondary btn-sm" data-diag-action="refresh">' +
      esc(window.t("diag.refresh")) + "</button></div></header>";
    const tabs = ["traces", "channels", "external", "usage"]
      .map((tab) => {
        const selected = tab === this.activeTab;
        return (
          '<button type="button" class="diag-tab" role="tab" id="diag-tab-' + tab +
          '" aria-selected="' + String(selected) + '" aria-controls="diag-panel-' + tab +
          '" tabindex="' + (selected ? "0" : "-1") +
          '" data-diag-action="tab" data-diag-tab="' + tab +
          '" data-diag-role="tab">' + esc(window.t(this._tabLabelKey(tab))) + "</button>"
        );
      })
      .join("");
    let body = "";
    if (this.loading) body = '<p class="diag-state">' + esc(window.t("diag.loading")) + "</p>";
    else if (this.error) {
      body =
        '<div class="request-feedback is-error" role="status"><span>' + esc(this.error) + "</span>" +
        '<button type="button" class="btn btn-sm btn-secondary" data-diag-action="refresh">' +
        esc(window.t("diag.retry")) + "</button></div>";
    } else {
      body = '<div id="diag-panel-' + this.activeTab + '" role="tabpanel" aria-labelledby="diag-tab-' +
        this.activeTab + '">' + this._renderPanel() + "</div>";
    }
    const feedback = this.feedback
      ? '<div class="request-feedback" role="status"><span>' + esc(this.feedback) + "</span>" +
        '<button type="button" class="btn btn-sm btn-secondary" data-diag-action="feedback-dismiss">' +
        esc(window.t("diag.close")) + "</button></div>"
      : "";
    root.innerHTML =
      header + '<div class="page-body diag-body">' + feedback +
      '<div class="diag-tabs" role="tablist" aria-label="' + esc(window.t("nav.diagnostics")) + '">' +
      tabs + "</div>" + body + "</div>";
    window.lmHydrateIcons?.();
  }

  _tabLabelKey(tab) {
    return {
      traces: "diag.tabTraces",
      channels: "diag.tabChannels",
      external: "diag.tabExternal",
      usage: "diag.tabUsage",
    }[tab];
  }

  _renderPanel() {
    if (this.activeTab === "traces") return this._renderTraces();
    if (this.activeTab === "channels") return this._renderChannels();
    if (this.activeTab === "external") return this._renderExternal();
    return this._renderUsage();
  }
}
