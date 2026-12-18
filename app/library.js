"use strict";
let assets = [];
const checked = new Set();
let libraryError = "";
let libraryUploading = false;
let librarySignature = "";
let libraryNotice = "";
let deleteTargets = [];
let deleting = false;
let previewItems = [];
let previewIndex = 0;
function navigate(to) {
  for (const name of ["creation", "library", "works"]) {
    $(name).hidden = name !== to;
    $("nav-" + name).setAttribute("aria-current", name === to ? "page" : "false");
  }
  if (to === "library") refreshLibrary();
  if (to === "works") refreshWorks();
}
function tags(group, status) {
  const cell = element("td");
  if (status === "queued" || status === "labeling") {
    const indicator = element("span", status === "queued" ? "待识别" : "识别中", "loading");
    indicator.setAttribute("role", "status");
    cell.append(indicator);
  } else if (status === "failed") cell.textContent = "识别失败";
  else if (!group?.length) cell.textContent = "无";
  else cell.append(...group.map(value => element("span", value, "tag")));
  return cell;
}
const previewDialog = $("asset-preview");
const previousAsset = $("asset-prev");
const nextAsset = $("asset-next");
function drawAsset() {
  const asset = previewItems[previewIndex];
  $("asset-view").querySelector("video")?.pause();
  const media = element(asset.type === "video" ? "video" : "img");
  media.src = "/asset?" + new URLSearchParams({id: asset.id, original: "1"});
  if (asset.type === "video") {
    media.controls = true;
    media.preload = "metadata";
    media.playsInline = true;
  } else media.alt = asset.name;
  $("asset-preview-title").textContent = asset.name;
  $("asset-preview-title").title = asset.name;
  $("asset-preview-detail").textContent = [
    asset.type === "video" ? "视频" : "图片", asset.ratio,
    asset.duration == null ? "" : Math.round(asset.duration * 10) / 10 + " 秒",
  ].filter(Boolean).join(" · ");
  $("asset-preview-position").textContent = `${previewIndex + 1} / ${previewItems.length}`;
  $("asset-view").replaceChildren(media);
  previousAsset.disabled = previewIndex === 0;
  nextAsset.disabled = previewIndex === previewItems.length - 1;
}
function showAsset(asset, visible) {
  previewItems = visible;
  previewIndex = previewItems.findIndex(item => item.id === asset.id);
  drawAsset();
  previewDialog.showModal();
}
function shiftAsset(step) {
  const position = previewIndex + step;
  if (position < 0 || position >= previewItems.length) return;
  const focused = document.activeElement;
  previewIndex = position;
  drawAsset();
  if (focused === nextAsset && nextAsset.disabled) previousAsset.focus();
  if (focused === previousAsset && previousAsset.disabled) nextAsset.focus();
}
previousAsset.onclick = () => shiftAsset(-1);
nextAsset.onclick = () => shiftAsset(1);
previewDialog.addEventListener("keydown", event => {
  if (event.target.closest("video") || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  shiftAsset(event.key === "ArrowLeft" ? -1 : 1);
});
function updateOptions(id, values, label) {
  const select = $(id);
  const current = select.value;
  select.replaceChildren(new Option(label, ""), ...[...new Set(values)].sort().map(value => new Option(value)));
  if (values.includes(current)) select.value = current;
}
function renderLibrary() {
  const query = $("library-search").value.trim().toLowerCase();
  const type = $("type-filter").value;
  const ratio = $("ratio-filter").value, person = $("people-filter").value, scene = $("scene-filter").value;
  const visible = assets.filter(asset => (!type || asset.type === type) && (!ratio || asset.ratio === ratio)
    && (!person || asset.people?.includes(person)) && (!scene || asset.scenes?.includes(scene))
    && [asset.name, ...(asset.people || []), ...(asset.scenes || [])].join(" ").toLowerCase().includes(query));
  const rows = $("asset-rows");
  const previews = visible.filter(asset => asset.ratio);
  rows.replaceChildren();
  for (const asset of visible) {
    const row = element("tr");
    const select = element("input");
    select.type = "checkbox";
    select.checked = checked.has(asset.id);
    select.setAttribute("aria-label", "选择 " + asset.name);
    select.addEventListener("change", () => {
      libraryNotice = "";
      select.checked ? checked.add(asset.id) : checked.delete(asset.id);
      updateSelection();
    });
    const selection = element("td"); selection.append(select);
    const material = element("td");
    const shot = button("", () => showAsset(asset, previews));
    shot.className = "thumb";
    shot.disabled = !asset.ratio;
    shot.setAttribute("aria-label", "预览 " + asset.name);
    if (asset.ratio) {
      const preview = element("img"); preview.alt = ""; preview.src = "/asset?id=" + encodeURIComponent(asset.id);
      shot.append(preview);
      if (asset.type === "video") shot.append(element("span", "▶", "play"));
    } else shot.textContent = "—";
    const caption = element("div", "", "asset-caption");
    const name = element("span", asset.name, "asset-name");
    name.title = asset.name;
    caption.append(name, element("small", asset.type === "video" ? "视频" : "图片"));
    if (asset.error) caption.append(element("small", asset.error, "asset-error"));
    const item = element("div", "", "asset-item");
    item.append(shot, caption);
    material.append(item);
    const duration = asset.duration == null ? "—" : Math.round(asset.duration * 10) / 10 + " 秒";
    const size = asset.size < 1048576 ? (asset.size / 1024).toFixed(1) + " KB" : (asset.size / 1048576).toFixed(1) + " MB";
    row.append(selection, material, tags(asset.people, asset.status), tags(asset.scenes, asset.status),
               element("td", asset.ratio || "—"), element("td", duration), element("td", size));
    ["人物", "场景", "比例", "时长", "大小"].forEach((label, index) => {
      row.cells[index + 2].dataset.label = label;
    });
    rows.append(row);
  }
  if (!visible.length) {
    const row = rows.insertRow(), cell = row.insertCell(); cell.colSpan = 7;
    cell.className = "table-empty";
    cell.append(element("strong", assets.length ? "没有匹配的素材" : "素材库还没有内容"),
                element("p", assets.length ? "试试清除筛选条件或换一个关键词。" : "上传图片或视频后，可以用人物、场景和比例查找。"));
  }
  updateSelection();
}
function updateSelection() {
  $("use-assets").disabled = !checked.size || deleting || assets.some(asset => checked.has(asset.id) && !asset.ratio);
  $("delete-assets").disabled = !checked.size || deleting;
  $("library-status").textContent = libraryError || libraryNotice || (libraryUploading ? "正在上传…" :
    assets.length + " 件素材" + (checked.size ? " · 已选 " + checked.size + " 件" : ""));
}
async function refreshLibrary() {
  try {
    assets = await request("/api/library");
    const snapshot = JSON.stringify(assets);
    if (snapshot === librarySignature) return;
    librarySignature = snapshot;
    const ids = new Set(assets.map(asset => asset.id));
    for (const id of checked) if (!ids.has(id)) checked.delete(id);
    updateOptions("people-filter", assets.flatMap(asset => asset.people || []), "全部人物");
    updateOptions("scene-filter", assets.flatMap(asset => asset.scenes || []), "全部场景");
    updateOptions("ratio-filter", assets.flatMap(asset => asset.ratio ? [asset.ratio] : []), "全部比例");
    renderLibrary();
  } catch (err) { libraryError = err.message; updateSelection(); }
}
$("nav-creation").onclick = () => navigate("creation");
$("nav-library").onclick = () => navigate("library");
for (const id of ["library-search", "people-filter", "scene-filter", "ratio-filter", "type-filter"]) $(id).addEventListener("input", renderLibrary);
previewDialog.addEventListener("close", () => {
  $("asset-view").querySelector("video")?.pause();
  $("asset-view").replaceChildren();
  previewItems = [];
});
$("delete-assets").onclick = () => {
  deleteTargets = assets.filter(asset => checked.has(asset.id));
  if (!deleteTargets.length) return;
  $("delete-scope").textContent = `即将删除 ${deleteTargets.length} 件素材（包括筛选条件下未显示的已选素材）。`;
  $("delete-list").replaceChildren(...deleteTargets.map(asset => element("li", asset.name)));
  $("delete-dialog").showModal();
};
$("cancel-delete").onclick = () => $("delete-dialog").close();
$("delete-dialog").addEventListener("cancel", event => { if (deleting) event.preventDefault(); });
$("confirm-delete").onclick = async () => {
  deleting = true;
  $("confirm-delete").disabled = $("cancel-delete").disabled = true;
  libraryNotice = libraryError = "";
  updateSelection();
  try {
    const result = await post("library-delete", {assets: deleteTargets.map(asset => asset.id)});
    for (const id of result.deleted) checked.delete(id);
    const removed = new Set(result.deleted);
    setComposerAssets(composerAssets.filter(asset => !removed.has(asset.id)));
    libraryNotice = `已删除 ${result.deleted.length} 件素材。`;
    if (result.failed.length) libraryError = libraryNotice + "以下素材未能删除：" + result.failed.map(asset => asset.name).join("、");
    await refreshLibrary();
  } catch (err) { libraryError = err.message; }
  finally {
    deleting = false;
    $("confirm-delete").disabled = $("cancel-delete").disabled = false;
    $("delete-dialog").close();
    updateSelection();
  }
};
$("library-upload").onclick = () => $("library-files").click();
$("library-files").onchange = async () => {
  const input = $("library-files"), files = [...input.files];
  input.value = "";
  libraryError = libraryNotice = ""; libraryUploading = true; $("library-upload").disabled = true; updateSelection();
  const errors = [];
  try {
    for (const file of files) {
      try {
        const reason = selectionError(file);
        if (reason) throw new Error(reason);
        await request("/api/library-upload?" + new URLSearchParams({filename: file.name}), {
          method: "POST", headers: {"X-Local-Token": token, "Content-Type": "application/octet-stream"}, body: file});
        await refreshLibrary();
      } catch (err) { errors.push(file.name + "：" + err.message); }
    }
  } finally {
    libraryUploading = false; $("library-upload").disabled = false; libraryError = errors.join("；"); updateSelection();
  }
};
$("use-assets").onclick = () => {
  if (importingAssets) {
    libraryError = "正在创建任务，请稍候。"; updateSelection(); return;
  }
  const selected = new Set(composerAssets.map(asset => asset.id));
  const selection = assets.filter(asset => checked.has(asset.id) && !selected.has(asset.id));
  if (composerAssets.length + selection.length > 12) {
    libraryError = "一次创作最多选 12 件素材。"; updateSelection(); return;
  }
  libraryError = "";
  setComposerAssets([...composerAssets, ...selection]);
  checked.clear();
  renderLibrary();
  navigate("creation");
  $("new-job").elements.idea.focus();
};
setInterval(() => { if (!$("library").hidden) refreshLibrary(); }, 2000);
