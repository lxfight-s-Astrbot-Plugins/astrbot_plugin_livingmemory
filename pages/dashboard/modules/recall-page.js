/**
 * Recall Page - 召回测试页面
 * 负责测试记忆召回功能
 */

import { esc, statusPill, typeLabel, normalizeImportance, showToast } from "./utils.js";

export class RecallPage {
  constructor(state, apiClient, peekPanel) {
    this.state = state;
    this.api = apiClient;
    this.peek = peekPanel;
  }

  /**
   * 初始化召回页面事件监听
   */
  initEventListeners() {
    const queryInput = document.getElementById("recall-query");
    const searchBtn = document.getElementById("recall-search-btn");
    const kSlider = document.getElementById("recall-k");
    const kValue = document.getElementById("recall-k-value");

    // k 值滑块
    if (kSlider && kValue) {
      kSlider.addEventListener("input", () => {
        kValue.textContent = kSlider.value;
      });
    }

    // 搜索按钮
    if (searchBtn) {
      searchBtn.addEventListener("click", () => this.runRecall());
    }

    // 回车搜索（Ctrl+Enter 或 Cmd+Enter）
    if (queryInput) {
      queryInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          this.runRecall();
        }
      });
    }
  }

  /**
   * 执行召回测试
   */
  async runRecall() {
    const searchBtn = document.getElementById("recall-search-btn");
    // 回车触发不经过按钮 disabled 守卫，需显式防并发（慢响应覆盖新结果）
    if (searchBtn && searchBtn.disabled) return;
    const query = document.getElementById("recall-query").value.trim();
    const k = parseInt(document.getElementById("recall-k").value) || 5;
    const sessionId = document.getElementById("recall-session").value.trim();

    if (!query) {
      showToast(window.t("recall.enterQuery"), true);
      document.getElementById("recall-query").focus();
      return;
    }

    if (searchBtn) searchBtn.disabled = true;
    const feedback = document.getElementById("recall-feedback");
    const results = document.getElementById("recall-results");
    if (feedback) {
      feedback.hidden = false;
      feedback.classList.remove("is-error");
      feedback.textContent = window.t("recall.searching");
    }
    results?.setAttribute("aria-busy", "true");
    if (results) results.replaceChildren();
    this.state._recallCache = null;
    document.getElementById("recall-stats")?.classList.add("hidden");
    document.getElementById("recall-query").readOnly = true;
    document.getElementById("recall-k").disabled = true;
    document.getElementById("recall-session").disabled = true;

    const startTime = Date.now();

    try {
      const params = { query, k };
      if (sessionId) params.session_id = sessionId;

      const data = await this.api.post("recall/test", params);
      const elapsed = Date.now() - startTime;

      this.state._recallCache = { data, elapsed };
      this.renderResults(data, elapsed);
      if (feedback) feedback.hidden = true;
    } catch (e) {
      if (feedback) {
        feedback.textContent = e.message || window.t("recall.fail");
        feedback.classList.add("is-error");
      }
    } finally {
      if (searchBtn) searchBtn.disabled = false;
      results?.setAttribute("aria-busy", "false");
      document.getElementById("recall-query").readOnly = false;
      document.getElementById("recall-k").disabled = false;
      document.getElementById("recall-session").disabled = false;
    }
  }

  /**
   * 渲染召回结果
   * @param {Object} data - 召回结果数据
   * @param {number} elapsed - 耗时（毫秒）
   */
  renderResults(data, elapsed) {
    const memories = data.results || data.memories || [];
    const count = memories.length;

    // 更新统计信息
    const statsEl = document.getElementById("recall-stats");
    const countText = document.getElementById("recall-count-text");
    const timeText = document.getElementById("recall-time-text");
    const contextText = document.getElementById("recall-context-text");

    if (statsEl) statsEl.classList.remove("hidden");
    if (countText) countText.textContent = window.t("recall.resultsCount", count);
    if (timeText) {
      const time = data.elapsed_time_ms ?? elapsed;
      timeText.textContent = time < 1000 ? window.t("recall.ms", Math.round(time)) : window.t("recall.timeElapsed", (time / 1000).toFixed(2));
    }
    // 回显卡片的检索范围：输入框可能已被改写，结果归属只能由响应确认
    if (contextText) {
      const scope = ["k=" + (data.k ?? "-")];
      if (data.session_id_filter) {
        scope.push(window.t("detail.sessionId") + " " + data.session_id_filter);
      }
      contextText.textContent = scope.join(" · ");
    }

    const resultsEl = document.getElementById("recall-results");
    if (!resultsEl) return;

    if (count === 0) {
      resultsEl.innerHTML = '<div class="empty-state" role="status"><i data-lucide="search" aria-hidden="true"></i><span>' +
        window.t("recall.noMatch") + "</span><small>" + window.t("recall.suggest") + "</small></div>";
      window.lmHydrateIcons?.();
      return;
    }

    let html = '<div class="recall-results-list">';

    memories.forEach((mem, idx) => {
      const memoryId = mem.memory_id ?? mem.id;
      const content = mem.content || mem.text || mem.summary || "";
      const meta = mem.metadata || {};
      const score = mem.similarity_score ?? mem.score;
      const importance = normalizeImportance(meta.importance ?? 0.5).toFixed(1);
      const breakdown = mem.score_breakdown || {};
      const reasons = new Set();
      const scores = [];
      for (const [field, label, reason] of [
        ["document_keyword_score", "graph.scoreDocKW", "recall.word"],
        ["document_vector_score", "graph.scoreDocVec", "recall.meaning"],
        ["graph_keyword_score", "graph.scoreGraphKW", "recall.graph"],
        ["graph_vector_score", "graph.scoreGraphVec", "recall.graph"],
      ]) {
        const value = breakdown[field];
        if (value > 0) {
          reasons.add(reason);
          scores.push('<span>' + esc(window.t(label)) + ' <b>' + Number(value).toFixed(3) + '</b></span>');
        }
      }

      html += '<article class="result-card recall-result-item">';
      html += '<button type="button" class="recall-open" title="' + esc(window.t("table.openMemory", memoryId)) + '">';
      html += '<span class="recall-result-header">';
      html += '<span class="recall-result-rank">#' + (idx + 1) + '</span>';
      html += '<span class="type-tag">' + esc(typeLabel(meta.memory_type || "GENERAL")) + '</span>';
      if (meta.status && meta.status !== "active") html += statusPill(meta.status);
      if (meta.create_time) {
        const date = new Date(meta.create_time * 1000);
        html += '<span class="recall-result-id">' + date.toLocaleDateString(window.getLanguage()) + '</span>';
      }
      html += '</span><span class="recall-result-content">' + esc(content) + '</span>';
      if (reasons.size) {
        html += '<span class="recall-result-routes">';
        for (const key of reasons) html += '<span class="recall-route-chip">' + esc(window.t(key)) + '</span>';
        html += '</span>';
      }
      html += '</button>';
      html += '<details class="recall-scores"><summary>' + esc(window.t("recall.scores")) + '</summary>';
      html += '<div class="recall-result-meta text-secondary">';
      if (score != null) html += '<span>' + esc(window.t("recall.resultScore")) + ' <b>' + Number(score).toFixed(3) + '</b></span>';
      html += scores.join("");
      html += '<span>' + esc(window.t("detail.importance")) + ' ' + importance + '/10</span>';
      html += '<span>' + esc(window.t("recall.resultId")) + ' ' + esc(String(memoryId)) + '</span>';
      if (meta.session_id) html += '<span>' + esc(window.t("detail.sessionId")) + ' ' + esc(String(meta.session_id)) + '</span>';
      html += '</div></details></article>';
    });

    resultsEl.innerHTML = html + '</div>';
    resultsEl.querySelectorAll(".recall-open").forEach((button, index) => {
      button.addEventListener("click", () => {
        const memory = memories[index];
        this.peek.renderMemory({
          memory_id: memory.memory_id ?? memory.id,
          summary: memory.content || memory.text || memory.summary,
          content: memory.content || memory.text,
          memory_type: memory.metadata?.memory_type,
          importance: memory.metadata?.importance,
          status: memory.metadata?.status,
          created_at: memory.metadata?.create_time
            ? new Date(memory.metadata.create_time * 1000).toLocaleString()
            : "--",
          raw: memory
        });
      });
    });
  }
}
