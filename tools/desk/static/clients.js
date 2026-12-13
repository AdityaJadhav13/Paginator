// Pageinator Desk: the papers list (clients.html). One Desk per newspaper; this page lists them and opens each one.
// The Marathi is a first draft for the native editor's review (D-5), like strings.js.

const WORDS = {
  "app.name": ["Pageinator Desk", "Pageinator Desk"],
  "app.tag": ["papers", "वृत्तपत्रे"],
  "lang.legend": ["Language", "भाषा"],
  "list.title": ["Papers", "वृत्तपत्रे"],
  "list.lead": [
    "Each paper has its own Desk: its own style, editions and files. Open a paper to work on its editions.",
    "प्रत्येक वृत्तपत्राचा स्वतःचा डेस्क असतो: त्याची स्वतःची शैली, अंक आणि फाइल्स. अंकांवर काम करण्यासाठी वृत्तपत्र उघडा.",
  ],
  "list.empty": ["No papers yet. Add the first one below.", "अजून एकही वृत्तपत्र नाही. खाली पहिले जोडा."],
  "list.loading": ["Loading…", "लोड होत आहे…"],
  "state.running": ["Open now", "आता उघडे"],
  "state.ready": ["Ready", "तयार"],
  "state.setup": ["Style not set up yet", "शैली अजून तयार नाही"],
  "state.missing": ["Desk folder missing", "डेस्क फोल्डर सापडत नाही"],
  "fact.folder": ["Folder: {home}", "फोल्डर: {home}"],
  "btn.open": ["Open", "उघडा"],
  "btn.opening": ["Opening…", "उघडत आहे…"],
  "btn.stop": ["Close", "बंद करा"],
  "btn.rename": ["Rename", "नाव बदला"],
  "ask.name": ["The paper's name:", "वृत्तपत्राचे नाव:"],
  "ask.nameMr": ["The paper's name in Marathi (optional):", "वृत्तपत्राचे मराठी नाव (ऐच्छिक):"],
  "ask.stop": [
    "Close the Desk of “{name}”? A layout that is running there stops.",
    "“{name}” चा डेस्क बंद करायचा? तिथे सुरू असलेली मांडणी थांबेल.",
  ],
  "add.title": ["Add a paper", "वृत्तपत्र जोडा"],
  "add.name": ["Name (English letters)", "नाव (इंग्रजी अक्षरांत)"],
  "add.nameMr": ["Name in Marathi (optional)", "मराठी नाव (ऐच्छिक)"],
  "add.submit": ["Add paper", "वृत्तपत्र जोडा"],
  "add.hint": [
    "A new paper starts empty. Its style (page size, columns, masthead, fonts) is set up from its past pages before its first edition.",
    "नवे वृत्तपत्र रिकामे सुरू होते. पहिल्या अंकापूर्वी त्याची शैली (पानाचा आकार, स्तंभ, शीर्षपट्टी, फॉन्ट) त्याच्या जुन्या पानांवरून तयार केली जाते.",
  ],
  "add.done": ["Added “{name}”.", "“{name}” जोडले."],
  "err.offline": [
    "The papers list is not answering. Is it still running?",
    "वृत्तपत्रांची यादी प्रतिसाद देत नाही. ती अजून सुरू आहे का?",
  ],
};

const PREF = "pageinator.papers.lang";
let uiLang = localStorage.getItem(PREF) === "mr" ? "mr" : "en";
let papers = null;
const busy = new Set();

function t(key, vars = {}) {
  const entry = WORDS[key];
  const text = entry ? entry[uiLang === "mr" ? 1 : 0] : key;
  return text.replace(/\{(\w+)\}/g, (_, k) => (k in vars ? String(vars[k]) : `{${k}}`));
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
}

async function api(method, path, json) {
  const init = { method, headers: {}, cache: "no-store", credentials: "same-origin" };
  if (method !== "GET") {
    init.headers["X-Desk"] = "1";
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(json ?? {});
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch {
    throw new Error(t("err.offline"));
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

function notice(text, ok = false) {
  const n = document.getElementById("notice");
  n.textContent = text || "";
  n.hidden = !text;
  n.classList.toggle("ok", ok);
}

function applyWords() {
  document.documentElement.lang = uiLang;
  for (const node of document.querySelectorAll("[data-t]")) node.textContent = t(node.dataset.t);
  for (const r of document.querySelectorAll('input[name="lang"]')) r.checked = r.value === uiLang;
  document.title = `${t("list.title")} — ${t("app.name")}`;
  render();
}

function stateOf(p) {
  if (!p.home_found) return ["missing", t("state.missing")];
  if (p.running) return ["running", t("state.running")];
  if (!p.set_up) return ["setup", t("state.setup")];
  return ["ready", t("state.ready")];
}

function render() {
  const list = document.getElementById("papers");
  if (papers === null) {
    list.replaceChildren(el("li", { class: "hint" }, t("list.loading")));
    return;
  }
  list.removeAttribute("aria-busy");
  if (!papers.length) {
    list.replaceChildren(el("li", { class: "hint" }, t("list.empty")));
    return;
  }
  list.replaceChildren(
    ...papers.map((p) => {
      const [kind, label] = stateOf(p);
      const working = busy.has(p.id);
      return el(
        "li",
        { class: "paper" },
        el(
          "div",
          { class: "who" },
          el(
            "div",
            {},
            el("span", { class: "name" }, p.name),
            p.name_mr ? el("span", { class: "name-mr", lang: "mr" }, p.name_mr) : null,
          ),
          el(
            "div",
            { class: "facts" },
            el("span", { class: `state ${kind}` }, label),
            " · ",
            t("fact.folder", { home: p.home }),
          ),
        ),
        el(
          "div",
          { class: "actions" },
          el("button", { type: "button", class: "btn", onclick: () => rename(p), disabled: working }, t("btn.rename")),
          p.running
            ? el("button", { type: "button", class: "btn", onclick: () => stop(p), disabled: working }, t("btn.stop"))
            : null,
          el(
            "button",
            { type: "button", class: "btn primary", onclick: () => open(p), disabled: working || !p.home_found },
            working ? t("btn.opening") : t("btn.open"),
          ),
        ),
      );
    }),
  );
}

async function load() {
  try {
    papers = (await api("GET", "/api/clients")).clients;
  } catch (e) {
    notice(e.message);
    papers = papers || [];
  }
  render();
}

async function open(p) {
  // the paper's Desk opens in a new tab (never one already showing it, which would lose its state); a tab opened
  // before the await keeps the browser's pop-up permission
  const tab = window.open("about:blank", "_blank");
  busy.add(p.id);
  render();
  try {
    const got = await api("POST", `/api/clients/${encodeURIComponent(p.id)}/open`);
    notice("");
    if (tab) tab.location.href = got.url;
    else window.location.href = got.url;
  } catch (e) {
    if (tab) tab.close();
    notice(e.message);
  } finally {
    busy.delete(p.id);
    await load();
  }
}

async function stop(p) {
  if (!window.confirm(t("ask.stop", { name: p.name }))) return;
  busy.add(p.id);
  render();
  try {
    await api("POST", `/api/clients/${encodeURIComponent(p.id)}/stop`);
    notice("");
  } catch (e) {
    notice(e.message);
  } finally {
    busy.delete(p.id);
    await load();
  }
}

async function rename(p) {
  const name = window.prompt(t("ask.name"), p.name);
  if (name === null) return;
  const nameMr = window.prompt(t("ask.nameMr"), p.name_mr || "");
  if (nameMr === null) return;
  try {
    await api("PUT", `/api/clients/${encodeURIComponent(p.id)}`, { name, name_mr: nameMr });
    notice("");
  } catch (e) {
    notice(e.message);
  }
  await load();
}

document.getElementById("add-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const name = document.getElementById("add-name");
  const nameMr = document.getElementById("add-name-mr");
  try {
    const got = await api("POST", "/api/clients", { name: name.value, name_mr: nameMr.value });
    name.value = "";
    nameMr.value = "";
    notice(t("add.done", { name: got.name }), true);
  } catch (e) {
    notice(e.message);
  }
  await load();
});

for (const r of document.querySelectorAll('input[name="lang"]')) {
  r.addEventListener("change", () => {
    uiLang = r.value === "mr" ? "mr" : "en";
    localStorage.setItem(PREF, uiLang);
    applyWords();
  });
}

applyWords();
load();
setInterval(load, 10000);
