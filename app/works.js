"use strict";

const workPlayer = $("work-player");
const workPlayerMedia = $("work-player-media");
const workDate = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function playWork(work) {
  const video = element(work.is_image ? "img" : "video");
  video.src = work.video;
  if (work.is_image) video.alt = work.title;
  else {
    if (work.cover) video.poster = work.cover;
    video.controls = true;
    video.playsInline = true;
  }
  video.setAttribute("aria-label", work.title);
  $("work-player-title").textContent = work.title;
  $("work-player-error").hidden = true;
  video.addEventListener("error", () => { $("work-player-error").hidden = false; });
  workPlayerMedia.replaceChildren(video);
  workPlayer.showModal();
  if (!work.is_image) video.play().catch(() => {});
}

function workCard(work) {
  const card = element("article", "", "work-card");
  const poster = element("button", "", "work-poster");
  poster.type = "button";
  poster.setAttribute("aria-label", (work.is_image ? "查看 " : "播放 ") + work.title);
  if (work.cover) {
    const image = element("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = work.cover;
    image.addEventListener("error", () => image.remove());
    poster.append(image);
  }
  const play = element("span", "", "work-play-icon");
  play.setAttribute("aria-hidden", "true");
  poster.append(play);
  poster.onclick = () => playWork(work);

  const details = element("div", "", "work-details");
  const date = element("time", workDate.format(new Date(work.produced_at)));
  date.dateTime = work.produced_at;
  details.append(element("h3", work.title));
  if (work.body) details.append(element("p", work.body, "work-body"));
  details.append(date);
  card.append(poster, details);
  return card;
}

async function refreshWorks() {
  const status = $("works-status");
  const grid = $("works-grid");
  status.textContent = "正在读取作品…";
  status.classList.remove("works-empty");
  try {
    const works = await request("/api/works");
    grid.replaceChildren(...works.map(workCard));
    status.textContent = works.length ? `${works.length} 部作品` : "暂无已交付的作品";
  } catch (err) {
    grid.replaceChildren();
    status.textContent = err.message;
  }
  status.classList.toggle("works-empty", !grid.childElementCount);
}

$("nav-works").onclick = () => navigate("works");
workPlayer.addEventListener("close", () => {
  const video = workPlayerMedia.querySelector("video");
  if (!video) return;
  video.pause();
  video.removeAttribute("src");
  video.load();
  workPlayerMedia.replaceChildren();
});
