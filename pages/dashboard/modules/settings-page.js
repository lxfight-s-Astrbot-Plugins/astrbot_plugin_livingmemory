import { esc, showToast, confirmAction, canDiscardChanges } from "./utils.js";

const ROUNDS = "reflection_engine.summary_trigger_rounds";
const TOP_K = "recall_engine.top_k";
const SCOPE = "filtering_settings.memory_scope_mode";
const QUICK_GROUPS = [
  ["pace", [[ROUNDS, "rounds"], [TOP_K, "amount"]]],
  ["sharing", [[SCOPE, "scope"], ["filtering_settings.use_persona_filtering", "persona"]]],
  ["capture", [["session_manager.enable_full_group_capture", "group"], ["profile_settings.enabled", "profile"]]],
];
const PRESETS = [
  ["light", 20, 3],
  ["balanced", 10, 5],
  ["detailed", 5, 8],
];
const DEPENDENCIES = {
  "recall_engine.rerank_provider_id": "recall_engine.rerank_enabled",
  "recall_engine.rerank_candidates": "recall_engine.rerank_enabled",
  "recall_engine.recent_context_max_age_seconds": "recall_engine.inject_with_recent_context",
  "recall_engine.search_cache_ttl_seconds": "recall_engine.search_cache_enabled",
  "recall_engine.search_cache_max_size": "recall_engine.search_cache_enabled",
  "trace_settings.max_file_mb": "trace_settings.persist_enabled",
  "trace_settings.retention_days": "trace_settings.persist_enabled",
  "agent_tools.agentic_recall_max_calls": "agent_tools.enable_agentic_recall_beta",
  "agent_tools.agentic_recall_time_budget_seconds": "agent_tools.enable_agentic_recall_beta",
  "agent_tools.agentic_recall_max_result_chars": "agent_tools.enable_agentic_recall_beta",
  "graph_memory.atom_maintenance_interval_hours": "graph_memory.atom_enabled",
  "graph_memory.atom_forget_delay_days": "graph_memory.atom_enabled",
  "graph_memory.atom_purge_delay_days": "graph_memory.atom_enabled",
  "access_control.allowed_ids": "access_control.whitelist_enabled",
  "agent_tools.forget_tool_max_memories": "agent_tools.enable_forget_tool",
  "agent_tools.forget_tool_cooldown_seconds": "agent_tools.enable_forget_tool",
};

const CATEGORIES = [
  {
    titleKey: "settings.catMemory",
    sections: [
      "reflection_engine",
      "importance_decay",
      "memory_dedup",
      "memory_consolidation",
      "forgetting_agent",
      "channel_memory",
    ],
  },
  {
    titleKey: "settings.catRecall",
    sections: [
      "recall_engine",
      "fusion_strategy",
      "agent_tools",
      "trace_settings",
    ],
  },
  {
    titleKey: "settings.catGraph",
    sections: ["graph_memory"],
  },
  {
    titleKey: "settings.catScope",
    sections: [
      "access_control",
      "filtering_settings",
      "session_manager",
      "profile_settings",
    ],
  },
  {
    titleKey: "settings.catSystem",
    sections: [
      "backup_settings",
      "migration_settings",
      "index_rebuild_settings",
    ],
  },
];

/* 保存这些值会带来不可逆或大范围影响，提交前需要一次明确的二次确认。 */
const DANGEROUS_RULES = [
  {
    path: "memory_consolidation.keep_original",
    when: (next) => next === "delete",
    messageKey: "settings.dangerKeepOriginal",
  },
  {
    path: "forgetting_agent.auto_cleanup_enabled",
    when: (next, previous) => next === true && previous !== true,
    messageKey: "settings.dangerAutoCleanup",
  },
  {
    path: "graph_memory.enabled",
    when: (next, previous) => next === false && previous !== false,
    messageKey: "settings.dangerGraphOff",
  },
];

/* schema 文案里明确提到需要重载插件的字段，在字段旁给出徽标。 */
const RELOAD_HINT_RE = /(重载|reload|restart|重启)/i;

export class SettingsPage {
  constructor(state, apiClient) {
    this.state = state;
    this.api = apiClient;
    this.sections = [];
    this.adapterOwnership = [];
    this._query = "";
    this._activeTab = "quick";
    this._section = "reflection_engine";
    this._busy = false;
    this._bound = false;
    /* 编辑中的值在搜索/展开重渲染后仍需保留，避免输入被丢掉。 */
    this._formValues = {};
    /* 服务端加载值（脏检查基线）；null 表示尚未加载完成。 */
    this._baseline = null;
    this._suppressCapture = false;
  }

  currentLang() {
    if (typeof window.getLanguage === "function") return window.getLanguage();
    return "zh";
  }

  async fetch(preserveDraft = false) {
    const container = document.getElementById("settings-container");
    if (!container) return;
    if (!this._bound) this.bindEvents();
    if (!this.sections.length) {
      container.innerHTML =
        '<p class="text-tertiary">' + esc(window.t("settings.loading")) + "</p>";
    }
    try {
      const lang = this.currentLang();
      const data = await this.api.get("config", { lang, ownership: 0 });
      if (lang !== this.currentLang()) return;
      this.sections = Array.isArray(data.sections) ? data.sections : [];
      this.adapterOwnership = null;
      if (!preserveDraft) this._formValues = {};
      this.renderFeedback("");
      this._suppressCapture = true;
      try {
        this.render();
      } finally {
        this._suppressCapture = false;
      }
      const baseline = {};
      this.sections.forEach((section) => {
        (section.fields || []).forEach((field) => {
          baseline[field.path] = field.value;
        });
      });
      this._baseline = JSON.stringify(baseline);
      this.updateSave();
    } catch (error) {
      this.renderFeedback(error.message || window.t("settings.loadFailed"), true);
      container.innerHTML =
        '<p class="text-tertiary">' + esc(window.t("settings.loadFailed")) + "</p>";
    }
  }

  renderFeedback(message, isError = false) {
    const bar = document.getElementById("settings-feedback");
    const label = document.getElementById("settings-feedback-message");
    if (!bar || !label) return;
    bar.hidden = !message;
    bar.classList.toggle("is-error", Boolean(message) && Boolean(isError));
    label.textContent = message || "";
  }

  /* 过滤/展开重渲染前先收走当前 DOM 值，避免只渲染子集时误判脏状态。 */
  _captureVisibleValues() {
    if (this._suppressCapture || typeof document.querySelectorAll !== "function") return;
    document.querySelectorAll("[data-setting-path]").forEach((control) => {
      this._formValues[control.dataset.settingPath] = this._readControlValue(control);
    });
  }

  _snapshotValues() {
    if (this._baseline === null) return null;
    let current;
    try {
      current = { ...JSON.parse(this._baseline) };
    } catch (_error) {
      return null;
    }
    try {
      Object.assign(current, this.collectValues());
    } catch (_error) {
      return null;
    }
    return JSON.stringify(current);
  }

  hasUnsavedChanges() {
    if (this._baseline === null) return false;
    const current = this._snapshotValues();
    return current === null || current !== this._baseline;
  }

  updateSave() {
    const save = document.getElementById("settings-save-btn");
    if (save) save.disabled = this._busy || !this.hasUnsavedChanges();
  }

  canLeave() {
    return canDiscardChanges(this._busy, this.hasUnsavedChanges());
  }

  _isFieldModified(field) {
    if (!this._hasDefault(field)) return false;
    const current = this._fieldValue(field);
    const def = field.default;
    if (typeof def === "boolean") return Boolean(current) !== def;
    if (typeof def === "number") return Number(current) !== def;
    if (def && typeof def === "object") return JSON.stringify(current) !== JSON.stringify(def);
    return String(current ?? "") !== String(def ?? "");
  }

  matches(field, query) {
    if (!query && this._activeTab === "modified") return this._isFieldModified(field);
    if (!query) return true;
    const haystack = [field.label, field.hint, field.path, ...(field.option_labels || [])].join(" ").toLowerCase();
    return haystack.includes(query);
  }

  _fieldValue(field) {
    if (Object.prototype.hasOwnProperty.call(this._formValues, field.path)) {
      return this._formValues[field.path];
    }
    return field.value;
  }

  _formatDefault(field) {
    const value = field.default;
    if (typeof value === "boolean") return window.t(value ? "settings.on" : "settings.off");
    if (field.option_labels) return field.option_labels[field.options.indexOf(value)] || value;
    if (value && typeof value === "object") return JSON.stringify(value);
    return String(value);
  }

  _hasDefault(field) {
    return (
      field.type !== "adapter-list" &&
      Object.prototype.hasOwnProperty.call(field, "default") &&
      field.default !== undefined &&
      field.default !== null
    );
  }

  _inkPace(rounds, amount) {
    const format = (key, value) => esc(window.t(key, "{0}")).replace("{0}", `<b>${esc(value)}</b>`);
    const recall = Number(amount) === 0 && amount !== ""
      ? esc(window.t("ink.off"))
      : format("ink.recall", amount || "–");
    return `<span>${format("ink.interval", rounds || "–")}</span><span>${recall}</span>`;
  }

  render() {
    const container = document.getElementById("settings-container");
    if (!container) return;
    this._captureVisibleValues();
    if (!this.sections.length) {
      container.innerHTML =
        '<p class="text-tertiary">' + esc(window.t("settings.empty")) + "</p>";
      return;
    }

    const query = this._query.trim().toLowerCase();
    const sections = new Map(this.sections.map(section => [section.key, section]));
    const fields = new Map(this.sections.flatMap(s => s.fields.map(f => [f.path, f])));
    const value = key => fields.has(key) && this._fieldValue(fields.get(key));
    const tab = this._activeTab;
    const t = key => esc(window.t("settings." + key));
    const modified = tab === "modified";
    let html = '<div class="settings-tabs">' +
      [["quick", "quickTitle"], ["advanced", "advancedTitle"], ["modified", "tabModified"]]
        .map(([id, title]) => `<button type="button" class="settings-tab-btn" data-settings-tab="${id}" aria-pressed="${!query && tab === id}">${t(title)}</button>`).join("") +
      '</div>';

    if (!query && tab === "quick") {
      for (const [name, paths] of QUICK_GROUPS) {
        const rows = paths.filter(([path]) => fields.has(path));
        if (!rows.length) continue;
        const pace = name === "pace" && rows.length === 2;
        const active = pace ? PRESETS.findIndex(([, r, k]) =>
          Number(value(ROUNDS)) === r && Number(value(TOP_K)) === k) : -1;
        const expanded = this._customPace ?? (active < 0);
        const presets = pace
          ? `<div class="ink-only ink-reading" aria-live="polite">${this._inkPace(value(ROUNDS), value(TOP_K))}</div>` +
            '<div class="settings-presets">' + PRESETS.map(([key, rounds, amount], i) =>
              `<button type="button" data-preset="${i}" aria-pressed="${i === active}">
                <strong>${t(key)}</strong><span>${esc(window.t("settings.presetDetail", rounds, amount))}</span></button>`
            ).join("") +
            `<button type="button" class="ink-only" data-custom-pace aria-expanded="${expanded}">${esc(window.t("ink.custom"))}</button></div>`
          : "";
        const heading = `<span class="settings-heading">${t(name)}</span><span class="ink-only">${esc(window.t("ink." + name))}</span>`;
        html += `<section class="settings-quick" data-quick="${name}"><h2>${heading}</h2><div class="settings-fields">${presets}` +
          rows.map(([path, key]) => {
            const f = fields.get(path);
            const row = {...f, label: window.t("settings." + key), hint: window.t("settings." + key + "Hint")};
            if (path === SCOPE) {
              const legacyMode = value("filtering_settings.use_session_filtering") ? "session" : "global";
              row.option_labels = f.options.map(mode => mode === "legacy"
                ? window.t("settings.scope_legacy", window.t("settings.scope_" + legacyMode))
                : window.t("settings.scope_" + mode));
            }
            return this.renderField(row, true);
          }).join("") + '</div></section>';
      }
    } else {
      const selected = sections.has(this._section) ? this._section : this.sections[0].key;
      if (!query && !modified) {
        const sectionsLeft = new Set(sections.keys());
        let choices = "";
        for (const cat of [...CATEGORIES, {titleKey: "settings.catOther", sections: [...sections.keys()]}]) {
          const opts = cat.sections.filter(key => sectionsLeft.delete(key)).map(key =>
            `<option value="${esc(key)}"${selected === key ? " selected" : ""}>${esc(sections.get(key).title)}</option>`).join("");
          if (opts) choices += `<optgroup label="${esc(window.t(cat.titleKey))}">${opts}</optgroup>`;
        }
        html += `<nav class="ink-only ink-sections" aria-label="${t("advancedTitle")}">` +
          this.sections.map(({key, title}) =>
            `<button type="button" data-ink-section="${esc(key)}" aria-pressed="${key === selected}">${esc(title)}</button>`
          ).join("") + "</nav>";
        html += `<select class="input settings-section-select" data-settings-section aria-label="${t("advancedTitle")}">${choices}</select>`;
      }
      let count = 0;
      const result = this.sections.map(section => {
        if (!query && !modified && section.key !== selected) return "";
        const toggle = section.key + ".enabled";
        const shown = section.fields.filter(f => {
          if (query || modified) return this.matches(f, query);
          if (f.path !== toggle && fields.has(toggle) && !value(toggle)) return false;
          if (f.path === "recall_engine.injection_method") return false;
          if (f.path === "recall_engine.recent_memory_max_age_hours") return Number(value("recall_engine.recent_memory_count")) > 0;
          if (f.path === "filtering_settings.use_session_filtering") return value(SCOPE) === "legacy";
          if (["filtering_settings.user_scope_ignore_platform", "filtering_settings.scope_platform_aliases"].includes(f.path)) return value(SCOPE) === "user";
          return !DEPENDENCIES[f.path] || value(DEPENDENCIES[f.path]);
        });
        if (!shown.length) return "";
        count += shown.length;
        const heading = `<h2${query || modified ? "" : ' class="ink-only"'}>${esc(section.title)}</h2>`;
        return `<section class="settings-group" data-section="${esc(section.key)}">${heading}<div class="settings-fields">${shown.map(f => this.renderField(f)).join("")}</div></section>`;
      }).join("");
      if (query) html += `<div class="settings-search-bar">${esc(window.t("settings.matchesCount", count))}<button type="button" class="btn btn-sm btn-ghost settings-clear-search-btn">${t("clearSearch")}</button></div>`;
      html += result || `<p class="settings-empty">${t(query ? "noMatches" : "noModified")}</p>`;
    }

    if (query || (tab === "advanced" && this._section === "filtering_settings")) {
      const ownership = this.adapterOwnership || [];
      const adapterField = this.sections.flatMap(section => section.fields || [])
        .find(field => field.type === "adapter-list");
      if ((!query || window.t("settings.adapterOwnership").toLowerCase().includes(query)) && adapterField?.options?.length) {
        if (!this.adapterOwnership) {
          html += `<button type="button" class="btn btn-secondary" data-load-ownership>${t("adapterOwnership")}</button>`;
        } else if (!ownership.length) {
          html += `<p>${t("adapterOwnership")} · 0</p>`;
        } else {
          const options = adapterField.options.map((id, i) => '<option value="' + esc(id) + '">' +
            esc(adapterField.option_labels[i]) + '</option>').join("");
          html += '<details class="settings-group" open><summary><i data-lucide="chevron-right" class="settings-chevron"></i>' +
            esc(window.t("settings.adapterOwnership")) + '</summary>' + ownership.map((row, i) =>
            '<div class="adapter-ownership-row"><span>' + (row.adapter_id ? '' : esc(window.t("settings.adapterUnassigned")) + ' · ') + esc(row.adapter_id || row.session_id || window.t("settings.adapterUnknown")) +
            ' · ' + esc(window.t('settings.adapterCount', row.count)) + '</span><select class="input" data-adapter-target="' + i + '">' +
            options.replace('value="' + esc(row.adapter_id) + '"', 'value="' + esc(row.adapter_id) + '" selected') + '</select><button class="btn btn-secondary" data-adapter-assign="' + i + '"' + (row.adapter_id && adapterField.options.includes(row.adapter_id) ? ' disabled' : '') + '>' +
            esc(window.t("settings.adapterAssign")) + '</button></div>'
          ).join("") + '</details>';
        }
      }
    }

    container.innerHTML = html;
    this.updateSave();
    window.lmHydrateIcons?.();
  }

  renderField(field, quick = false) {
    const path = esc(field.path);
    const common = `id="setting-${path}" aria-label="${esc(field.label)}" ` +
      'data-setting-path="' + path + '" data-type="' + esc(field.type) + '"';
    const value = this._fieldValue(field);
    const isModified = this._isFieldModified(field);
    let control = "";
    if (field.type === "adapter-list" || field.type === "group-list") {
      /* null = 全部 只适用于 shared_adapter_ids；黑名单缺省应为空选。 */
      const selected =
        field.type === "adapter-list"
          ? value ?? field.options
          : Array.isArray(value)
          ? value
          : [];
      const cssClass = field.type === "adapter-list" ? "adapter-options" : "group-options";
      control = '<fieldset class="' + cssClass + '" ' + common +
        ' data-original="' + (value === null ? "null" : "set") + '">' + (field.options.length ? field.options.map((id, i) =>
        '<label><input type="checkbox" value="' + esc(id) + '"' +
        (Array.isArray(selected) && selected.includes(id) ? ' checked' : '') + '> ' + esc(field.option_labels[i]) + '</label>'
      ).join("") : '<span class="field-empty">' + esc(window.t("settings.groupListEmpty")) + '</span>') + '</fieldset>';
    } else if (field.type === "bool") {
      control =
        '<label class="settings-switch"><input type="checkbox" ' +
        common +
        (value ? " checked" : "") +
        '><span class="settings-slider"></span></label>';
    } else if (Array.isArray(field.options)) {
      const labels = Array.isArray(field.option_labels)
        ? field.option_labels
        : field.options;
      const options = field.options
        .map((option, index) => {
          const label = labels[index] || option;
          const selected = String(value) === String(option) ? " selected" : "";
          return (
            '<option value="' +
            esc(option) +
            '"' +
            selected +
            ">" +
            esc(label) +
            "</option>"
          );
        })
        .join("");
      control = '<select class="input" ' + common + ">" + options + "</select>";
    } else if (field.type === "int" || field.type === "float") {
      const attrs = [];
      if (field.min !== undefined) attrs.push('min="' + esc(field.min) + '"');
      if (field.max !== undefined) attrs.push('max="' + esc(field.max) + '"');
      if (field.step !== undefined) attrs.push('step="' + esc(field.step) + '"');
      control = `<button type="button" class="ink-only" data-step="-1" aria-label="${esc(window.t("ink.decrease", field.label))}">−</button>
        <input class="input" type="number" ${common} ${attrs.join(" ")} value="${esc(value)}">
        <button type="button" class="ink-only" data-step="1" aria-label="${esc(window.t("ink.increase", field.label))}">+</button>`;
    } else if (field.type === "list") {
      /* _formValues 里可能保存着用户正在编辑的原始字符串，避免重复编码。 */
      const listText =
        typeof value === "string"
          ? value
          : JSON.stringify(value ?? field.default ?? [], null, 2);
      control =
        '<textarea class="input textarea" rows="4" ' +
        common +
        ">" +
        esc(listText) +
        "</textarea>";
    } else if (field.type === "text") {
      /* 白名单/别名/隔离会话等长文本按 schema type 渲染为多行输入。 */
      control =
        '<textarea class="input textarea" rows="4" ' +
        common +
        ">" +
        esc(value ?? "") +
        "</textarea>";
    } else {
      control =
        '<input class="input" type="text" ' +
        common +
        ' value="' +
        esc(value ?? "") +
        '">';
    }

    const labelHtml =
      '<label class="settings-label" for="setting-' + path + '">' +
      esc(field.label) +
      (RELOAD_HINT_RE.test(field.hint || "")
        ? '<span class="settings-reload-badge">' + esc(window.t("settings.reloadRequired")) + "</span>"
        : "") +
      "</label>";
    const defaultHtml = this._hasDefault(field)
      ? '<div class="settings-default">' +
        '<span class="settings-default-label">' + esc(window.t("settings.defaultValue")) + ":</span>" +
        '<code class="settings-default-value">' + esc(this._formatDefault(field)) + "</code>" +
        '<button type="button" class="btn btn-sm btn-ghost settings-reset-btn" data-reset-path="' + path +
        '" data-reset-type="' + esc(field.type) +
        '" data-default="' + esc(JSON.stringify(field.default)) + '">' +
        esc(window.t("settings.restoreDefault")) +
        "</button>" +
        (quick ? "" : '<span class="settings-modified-tag">' + esc(window.t("settings.modifiedBadge")) + "</span>") +
        "</div>"
      : "";
    return (
      '<div class="settings-field' + (isModified ? " is-modified" : "") + '">' +
      '<div class="settings-field-head">' +
      '<div class="settings-field-meta">' +
      labelHtml +
      (quick || field.path === "recall_engine.embedding_doc_prefix"
        ? '<div class="settings-hint">' + esc(field.hint) + '</div>'
        : '<details class="settings-help"><summary>' + esc(window.t("settings.help")) + '</summary><code>' + path + '</code><div class="settings-hint">' + esc(field.hint || "") + '</div></details>') +
      "</div>" +
      '<div class="settings-field-control">' +
      control +
      "</div>" +
      "</div>" +
      defaultHtml +
      "</div>"
    );
  }

  _rememberValue(control) {
    const { settingPath: path, type } = control.dataset;
    if (!path) return;
    if (type === "adapter-list" || type === "group-list") {
      control.dataset.edited = "1";
    }
    this._formValues[path] = this._readControlValue(control);
  }

  _readControlValue(control) {
    const { type, original, edited } = control.dataset;
    if (type === "adapter-list" || type === "group-list") {
      if (type === "adapter-list" && original === "null" && !edited) return null;
      return Array.from(control.querySelectorAll("input:checked"), (input) => input.value);
    }
    if (type === "bool") return Boolean(control.checked);
    if (type === "list") {
      try {
        const parsed = JSON.parse(control.value);
        if (Array.isArray(parsed)) return parsed;
      } catch (_error) {
        /* 未完成的 JSON 编辑保留原样，保存时再提示。 */
      }
    }
    return control.value;
  }

  _applyDefault(control, type, defaultValue) {
    if (type === "group-list" || type === "adapter-list") {
      const selected = Array.isArray(defaultValue)
        ? new Set(defaultValue.map(String))
        : new Set();
      control.querySelectorAll?.('input[type="checkbox"]').forEach((input) => {
        input.checked = selected.has(String(input.value));
      });
      if (control.dataset) control.dataset.edited = "1";
    } else if (type === "bool") {
      control.checked = Boolean(defaultValue);
    } else if (type === "list") {
      control.value = JSON.stringify(defaultValue ?? [], null, 2);
    } else {
      control.value = defaultValue ?? "";
    }
  }

  async _confirmDangerousChanges(values) {
    const previous = this._baseline ? JSON.parse(this._baseline) : {};
    const messages = DANGEROUS_RULES.filter((rule) =>
      rule.when(values[rule.path], previous[rule.path])
    ).map((rule) => window.t(rule.messageKey));
    if (!messages.length) return true;
    return confirmAction({
      title: window.t("settings.dangerTitle"),
      message: messages.join("\n\n"),
      confirmLabel: window.t("common.confirm"),
      destructive: true,
    });
  }

  bindEvents() {
    const save = document.getElementById("settings-save-btn");
    if (save && !save.dataset.bound) {
      save.dataset.bound = "1";
      save.addEventListener("click", () => this.save());
    }
    const search = document.getElementById("settings-search");
    if (search && !search.dataset.bound) {
      search.dataset.bound = "1";
      search.addEventListener("input", () => {
        this._query = search.value;
        this.render();
      });
    }
    const container = document.getElementById("settings-container");
    if (container && !container.dataset.bound) {
      container.dataset.bound = "1";
      container.addEventListener("input", (event) => {
        const control = event.target.closest?.("[data-setting-path]");
        if (control) {
          this._rememberValue(control);
          this.updateSave();
          const row = control.closest?.(".settings-field");
          if (row) {
            const field = this.sections.flatMap(s => s.fields).find(f => f.path === control.dataset.settingPath);
            row.classList.toggle("is-modified", this._isFieldModified(field));
          }
          const pace = control.closest?.('[data-quick="pace"]');
          if (pace) {
            const rounds = pace.querySelector(`[data-setting-path="${ROUNDS}"]`).value;
            const amount = pace.querySelector(`[data-setting-path="${TOP_K}"]`).value;
            pace.querySelector(".ink-reading").innerHTML = this._inkPace(rounds, amount);
            for (const btn of pace.querySelectorAll("[data-preset]")) {
              const [, r, k] = PRESETS[btn.dataset.preset];
              btn.setAttribute("aria-pressed", String(Number(rounds) === r && amount !== "" && Number(amount) === k));
            }
          }
        }
      });
      container.addEventListener("change", (event) => {
        const control = event.target.closest?.("[data-setting-path]");
        if (control) {
          this._rememberValue(control);
          this.updateSave();
        }
        if (event.target.dataset.settingsSection !== undefined) {
          this._section = event.target.value;
          this.render();
        } else if (control && (control.dataset.type === "bool" || control.tagName === "SELECT" || control.dataset.settingPath === "recall_engine.recent_memory_count")) {
          this.render();
        }
        if (event.target.dataset.adapterTarget !== undefined) {
          const index = event.target.dataset.adapterTarget;
          container.querySelector('[data-adapter-assign="' + index + '"]').disabled =
            event.target.value === this.adapterOwnership[Number(index)].adapter_id;
        }
      });
      container.addEventListener("click", async (event) => {
        const step = event.target.closest?.("[data-step]");
        if (step) {
          const input = step.parentElement.querySelector("input");
          input.stepUp(Number(step.dataset.step));
          input.dispatchEvent(new Event("input", { bubbles: true }));
          input.dispatchEvent(new Event("change", { bubbles: true }));
          return;
        }
        const custom = event.target.closest?.("[data-custom-pace]");
        if (custom) {
          this._customPace = custom.getAttribute("aria-expanded") !== "true";
          custom.setAttribute("aria-expanded", String(this._customPace));
          return;
        }
        const section = event.target.closest?.("[data-ink-section]");
        if (section) {
          this._section = section.dataset.inkSection;
          this.render();
          container.querySelector('[data-ink-section][aria-pressed="true"]').focus({preventScroll: true});
          container.closest(".page-body").scrollTop = 0;
          return;
        }
        const preset = event.target.closest?.("[data-preset]");
        if (preset) {
          this._customPace = false;
          const [, rounds, amount] = PRESETS[preset.dataset.preset];
          for (const [key, val] of [[ROUNDS, rounds], [TOP_K, amount]]) {
            container.querySelector(`[data-setting-path="${key}"]`).value = val;
          }
          this.render();
          return;
        }
        const tabBtn = event.target.closest?.("[data-settings-tab]");
        if (tabBtn) {
          this._activeTab = tabBtn.dataset.settingsTab;
          this._query = "";
          search.value = "";
          this.render();
          return;
        }

        const clearBtn = event.target.closest?.(".settings-clear-search-btn");
        if (clearBtn) {
          this._query = "";
          const searchInput = document.getElementById("settings-search");
          if (searchInput) searchInput.value = "";
          this.render();
          return;
        }

        const resetButton = event.target.closest?.("[data-reset-path]");
        if (resetButton) {
          const path = resetButton.dataset.resetPath;
          const control = container.querySelector('[data-setting-path="' + path + '"]');
          if (control) {
            const defaultValue = JSON.parse(resetButton.dataset.default);
            this._applyDefault(control, resetButton.dataset.resetType, defaultValue);
            this._rememberValue(control);
            this.render();
          }
          return;
        }

        const load = event.target.closest?.("[data-load-ownership]");
        if (load) {
          load.disabled = true;
          try {
            const data = await this.api.get("config", {lang: this.currentLang()});
            this.adapterOwnership = data.adapter_ownership;
            this.render();
          } catch (error) {
            load.disabled = false;
            this.renderFeedback(error.message, true);
          }
          return;
        }
        const button = event.target.closest?.("[data-adapter-assign]");
        if (!button || button.disabled) return;
        const index = Number(button.dataset.adapterAssign);
        const row = this.adapterOwnership[index];
        const target = container.querySelector('[data-adapter-target="' + index + '"]');
        button.disabled = true;
        try {
          await this.api.post("adapters/assign", {
            adapter_id: target.value,
            source_adapter_id: row.adapter_id,
            session_id: row.session_id,
          });
          await this.fetch(true);
        } catch (error) {
          this.renderFeedback(error.message, true);
          button.disabled = false;
        }
      });
    }
    this._bound = true;
  }

  collectValues() {
    const types = new Map(this.sections.flatMap((section) =>
      (section.fields || []).map((field) => [field.path, field.type])
    ));
    const values = { ...this._formValues };
    document.querySelectorAll("[data-setting-path]").forEach((element) => {
      const { settingPath, type } = element.dataset;
      types.set(settingPath, type);
      values[settingPath] = this._readControlValue(element);
    });
    for (const [path, value] of Object.entries(values)) {
      const type = types.get(path);
      if (type === "int" || type === "float") {
        const parsed = Number(value);
        if (String(value ?? "").trim() === "" || !Number.isFinite(parsed) ||
            (type === "int" && !Number.isInteger(parsed))) {
          throw new Error(path);
        }
        values[path] = parsed;
      } else if (type === "list" && !Array.isArray(value)) {
        throw new Error(path);
      }
    }
    return values;
  }

  async save() {
    if (this._busy) return;
    const button = document.getElementById("settings-save-btn");
    let values;
    try {
      const previous = JSON.parse(this._baseline ?? "{}");
      values = Object.fromEntries(Object.entries(this.collectValues()).filter(
        ([path, value]) => JSON.stringify(value) !== JSON.stringify(previous[path])
      ));
    } catch (error) {
      const field = this.sections.flatMap(s => s.fields).find(f => f.path === error.message);
      const message = window.t("settings.invalidValue", field?.label || error.message);
      this.renderFeedback(message, true);
      showToast(message, true);
      return;
    }
    if (!Object.keys(values).length) return;
    if (!await this._confirmDangerousChanges(values)) {
      this.renderFeedback(window.t("settings.saveCancelled"));
      return;
    }
    this._busy = true;
    if (button) button.disabled = true;
    try {
      await this.api.post("config/update", { values });
      const quick = Object.keys(values).every(path => QUICK_GROUPS.some(([,rows]) => rows.some(([key]) => key === path)));
      const saved = window.t(quick ? "settings.quickSaved" : "settings.saved");
      this.renderFeedback(saved);
      showToast(saved);
      await this.fetch();
    } catch (error) {
      const message = error.message || window.t("settings.saveFailed");
      this.renderFeedback(message, true);
      showToast(message, true);
    } finally {
      this._busy = false;
      this.updateSave();
    }
  }
}
