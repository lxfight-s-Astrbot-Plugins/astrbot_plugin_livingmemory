import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import vm from "node:vm";

const here = dirname(fileURLToPath(import.meta.url));
const dashboard = join(here, "../../pages/dashboard");
const read = (name) => readFileSync(join(dashboard, name), "utf-8");

function bootI18n({ search = "", storedLang = null, navLang = "zh-CN" } = {}) {
  const appendedScripts = [];
  const events = [];
  const attrs = {};
  const domEl = {
    textContent: "",
    getAttribute: (name) => (name === "data-i18n" ? "common.save" : null),
    setAttribute() {},
  };
  const storage = new Map();
  if (storedLang) storage.set("lmem_lang", storedLang);

  const sandbox = {
    window: {
      location: { search, href: "https://host.local/pages/livingmemory/index.html" },
      dispatchEvent(ev) {
        events.push(ev);
      },
    },
    document: {
      baseURI: "https://host.local/pages/livingmemory/index.html",
      documentElement: {
        setAttribute(k, v) {
          attrs[k] = v;
        },
      },
      head: {
        appendChild(node) {
          appendedScripts.push(node);
        },
      },
      createElement(tag) {
        return { tagName: tag.toUpperCase(), src: "", async: false, onerror: null };
      },
      addEventListener() {},
      querySelectorAll(sel) {
        return sel === "[data-i18n]" ? [domEl] : [];
      },
    },
    localStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
    },
    navigator: { language: navLang },
    URL,
    URLSearchParams,
    CustomEvent: class {
      constructor(type, opts) {
        this.type = type;
        this.detail = opts?.detail;
      }
    },
  };
  vm.runInNewContext(read("i18n.js"), sandbox);
  return { sandbox, appendedScripts, events, attrs, domEl };
}

test("default zh works synchronously without loading external locale packs", () => {
  const { sandbox, appendedScripts, attrs } = bootI18n();
  assert.equal(sandbox.window.getLanguage(), "zh");
  assert.equal(attrs.lang, "zh-CN");
  assert.equal(sandbox.window.t("common.save"), "保存");
  assert.equal(appendedScripts.length, 0);
});

test("switching to ja loads external locale pack and applies translations on registration", () => {
  const { sandbox, appendedScripts, events, attrs, domEl } = bootI18n();
  sandbox.window.setLanguage("ja");

  assert.equal(sandbox.window.getLanguage(), "ja");
  assert.equal(attrs.lang, "ja");
  assert.equal(appendedScripts.length, 1);
  assert.match(appendedScripts[0].src, /assets\/i18n-ja\.min\.js$/);
  // 未加载完时回退到中文，不显示裸 key
  assert.equal(sandbox.window.t("common.save"), "保存");

  // 执行构建产物注册语言包
  vm.runInNewContext(read("assets/i18n-ja.min.js"), sandbox);
  assert.equal(sandbox.window.t("common.save"), "保存");
  assert.equal(sandbox.window.t("common.cancel"), "キャンセル");
  assert.equal(domEl.textContent, "保存");
  assert.equal(events.at(-1).detail.source, "locale-pack");
});

test("all external locale JSON packs keep 100% key parity with zh", () => {
  const zhSrc = read("i18n.js");
  const match = zhSrc.match(/const MSG_ZH = (\{[\s\S]*?\n  \});/);
  assert.ok(match, "MSG_ZH block found");
  const zhKeys = Object.keys(JSON.parse(match[1])).sort();

  for (const lang of ["en", "ru", "ja"]) {
    const pack = JSON.parse(read(`locales/${lang}.json`));
    const keys = Object.keys(pack).sort();
    assert.deepEqual(keys, zhKeys, `locale ${lang} keys must match zh`);
  }
});

test("lmRegisterMessages continues to support lazy page dictionaries across languages", () => {
  const { sandbox } = bootI18n();
  sandbox.window.lmRegisterMessages({
    "custom.hello": { zh: "你好", en: "Hello", ru: "Привет", ja: "こんにちは" },
  });
  assert.equal(sandbox.window.t("custom.hello"), "你好");
  sandbox.window.setLanguage("en");
  assert.equal(sandbox.window.t("custom.hello"), "Hello");
});

test("positional placeholders work in both source i18n.js and built base.min.js", () => {
  const { sandbox } = bootI18n();
  assert.equal(sandbox.window.t("common.page", 1, 5, 42), "第 1 / 5 页 · 共 42 条");
  assert.equal(sandbox.window.t("table.openMemory", 7), "查看记忆 7");
  assert.equal(sandbox.window.t("flow.importReading", "$1_demo.json"), "正在读取 $1_demo.json…");

  // 直接执行构建产物 assets/base.min.js，确保压缩后不会出现未转义正则回归
  const builtSandbox = {
    window: {
      location: { search: "", href: "https://host.local/pages/livingmemory/index.html" },
      matchMedia: () => ({ matches: false, addEventListener() {} }),
      addEventListener() {},
      dispatchEvent() {},
    },
    document: {
      baseURI: "https://host.local/pages/livingmemory/index.html",
      documentElement: {
        dataset: {},
        setAttribute() {},
        removeAttribute() {},
        style: { setProperty() {}, removeProperty() {} },
      },
      body: { style: { setProperty() {}, removeProperty() {} } },
      head: { appendChild() {}, insertBefore() {} },
      createElement: () => ({ id: "", style: {} }),
      getElementById: () => null,
      addEventListener() {},
      querySelectorAll: () => [],
    },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    navigator: { language: "zh-CN" },
    URL,
    URLSearchParams,
    CustomEvent: class {
      constructor(type, opts) {
        this.type = type;
        this.detail = opts?.detail;
      }
    },
  };
  vm.runInNewContext(read("assets/base.min.js"), builtSandbox);
  assert.equal(builtSandbox.window.t("common.page", 2, 10, 199), "第 2 / 10 页 · 共 199 条");
  assert.equal(builtSandbox.window.t("table.openMemory", 42), "查看记忆 42");
});
