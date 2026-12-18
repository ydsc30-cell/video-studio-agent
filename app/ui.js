"use strict";
const $ = id => document.getElementById(id);
let token = document.querySelector('meta[name="local-token"]').content;
const labels = {
  generating: "项目 Agent 正在处理剪辑要求", plans: "请查看方案并选择", previewing: "正在生成低清预览",
  preview: "预览已就绪", rendering: "正在生成正式版并检查成片", review: "技术质检通过，请复查正式成片",
  done: "已交付", import_error: "素材导入失败", error: "处理剪辑要求失败", qa_error: "正式成片质检未完成",
  awaiting_input: "请补充信息",
};
const operations = {
  generate: "项目 Agent 正在处理剪辑要求", choose: "正在准备预览", feedback: "正在按意见更新方案",
  export: "正在生成正式成片", deliver: "正在生成交付清单",
};
let active = new URLSearchParams(location.search).get("job") || "";
let lastView = "";
let timer;
let pollSequence = 0;
let composerAssets = [];
let taskList = [];
let historyKeys = [];
let taskState = null;
let manualScroll = 0;
const drafts = new Map();
const tabId = crypto.randomUUID();
function alive() { post("tab", {tab: tabId}).catch(() => {}); }
alive();
setInterval(alive, 15000);
window.addEventListener("pageshow", alive);
window.addEventListener("pagehide", () => navigator.sendBeacon(
  "/api/tab?token=" + encodeURIComponent(token),
  JSON.stringify({tab: tabId, closed: true})
));

function element(type, text, className) {
  const node = document.createElement(type);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function error(text = "") {
  $("error").hidden = !text;
  $("error").textContent = text;
}

async function request(path, options, renew = true) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (err) {
    if (err instanceof TypeError) throw new Error("无法连接本机工作台。请确认工作台仍在运行，重新打开页面后再试。");
    throw err;
  }
  const data = await response.json();
  if (renew && response.status === 403 && data.code === "session_expired" && options?.headers?.["X-Local-Token"]) {
    const page = await fetch("/", {cache: "no-store"});
    const currentToken = new DOMParser().parseFromString(await page.text(), "text/html").querySelector('meta[name="local-token"]')?.content;
    if (page.ok && currentToken) {
      token = currentToken;
      return request(path, {...options, headers: {...options.headers, "X-Local-Token": token}}, false);
    }
  }
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}

function post(action, data = {}) {
  return request("/api/" + action, {
    method: "POST", headers: {"Content-Type": "application/json", "X-Local-Token": token},
    body: JSON.stringify({job: active, ...data}),
  });
}

async function jobs() {
  taskList = await request("/api/job-list");
  renderTaskList();
}

function renderTaskList() {
  $("conversation-title").textContent = taskList.find(task => task.id === active)?.title || active || "新任务";
  $("jobs").replaceChildren(...taskList.map(task => {
    const row = element("li");
    const entry = button(task.title, () => changeJob(task.id));
    entry.className = "task-link";
    entry.title = task.title;
    if (task.id === active) entry.setAttribute("aria-current", "page");
    row.append(entry);
    return row;
  }));
}

function changeJob(name) {
  if (name === active) return;
  closeModelMenu();
  const form = $("new-job");
  drafts.set(active, {idea: form.elements.idea.value, files: composerAssets,
    model: creationModel.remembered, effort: creationModel.strength});
  active = name;
  taskState = null;
  const draft = drafts.get(name);
  composerAssets = draft?.files || [];
  form.elements.idea.value = draft?.idea || "";
  $("chat-options").open = false;
  creationModel.remembered = draft?.model || "";
  creationModel.strength = draft?.effort || "";
  fillPicker(creationModel);
  updateComposer(null);
  history.replaceState(null, "", name ? "/?" + new URLSearchParams({job: name}) : "/");
  lastView = "";
  error();
  $("work").replaceChildren();
  renderTaskList();
  $("creation").classList.remove("show-tasks");
  $("toggle-tasks").setAttribute("aria-expanded", "false");
  $("status").textContent = "";
  $("task-model").hidden = true;
  historyKeys = [];
  $("work-anchor").append($("work"));
  $("conversation-log").replaceChildren();
  $("empty-chat").hidden = Boolean(name);
  $("conversation-scroll").scrollTop = 0;
  poll();
}

function button(label, handler) {
  const el = element("button", label);
  el.type = "button";
  el.addEventListener("click", async () => {
    el.disabled = true;
    error();
    try { await handler(); }
    catch (err) { error(err.message); }
    finally { el.disabled = false; }
  });
  return el;
}

async function apply(action, data) {
  const controls = [...$("work").querySelectorAll("button")].filter(control => !control.disabled);
  for (const control of controls) control.disabled = true;
  try { await post(action, data); }
  catch (err) {
    for (const control of controls) control.disabled = false;
    throw err;
  }
  await poll();
}

function planText(raw) {
  const box = element("div", "", "plan-text");
  for (const block of raw.split("\n\n").slice(1)) {
    if (block.startsWith("### ")) box.append(element("h4", block.slice(4)));
    else if (block.startsWith("|")) {
      const table = element("table");
      for (const line of block.split("\n")) {
        if (/^\|[|:\s-]+$/.test(line)) continue;
        const row = table.insertRow();
        for (const cell of line.slice(1, -1).split("|")) {
          const target = row.insertCell();
          cell.trim().split("<br>").forEach((part, index) => {
            if (index) target.append(element("br"));
            target.append(document.createTextNode(part));
          });
        }
      }
      box.append(table);
    } else box.append(element("p", block.replaceAll("**", "").replaceAll("<br>", "\n")));
  }
  return box;
}

function updateComposer(state) {
  const form = $("new-job");
  const hasPlans = Boolean(state?.plans?.length && !state.question);
  $("chat-topic").hidden = Boolean(active);
  $("chat-target").hidden = $("chat-show-again").hidden = !hasPlans;
  $("chat-options").hidden = Boolean(active && !hasPlans);
  const target = form.elements.target;
  if (hasPlans) {
    const selected = target.value;
    target.replaceChildren(new Option("未指定", ""), ...state.plans.map(plan => new Option(
      plan.id === "DIRECT" ? "执行清单" : "方案 " + plan.id, plan.id)));
    if (state.plans.some(plan => plan.id === selected)) target.value = selected;
  }
  form.elements.idea.placeholder = state?.question ? "回复 Agent，或附上补充素材"
    : active ? "继续发送消息，或拖入补充素材" : "描述你想怎么剪，或拖入素材";
  $("chat-send").disabled = importingAssets || Boolean(active && (!state || state.busy));
  renderComposerAssets();
}

async function ensurePresented(state) {
  if (state.revision) await post("present", {job: state.job, revision: state.revision});
}


function render(state) {
  const work = $("work");
  work.replaceChildren();
  work.hidden = false;
  error(state.error);
  if (state.busy) return;
  const isPlanning = state.plans && ["plans", "preview", "qa_error"].includes(state.stage);
  if (state.video) {
    const section = element("section", "", "panel viewer");
    const assets = element("div", "", "assets");
    const video = element(state.is_image ? "img" : "video");
    const media = name => "/media?" + new URLSearchParams({job: state.job, name});
    if (state.is_image) video.alt = "作品预览";
    else {
      video.controls = true;
      video.preload = "metadata";
    }
    video.src = media(state.video);
    const cover = element("img");
    cover.alt = "作品封面";
    cover.src = media(state.cover);
    const cards = [[video, state.stage === "preview" ? "预览作品" : "正式作品"]];
    if (state.cover) cards.push([cover, "封面"]);
    for (const [file, caption] of cards) {
      const figure = element("figure");
      figure.append(file, element("figcaption", caption));
      assets.append(figure);
    }
    const heading = element("div", "", "section-head");
    heading.append(element("h2", state.stage === "preview" ? "低清预览" : "正式成片"));
    const publish = element("details", "", "publish-copy");
    publish.append(element("summary", "发布文案"), element("pre", state.publish));
    section.append(heading, assets, publish);
    if (state.stage === "preview") {
      section.append(button("已看过预览，导出正式版", () => apply("export", {version: state.version})));
    } else if (state.stage === "review") {
      if (state.review_plan) {
        const plan = element("details");
        plan.append(element("summary", "查看已确认的方案"), planText(state.review_plan));
        section.append(plan);
      }
      const label = element("label", "", "check");
      const reviewed = element("input");
      reviewed.type = "checkbox";
      label.append(reviewed, document.createTextNode(state.is_image ? "我已查看正式图片，画面和文字与方案一致。"
        : "我已完整播放并核对画面、文字及声音，正式成片与方案一致。"));
      const finish = button("已核对成片，生成交付清单", () => apply("deliver", {
        version: state.version, reviewed: reviewed.checked,
      }));
      finish.disabled = true;
      reviewed.addEventListener("change", () => { finish.disabled = !reviewed.checked; });
      section.append(label, finish);
    }
    work.append(section);
  }
  if (state.studio_preview) {
    const section = element("section", "", "panel viewer");
    const heading = element("div", "", "section-head");
    heading.append(element("h2", "HyperFrames Studio 预览"));
    const assets = element("div", "", "assets");
    const figure = element("figure");
    const cover = element("img");
    cover.alt = "当前工程预览封面";
    cover.src = "/media?" + new URLSearchParams({job: state.job, name: "preview_cover.png"});
    figure.append(cover, element("figcaption", "检查通过的当前工程"));
    assets.append(figure);
    const open = element("a", "在新窗口打开 Studio", "button");
    open.href = state.studio_preview.url;
    open.target = "_blank";
    open.rel = "noopener";
    const actions = element("div", "", "plan-actions");
    if (state.studio_preview.running) actions.append(open);
    else actions.append(button("重新打开 Studio", () => apply("reopen", {version: state.version})));
    const publish = element("details", "", "publish-copy");
    publish.append(element("summary", "发布文案"), element("pre", state.publish || ""));
    section.append(heading, assets, actions, publish);
    if (state.studio_preview.running) {
      section.append(button("已看过 Studio 预览，导出正式版", () => apply("export", {version: state.version})));
    }
    work.append(section);
  }
  if (state.stage === "error" && !state.question) work.append(button("重试提交", () => apply("generate")));
  if (!isPlanning) return;
  const grid = element("div", "", "plans");
  for (const plan of state.plans) {
    const card = element("article");
    const details = element("details");
    details.open = Boolean(plan.world);
    details.append(element("summary", plan.world ? "完整故事线" : "完整方案"), planText(plan.text));
    const label = `按 ${plan.id} 生成预览`;
    const choose = button(label, async () => {
      await ensurePresented(state);
      await apply("choose", {revision: state.revision, selected: plan.id, label});
    });
    details.open = false;
    const planActions = element("div", "", "plan-actions");
    planActions.append(choose);
    const meta = element("div", "", "plan-meta");
    meta.append(element("span", plan.id === "DIRECT" ? "直接执行" : "故事线 " + plan.id, "source-label"),
                element("span", plan.duration_range ? `${plan.duration_range[0]}～${plan.duration_range[1]} 秒` :
                  (typeof plan.duration === "number" ? plan.duration + " 秒" : "")));
    if (plan.recommended) meta.append(element("span", "导演推荐", "source-label"));
    if (plan.bold) meta.append(element("span", "大胆方案", "source-label"));
    card.append(meta, element("h3", plan.title), element("p", plan.summary || "", "plan-summary"));
    if (plan.world) {
      card.append(element("p", `世界：${plan.world}`, "plan-voice-summary"),
                  element("p", `装置：${plan.device}｜形式：${plan.form}`, "plan-voice-summary"),
                  element("p", `前两秒：${plan.first_two_seconds}`, "plan-voice-summary"));
    }
    if (plan.voice_summary) card.append(element("p", plan.voice_summary, "plan-voice-summary"));
    card.append(planActions, details);
    grid.append(card);
  }
  if (state.stage === "preview") {
    const alternatives = element("details", "", "history-content");
    alternatives.append(element("summary", "查看方案或改选"), grid);
    work.append(alternatives);
  } else work.append(element("h2", "选择创作方案", "work-heading"), grid);
  if (state.stage === "plans") ensurePresented(state).catch(() => {});
}

const runEvents = {
  "cli.started": "已启动 Codex CLI",
  "thread.started": "Codex 已建立本任务会话",
  "thread.resumed": "Codex 已接续本任务会话",
  "thread.recovered": "原会话文件不可用，正在用本任务记录恢复上下文",
  "turn.started": "Codex 已开始处理请求",
  "turn.completed": "Codex 本轮处理完成",
  "turn.failed": "Codex 本轮处理失败",
  "cli.completed": "Codex CLI 已结束",
  "cli.failed": "Codex CLI 异常结束",
  "custom.started": "已向自定义模型发起请求",
  "custom.completed": "自定义模型已返回结果",
  "custom.failed": "自定义模型请求失败",
};
const toolEvents = {command_execution: "本机命令", mcp_tool_call: "工具调用", web_search: "网页搜索"};

function historyPlans(host, job, revision) {
  return request("/api/history-plan?" + new URLSearchParams({job, revision})).then(plans => {
    const grid = element("div", "", "plans");
    for (const plan of plans) {
      const card = element("article");
      const details = element("details");
      details.append(element("summary", "完整方案"), planText(plan.text));
      card.append(element("div", plan.id === "DIRECT" ? "执行清单" : "方案 " + plan.id, "plan-meta"),
                  element("h3", plan.title), element("p", plan.summary, "plan-summary"), details);
      grid.append(card);
    }
    host.append(grid);
  }).catch(err => host.append(element("p", err.message)));
}

function historyMedia(host, job, entry) {
  const query = new URLSearchParams({job, version: entry.version, stage: entry.stage});
  return request("/api/history-output?" + query).then(result => {
    const assets = element("div", "", "assets");
    const media = element(result.is_image || result.studio_preview ? "img" : "video");
    if (result.is_image || result.studio_preview) {
      media.alt = result.studio_preview ? "HyperFrames 历史预览封面" : "历史作品";
      media.loading = "lazy";
    } else {
      media.controls = true;
      media.preload = "none";
    }
    media.src = "/history-media?" + query;
    assets.append(media);
    if (result.studio_preview) {
      const note = element("p", result.studio_preview.running ? "Studio 正在运行" : "历史 Studio 已停止；可在当前版本预览中重新打开。", "conversation-note");
      host.append(note);
      if (result.studio_preview.running) {
        const open = element("a", "在新窗口打开 Studio", "button");
        open.href = result.studio_preview.url;
        open.target = "_blank";
        open.rel = "noopener";
        host.append(open);
      }
    }
    if (result.cover) {
      const cover = element("img");
      cover.alt = "封面";
      cover.loading = "lazy";
      cover.src = "/history-media?" + query + "&cover=1";
      assets.append(cover);
    }
    host.append(assets);
    if (result.publish) {
      const details = element("details");
      details.append(element("summary", "发布文案"), element("pre", result.publish));
      host.append(details);
    }
  }).catch(err => host.append(element("p", err.message, "conversation-note")));
}

function historyEntry(job, entry) {
  if (toolEvents[entry.item_type]) return element("li");
  const user = entry.type === "user";
  const result = entry.type === "result";
  const agent = entry.type === "message" || result;
  const clock = entry.at ? new Date(entry.at).toLocaleTimeString("zh-CN", {hour12: false, hour: "2-digit", minute: "2-digit"}) : "";
  const text = user || agent || entry.type === "progress" ? entry.text : runEvents[entry.event] || "";
  if (!text && !result) return element("li");
  const line = element("li", "", user ? "turn turn-user" : agent ? "turn turn-agent" : "turn turn-system");
  const caption = user ? "你" : agent ? "项目 Agent" : entry.phase || "处理过程";
  const body = element("div", "", "turn-body");
  line.append(element("small", [caption, clock].filter(Boolean).join(" · ")), body);
  if (text) body.append(element("p", text, "turn-text"));
  if (entry.files?.length) {
    const files = element("ul", "", "turn-files");
    for (const file of entry.files) {
      const item = element("li");
      if (typeof file === "string") item.textContent = file;
      else {
        const link = element("a");
        link.href = "/chat-file?" + new URLSearchParams({job, path: file.path});
        link.target = "_blank";
        link.rel = "noopener";
        if (/\.(png|jpe?g|bmp|webp|gif)$/i.test(file.name)) {
          const thumbnail = element("img");
          thumbnail.src = link.href;
          thumbnail.loading = "lazy";
          thumbnail.alt = "";
          link.append(thumbnail);
        }
        link.append(element("span", file.name));
        item.append(link);
      }
      files.append(item);
    }
    body.append(files);
  }
  if (entry.artifacts?.length) {
    const artifacts = element("ul", "", "turn-files");
    for (const artifact of entry.artifacts) {
      const link = element("a", artifact.label || artifact.path);
      link.href = "/agent-file?" + new URLSearchParams({job, path: artifact.path});
      link.target = "_blank";
      link.rel = "noopener";
      const file = element("li");
      file.append(link);
      artifacts.append(file);
    }
    body.append(artifacts);
  }
  if (result && (entry.revision || entry.version)) {
    line.classList.add("turn-result");
    const host = element("div", "", "history-artifact");
    const label = [entry.revision ? "方案" : "", entry.version ? (entry.stage === "preview" ? "预览" : "正式作品") + " · " + entry.version : ""]
      .filter(Boolean).join(" · ");
    host.append(element("h3", label));
    body.append(host);
    line.loadArtifacts = () => {
      line.loading ||= Promise.all([
        entry.revision && historyPlans(host, job, entry.revision),
        entry.version && historyMedia(host, job, entry),
      ]);
      return line.loading;
    };
  }
  return line;
}

function showToolRuns(list, entries) {
  let index = 0;
  while (index < entries.length) {
    const first = index;
    const counts = new Map();
    while (index < entries.length && toolEvents[entries[index].item_type]) {
      const entry = entries[index++];
      const label = toolEvents[entry.item_type];
      const count = counts.get(label) || {started: 0, ended: 0};
      if (entry.event === "item.started") count.started++;
      else if (entry.event === "item.completed") count.ended++;
      counts.set(label, count);
    }
    if (index === first) {
      index++;
      continue;
    }
    const labels = [...counts].map(([label, count]) =>
      label + (count.ended ? " " + count.ended + " 次" : "") + (count.started > count.ended ? " · 执行中" : ""));
    const host = list.children[first];
    host.className = "turn turn-system tool-run";
    host.textContent = labels.join(" · ");
  }
}

function renderConversation(state) {
  const list = $("conversation-log");
  const entries = state.events || [];
  const keys = entries.map(entry => JSON.stringify(entry));
  const work = $("work");
  if (historyKeys.length > keys.length || !historyKeys.every((key, index) => key === keys[index])) {
    $("work-anchor").append(work);
    list.replaceChildren();
    historyKeys = [];
  }
  for (const entry of entries.slice(historyKeys.length)) list.append(historyEntry(state.job, entry));
  if (keys.length !== historyKeys.length) showToolRuns(list, entries);
  historyKeys = keys;
  let current = -1;
  if (!state.busy) current = entries.findLastIndex(entry => entry.type === "result" && (
    (entry.stage === "plans" && state.stage === "plans" && entry.revision === state.revision) ||
    (entry.version && entry.version === state.version && entry.stage === state.stage)));
  const pending = [];
  for (let index = 0; index < list.children.length; index++) {
    const row = list.children[index];
    row.classList.toggle("current-artifact", index === current);
    if (index !== current && row.loadArtifacts) pending.push(row.loadArtifacts());
  }
  const host = list.children[current]?.querySelector(".turn-body") || $("work-anchor");
  if (work.parentNode !== host) host.append(work);
  return Promise.all(pending);
}

async function poll() {
  clearTimeout(timer);
  const name = active;
  const sequence = ++pollSequence;
  if (!name) return;
  try {
    const state = await request("/api/state?" + new URLSearchParams({job: name}));
    if (name !== active || sequence !== pollSequence) return;
    $("status").textContent = state.busy ? state.message || operations[state.operation] || "项目 Agent 正在处理"
      : state.question ? "请补充信息" : ["error", "qa_error", "import_error"].includes(state.stage) ? labels[state.stage] : "";
    const started = Date.parse(state.started_at);
    if (state.busy && Number.isFinite(started)) {
      const seconds = Math.max(0, Math.floor((Date.now() - started) / 1000));
      $("status").textContent += seconds >= 60 ? ` · 已用时 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒` : ` · 已用时 ${seconds} 秒`;
    }
    $("task-model").textContent = "创作模型 · " + (state.codex_model?.label || "沿用 CLI 默认") +
      (state.codex_model?.effort ? " · " + (effortNames[state.codex_model.effort] || state.codex_model.effort) : "");
    $("task-model").hidden = false;
    const scroll = $("conversation-scroll");
    const follow = !lastView || scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 64;
    const historyReady = renderConversation(state);
    const key = JSON.stringify([name, state.stage, state.busy, state.revision, state.version, state.error, state.question]);
    if (key !== lastView) {
      const previous = taskState;
      taskState = state;
      if (!previous && !drafts.has(name)) {
        creationModel.remembered = state.codex_model?.id || "";
        creationModel.strength = state.codex_model?.effort || "";
        fillPicker(creationModel);
      }
      if (!previous || previous.revision !== state.revision) $("new-job").elements.target.value = "";
      lastView = key;
      updateComposer(state);
      render(state);
    }
    if (follow) {
      const last = $("conversation-log").querySelector(".current-artifact");
      let later = last?.nextElementSibling;
      while (later && !later.matches(".turn-user, .turn-agent")) later = later.nextElementSibling;
      if (state.video && last && !later && scroll.dataset.work !== state.job + state.version + state.stage) {
        scroll.dataset.work = state.job + state.version + state.stage;
        const gesture = manualScroll;
        const align = () => {
          if (name === active && last.isConnected && gesture === manualScroll) {
            scroll.scrollTop += last.getBoundingClientRect().top - scroll.getBoundingClientRect().top - 12;
          }
        };
        align();
        historyReady.then(() => requestAnimationFrame(align));
      } else scroll.scrollTop = scroll.scrollHeight;
    }
  } catch (err) {
    if (name === active && sequence === pollSequence) error(err.message);
  } finally {
    if (name === active && sequence === pollSequence) timer = setTimeout(poll, 1800);
  }
}

for (const event of ["wheel", "touchmove", "pointerdown", "keydown"]) {
  $("conversation-scroll").addEventListener(event, () => { manualScroll++; }, {passive: true});
}

$("new-task").onclick = () => changeJob("");
$("toggle-tasks").onclick = () => {
  const opened = $("creation").classList.toggle("show-tasks");
  $("toggle-tasks").setAttribute("aria-expanded", String(opened));
};
const sourceInput = $("new-job").elements.source;
let importingAssets = false;
const formats = {
  image: /\.(jpe?g|png|webp|bmp)$/i, gif: /\.gif$/i,
  video: /\.(mp4|mov|mkv|avi|flv|webm|m4v)$/i, audio: /\.(wav|mp3|m4a|aac)$/i,
};
function selectionError(file) {
  if (!file || !Object.values(formats).some(format => format.test(file.name))) {
    return "请选择项目支持的图片、GIF、视频或音频。";
  }
  if (!file.size || file.size > 2 * 1024 ** 3) return "每件素材须非空且不超过 2 GB。";
  return "";
}
function renderComposerAssets() {
  const list = $("creation-assets");
  sourceInput.disabled = $("choose-from-library").disabled = importingAssets;
  list.hidden = !composerAssets.length;
  list.replaceChildren(...composerAssets.map((asset, index) => {
    const row = element("li");
    row.title = asset.name;
    const media = asset.type === "audio" ? element("span", "音频", "composer-gif-label") :
      element(asset.localFile && asset.type === "video" && !asset.thumbnail ? "video" : "img");
    if (media.tagName === "VIDEO") {
      media.preload = "auto";
      media.muted = true;
      media.playsInline = true;
      media.addEventListener("loadeddata", () => {
        const canvas = document.createElement("canvas");
        const scale = Math.min(1, 240 / Math.max(media.videoWidth, media.videoHeight));
        canvas.width = Math.max(1, Math.round(media.videoWidth * scale));
        canvas.height = Math.max(1, Math.round(media.videoHeight * scale));
        canvas.getContext("2d").drawImage(media, 0, 0, canvas.width, canvas.height);
        asset.thumbnail = canvas.toDataURL("image/jpeg", .8);
        const thumb = element("img");
        thumb.alt = asset.name;
        thumb.src = asset.thumbnail;
        media.replaceWith(thumb);
        media.removeAttribute("src");
        media.load();
      }, {once: true});
    } else if (media.tagName === "IMG") media.alt = asset.name;
    if (asset.type !== "audio") media.src = asset.thumbnail || asset.url || "/asset?" + new URLSearchParams({id: asset.id});
    const remove = button("×", () => {
      setComposerAssets(composerAssets.filter(item => item !== asset));
      const target = (list.children[index] || list.lastElementChild)?.querySelector("button");
      (target || sourceInput).focus();
    });
    remove.className = "asset-remove";
    remove.disabled = importingAssets;
    remove.setAttribute("aria-label", "移除 " + asset.name);
    row.append(media);
    if (asset.type === "video") {
      const play = element("span", "▶", "play");
      play.setAttribute("aria-hidden", "true");
      row.append(play);
    } else if (asset.type === "gif") {
      row.append(element("span", "GIF", "composer-gif-label"));
    }
    row.append(remove);
    return row;
  }));
}
function setComposerAssets(items) {
  const remaining = new Set(items);
  for (const item of composerAssets) if (item.url && !remaining.has(item)) URL.revokeObjectURL(item.url);
  composerAssets = items;
  renderComposerAssets();
}
function addLocalFiles(files) {
  if (importingAssets) return;
  const pending = [];
  for (const file of files) {
    const reason = selectionError(file);
    if (reason) { error(file.name + "：" + reason); return; }
    if (![...composerAssets.map(item => item.localFile).filter(Boolean), ...pending].some(item =>
      item.name === file.name && item.size === file.size && item.lastModified === file.lastModified)) pending.push(file);
  }
  if (composerAssets.length + pending.length > 12) { error("一次创作最多选 12 件素材。"); return; }
  setComposerAssets([...composerAssets, ...pending.map(file => ({
    localFile: file, name: file.name, type: Object.keys(formats).find(type => formats[type].test(file.name)),
    url: URL.createObjectURL(file),
  }))]);
  error();
}
sourceInput.addEventListener("change", () => {
  addLocalFiles(sourceInput.files);
  sourceInput.value = "";
});
const sourceZone = $("new-job");
$("choose-from-library").onclick = () => navigate("library");
sourceZone.addEventListener("dragover", event => { event.preventDefault(); sourceZone.classList.add("drag-over"); });
sourceZone.addEventListener("dragleave", event => { if (!sourceZone.contains(event.relatedTarget)) sourceZone.classList.remove("drag-over"); });
sourceZone.addEventListener("drop", event => {
  event.preventDefault();
  sourceZone.classList.remove("drag-over");
  addLocalFiles(event.dataTransfer.files);
});
$("creative-idea").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!$("chat-send").disabled) $("new-job").requestSubmit();
  }
});
$("new-job").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  if ($("chat-send").disabled || importingAssets) return;
  const name = active;
  const state = taskState;
  const message = form.elements.idea.value.trim();
  if (name && !message && !composerAssets.length) return;
  if (!name && !message && !composerAssets.length) {
    error("请输入消息或添加素材。");
    return;
  }
  importingAssets = true;
  updateComposer(state);
  error();
  try {
    const files = composerAssets.flatMap(asset => asset.localFile ? [asset.localFile] : []);
    const manifest = composerAssets.map(asset => asset.localFile ? [asset.localFile.name, asset.localFile.size] : asset.id);
    const model = creationModel.value();
    const payload = {message, ...model};
    const kind = "message";
    if (state?.plans && !state.question) {
      payload.revision = state.revision;
      if (form.elements.target.value) payload.selected = form.elements.target.value;
      if (form.elements.show_again.checked) payload.show_again = true;
      await ensurePresented(state);
    }
    let next = name;
    if (!name || files.length || manifest.length) {
      const query = new URLSearchParams({files: JSON.stringify(manifest), idea: message});
      if (name) {
        query.set("job", name);
        query.set("kind", kind);
        query.set("details", JSON.stringify(payload));
      } else {
        query.set("topic", form.elements.topic.value);
        query.set("model", model.model);
        query.set("effort", model.effort);
      }
      const data = await request("/api/upload?" + query, {
        method: "POST", headers: {"X-Local-Token": token, "Content-Type": "application/octet-stream"}, body: new Blob(files),
      });
      next = data.job;
    } else await post(kind, {job: name, ...payload});
    if (active === name) {
      setComposerAssets([]);
      form.elements.idea.value = "";
      form.elements.topic.value = "";
      $("chat-options").open = false;
      if (next !== name) changeJob(next);
      else await poll();
    }
    jobs().catch(() => {});
  } catch (err) { error(err.message); }
  finally { importingAssets = false; updateComposer(taskState); }
});
$("empty-chat").hidden = Boolean(active);
jobs().then(poll).catch(err => error(err.message));

const effortNames = {minimal: "极低", low: "低", medium: "中", high: "高", xhigh: "很高", max: "最高", ultra: "超高", none: "关闭"};
const modelPickers = new Set();
let modelCatalog = {models: [], custom: [], default: null};
let configPicker = null;
let openPicker = null;
const configForm = $("model-config-form");

function closeModelMenu(restoreFocus = false) {
  if (!openPicker) return;
  const picker = openPicker;
  openPicker = null;
  picker.menu.hidden = true;
  picker.trigger.setAttribute("aria-expanded", "false");
  if (restoreFocus) picker.trigger.focus();
}
document.addEventListener("pointerdown", event => {
  if (openPicker && !openPicker.wrap.contains(event.target)) closeModelMenu();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && openPicker) {
    event.preventDefault();
    closeModelMenu(true);
  }
});

function createModelPicker(host, choice) {
  const model = element("select");
  const effort = element("select");
  const note = element("small", "", "model-note");
  const wrap = element("div", "", "model-menu-wrap");
  const menu = element("div", "", "model-menu");
  const choices = element("div", "", "model-menu-options");
  const footer = element("div", "", "model-menu-footer");
  const trigger = element("button", "沿用 CLI 默认", "model-menu-trigger");
  trigger.type = "button";
  trigger.setAttribute("aria-expanded", "false");
  trigger.setAttribute("aria-label", "选择执行模型");
  menu.hidden = true;
  model.hidden = true;
  note.hidden = true;
  model.setAttribute("aria-label", "执行模型");
  effort.setAttribute("aria-label", "思考强度");
  const configure = button("配置自定义模型", () => {
    closeModelMenu();
    openModelConfig(picker);
  });
  footer.append(configure);
  menu.append(choices, footer);
  wrap.append(trigger, menu);
  host.append(model, wrap, effort, note);
  const picker = {host, model, effort, note, wrap, menu, choices, trigger,
    remembered: choice?.id || "", strength: choice?.effort || "",
    value: () => ({model: model.value, effort: effort.value})};
  modelPickers.add(picker);
  trigger.onclick = () => {
    if (openPicker === picker) { closeModelMenu(); return; }
    closeModelMenu();
    openPicker = picker;
    trigger.setAttribute("aria-expanded", "true");
    menu.hidden = false;
    menu.style.removeProperty("--menu-shift");
    const bounds = trigger.getBoundingClientRect();
    menu.classList.toggle("opens-down", bounds.top < menu.offsetHeight + 8 && innerHeight - bounds.bottom > bounds.top);
    const popup = menu.getBoundingClientRect();
    const viewport = document.documentElement.clientWidth;
    const shift = popup.left < 10 ? 10 - popup.left : Math.min(0, viewport - 10 - popup.right);
    menu.style.setProperty("--menu-shift", shift + "px");
    choices.querySelector('[aria-pressed="true"]')?.focus();
  };
  fillPicker(picker);
  model.addEventListener("change", () => {
    if (model.value === "__config__") {
      model.value = picker.remembered;
      openModelConfig(picker);
      return;
    }
    picker.remembered = model.value;
    picker.strength = "";
    fillPicker(picker);
  });
  effort.addEventListener("change", () => { picker.strength = effort.value; });
  return picker;
}

function fillEfforts(picker) {
  const {effort} = picker;
  const selected = [...modelCatalog.models, ...modelCatalog.custom].find(item => item.id === picker.remembered)
    || (!picker.remembered ? modelCatalog.default : null);
  const options = selected?.efforts || [];
  effort.replaceChildren(new Option(options.length ? "思考强度：默认" : "思考强度：由模型决定", ""),
    ...options.map(id => new Option(effortNames[id] || id, id)));
  effort.disabled = !options.length;
  effort.value = options.includes(picker.strength) ? picker.strength : "";
}

function fillPicker(picker) {
  const local = element("optgroup");
  local.label = "本地 Codex";
  const knownDefault = modelCatalog.models.some(item => item.id === modelCatalog.default?.id);
  local.append(new Option(knownDefault ? "CLI 默认（" + modelCatalog.default.label + "）" : "沿用 CLI 默认", ""),
    ...modelCatalog.models.map(item => new Option(item.label, item.id)));
  const custom = element("optgroup");
  custom.label = "自定义模型";
  custom.append(...modelCatalog.custom.map(item => new Option(item.label, item.id)), new Option("＋ 自定义模型…", "__config__"));
  picker.model.replaceChildren(local, custom);
  const available = [...picker.model.options].some(option => option.value === picker.remembered);
  picker.model.value = available ? picker.remembered : "";
  picker.trigger.textContent = picker.model.selectedOptions[0]?.text || "选择执行模型";
  picker.choices.replaceChildren();
  for (const group of [local, custom]) {
    picker.choices.append(element("div", group.label, "model-menu-heading"));
    for (const option of group.children) {
      if (option.value === "__config__") continue;
      const item = element("button", option.text, "model-menu-choice");
      item.type = "button";
      item.setAttribute("aria-pressed", String(option.value === picker.model.value));
      item.onclick = () => {
        picker.model.value = option.value;
        picker.model.dispatchEvent(new Event("change"));
        closeModelMenu(true);
      };
      picker.choices.append(item);
    }
    if (group === custom && !modelCatalog.custom.length) {
      picker.choices.append(element("p", "尚未配置自定义模型。", "model-menu-empty"));
    }
  }
  picker.note.textContent = !available && !modelCatalog.loading ? "原模型当前不可用。此处将使用 CLI 默认，或可重新选择。"
    : modelCatalog.codex_unavailable ? "暂时无法读取本地 Codex 列表，可使用 CLI 默认。" : "";
  picker.note.hidden = !picker.note.textContent;
  fillEfforts(picker);
}

function configOptions(selected = "") {
  configForm.elements.profile.replaceChildren(new Option("添加新模型", ""),
    ...modelCatalog.custom.map(item => new Option(item.label, item.id)));
  configForm.elements.profile.value = selected;
}

function openModelConfig(picker = null) {
  configPicker = picker;
  configForm.reset();
  configOptions();
  $("model-config-message").hidden = true;
  $("model-config-dialog").showModal();
}

$("model-config-button").onclick = () => openModelConfig();
$("model-config-cancel").onclick = () => $("model-config-dialog").close();
$("model-config-dialog").addEventListener("close", () => { configForm.elements.key.value = ""; configPicker = null; });
configForm.elements.profile.onchange = () => {
  const selected = modelCatalog.custom.find(item => item.id === configForm.elements.profile.value);
  configForm.elements.url.value = selected?.url || "";
  configForm.elements.model.value = selected?.label || "";
  configForm.elements.key.value = "";
  configForm.elements.reasoning.checked = Boolean(selected?.efforts.length);
};
function configValues() {
  const fields = configForm.elements;
  return {url: fields.url.value, model: fields.model.value, key: fields.key.value, reasoning: fields.reasoning.checked};
}
$("model-config-test").onclick = async () => {
  if (!configForm.reportValidity()) return;
  const test = $("model-config-test");
  const save = configForm.querySelector('button[type="submit"]');
  const close = $("model-config-cancel");
  const note = $("model-config-message");
  test.disabled = save.disabled = close.disabled = true;
  note.hidden = false;
  note.textContent = "正在测试连接…";
  try {
    const result = await post("custom-model-test", configValues());
    note.textContent = result.message;
  } catch (err) {
    note.textContent = err.message;
  } finally {
    test.disabled = save.disabled = close.disabled = false;
  }
};
configForm.addEventListener("input", () => {
  if (!$("model-config-test").disabled) $("model-config-message").hidden = true;
});
$("model-config-dialog").addEventListener("cancel", event => {
  if ($("model-config-test").disabled) event.preventDefault();
});
configForm.addEventListener("submit", async event => {
  event.preventDefault();
  const save = configForm.querySelector('button[type="submit"]');
  const note = $("model-config-message");
  save.disabled = $("model-config-test").disabled = true;
  note.hidden = true;
  const fields = configForm.elements;
  try {
    const saved = await post("custom-model", configValues());
    fields.key.value = "";
    const caller = configPicker;
    const index = modelCatalog.custom.findIndex(item => item.id === saved.id);
    if (index < 0) modelCatalog.custom.push(saved);
    else modelCatalog.custom[index] = saved;
    if (caller) {
      caller.remembered = saved.id;
      caller.strength = "";
    }
    updatePickers();
    $("model-config-dialog").close();
  } catch (err) {
    note.textContent = err.message;
    note.hidden = false;
  } finally {
    save.disabled = $("model-config-test").disabled = false;
  }
});

function updatePickers() {
  for (const picker of modelPickers) {
    if (picker.host.isConnected) fillPicker(picker);
    else modelPickers.delete(picker);
  }
}

async function loadModels() {
  try {
    modelCatalog = await request("/api/models");
  } catch {
    modelCatalog.codex_unavailable = true;
  } finally {
    if ($("model-config-dialog").open) configOptions(configForm.elements.profile.value);
    updatePickers();
  }
}
modelCatalog.loading = true;
const creationModel = createModelPicker($("creation-model-picker"));
updateComposer(null);
loadModels();

