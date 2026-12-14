import test from "node:test";
import assert from "node:assert/strict";

import { SettingsPage } from "../../pages/dashboard/modules/settings-page.js";

function createDocumentStub(container) {
  return {
    getElementById(id) {
      if (id === "settings-container") return container;
      return null;
    },
  };
}

const sections = [
  {
    key: "recall_engine",
    title: "Recall",
    fields: [
      {
        path: "recall_engine.top_k",
        label: "Top K",
        hint: "Number of memories",
        type: "int",
        value: 5,
        min: 0,
        max: 50,
        step: 1,
      },
      {
        path: "recall_engine.max_k",
        label: "Max K",
        hint: "Agent result limit",
        type: "int",
        value: 10,
        min: 1,
        max: 50,
        step: 1,
      },
    ],
  },
  {
    key: "backup_settings",
    title: "Backup",
    fields: [
      {
        path: "backup_settings.enabled",
        label: "Enable backups",
        hint: "",
        type: "bool",
        value: true,
      },
    ],
  },
];

function createPage(container) {
  globalThis.document = createDocumentStub(container);
  globalThis.window = {
    t(key, value) {
      return value ? `${key}:${value}` : key;
    },
  };
  const page = new SettingsPage({}, { get: async () => ({ sections }) });
  page.sections = structuredClone(sections);
  return page;
}

test("settings open on common fields only", () => {
  const container = { innerHTML: "" };
  const page = createPage(container);

  page.render();

  assert.match(container.innerHTML, /class="settings-quick"/);
  assert.match(container.innerHTML, /settings\.quickTitle/);
  assert.doesNotMatch(container.innerHTML, /backup_settings.enabled/);
  assert.doesNotMatch(container.innerHTML, /data-section="recall_engine"/);
  assert.doesNotMatch(container.innerHTML, /<details[^>]* open/);

  assert.equal(
    (container.innerHTML.match(/data-setting-path="recall_engine\.top_k"/g) || []).length,
    1
  );
});

test("search filters fields and expands matching categories", () => {
  const container = { innerHTML: "" };
  const page = createPage(container);
  page._query = "max";

  page.render();

  assert.doesNotMatch(container.innerHTML, /backup_settings/);
  assert.match(container.innerHTML, /data-section="recall_engine"/);
  assert.match(container.innerHTML, /recall_engine\.max_k/);
});


test("adapter selection shows shared members and preserves an untouched legacy policy", () => {
  global.window = { t: key => key };
  const page = new SettingsPage({}, {});
  const html = page.renderField({path: "filtering_settings.shared_adapter_ids", type: "adapter-list", value: ["qq-a"], label: "Shared adapters", options: ["qq-a", "wechat-a"], option_labels: ["QQ", "WeChat"]});
  assert.match(html, /value="qq-a" checked/);
  assert.doesNotMatch(html, /value="wechat-a" checked/);
  const element = {dataset: {settingPath: "filtering_settings.shared_adapter_ids", type: "adapter-list", original: "null"}, querySelectorAll: () => [{value: "qq-a"}]};
  global.document = {querySelectorAll: () => [element]};
  assert.equal(page.collectValues()[element.dataset.settingPath], null);
  element.dataset.edited = "1";
  assert.deepEqual(page.collectValues()[element.dataset.settingPath], ["qq-a"]);
});

test("schema text fields render as textareas while numeric fields stay number inputs", () => {
  globalThis.window = { t: (key) => key };
  const page = new SettingsPage({}, {});
  const textHtml = page.renderField({
    path: "access_control.identity_aliases",
    label: "Aliases",
    hint: "每行一个",
    type: "text",
    value: "telegram:1=小明\nqq:2=小红",
    default: "",
  });
  assert.match(textHtml, /<textarea[^>]*data-setting-path="access_control\.identity_aliases"/);
  assert.match(textHtml, /telegram:1=小明/);
  assert.doesNotMatch(textHtml, /<input[^>]*type="text"/);

  const numberHtml = page.renderField({
    path: "recall_engine.top_k",
    label: "Top K",
    type: "int",
    value: 5,
    default: 5,
  });
  assert.match(numberHtml, /type="number"/);
  assert.doesNotMatch(numberHtml, /textarea/);
});

test("fields expose schema defaults, restore buttons and reload hints", () => {
  globalThis.window = { t: (key) => key };
  const page = new SettingsPage({}, {});
  const html = page.renderField({
    path: "agent_tools.enable_agentic_recall_beta",
    label: "Beta recall",
    hint: "保存并成功重载插件后生效",
    type: "bool",
    value: true,
    default: false,
  });

  assert.match(html, /class="settings-default"/);
  assert.match(html, /settings\.defaultValue/);
  assert.match(html, /data-default="false"/);
  assert.match(html, /data-reset-path="agent_tools\.enable_agentic_recall_beta"/);
  assert.match(html, /settings-reload-badge/);
  assert.match(html, /settings\.reloadRequired/);

  const plain = page.renderField({ path: "recall_engine.max_k", label: "Max", type: "int", value: 10 });
  assert.doesNotMatch(plain, /settings-reload-badge/, "普通字段不应出现重载徽标");
  assert.doesNotMatch(plain, /settings-default/, "没有 schema default 的字段不显示默认值行");

  const numeric = { value: "" };
  page._applyDefault(numeric, "int", 5);
  assert.equal(numeric.value, 5);
  const booleanControl = { checked: false };
  page._applyDefault(booleanControl, "bool", true);
  assert.equal(booleanControl.checked, true);
});

test("dirty tracking compares the current form to the loaded baseline", async () => {
  globalThis.window = { t: (key) => key };
  const page = new SettingsPage({}, {});
  const control = { dataset: { settingPath: "recall_engine.top_k", type: "int" }, value: "5" };
  globalThis.document = { querySelectorAll: () => [control] };
  try {
    page._baseline = JSON.stringify({ "recall_engine.top_k": 5 });
    assert.equal(page.hasUnsavedChanges(), false);

    control.value = "9";
    assert.equal(page.hasUnsavedChanges(), true);

    control.value = "5";
    assert.equal(page.hasUnsavedChanges(), false);

    page._busy = true;
    assert.equal(await page.canLeave(), false, "保存中不允许离开");
  } finally {
    delete globalThis.document;
  }
});

function createSavePage(postImpl) {
  const feedbackBar = {
    hidden: true,
    classes: new Set(),
    classList: {
      toggle(name, enabled) {
        if (enabled) feedbackBar.classes.add(name);
        else feedbackBar.classes.delete(name);
      },
    },
  };
  const feedbackLabel = { textContent: "" };
  const saveButton = { disabled: false };
  const elements = {
    "settings-save-btn": saveButton,
    "settings-feedback": feedbackBar,
    "settings-feedback-message": feedbackLabel,
  };
  const toasts = [];
  globalThis.window = {
    t: (key, ...args) => (args.length ? `${key}:${args.join(",")}` : key),
    lmShowToast: (message, isError) => toasts.push({ message, isError }),
  };
  globalThis.document = {
    getElementById: (id) => elements[id] || null,
    querySelectorAll: () => [
      {
        dataset: { settingPath: "memory_consolidation.keep_original", type: "string" },
        value: "delete",
      },
    ],
  };
  const posts = [];
  const page = new SettingsPage(
    {},
    {
      post: async (...args) => {
        posts.push(args);
        return postImpl ? postImpl() : {};
      },
      get: async () => ({ sections: [] }),
    }
  );
  page._baseline = JSON.stringify({ "memory_consolidation.keep_original": "archive" });
  return { page, feedbackBar, feedbackLabel, saveButton, posts, toasts };
}

test("cancelling the dangerous-change confirmation does not submit", async () => {
  const env = createSavePage();
  try {
    env.page._confirmDangerousChanges = async () => false;
    await env.page.save();

    assert.equal(env.posts.length, 0, "取消确认后不得提交");
    assert.equal(env.feedbackLabel.textContent, "settings.saveCancelled");
    assert.equal(env.saveButton.disabled, false, "取消后按钮恢复可用");
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});

test("confirming the dangerous change submits and reports success", async () => {
  const env = createSavePage();
  try {
    let confirmedValues = null;
    env.page._confirmDangerousChanges = async (values) => {
      confirmedValues = values;
      return true;
    };
    await env.page.save();

    assert.deepEqual(confirmedValues, { "memory_consolidation.keep_original": "delete" });
    assert.equal(env.posts.length, 1);
    assert.equal(env.posts[0][0], "config/update");
    assert.equal(env.feedbackLabel.textContent, "settings.saved");
    assert.equal(env.feedbackBar.hidden, false);
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});

test("save failure renders an error feedback bar", async () => {
  const env = createSavePage(() => {
    throw new Error("backend exploded");
  });
  try {
    env.page._confirmDangerousChanges = async () => true;
    await env.page.save();

    assert.equal(env.feedbackLabel.textContent, "backend exploded");
    assert.equal(env.feedbackBar.hidden, false);
    assert.equal(env.feedbackBar.classes.has("is-error"), true);
    assert.equal(env.toasts.at(-1).isError, true);
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});

test("saving includes a reset hidden by modified-only and an edit hidden by search", async () => {
  const delay = "example.delay";
  const retries = "example.retries";
  const limit = "example.limit";
  const fields = [
    { path: delay, label: "Delay", type: "float", value: 0.25, default: 0.5 },
    { path: retries, label: "Retries", type: "int", value: 2, default: 3 },
    { path: limit, label: "Limit", type: "int", value: 4, default: 5 },
  ];
  const controls = fields.map((field) => ({
    dataset: { settingPath: field.path, type: field.type },
    value: String(field.value),
  }));
  const listeners = {};
  const container = {
    dataset: {},
    innerHTML: "",
    addEventListener(type, listener) { listeners[type] = listener; },
    querySelector(selector) {
      return controls.find((control) => selector.includes(control.dataset.settingPath));
    },
  };
  globalThis.window = { t: (key) => key };
  globalThis.document = {
    getElementById: (id) => id === "settings-container" ? container : null,
    querySelectorAll: () => controls.filter((control) =>
      container.innerHTML.includes(`data-setting-path="${control.dataset.settingPath}"`)
    ),
  };
  const posts = [];
  const page = new SettingsPage({}, {
    get: async () => ({ sections: [{ key: "example", title: "Example", fields }] }),
    post: async (route, body) => {
      posts.push({ route, body });
      for (const field of fields) {
        if (Object.hasOwn(body.values, field.path)) {
          field.value = body.values[field.path];
        }
      }
    },
  });

  try {
    page._activeTab = "modified";
    await page.fetch();
    assert.equal(page.hasUnsavedChanges(), false);

    const reset = { dataset: { resetPath: delay, resetType: "float", default: "0.5" } };
    await listeners.click({
      target: { closest: (selector) => selector === "[data-reset-path]" ? reset : null },
    });
    assert.doesNotMatch(container.innerHTML, /data-setting-path="example\.delay"/);
    assert.equal(page.hasUnsavedChanges(), true);

    controls[1].value = "7";
    listeners.input({ target: { closest: () => controls[1] } });
    page._query = "limit";
    page.render();
    assert.doesNotMatch(container.innerHTML, /data-setting-path="example\.retries"/);
    await page.save();

    assert.deepEqual(posts, [{ route: "config/update", body: { values: { [delay]: 0.5, [retries]: 7 } } }]);
    assert.equal(JSON.parse(page._baseline)[delay], 0.5);
    assert.equal(JSON.parse(page._baseline)[limit], 4);
    assert.equal(page.hasUnsavedChanges(), false);
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});

test("hidden drafts retain types and get validated when saved", () => {
  const page = new SettingsPage({}, {});
  page.sections = [{ fields: [
    { path: "limit", type: "int" },
    { path: "enabled", type: "bool" },
    { path: "tags", type: "list" },
  ] }];
  globalThis.document = { querySelectorAll: () => [] };
  try {
    page._formValues = { limit: "5", enabled: false, tags: [] };
    assert.deepEqual(page.collectValues(), { limit: 5, enabled: false, tags: [] });
    page._formValues.limit = "5.5";
    assert.throws(() => page.collectValues(), /limit/);
    page._formValues.limit = "5";
    page._formValues.tags = "{unfinished";
    assert.throws(() => page.collectValues(), /tags/);
  } finally {
    delete globalThis.document;
  }
});

test("editing a filtered-out field still counts as dirty", () => {
  globalThis.window = { t: (key) => key };
  const page = new SettingsPage({}, {});
  globalThis.document = {
    querySelectorAll: () => [
      { dataset: { settingPath: "recall_engine.max_k", type: "int" }, value: "10" },
    ],
  };
  try {
    page._baseline = JSON.stringify({ "recall_engine.top_k": 5, "recall_engine.max_k": 10 });
    page._formValues = { "recall_engine.top_k": 9 }; // 已被搜索条件隐藏的字段
    assert.equal(page.hasUnsavedChanges(), true);

    page._formValues = {};
    assert.equal(page.hasUnsavedChanges(), false);
  } finally {
    delete globalThis.document;
  }
});

test("list textareas keep raw JSON while editing instead of double-encoding", () => {
  globalThis.window = { t: (key) => key };
  const page = new SettingsPage({}, {});
  const html = page.renderField({
    path: "some.list_field",
    label: "List",
    type: "list",
    value: "[1, 2]",
    default: [],
  });
  assert.match(html, />\[1, 2\]</);
  assert.doesNotMatch(html, /&quot;\[1, 2\]&quot;/);

  page._rememberValue({
    dataset: { settingPath: "some.list_field", type: "list" },
    value: "[3]",
  });
  assert.deepEqual(page._formValues["some.list_field"], [3]);
});

test("dangerous-change detection only fires for risky transitions", async () => {
  globalThis.window = { t: (key) => key };
  globalThis.document = { getElementById: () => null };
  const page = new SettingsPage({}, {});
  try {
    page._baseline = JSON.stringify({
      "memory_consolidation.keep_original": "archive",
      "forgetting_agent.auto_cleanup_enabled": false,
      "graph_memory.enabled": true,
    });
    assert.equal(
      await page._confirmDangerousChanges({
        "memory_consolidation.keep_original": "archive",
        "forgetting_agent.auto_cleanup_enabled": false,
        "graph_memory.enabled": true,
      }),
      true,
      "未改变危险项时直接放行"
    );
    assert.equal(
      await page._confirmDangerousChanges({
        "memory_consolidation.keep_original": "delete",
        "forgetting_agent.auto_cleanup_enabled": false,
        "graph_memory.enabled": true,
      }),
      false,
      "危险切换需要确认（测试环境没有 dialog 时按取消）"
    );
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});

test("settings category tab switching filters to specific category", () => {
  const container = { innerHTML: "" };
  const page = createPage(container);

  page._activeTab = "advanced";
  page.render();

  assert.match(container.innerHTML, /data-section="recall_engine"/);
  assert.doesNotMatch(container.innerHTML, /data-section="backup_settings"/);
  assert.match(container.innerHTML, /recall_engine\.top_k/);
  assert.match(container.innerHTML, /recall_engine\.max_k/);
});

test("settings modified-only filter shows only changed values", () => {
  const container = { innerHTML: "" };
  const page = createPage(container);

  page.sections[0].fields[0].default = 5;
  page.sections[0].fields[0].value = 9;
  page.sections[0].fields[1].default = 10;
  page.sections[0].fields[1].value = 10;

  page._activeTab = "modified";
  page.render();

  assert.match(container.innerHTML, /recall_engine\.top_k/);
  assert.doesNotMatch(container.innerHTML, /recall_engine\.max_k/);
  assert.match(container.innerHTML, /settings\.modifiedBadge/);
});

test("group-list defaults to unchecked, collects checked items, and resets to default", () => {
  globalThis.window = { t: (key) => key };
  const page = new SettingsPage({}, {});
  try {
    for (const emptyValue of [[], null, undefined]) {
      const html = page.renderField({
        path: "filtering_settings.group_blacklist",
        type: "group-list",
        value: emptyValue,
        default: [],
        label: "Group blacklist",
        options: ["10001", "10002"],
        option_labels: ["Group A", "Group B"],
      });
      assert.doesNotMatch(html, /checked/, `value=${String(emptyValue)} 不应勾选任何群`);
    }

    const selectedHtml = page.renderField({
      path: "filtering_settings.group_blacklist",
      type: "group-list",
      value: ["10002"],
      default: [],
      label: "Group blacklist",
      options: ["10001", "10002"],
      option_labels: ["Group A", "Group B"],
    });
    assert.doesNotMatch(selectedHtml, /value="10001" checked/);
    assert.match(selectedHtml, /value="10002" checked/);

    const groupElement = {
      dataset: { settingPath: "filtering_settings.group_blacklist", type: "group-list", original: "set" },
      querySelectorAll: () => [{ value: "10002" }],
    };
    const adapterElement = {
      dataset: { settingPath: "filtering_settings.shared_adapter_ids", type: "adapter-list", original: "null" },
      querySelectorAll: () => [{ value: "qq-a" }],
    };
    globalThis.document = { querySelectorAll: () => [groupElement, adapterElement] };

    const collected = page.collectValues();
    assert.deepEqual(collected["filtering_settings.group_blacklist"], ["10002"]);
    assert.equal(collected["filtering_settings.shared_adapter_ids"], null);

    groupElement.querySelectorAll = () => [];
    assert.deepEqual(page.collectValues()["filtering_settings.group_blacklist"], []);

    const boxes = [
      { value: "10001", checked: true },
      { value: "10002", checked: true },
    ];
    const control = {
      dataset: {},
      querySelectorAll: () => boxes,
    };
    page._applyDefault(control, "group-list", []);
    assert.deepEqual(
      boxes.map((b) => b.checked),
      [false, false]
    );
    assert.equal(control.dataset.edited, "1");
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});

test("fetch initializes baseline so unsaved changes are detected", async () => {
  const container = { innerHTML: "", dataset: { bound: "1" } };
  const control = { dataset: { settingPath: "recall_engine.top_k", type: "int" }, value: "5" };
  globalThis.document = {
    getElementById: (id) => (id === "settings-container" ? container : null),
    querySelectorAll: () => [control],
  };
  globalThis.window = {
    t: (key) => key,
    getLanguage: () => "zh",
  };
  const page = new SettingsPage({}, { get: async () => ({ sections }) });
  try {
    await page.fetch();
    assert.notEqual(page._baseline, null);
    assert.equal(page.hasUnsavedChanges(), false);

    control.value = "8";
    assert.equal(page.hasUnsavedChanges(), true);
  } finally {
    delete globalThis.document;
    delete globalThis.window;
  }
});


test("search finds dependent fields without enabling the feature", () => {
  const container = {innerHTML: ""};
  const page = createPage(container);
  page.sections = [{key:"recall_engine", title:"Recall", fields:[
    {path:"recall_engine.rerank_enabled", type:"bool", value:false, label:"Rerank"},
    {path:"recall_engine.rerank_candidates", type:"int", value:20, label:"Candidates"},
  ]}];
  page._activeTab = "advanced";
  page.render();
  assert.doesNotMatch(container.innerHTML, /rerank_candidates/);
  page._query = "candidates";
  page.render();
  assert.match(container.innerHTML, /rerank_candidates/);
  assert.deepEqual(page._formValues, {});
});

test("Ink displays the configured pace and distinguishes disabled recall from a preset", () => {
  const container = { innerHTML: "" };
  const page = createPage(container);
  window.t = (key, value) => value ? key + " " + value : key;
  page.sections.push({ key: "reflection_engine", title: "Reflection", fields: [
    { path: "reflection_engine.summary_trigger_rounds", label: "Turns", type: "int", value: 10 },
  ] });
  page.render();
  assert.match(container.innerHTML, /ink.interval <b>10<\/b>/);
  assert.match(container.innerHTML, /ink.recall <b>5<\/b>/);
  assert.match(container.innerHTML, /data-custom-pace aria-expanded="false"/);
  page.sections[0].fields[0].value = 0;
  page.render();
  assert.match(container.innerHTML, /ink.off/);
  assert.match(container.innerHTML, /data-custom-pace aria-expanded="true"/);
});
