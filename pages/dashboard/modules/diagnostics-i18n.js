/**
 * Diagnostics Page 懒加载文案字典、样式注入与格式化工具。
 */

import { esc } from "./utils.js";

/* ================================================================
   Lazy i18n messages (zh/en/ru/ja)
   ================================================================ */
export const DIAG_MESSAGES = {
  "diag.tabTraces": { zh: "召回追踪", en: "Traces", ru: "Трассировки", ja: "検索トレース" },
  "diag.tabChannels": { zh: "频道记忆", en: "Channels", ru: "Каналы", ja: "チャンネル記憶" },
  "diag.currentMessage": { zh: "插件 · 当前消息只读", en: "Plugin · Live read", ru: "Плагин · Сообщение", ja: "プラグイン · 現在の会話" },
  "diag.background": { zh: "插件 · 指定会话只读", en: "Plugin · Scheduled read", ru: "Плагин · Фоновый чат", ja: "プラグイン · 指定の会話" },
  "diag.organize": { zh: "插件 · 后台自动整理", en: "Plugin · Automatic background organization", ru: "Плагин · Фоновое упорядочение", ja: "プラグイン · バックグラウンド自動整理" },
  "diag.allowOrganize": { zh: "允许后台自动整理", en: "Allow automatic background organization", ru: "Разрешить фоновое упорядочение", ja: "バックグラウンド自動整理を許可" },
  "diag.organizeHint": {
    zh: "单独授权后，插件可在后台读取指定私聊（FriendMessage）与人格的可见记忆，自动分组或撤销分组。原文保留。可随时在授权列表中吊销权限。",
    en: "Allow background reading, grouping and undo for eligible memories in one private chat (FriendMessage) and persona. Original text is retained. Revoke access from the grants list at any time.",
    ru: "Плагин сможет читать и группировать доступные воспоминания одного личного чата (FriendMessage) и персоны, а также отменять группировку. Исходный текст сохраняется. Доступ можно отозвать в списке разрешений.",
    ja: "指定した個人チャット（FriendMessage）とペルソナの閲覧可能な記憶をバックグラウンドで読み取り、自動でグループ化または解除します。原文は保持されます。アクセス権一覧でいつでも取り消せます。"
  },
  "diag.organizeRequired": {
    zh: "请填写一个私聊 UMO（如 qq:FriendMessage:12345）和一个人格 ID，不可使用通配符。",
    en: "Enter one private chat UMO (e.g. qq:FriendMessage:12345) and one persona ID without wildcards.",
    ru: "Укажите один UMO личного чата (например, qq:FriendMessage:12345) и один ID персоны без подстановочных знаков.",
    ja: "個人チャットの UMO（例 qq:FriendMessage:12345）とペルソナ ID を1つずつ入力してください。ワイルドカードは使えません。"
  },
  "diag.httpRead": { zh: "HTTP · 只读", en: "HTTP · Read only", ru: "HTTP · Чтение", ja: "HTTP · 読み取り専用" },
  "diag.httpWrite": { zh: "HTTP · 读写", en: "HTTP · Read/write", ru: "HTTP · Чтение и запись", ja: "HTTP · 読み書き" },
  "diag.boundPersona": { zh: "人格 ID *", en: "Persona ID *", ru: "ID персоны *", ja: "ペルソナ ID *" },
  "diag.boundOrigin": { zh: "会话 UMO *", en: "Conversation UMO *", ru: "UMO чата *", ja: "会話 UMO *" },
  "diag.originRequired": { zh: "请填写一个会话 UMO 和一个人格 ID", en: "Enter one UMO and one persona ID", ru: "Укажите один UMO и один ID персоны", ja: "会話 UMO とペルソナ ID を1つずつ入力してください" },
  "diag.copyManually": { zh: "请手动复制", en: "Copy manually", ru: "Скопируйте вручную", ja: "手動でコピーしてください" },
  "diag.tabExternal": { zh: "插件联动与 API", en: "Plugins & API", ru: "Плагины и API", ja: "プラグインと API" },
  "diag.tabUsage": { zh: "LLM 用量", en: "LLM usage", ru: "Использование LLM", ja: "LLM 使用量" },
  "diag.loading": { zh: "正在加载…", en: "Loading…", ru: "Загрузка…", ja: "読み込み中…" },
  "diag.refresh": { zh: "刷新", en: "Refresh", ru: "Обновить", ja: "更新" },
  "diag.retry": { zh: "重试", en: "Retry", ru: "Повторить", ja: "再試行" },
  "diag.loadFailed": { zh: "加载失败", en: "Failed to load", ru: "Не удалось загрузить", ja: "読み込みに失敗しました" },
  "diag.empty": { zh: "暂无数据", en: "No data", ru: "Нет данных", ja: "データがありません" },
  "diag.close": { zh: "关闭", en: "Close", ru: "Закрыть", ja: "閉じる" },
  "diag.time": { zh: "时间", en: "Time", ru: "Время", ja: "時刻" },
  "diag.scope": { zh: "会话/作用域", en: "Scope", ru: "Область", ja: "スコープ" },
  "diag.cacheHit": { zh: "缓存", en: "Cache", ru: "Кэш", ja: "キャッシュ" },
  "diag.cacheYes": { zh: "命中", en: "hit", ru: "попадание", ja: "ヒット" },
  "diag.cacheNo": { zh: "未命中", en: "miss", ru: "промах", ja: "ミス" },
  "diag.routes": { zh: "路由", en: "Routes", ru: "Маршруты", ja: "ルート" },
  "diag.injected": { zh: "注入", en: "Injected", ru: "Внедрено", ja: "注入" },
  "diag.duration": { zh: "耗时", en: "Duration", ru: "Длительность", ja: "所要時間" },
  "diag.limit": { zh: "条数", en: "Limit", ru: "Лимит", ja: "件数" },
  "diag.sessionOptional": { zh: "会话过滤（可选）", en: "Session filter (optional)", ru: "Фильтр сессии (опц.)", ja: "セッション絞り込み（任意）" },
  "diag.recorderOn": { zh: "追踪已开启", en: "Trace recorder on", ru: "Запись трассировок включена", ja: "トレース記録オン" },
  "diag.recorderOff": { zh: "追踪未开启", en: "Trace recorder off", ru: "Запись трассировок выключена", ja: "トレース記録オフ" },
  "diag.records": { zh: "记录 {0} 条", en: "{0} records", ru: "Записей: {0}", ja: "記録 {0} 件" },
  "diag.persistOn": { zh: "落盘开启", en: "Persist on", ru: "Сохранение включено", ja: "永続化オン" },
  "diag.persistOff": { zh: "仅内存", en: "Memory only", ru: "Только память", ja: "メモリのみ" },
  "diag.tracesEmpty": { zh: "暂无追踪记录；产生召回后再次刷新。", en: "No traces yet. Refresh after a recall runs.", ru: "Трассировок пока нет. Обновите после поиска.", ja: "トレースはまだありません。検索後に更新してください。" },
  "diag.tracesDisabled": { zh: "召回追踪未开启，请在配置中启用 traces 后刷新。", en: "Trace recording is disabled. Enable traces in the configuration and refresh.", ru: "Запись трассировок отключена. Включите traces в конфигурации и обновите.", ja: "トレース記録が無効です。設定で traces を有効にして更新してください。" },
  "diag.detail": { zh: "追踪详情", en: "Trace detail", ru: "Детали трассировки", ja: "トレース詳細" },
  "diag.route": { zh: "路由", en: "Route", ru: "Маршрут", ja: "ルート" },
  "diag.candidates": { zh: "候选", en: "Candidates", ru: "Кандидаты", ja: "候補" },
  "diag.ok": { zh: "成功", en: "OK", ru: "Успех", ja: "成功" },
  "diag.error": { zh: "错误", en: "Errors", ru: "Ошибки", ja: "エラー" },
  "diag.filters": { zh: "过滤条件", en: "Filters", ru: "Фильтры", ja: "フィルター" },
  "diag.minImportance": { zh: "最低重要性 {0}", en: "min importance {0}", ru: "мин. важность {0}", ja: "最低重要度 {0}" },
  "diag.minSimilarity": { zh: "最低相似度 {0}", en: "min similarity {0}", ru: "мин. сходство {0}", ja: "最低類似度 {0}" },
  "diag.rejected": { zh: "被拒绝", en: "Rejected", ru: "Отклонено", ja: "却下" },
  "diag.topCandidates": { zh: "候选 Top {0}", en: "Top {0} candidates", ru: "Топ-{0} кандидатов", ja: "候補トップ {0}" },
  "diag.score": { zh: "分数", en: "Score", ru: "Балл", ja: "スコア" },
  "diag.injectedList": { zh: "注入记忆", en: "Injected memories", ru: "Внедрённые памяти", ja: "注入された記憶" },
  "diag.agentic": { zh: "Agent 自主回忆", en: "Agentic recall", ru: "Агентный поиск", ja: "エージェント検索" },
  "diag.budget": { zh: "预算", en: "Budget", ru: "Бюджет", ja: "バジェット" },
  "diag.notes": { zh: "备注", en: "Notes", ru: "Заметки", ja: "ノート" },
  "diag.lineage": { zh: "血缘", en: "Lineage", ru: "Происхождение", ja: "系譜" },
  "diag.lineageTitle": { zh: "记忆血缘 #{0}", en: "Memory lineage #{0}", ru: "Происхождение памяти #{0}", ja: "記憶の系譜 #{0}" },
  "diag.memoryId": { zh: "记忆 ID", en: "Memory ID", ru: "ID памяти", ja: "記憶 ID" },
  "diag.memoryIdPh": { zh: "输入记忆 ID 查血缘", en: "Memory ID for lineage", ru: "ID памяти для происхождения", ja: "系譜を見る記憶 ID" },
  "diag.lineageSearch": { zh: "查血缘", en: "Load lineage", ru: "Загрузить", ja: "系譜を読む" },
  "diag.lineageEmpty": { zh: "该记忆没有可用的血缘信息。", en: "No lineage information for this memory.", ru: "Нет данных о происхождении памяти.", ja: "この記憶の系譜情報はありません。" },
  "diag.memoryInfo": { zh: "记忆信息", en: "Memory", ru: "Память", ja: "記憶情報" },
  "diag.summary": { zh: "摘要", en: "Summary", ru: "Сводка", ja: "要約" },
  "diag.importance": { zh: "重要性", en: "Importance", ru: "Важность", ja: "重要度" },
  "diag.status": { zh: "状态", en: "Status", ru: "Статус", ja: "ステータス" },
  "diag.createdAt": { zh: "创建时间", en: "Created", ru: "Создано", ja: "作成日時" },
  "diag.sources": { zh: "来源消息", en: "Source messages", ru: "Исходные сообщения", ja: "元メッセージ" },
  "diag.window": { zh: "窗口", en: "Window", ru: "Окно", ja: "期間" },
  "diag.supersedes": { zh: "被取代", en: "Supersedes", ru: "Заменяет", ja: "置き換え" },
  "diag.links": { zh: "关联 ID", en: "Linked IDs", ru: "Связанные ID", ja: "関連 ID" },
  "diag.graphSummary": { zh: "图谱摘要", en: "Graph summary", ru: "Сводка графа", ja: "グラフ概要" },
  "diag.graphCounts": { zh: "节点 {0} · 关系 {1}", en: "{0} nodes · {1} edges", ru: "узлов: {0} · связей: {1}", ja: "ノード {0} · 関係 {1}" },
  "diag.traceHits": { zh: "命中该记忆的追踪", en: "Traces hitting this memory", ru: "Трассировки с этой памятью", ja: "この記憶に一致したトレース" },
  "diag.channelsEmpty": { zh: "通道记忆未开启或无数据。", en: "Channel memories are disabled or empty.", ru: "Память каналов отключена или пуста.", ja: "チャンネル記憶が無効かデータがありません。" },
  "diag.platform": { zh: "平台", en: "Platform", ru: "Платформа", ja: "プラットフォーム" },
  "diag.channelId": { zh: "频道 ID", en: "Channel ID", ru: "ID канала", ja: "チャンネル ID" },
  "diag.memoryCount": { zh: "记忆数", en: "Memories", ru: "Памяти", ja: "記憶数" },
  "diag.latest": { zh: "最近写入", en: "Latest write", ru: "Последняя запись", ja: "最終書き込み" },
  "diag.channelMemories": { zh: "频道记忆：{0}", en: "Channel memories: {0}", ru: "Памяти канала: {0}", ja: "チャンネル記憶: {0}" },
  "diag.back": { zh: "返回频道列表", en: "Back to channels", ru: "Назад к каналам", ja: "チャンネル一覧へ" },
  "diag.preview": { zh: "内容预览", en: "Preview", ru: "Предпросмотр", ja: "内容プレビュー" },
  "diag.loadMore": { zh: "加载更多", en: "Load more", ru: "Загрузить ещё", ja: "さらに読み込む" },
  "diag.channelMemoriesEmpty": { zh: "该频道暂无记忆。", en: "No memories in this channel.", ru: "В этом канале нет памятей.", ja: "このチャンネルに記憶はありません。" },
  "diag.keys": { zh: "访问授权", en: "Access grants", ru: "Разрешения", ja: "アクセス権" },
  "diag.name": { zh: "名称", en: "Name", ru: "Имя", ja: "名前" },
  "diag.personaWhitelist": { zh: "人格白名单", en: "Persona allowlist", ru: "Список персон", ja: "ペルソナ許可リスト" },
  "diag.scopeWhitelist": { zh: "作用域白名单", en: "Scope allowlist", ru: "Список областей", ja: "スコープ許可リスト" },
  "diag.rateLimit": { zh: "请求/分钟", en: "Requests/min", ru: "Запросов/мин", ja: "リクエスト/分" },
  "diag.writeLimit": { zh: "写入/分钟", en: "Writes/min", ru: "Записей/мин", ja: "書き込み/分" },
  "diag.lastUsed": { zh: "最近使用", en: "Last used", ru: "Последнее использование", ja: "最終使用" },
  "diag.active": { zh: "有效", en: "Active", ru: "Активен", ja: "有効" },
  "diag.revoked": { zh: "已吊销", en: "Revoked", ru: "Отозван", ja: "失効" },
  "diag.revoke": { zh: "吊销", en: "Revoke", ru: "Отозвать", ja: "失効させる" },
  "diag.revokeTitle": { zh: "确认吊销该 Key？", en: "Revoke this key?", ru: "Отозвать этот ключ?", ja: "このキーを失効させますか？" },
  "diag.revokeMessage": { zh: "Key「{0}」将立即失效，无法恢复。", en: "Key “{0}” stops working immediately and cannot be restored.", ru: "Ключ «{0}» немедленно перестанет работать.", ja: "キー「{0}」は即座に無効になり、元に戻せません。" },
  "diag.revokedDone": { zh: "Key 已吊销", en: "Key revoked", ru: "Ключ отозван", ja: "キーを失効させました" },
  "diag.revokeFailed": { zh: "吊销 Key 失败", en: "Failed to revoke key", ru: "Не удалось отозвать ключ", ja: "キーの失効に失敗しました" },
  "diag.createTitle": { zh: "新建授权", en: "New grant", ru: "Новое разрешение", ja: "権限の追加" },
  "diag.create": { zh: "创建授权", en: "Create grant", ru: "Создать", ja: "作成" },
  "diag.creating": { zh: "创建中…", en: "Creating…", ru: "Создание…", ja: "作成中…" },
  "diag.mode": { zh: "模式", en: "Mode", ru: "Режим", ja: "モード" },
  "diag.personasPh": { zh: "persona1, persona2（逗号分隔）", en: "persona1, persona2 (comma separated)", ru: "persona1, persona2 (через запятую)", ja: "persona1, persona2（カンマ区切り）" },
  "diag.scopesPh": { zh: "scope1, scope2（逗号分隔）", en: "scope1, scope2 (comma separated)", ru: "scope1, scope2 (через запятую)", ja: "scope1, scope2（カンマ区切り）" },
  "diag.createFailed": { zh: "创建 Key 失败", en: "Failed to create key", ru: "Не удалось создать ключ", ja: "キーの作成に失敗しました" },
  "diag.tokenTitle": { zh: "一次性 Token", en: "One-time token", ru: "Одноразовый токен", ja: "ワンタイムトークン" },
  "diag.tokenWarning": { zh: "该 Token 只显示一次，关闭后无法再次查看，请立即复制保存。", en: "This token is shown once. Copy it now; it cannot be displayed again.", ru: "Токен показывается один раз. Скопируйте его сейчас.", ja: "このトークンは一度だけ表示されます。今すぐコピーしてください。" },
  "diag.tokenCopy": { zh: "复制", en: "Copy", ru: "Копировать", ja: "コピー" },
  "diag.tokenCopied": { zh: "已复制", en: "Copied", ru: "Скопировано", ja: "コピーしました" },
  "diag.tokenClose": { zh: "我已保存，关闭", en: "Saved, close", ru: "Сохранил, закрыть", ja: "保存しました、閉じる" },
  "diag.noKeys": { zh: "暂无授权", en: "No grants yet", ru: "Разрешений пока нет", ja: "権限がありません" },
  "diag.externalDisabled": { zh: "外部 API 未启用", en: "External API is disabled", ru: "Внешний API отключён", ja: "外部 API は無効です" },
  "diag.externalDisabledHint": { zh: "在 AstrBot 插件配置页开启 external_api.enabled 并重载插件后，可在此管理 API Key 与审计。", en: "Enable external_api.enabled on the AstrBot plugin config page and reload the plugin to manage keys and audit here.", ru: "Включите external_api.enabled на странице конфигурации плагина AstrBot и перезагрузите плагин, чтобы управлять ключами и аудитом.", ja: "AstrBot のプラグイン設定で external_api.enabled を有効にしてプラグインを再読み込みすると、ここでキーと監査を管理できます。" },
  "diag.audit": { zh: "最近审计（50 条）", en: "Recent audit (50)", ru: "Аудит (50)", ja: "最近の監査（50 件）" },
  "diag.action": { zh: "动作", en: "Action", ru: "Действие", ja: "操作" },
  "diag.statusCode": { zh: "状态码", en: "Status", ru: "Статус", ja: "ステータス" },
  "diag.latency": { zh: "耗时 (ms)", en: "Latency (ms)", ru: "Задержка (мс)", ja: "レイテンシ (ms)" },
  "diag.keyName": { zh: "Key", en: "Key", ru: "Ключ", ja: "キー" },
  "diag.auditEmpty": { zh: "暂无审计记录。", en: "No audit records yet.", ru: "Записей аудита пока нет.", ja: "監査記録はまだありません。" },
  "diag.usageCalls": { zh: "调用次数", en: "Calls", ru: "Вызовы", ja: "呼び出し回数" },
  "diag.usageInput": { zh: "输入 token", en: "Input tokens", ru: "Входные токены", ja: "入力トークン" },
  "diag.usageOutput": { zh: "输出 token", en: "Output tokens", ru: "Выходные токены", ja: "出力トークン" },
  "diag.usageTotal": { zh: "总 token", en: "Total tokens", ru: "Всего токенов", ja: "合計トークン" },
  "diag.usageEstimated": { zh: "估算调用", en: "Estimated calls", ru: "Оценочные вызовы", ja: "推定呼び出し" },
  "diag.usageFallback": { zh: "回退次数", en: "Fallbacks", ru: "Резервные вызовы", ja: "フォールバック" },
  "diag.provider": { zh: "Provider", en: "Provider", ru: "Провайдер", ja: "プロバイダー" },
  "diag.usageProviders": { zh: "Provider 分布", en: "Provider distribution", ru: "Распределение провайдеров", ja: "プロバイダー分布" },
  "diag.usageFallbackChain": { zh: "回退链", en: "Fallback chain", ru: "Цепочка резерва", ja: "フォールバック連鎖" },
  "diag.usageNoFallback": { zh: "未配置回退", en: "No fallback configured", ru: "Резерв не настроен", ja: "フォールバック未設定" },
  "diag.usageTimeout": { zh: "单 Provider 超时", en: "Per-provider timeout", ru: "Тайм-аут провайдера", ja: "プロバイダー別タイムアウト" },
  "diag.seconds": { zh: "{0} 秒", en: "{0}s", ru: "{0} с", ja: "{0} 秒" },
  "diag.usageEmpty": { zh: "暂无用量数据。", en: "No usage data yet.", ru: "Данных об использовании пока нет.", ja: "使用量データはまだありません。" },
  "diag.unknown": { zh: "--", en: "--", ru: "--", ja: "--" },
};

export function registerDiagnosticsMessages() {
  if (typeof window !== "undefined" && typeof window.lmRegisterMessages === "function") {
    window.lmRegisterMessages(DIAG_MESSAGES);
  }
}

export function ensureDiagnosticsStyles() {
  if (typeof document === "undefined" || !document.head || typeof document.createElement !== "function") {
    return;
  }
  if (document.getElementById("diagnostics-page-styles")) return;
  const link = document.createElement("link");
  link.id = "diagnostics-page-styles";
  link.rel = "stylesheet";
  link.href = new URL("./assets/diagnostics.min.css", document.baseURI).href;
  document.head.appendChild(link);
}

export function formatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "--";
  return String(Math.round(number)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

export function formatTime(value) {
  if (value === null || value === undefined || value === "") return "--";
  const numeric = Number(value);
  if (Number.isFinite(numeric) && numeric > 0) {
    const millis = numeric < 1e12 ? numeric * 1000 : numeric;
    try {
      return new Date(millis).toLocaleString();
    } catch (_error) {
      return String(value);
    }
  }
  return String(value);
}

export function asArray(value) {
  return Array.isArray(value) ? value : [];
}

export function isPlainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

export function formatOk(value) {
  if (typeof value === "boolean") return '<i data-lucide="' + (value ? "check" : "x") + '"></i>';
  return esc(String(value));
}

export function routeRows(routes) {
  if (!routes) return [];
  if (Array.isArray(routes)) {
    return routes.map((route, index) => ({
      name: route.name || route.route || `route_${index + 1}`,
      candidates: route.candidates ?? route.candidate_count ?? 0,
      ok: route.ok ?? route.success ?? 0,
      error: route.error ?? route.errors ?? 0,
      ms: route.ms ?? route.elapsed_ms ?? route.duration_ms ?? 0,
    }));
  }
  return Object.entries(routes).map(([name, route]) => ({
    name,
    candidates: route?.candidates ?? route?.candidate_count ?? 0,
    ok: route?.ok ?? route?.success ?? 0,
    error: route?.error ?? route?.errors ?? 0,
    ms: route?.ms ?? route?.elapsed_ms ?? route?.duration_ms ?? 0,
  }));
}
