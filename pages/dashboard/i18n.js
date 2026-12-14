/* global localStorage, URLSearchParams, CustomEvent */

(() => {
  const LANG_KEY = "lmem_lang";
  const SUPPORTED = ["zh", "en", "ru", "ja"];
  let urlLanguageOverride = false;

  // 默认中文文案随首屏内联；en/ru/ja 拆分为独立语言包 assets/i18n-<lang>.min.js 按需加载。
  const MSG_ZH = {
    "common.close": "关闭",
    "common.cancel": "取消",
    "common.save": "保存",
    "common.refresh": "刷新",
    "common.confirm": "确定",
    "common.loading": "加载中...",
    "common.retry": "重试",
    "table.openMemory": "查看记忆 {0}",
    "recall.searching": "正在检索记忆…",
    "common.noData": "暂无数据",
    "common.unavailable": "暂不可用",
    "common.page": "第 {0} / {1} 页 · 共 {2} 条",
    "common.perPage": "每页",
    "common.perPage20": "20 条/页",
    "common.perPage50": "50 条/页",
    "common.perPage100": "100 条/页",
    "common.enabled": "已启用",
    "common.disabled": "未启用",
    "page.title": "LivingMemory 控制台",
    "header.lang": "语言",
    "language.toast": "语言：{0}",
    "header.theme": "外观与主题",
    "appearance.pink": "粉色猫咪",
    "appearance.macos": "macOS 26 · 液态玻璃",
    "appearance.tabTheme": "主题",
    "appearance.tabAdvanced": "高级",
    "appearance.accent": "强调色",
    "appearance.accentCustom": "自定义颜色",
    "appearance.wallpaper": "壁纸",
    "appearance.upload": "图片",
    "appearance.wp.aurora": "极光",
    "appearance.wp.dusk": "黄昏",
    "appearance.wp.forest": "森林",
    "appearance.wp.graphite": "石墨",
    "appearance.wp.none": "无",
    "appearance.wp.image": "自定义图片",
    "appearance.glass": "玻璃强度",
    "appearance.radius": "圆角",
    "appearance.density": "密度",
    "appearance.font": "字体",
    "appearance.optDefault": "默认",
    "appearance.optSharp": "直角",
    "appearance.optRound": "圆润",
    "appearance.optCompact": "紧凑",
    "appearance.optSpacious": "宽松",
    "appearance.optSerif": "衬线",
    "appearance.optMono": "等宽",
    "appearance.css": "自定义 CSS",
    "appearance.export": "导出",
    "appearance.import": "导入",
    "appearance.reset": "恢复默认",
    "appearance.importFailed": "不是有效的主题文件",
    "appearance.style": "视觉风格",
    "appearance.mode": "明暗模式",
    "appearance.system": "自动",
    "appearance.light": "浅色",
    "appearance.dark": "深色",
    "appearance.studio": "Studio · 轻盈",
    "appearance.paper": "Paper · 书页",
    "appearance.ink": "Ink · 墨屿",
    "ink.search": "搜索记忆",
    "ink.workspace": "工作区",
    "ink.manage": "管理",
    "ink.maintenance": "系统",
    "ink.pace": "记忆节奏",
    "ink.interval": "每 {0} 轮总结一次",
    "ink.recall": "每次最多召回 {0} 条",
    "ink.off": "自动召回已关闭",
    "ink.decrease": "减小{0}",
    "ink.increase": "增大{0}",
    "ink.custom": "自定义",
    "ink.sharing": "共享与隔离",
    "ink.capture": "记忆采集",
    "appearance.terminal": "Terminal · 终端",
    "flow.resetFilters": "重置筛选",
    "flow.status": "状态",
    "flow.type": "类型",
    "flow.persona": "人设",
    "flow.sort": "排序",
    "flow.transfer": "导入与导出",
    "flow.exportAll": "导出全部记忆，不受上方筛选条件限制。",
    "flow.exportSelected": "仅导出当前选中的 {0} 条记忆。",
    "flow.importSteps": "选择文件 → 检查预览 → 确认导入",
    "flow.selectedOnPage": "本页已选 {0} 条",
    "flow.clearSelection": "取消选择",
    "flow.exporting": "正在生成导出文件…",
    "flow.importReading": "正在读取 {0}…",
    "flow.importPreviewing": "正在预检 {0}…",
    "flow.importReview": "请检查 {0} 的预览并确认导入。",
    "flow.importing": "正在导入 {0}，请稍候…",
    "flow.importCancelled": "已取消导入，未写入记忆。",
    "flow.nothingToImport": "没有可导入的记忆：无效 {0} 条，重复 {1} 条。",
    "flow.unsavedTitle": "有未保存的修改",
    "flow.unsavedMessage": "离开或替换内容会丢弃当前修改。是否放弃？",
    "flow.keepEditing": "继续编辑",
    "flow.discard": "放弃修改",
    "flow.waitForSave": "正在处理，请完成后再离开。",
    "flow.working": "正在处理，请稍候…",
    "flow.recallShortcut": "快捷键：Ctrl / Cmd + Enter",
    "nav.memory": "记忆管理",
    "nav.menu": "菜单",
    "nav.graph": "知识图谱",
    "nav.system": "系统概览",
    "nav.recall": "召回测试",
    "nav.prompts": "提示词管理",
    "nav.settings": "设置",
    "nav.profile": "用户档案",
    "nav.diagnostics": "诊断",
    "settings.save": "保存设置",
    "settings.adapterUnassigned": "未归属",
    "settings.adapterOwnership": "记忆归属",
    "settings.adapterUnknown": "无来源作用域",
    "settings.adapterAssign": "分配归属",
    "settings.adapterCount": "{0} 条记忆",
    "settings.groupListEmpty": "还没有记录到群聊：先在群里正常对话几次",
    "settings.quickSaved": "常用设置已保存",
    "settings.saved": "配置已保存，请重载插件",
    "settings.saveFailed": "保存配置失败",
    "settings.loading": "正在加载配置…",
    "settings.loadFailed": "加载配置失败",
    "settings.empty": "暂无可配置项",
    "settings.invalidValue": "配置项 {0} 的值无效",
    "settings.defaultValue": "默认值",
    "settings.restoreDefault": "恢复默认",
    "settings.reloadRequired": "需重载插件",
    "settings.dangerTitle": "确认保存危险配置？",
    "settings.dangerKeepOriginal": "记忆整合会直接删除被合并的旧记忆，无法恢复。",
    "settings.dangerAutoCleanup": "自动清理会永久删除久远且低重要性的记忆。",
    "settings.dangerGraphOff": "关闭图记忆会停用图谱检索与图谱视图。",
    "settings.saveCancelled": "已取消保存",
    "settings.searchPlaceholder": "搜索配置项…",
    "settings.noMatches": "没有匹配的配置项",
    "settings.advancedTitle": "高级设置",
    "settings.tabModified": "非默认项",
    "settings.help": "详细说明",
    "settings.pace": "记忆频率",
    "settings.sharing": "共享范围",
    "settings.capture": "记录偏好",
    "settings.light": "精简",
    "settings.balanced": "均衡",
    "settings.detailed": "详细",
    "settings.presetDetail": "{0} 轮 · {1} 条",
    "settings.rounds": "每隔多少轮总结",
    "settings.roundsHint": "一问一答算一轮。轮数越大，总结越少。",
    "settings.amount": "每次最多召回几条",
    "settings.amountHint": "设为 0 可关闭自动召回。",
    "settings.scope": "谁可以共享记忆",
    "settings.scopeHint": "切换后不会自动迁移已有记忆。",
    "settings.scope_legacy": "沿用原设置 · {0}",
    "settings.on": "开启",
    "settings.off": "关闭",
    "settings.scope_session": "每个会话独立",
    "settings.scope_user": "同一用户跨会话共享",
    "settings.scope_global": "所有人共享",
    "settings.persona": "按人格分别召回",
    "settings.personaHint": "只查找当前人格的记忆。",
    "settings.group": "记录全部群聊消息",
    "settings.groupHint": "包括没有提及机器人的发言。",
    "settings.profile": "维护用户档案",
    "settings.profileHint": "从对话中整理长期偏好和个人信息。",
    "merge.selected": "合并并归档原记忆",
    "merge.busy": "正在合并…",
    "merge.done": "已合并为记忆 #{0}，原记忆已归档",
    "settings.quickTitle": "常用设置",
    "settings.matchesCount": "找到 {0} 项匹配",
    "settings.clearSearch": "清除搜索",
    "settings.noModified": "当前配置项均为默认值",
    "settings.modifiedBadge": "已修改",
    "settings.catOther": "其他配置",
    "settings.catMemory": "记忆生成与生命周期",
    "settings.catRecall": "召回与工具",
    "settings.catGraph": "图谱与原子",
    "settings.catScope": "访问与隔离",
    "settings.catSystem": "系统与维护",
    "stats.total": "总记忆",
    "stats.active": "活跃",
    "stats.archived": "已归档",
    "stats.deleted": "已删除",
    "stats.sessions": "活跃会话",
    "stats.graphNodes": "图谱节点",
    "stats.atoms": "原子记忆",
    "filter.keyword": "关键字（支持 memory_id / 内容搜索）",
    "filter.sessionId": "会话 ID（可选）",
    "filter.statusAll": "全部状态",
    "filter.statusActive": "活跃",
    "filter.statusArchived": "已归档",
    "filter.statusDeleted": "已删除",
    "filter.typeAll": "全部类型",
    "filter.allPersonas": "全部人设",
    "filter.defaultPersona": "默认人设",
    "filter.apply": "筛选",
    "sort.createdDesc": "最新创建",
    "sort.createdAsc": "最早创建",
    "sort.updatedDesc": "最近更新",
    "sort.importanceDesc": "重要性高到低",
    "sort.importanceAsc": "重要性低到高",
    "sort.typeAsc": "类型 A-Z",
    "table.id": "记忆 ID",
    "table.summary": "摘要",
    "table.type": "类型",
    "table.importance": "重要性",
    "table.status": "状态",
    "table.created": "创建时间",
    "table.noData": "暂无数据",
    "table.updated": "更新于 {0}",
    "table.consolidated": "整合 {0}",
    "table.consolidatedTitle": "由记忆整合合并产生",
    "pagination.prev": "上一页",
    "pagination.next": "下一页",
    "delete.confirmTitle": "确认删除？",
    "delete.confirmMsg": "即将删除 {0} 条记忆。\n此操作无法撤销！\n\n点击\"确定\"继续删除，点击\"取消\"保留。",
    "delete.selected": "删除所选 ({0})",
    "delete.selectedTitle": "删除当前页中选中的记忆",
    "delete.selectAll": "选择当前页全部记忆",
    "delete.selectOne": "选择记忆 #{0}",
    "delete.partialFailed": "部分删除失败：成功 {0} 条，失败 {1} 条\n失败ID: {2}",
    "delete.success": " 已成功删除 {0} 条记忆",
    "delete.error": "删除失败，请稍后重试",
    "batchEdit.button": "批量编辑 ({0})",
    "batchEdit.title": "批量编辑 {0} 条记忆",
    "batchEdit.field": "编辑字段",
    "batchEdit.importance": "重要性",
    "batchEdit.status": "状态",
    "batchEdit.type": "类型",
    "batchEdit.value": "新值",
    "batchEdit.typePlaceholder": "如 FACT / EVENT / PREFERENCE",
    "batchEdit.apply": "应用",
    "batchEdit.success": "已成功更新 {0} 条记忆",
    "batchEdit.partialFailed": "部分更新失败：成功 {0} 条，失败 {1} 条",
    "batchEdit.error": "批量编辑失败，请稍后重试",
    "batchEdit.valueRequired": "请输入新值",
    "batchEdit.importanceRange": "重要性必须在 0-10 之间",
    "transfer.formatTitle": "导出文件格式",
    "transfer.duplicateTitle": "导入重复项处理方式",
    "transfer.skipDuplicates": "跳过重复",
    "transfer.allowDuplicates": "允许重复",
    "transfer.export": "导出",
    "transfer.import": "导入",
    "transfer.exportTitle": "有选中项时导出所选，否则导出全部",
    "transfer.importTitle": "导入 JSON 或 CSV 记忆文件",
    "transfer.exportSuccess": "已导出 {0} 条记忆",
    "transfer.exportTruncated": "数据量较大：已导出前 {0} 条（共 {1} 条），可用筛选或减少选中后分批导出。",
    "transfer.importPreviewTitle": "确认导入记忆",
    "transfer.importPreview": "有效 {0} 条，计划导入 {1} 条，重复 {2} 条，无效 {3} 条，需要 LLM 总结 {4} 条。",
    "transfer.importSuccess": "已导入 {0} 条，跳过重复 {1} 条，失败 {2} 条",
    "transfer.sessionRemapped": "；已映射旧会话 ID {0} 条",
    "transfer.fileTooLarge": "导入文件不能超过 50 MiB",
    "transfer.failed": "记忆导入或导出失败",
    "detail.source": "来源",
    "detail.status": "状态",
    "detail.importance": "重要性",
    "detail.type": "类型",
    "detail.created": "创建时间",
    "edit.updateFailed": "更新失败",
    "status.active": "活跃",
    "status.archived": "已归档",
    "status.deleted": "已删除",
    "type.general": "通用",
    "type.fact": "事实",
    "type.factual": "事实",
    "type.preference": "偏好",
    "type.event": "事件",
    "type.episodic": "事件",
    "type.relational": "关系",
    "type.planned": "计划",
    "type.opinion": "观点",
    "graph.queryPh": "搜索人物、主题或记忆",
    "graph.sessionPh": "按会话 ID 筛选",
    "graph.searchBtn": "检索图谱",
    "graph.focusOnGraph": "在图谱中定位",
    "graph.overviewBtn": "全量图谱",
    "graph.limitedBtn": "受限概览",
    "graph.viewMode": "图谱维度",
    "graph.view2d": "2D",
    "graph.view3d": "3D",
    "graph.resetView": "重置视角",
    "graph.nodeList": "节点列表",
    "graph.nodeListTitle": "图谱节点列表",
    "graph.nodeListEmpty": "当前视图没有节点",
    "graph.canvasAria": "知识图谱画布：{0} 个节点，{1} 条关系",
    "graph.allRelations": "全部关系",
    "graph.pauseMotion": "暂停运转",
    "graph.resumeMotion": "继续运转",
    "graph.searchPh": "搜索记忆",
    "graph.scopePh": "会话",
    "graph.renderFail": "图谱加载失败",
    "graph.controls2d": "拖动平移或移动节点，滚轮或双指缩放",
    "graph.nodes": "节点",
    "graph.edges": "关系",
    "graph.nodeTopic": "主题",
    "graph.nodePerson": "人物",
    "graph.nodeFact": "事实",
    "graph.nodeSummary": "摘要",
    "graph.nodeUnknown": "节点",
    "graph.scoreDocKW": "文档关键词",
    "graph.scoreDocVec": "文档向量",
    "graph.scoreGraphKW": "图关键词",
    "graph.scoreGraphVec": "图向量",
    "graph.disabledMsg": "当前实例未启用图记忆功能，请先开启图记忆并完成索引。",
    "graph.errorFetch": "无法加载图谱概览",
    "graph.canvasEmpty": "当前范围内暂无可视化图数据。",
    "graph.loadingOverview": "正在加载图谱概览...",
    "graph.layouting": "正在生成图谱布局...",
    "graph.queryResult": "检索结果 · {0} 个节点 · {1} 条关系",
    "graph.loadingQuery": "正在检索\"{0}\"相关图谱...",
    "graph.loadingFocus": "正在聚焦记忆 #{0} 的关系图...",
    "graph.fullGraphConfirm": "全量图谱可能包含大量节点，加载时间较长并可能被服务端截断，是否继续？",
    "graph.loadingFullGraph": "正在加载全量图谱（{0}s）...",
    "graph.cancelled": "已取消加载",
    "graph.queryFail": "图谱检索失败",
    "graph.focusFail": "定位记忆失败",
    "graph.legendEmpty": "暂无图谱连接",
    "graph.nodeMeta": "{0} 条记忆 · {1} 条连接",
    "graph.unnamedNode": "未命名节点",
    "graph.bridgeError": "当前页面必须运行在 AstrBot 官方插件视图内。",
    "first.title": "让我们记住第一件事",
    "first.hint": "试着告诉机器人“周六上午十点在星野书店见”。聊几轮后，管理员可发送 /lmem summarize 立即总结。",
    "first.guide": "使用指南",
    "first.skip": "直接查看图谱",
    "recall.scores": "查看评分",
    "recall.word": "关键词匹配",
    "recall.meaning": "语义相近",
    "recall.graph": "图谱关联",
    "recall.ms": "耗时 {0} 毫秒",
    "recall.suggest": "试试记忆里的关键词，或清空会话筛选。",
    "recall.queryPh": "输入查询语句测试召回效果",
    "recall.kLabel": "结果数 (k)",
    "recall.sessionLabel": "会话 ID (可选)",
    "recall.sessionPh": "输入会话 ID 以过滤特定会话的记忆（支持多种格式）",
    "recall.searchBtn": "执行召回",
    "recall.resultsCount": "{0} 条结果",
    "recall.empty": "暂无召回结果 · 请输入查询内容并执行召回",
    "recall.noMatch": "未找到匹配的记忆",
    "recall.enterQuery": "请输入查询内容",
    "recall.fail": "召回失败",
    "recall.timeElapsed": "耗时 {0} 秒",
    "recall.resultId": "记忆 ID:",
    "recall.resultScore": "综合得分:",
    "bridge.error": "当前页面必须运行在 AstrBot 官方插件视图内",
    "misc.requestFailed": "请求失败",
    "misc.statsFail": "获取统计信息失败",
    "misc.fetchMemoriesFail": "获取记忆失败",
    "notReady.message": "插件尚未初始化完成：请在 AstrBot 配置中启用 Embedding Provider，保存后等待初始化完成。",
    "system.importanceDistribution": "重要性分布",
    "system.atomTypes": "原子类型",
    "system.sessionsTitle": "会话（按记忆条数）",
    "system.versionBackups": "版本备份",
    "system.noSessions": "暂无会话",
    "system.noBackups": "暂无备份",
    "system.noAtoms": "暂无原子数据",
    "system.files": "个文件",
    "system.memories": "条记忆",
    "system.fetchFailed": "获取系统数据失败",
    "system.atomFactual": "事实",
    "system.atomEpisodic": "事件",
    "system.atomRelational": "关系",
    "system.atomPlanned": "计划",
    "system.consolidationTitle": "记忆整合",
    "system.consolidatedCount": "已整合",
    "system.consolidationRun": "立即整合",
    "system.consConfirmTitle": "确认执行记忆整合？",
    "system.consConfirmMessage": "将立即执行一轮整合：按当前配置合并记忆，并归档或删除原始记忆。",
    "system.consStatus": "状态",
    "system.consTrigger": "触发",
    "system.consTriggerDaily": "每日",
    "system.consTriggerReflection": "反思时",
    "system.consGranularity": "粒度",
    "system.consGranularitySession": "同会话",
    "system.consGranularitySemantic": "语义聚类",
    "system.consKeep": "旧记忆",
    "system.consKeepArchive": "归档",
    "system.consKeepDelete": "删除",
    "system.consRunning": "整合中...",
    "system.consSkipped": "已跳过（未启用或冷却中）",
    "system.consResult": "整合完成：{0} 组、合并 {1} 条、归档 {2}、删除 {3}、失败 {4}",
    "system.consNoCandidates": "没有可整合的候选",
    "atom.entity": "实体",
    "atom.event": "事件",
    "atom.preference": "偏好",
    "atom.topic": "主题",
    "detail.content": "内容",
    "detail.metadata": "元数据",
    "detail.graphContext": "知识图谱关联",
    "detail.keyFacts": "关键事实",
    "detail.topics": "主题",
    "detail.editHistory": "编辑历史",
    "detail.editBtn": "编辑",
    "detail.resummarizeBtn": "重新总结",
    "detail.sourceMessages": "原始消息（{0} 条）",
    "detail.consolidatedFrom": "来源记忆（整合自 {0} 条）",
    "detail.resummarizeSuccess": "已重新总结（新 ID：{0}）",
    "detail.resummarizeFailed": "重新总结失败",
    "detail.deleteBtn": "删除",
    "detail.saveBtn": "保存修改",
    "detail.cancelBtn": "取消",
    "detail.memoryTitle": "记忆 #{0}",
    "detail.sessionId": "会话 ID",
    "detail.personaId": "人格 ID",
    "origin.agent": "Agent 写入",
    "origin.import": "导入",
    "origin.resummarize": "重新总结",
    "origin.auto": "自动总结",
    "detail.memorizeReason": "记忆原因",
    "detail.previousId": "原记忆 ID",
    "detail.botMessage": "机器人",
    "detail.qualityLow": "摘要质量偏低",
    "detail.loadFailed": "详情加载失败，显示本地缓存",
    "detail.updated": "更新时间",
    "detail.updateReason": "更新原因（可选）",
    "detail.reasonPh": "说明本次更新的原因",
    "detail.contentHint": "编辑内容、主题或关键事实将创建新记忆（ID会变更）",
    "detail.noChanges": "没有检测到修改",
    "detail.contentRequired": "记忆内容不能为空",
    "detail.contentUpdated": "内容已更新（新 ID：{0}）",
    "detail.topicsUpdated": "主题已更新",
    "detail.keyFactsUpdated": "关键事实已更新",
    "detail.statusUpdated": "状态 → {0}",
    "detail.typeUpdated": "类型 → {0}",
    "detail.importanceUpdated": "重要性 → {0}",
    "detail.nodeMemories": "关联记忆",
    "detail.nodeDegree": "连接度",
    "detail.nodeEntries": "条目",
    "detail.nodeWeight": "权重",
    "confirm.deleteTitle": "确认删除？",
    "confirm.deleteMessage": "即将删除记忆 #{0}。此操作无法撤销。",
    "memory.deleted": "记忆已删除",
    "memory.deleteFailed": "删除记忆失败",
    "graph2d.moduleFail": "2D 图谱模块未加载，请刷新页面重试。",
    "prompt.fetchFailed": "加载提示词列表失败",
    "prompt.noPrompts": "暂无提示词数据",
    "prompt.customized": "已自定义",
    "prompt.variables": "可用变量",
    "prompt.edit": "编辑",
    "prompt.customizedStatus": "（已自定义）",
    "prompt.defaultStatus": "（使用默认）",
    "prompt.saved": "提示词已保存",
    "prompt.saveFailed": "保存提示词失败",
    "prompt.loadFailed": "加载提示词详情失败",
    "prompt.reset": "载入默认内容",
    "prompt.resetDone": "已恢复为默认值",
    "prompt.resetFailed": "恢复默认失败",
    "prompt.defaultFilledStatus": "（待保存：默认内容）",
    "prompt.jsonRequired": "此模板必须要求 LLM 输出 JSON 格式，修改可能导致记忆功能失效"
  };

  const PACKS = { zh: MSG_ZH };
  const EXTRA = {};
  const loadingPacks = new Set();

  /* ---- Engine ---- */
  let currentLang = "zh";

  function getBridgeLocale() {
    try {
      const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
      if (bridge) {
        const ctx = bridge.getContext();
        if (ctx && ctx.locale) {
          const lang = String(ctx.locale).split("-")[0];
          if (SUPPORTED.includes(lang)) return lang;
        }
      }
    } catch (_) { /* ignore */ }
    return null;
  }

  function detectLanguage() {
    try {
      const params = new URLSearchParams(window.location.search);
      const langParam = params.get("lang");
      if (langParam && SUPPORTED.includes(langParam)) {
        urlLanguageOverride = true;
        return langParam;
      }
    } catch (_) { /* ignore */ }

    try {
      const stored = localStorage.getItem(LANG_KEY);
      if (stored && SUPPORTED.includes(stored)) return stored;
    } catch (_) { /* ignore */ }

    const bridgeLocale = getBridgeLocale();
    if (bridgeLocale) return bridgeLocale;

    try {
      const nav = (navigator.language || "").split("-")[0];
      if (SUPPORTED.includes(nav)) return nav;
    } catch (_) { /* ignore */ }

    return "zh";
  }

  function loadLocalePack(lang) {
    if (!lang || lang === "zh" || PACKS[lang] || loadingPacks.has(lang)) return;
    if (typeof document === "undefined" || !document.head || typeof document.createElement !== "function") {
      return;
    }
    loadingPacks.add(lang);
    try {
      const script = document.createElement("script");
      const base = document.baseURI || (window.location && window.location.href) || "";
      script.src = base ? new URL("./assets/i18n-" + lang + ".min.js", base).href : "./assets/i18n-" + lang + ".min.js";
      script.async = true;
      script.onerror = function () {
        loadingPacks.delete(lang);
      };
      document.head.appendChild(script);
    } catch (_) {
      loadingPacks.delete(lang);
    }
  }

  function listenBridgeLocale() {
    try {
      const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
      if (!bridge || typeof bridge.onContext !== "function") return;
      bridge.onContext(function (ctx) {
        if (!ctx || !ctx.locale) return;
        const lang = String(ctx.locale).split("-")[0];
        let hasLocalOverride = false;
        try {
          hasLocalOverride = SUPPORTED.includes(localStorage.getItem(LANG_KEY));
        } catch (_) { /* ignore */ }
        if (!urlLanguageOverride && !hasLocalOverride && SUPPORTED.includes(lang) && lang !== currentLang) {
          window.setLanguage(lang, { persist: false, source: "bridge" });
        }
      });
    } catch (_) { /* ignore */ }
  }

  /**
   * @param {string} key
   * @param {...(string|number)} args - positional replacements for {0}, {1}, ...
   */
  window.t = function (key, ...args) {
    const pack = PACKS[currentLang];
    const extra = EXTRA[key];
    let template =
      (pack && pack[key]) ||
      (extra && (extra[currentLang] || extra.zh)) ||
      MSG_ZH[key] ||
      key;
    args.forEach((arg, i) => {
      template = template.replaceAll("{" + i + "}", String(arg ?? ""));
    });
    return template;
  };

  window.setLanguage = function (lang, options = {}) {
    if (!SUPPORTED.includes(lang)) return;
    currentLang = lang;
    if (options.persist !== false) {
      try { localStorage.setItem(LANG_KEY, lang); } catch (_) { /* ignore */ }
    }
    document.documentElement.setAttribute("lang", languageTag(lang));
    if (!PACKS[lang]) {
      loadLocalePack(lang);
    }
    applyI18n();
    window.dispatchEvent(new CustomEvent("languagechange", { detail: { lang, source: options.source || "local" } }));
  };

  window.getLanguage = function () {
    return currentLang;
  };

  /**
   * 独立语言包脚本加载完成后的注册入口（由 assets/i18n-<lang>.min.js 调用）。
   * @param {string} lang
   * @param {Object<string, string>} messages
   */
  window.lmRegisterLocale = function (lang, messages) {
    if (!SUPPORTED.includes(lang) || !messages || typeof messages !== "object") return;
    PACKS[lang] = Object.assign({}, PACKS[lang], messages);
    loadingPacks.delete(lang);
    if (currentLang === lang) {
      applyI18n();
      window.dispatchEvent(new CustomEvent("languagechange", { detail: { lang, source: "locale-pack" } }));
    }
  };

  /**
   * 懒加载页面在首次进入时注册自己的文案（主表保持首屏最小）。
   * @param {Object<string, {zh:string,en:string,ru:string,ja:string}>} messages
   */
  window.lmRegisterMessages = function (messages) {
    if (!messages || typeof messages !== "object") return;
    Object.keys(messages).forEach(function (key) {
      EXTRA[key] = Object.assign({}, EXTRA[key], messages[key]);
    });
    applyI18n();
  };

  function applyI18n() {
    // data-i18n → textContent
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = window.t(el.getAttribute("data-i18n"));
    });
    // data-i18n-placeholder → placeholder
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", window.t(el.getAttribute("data-i18n-placeholder")));
    });
    // data-i18n-title → title
    document.querySelectorAll("[data-i18n-title]").forEach((el) => {
      el.setAttribute("title", window.t(el.getAttribute("data-i18n-title")));
    });
    // data-i18n-aria → aria-label
    document.querySelectorAll("[data-i18n-aria]").forEach((el) => {
      el.setAttribute("aria-label", window.t(el.getAttribute("data-i18n-aria")));
    });
  }

  /** 把界面语言映射到 <html lang>；ja 之前漏掉会回落成 en。 */
  function languageTag(lang) {
    return lang === "zh" ? "zh-CN" : lang === "ru" ? "ru" : lang === "ja" ? "ja" : "en";
  }

  // bootstrap
  currentLang = detectLanguage();
  document.documentElement.setAttribute("lang", languageTag(currentLang));
  if (currentLang !== "zh") {
    loadLocalePack(currentLang);
  }
  document.addEventListener("DOMContentLoaded", () => {
    applyI18n();
    listenBridgeLocale();
  });
})();
