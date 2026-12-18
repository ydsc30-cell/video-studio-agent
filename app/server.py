"""Single-user web interface bound to the loopback address."""
import json
import mimetypes
import re
import secrets
import shutil
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit

import agent_gateway as agent
import library
import codex_models
import custom_models
import preproduction as pp
from plan_presentation import render_presentation
from storylines import render_storylines
from probe_media import IMAGE_EXT

c = agent.c
CHAT_ACTIONS = {"message", "generate", "choose", "feedback", "followup", "continue", "export", "deliver", "reopen"}
ATTACHMENT_EXTENSIONS = c.MEDIA_EXTENSIONS | {".gif"}
DELIVERABLE_EXTENSIONS = ATTACHMENT_EXTENSIONS | {".txt", ".md", ".srt", ".ass", ".vtt", ".json", ".pdf"}
UI = Path(__file__).resolve().parent
TOKEN = secrets.token_urlsafe(32)
BUSY = threading.Lock()
TABS = {}
TAB_LOCK = threading.Lock()
LAST_TAB = 0
LABELS = None
MAX_VIDEO = 2 * 1024**3


def state_path(job):
    return job / "work/ui_state.json"


def read(job):
    return c.load_json(state_path(job))


def save(job, **update):
    state = read(job) if state_path(job).is_file() else {}
    pending = state_path(job).with_suffix(".tmp")
    c.save_json(pending, {**state, **update})
    pending.replace(state_path(job))


def log_event(job, **event):
    event.setdefault("at", c.shanghai_now().isoformat())
    with (job / "work/ui_events.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")


def history_output(job, version, stage, *, prefer_live=False):
    paths = c.version_paths(job, version)
    plan = c.load_json(paths["work"] / "plan.json")
    still = plan["format"] == "static_image"
    out = paths["output"]
    if stage == "preview":
        if plan.get("format") == "hyperframes":
            archive = job / "work/ui_history_media" / paths["version"]
            if archive.is_dir() and (not prefer_live or not (out / "preview_cover.png").is_file()):
                out = archive
            media = out / "preview_cover.png"
            cover = media
        else:
            name = "preview.png" if still else "preview.mp4"
            archive = job / "work/ui_history_media" / paths["version"]
            if archive.is_dir() and (not prefer_live or not (out / name).is_file()):
                out = archive
            media = out / name
            cover = out / "preview_cover.png"
    else:
        candidates = [path for path in out.glob("*.mp4") if path.name != "preview.mp4"]
        media = out / "image.png" if still else (candidates[0] if len(candidates) == 1 else None)
        cover = out / "cover.png"
    if not media or not media.is_file():
        return None, None
    return media, cover if cover.is_file() else None


def work_files(manifest_path):
    """Resolve the formal video and its display files from the delivery manifest."""
    output = manifest_path.parent
    job = output.parent.parent
    if manifest_path.resolve() != manifest_path or not manifest_path.is_file():
        raise ValueError("作品交付清单无效。")
    manifest = c.load_json(manifest_path)
    if manifest["job_id"] != job.name:
        raise ValueError("作品与交付清单不一致。")

    def artifact(kind, extensions):
        entry = manifest["outputs"].get(kind)
        if not entry:
            return None
        path = (job / entry["path"]).resolve()
        if (path.parent != output or path.suffix.lower() not in extensions
                or path.name.lower() in {"preview.mp4", "preview_cover.png"} or not path.is_file()):
            return None
        return path

    media = artifact("video", {".mp4"}) or artifact("image", IMAGE_EXT)
    return media, artifact("cover", IMAGE_EXT), artifact("publish", {".txt"})


def works_catalog():
    results = []
    for manifest_path in c.JOBS_DIR.glob("*/output/v*/manifest.json"):
        try:
            video, cover, publish = work_files(manifest_path)
            if not video:
                continue
            copy = publish.read_text(encoding="utf-8-sig") if publish else ""
            parts = re.split(r"(?m)^【(标题|描述|话题)】[ \t]*$", copy)
            fields = {key: value.strip() for key, value in zip(parts[1::2], parts[2::2])}
            timestamp = video.stat().st_mtime
            query = urlencode({"job": video.parents[2].name, "folder": video.parent.name})
            results.append((timestamp, {
                "title": fields.get("标题") or video.stem,
                "body": fields.get("描述", ""),
                "produced_at": datetime.fromtimestamp(timestamp, tz=c.SHANGHAI_TZ).isoformat(timespec="seconds"),
                "video": "/work-media?" + query,
                "is_image": video.suffix.lower() in IMAGE_EXT,
                "cover": "/work-media?" + query + "&cover=1" if cover else "",
            }))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # A stale or incomplete delivery does not hide other works.
    return [item for _, item in sorted(results, key=lambda entry: entry[0], reverse=True)]


def archive_preview(job, version):
    paths = c.version_paths(job, version)
    out = paths["output"]
    target = job / "work/ui_history_media" / paths["version"]
    if target.is_dir():
        return
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="preview-", dir=target.parent) as temporary:
        pending = Path(temporary) / "ready"
        pending.mkdir()
        for name in ("preview.png", "preview.mp4", "preview_cover.png", "publish.txt"):
            source = out / name
            if source.is_file():
                shutil.copy2(source, pending / name)
        studio = paths["work"] / "studio.json"
        if studio.is_file():
            shutil.copy2(studio, pending / "studio.json")
        pending.replace(target)


def user_event(job, kind, payload):
    messages = {"export": "已看过预览，导出正式版", "deliver": "已核对成片，生成交付清单",
                "reopen": "重新打开当前版本的 HyperFrames Studio 预览，不修改工程，也不正式渲染"}
    if kind == "generate":
        path = job / "work/ui_intake.json"
        entry = c.load_json(path) if path.is_file() else {
            "idea": c.load_brief(job)["user_direction"]["raw_text"],
            "sources": [source.relative_to(job).as_posix() for source in c.job_input_files(job)],
        }
        files = entry.get("attachments") or [{"name": Path(path).name, "path": path} for path in entry.get("sources", [])]
        if entry.get("attachment"):
            asset = entry["attachment"]
            files.append({"name": asset.get("name", "GIF 贴图.gif"), "path": asset["path"]})
        return {"text": entry["idea"] or "提交剪辑要求", "files": files}
    return {"text": payload.get("message") or payload.get("label") or messages.get(kind, ""),
            "files": payload.get("attachments", [])}


def legacy_history(job, events):
    """Read existing project records for tasks created before conversation logging."""
    first = next((i for i, entry in enumerate(events) if entry.get("type") == "user"), len(events))
    legacy = events[:first]
    if events and first == 0:
        initial = job / "work/ui_intake.json"
        first_entry = events[0]
        if (first_entry.get("action") == "generate" or
                (initial.is_file() and first_entry.get("files")
                 and first_entry["text"] == (c.load_json(initial)["idea"] or "提交剪辑要求"))):
            return events
    brief = c.load_brief(job)
    legacy.append({"type": "user", "at": brief["created_at"], **user_event(job, "generate", {})})
    work = job / "work"
    for path in sorted((work / "preproduction").glob("r*/proposal.json")):
        candidate = c.load_json(path)["candidate"]
        revision = candidate["revision"]
        created = candidate["created_at"]
        feedback = candidate.get("user_feedback")
        if feedback:
            legacy.append({"type": "user", "at": created, "text": feedback["user_message"]})
        if (path.parent / "presented.json").is_file():
            legacy.append({"type": "result", "at": created, "stage": "plans", "revision": revision})
        approval_path = path.with_name("approval.json")
        if approval_path.is_file() and not feedback:
            approval = c.load_json(approval_path)
            if approval.get("mode") == "user_selected":
                legacy.append({"type": "user", "at": approval["confirmed_at"], "text": approval["user_message"]})
    for path in sorted((work / "versions").glob("v*/plan.json")):
        version = c.load_json(path)["version"]
        out = c.version_paths(job, version)["output"]
        formal_stage = "done" if (out / "manifest.json").is_file() else "review"
        for stage in ("preview", formal_stage):
            media, _ = history_output(job, version, stage)
            if media:
                at = datetime.fromtimestamp(media.stat().st_mtime, tz=c.SHANGHAI_TZ).isoformat()
                legacy.append({"type": "result", "at": at, "stage": stage, "version": version})
    if first != len(events):
        # A new record may share the same artifact as an archived legacy snapshot.
        recorded = {(e.get("revision"), e.get("version"), e.get("stage")) for e in events[first:] if e.get("type") == "result"}
        cutoff = events[first]["at"]
        legacy = [e for e in legacy if e.get("at", "") <= cutoff and (e.get("type") != "result" or
                  (e.get("revision"), e.get("version"), e.get("stage")) not in recorded)]
    return sorted(legacy, key=lambda entry: entry.get("at", "")) + events[first:]


def find_job(name):
    job = c.resolve_job(name)
    if not state_path(job).is_file():
        raise ValueError("这不是本机界面创建的任务。")
    return job


def result_attachment(job, relative):
    path = (job / relative).resolve()
    if (not path.is_relative_to(job.resolve()) or not path.is_file()
            or path.suffix.lower() not in DELIVERABLE_EXTENSIONS):
        raise ValueError("Agent 返回的附件位置或格式无效。")
    return path


def workbench_model(model, effort):
    return codex_models.resolve_choice(model, effort)


def action(job, kind, data):
    state = read(job)
    if kind == "present":
        if pp.active_proposal(job)["revision"] != data.get("revision"):
            raise ValueError("方案已变化，请刷新页面。")
        pp.mark_presented(job)
        return

    version = state.get("version")
    pin = state.get("preview_pin")
    event = user_event(job, kind, data)
    operation = {**data, "text": event["text"]}
    if kind == "generate":
        path = job / "work/ui_intake.json"
        operation["input"] = c.load_json(path) if path.is_file() else {
            "idea": c.load_brief(job)["user_direction"]["raw_text"],
            "sources": [item["path"] for item in c.load_job_sources(job)["sources"]],
            "attachment": c.load_brief(job).get("gif_overlay"),
        }
    # Preserve the media shown to the user before the project may replace it.
    if version and state.get("stage") == "preview":
        paths = c.version_paths(job, version)
        out = paths["output"]
        if (any((out / name).is_file() for name in ("preview.mp4", "preview.png"))
                or (paths["work"] / "studio.json").is_file()):
            archive_preview(job, version)
    model = (workbench_model(data["model"], data.get("effort", "")) if "model" in data
             else state.get("codex_model"))
    request = {"action": kind, "user_operation": operation, "current_version": version,
               "last_result": state.get("agent_result"), "visible_preview": pin}
    result = agent.send(job, request, model)
    stage = result["stage"]
    message = result["message"]
    update = {"agent_result": result, "summary": message, "question": "", "pending_action": None,
              "codex_model": model, "error": ""}
    if stage == "question":
        update["question"] = message
    elif stage == "blocked":
        update["error"] = message
    elif stage == "plans":
        receipt = pp.active_proposal(job)
        update.update(stage=stage, version=None, preview_pin=None, visible_revision=receipt["revision"])
    elif stage in {"preview", "review"} or (stage == "done" and result["version"]):
        reported_version = result["version"]
        if not re.fullmatch(r"v[0-9]{3,}", reported_version):
            raise ValueError("Agent 返回的作品版本无效。")
        if stage == "preview":
            validated = pp.check_preview_artifacts(job, reported_version)
            archive_preview(job, reported_version)
        else:
            pp.check_published_version(job, reported_version, preview_pin=pin,
                                       require_manifest=stage == "done")
            validated = None
        update.update(stage=stage, version=reported_version, preview_pin=validated, visible_revision=None)
    save(job, **update)


def start(job, kind, payload):
    event = user_event(job, kind, payload)
    save(job, busy=True, operation=kind, error="", message="", started_at=c.shanghai_now().isoformat())
    log_event(job, type="user", action=kind, **event)

    def worker():
        try:
            action(job, kind, payload)
            state = read(job)
            receipt = state["agent_result"]
            result = {"stage": receipt["stage"], "text": receipt["message"]}
            if receipt["version"]:
                result["version"] = receipt["version"]
            if receipt.get("artifacts"):
                result["artifacts"] = receipt["artifacts"]
            if receipt["stage"] == "plans":
                result["revision"] = state["visible_revision"]
            log_event(job, type="result", **result)
        except (Exception, SystemExit) as exc:
            message = str(exc) or type(exc).__name__
            save(job, error=message)
            log_event(job, type="result", stage="error", text=message)
        finally:
            try:
                save(job, busy=False)
            finally:
                BUSY.release()

    threading.Thread(target=worker, daemon=True).start()


def presentations(candidate):
    if pp.is_storyline_document(candidate):
        sections = {}
        for section in re.split(r"(?m)^## ", render_storylines(candidate))[1:]:
            plan_id = section.split("｜", 1)[0].strip()
            sections[plan_id] = section
        ordered = sorted(candidate["plans"], key=lambda plan: plan["id"] != candidate.get("recommended_id"))
        return [{"id": plan["id"], "title": plan["name"], "duration": plan["duration_range"][1],
                 "duration_range": plan["duration_range"], "summary": plan["viewer_experience"],
                 "world": plan["world"], "device": plan["device"], "form": plan["form"],
                 "first_two_seconds": plan["first_two_seconds"], "engine": plan["engine"],
                 "recommended": plan["id"] == candidate.get("recommended_id"), "bold": plan["bold"],
                 "text": sections[plan["id"]]} for plan in ordered]
    result = []
    for plan in candidate["plans"]:
        single = {**candidate, "plans": [plan]}
        result.append({"id": plan["id"], "title": plan["title"], "duration": plan["duration_sec"],
                       "summary": plan["viewer_plan"]["finished_feel"],
                       "text": render_presentation(single).split("\n## ", 1)[-1]})
    return result


def recorded_events(job):
    events = job / "work/ui_events.jsonl"
    if events.is_file():
        with events.open(encoding="utf-8") as stream:
            return [json.loads(line) for line in stream if line.endswith("\n")]
    return []


def archived_studio(job, version, prefer_live=False):
    paths = c.version_paths(job, version)
    plan = c.load_json(paths["work"] / "plan.json")
    if plan.get("format") != "hyperframes":
        return None
    if prefer_live:
        import hyperframes_pipeline as hp
        return hp.preview_status(job.name, paths["version"])
    path = job / "work/ui_history_media" / paths["version"] / "studio.json"
    if not path.is_file():
        return None
    record = c.load_json(path)
    return {**record, "running": False, "state": "stopped"}


def public_state(job):
    state = read(job)
    state["events"] = legacy_history(job, recorded_events(job))
    if state["busy"]:
        return {**state, "job": job.name}
    candidate_path = job / "work/plan_candidates.json"
    if candidate_path.is_file() and state.get("stage") == "plans":
        candidate = c.load_json(candidate_path)
        state["revision"] = candidate["revision"]
        approval_path = job / "work" / "approval.json"
        if approval_path.is_file():
            state["selected_plan_id"] = c.load_json(approval_path)["selected_id"]
        state["plans"] = presentations(candidate)
    if candidate_path.is_file() and state.get("stage") == "review":
        candidate = c.load_json(candidate_path)
        selected = c.load_json(job / "work/approval.json")["selected_id"]
        candidate["plans"] = [plan for plan in candidate["plans"] if plan["id"] == selected]
        state["review_plan"] = presentations(candidate)[0]["text"]
    state["job"] = job.name
    version = state.get("version")
    if version and state.get("stage") in {"preview", "review", "done"}:
        paths = c.version_paths(job, version)
        plan = c.load_json(paths["work"] / "plan.json")
        if plan.get("format") == "hyperframes" and state["stage"] == "preview":
            studio = archived_studio(job, version, prefer_live=True)
            publish = paths["output"] / "publish.txt"
            state.update(studio_preview={"url": studio["url"], "running": bool(studio.get("running"))},
                         cover="preview_cover.png", is_image=False,
                         publish=publish.read_text(encoding="utf-8") if publish.is_file() else "")
        else:
            video, cover = history_output(job, version, state["stage"], prefer_live=True)
            if video:
                state.update(video=video.name, cover=cover.name if cover else None,
                             is_image=video.suffix.lower() == ".png",
                             publish=video.with_name("publish.txt").read_text(encoding="utf-8"))
    return state


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, data, content_type="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def same_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        try:
            if not self.same_host():
                self.send(403, {"error": "仅本机访问"})
                return
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path == "/":
                html = (UI / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
                self.send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            elif url.path in {"/ui.js", "/library.js", "/works.js", "/style.css"}:
                file = UI / url.path[1:]
                self.send(200, file.read_bytes(), mimetypes.guess_type(file.name)[0])
            elif url.path == "/api/jobs":
                self.send(200, [p.parent.parent.name for p in sorted(c.JOBS_DIR.glob("*/work/ui_state.json"), reverse=True)])
            elif url.path == "/api/job-list":
                paths = sorted(c.JOBS_DIR.glob("*/work/ui_state.json"), key=lambda path: path.parent.parent.stat().st_ctime, reverse=True)
                self.send(200, [{"id": path.parent.parent.name,
                                 "title": c.load_brief(path.parent.parent).get("topic") or path.parent.parent.name}
                                for path in paths])
            elif url.path == "/api/health":
                self.send(200, {"app": "short-video-workbench"})
            elif url.path == "/api/models":
                self.send(200, codex_models.available())
            elif url.path == "/api/library":
                self.send(200, library.catalog())
            elif url.path == "/api/works":
                self.send(200, works_catalog())
            elif url.path == "/work-media":
                root = c.JOBS_DIR.resolve()
                job = root / query["job"][0]
                output = job / "output"
                folder = output / query["folder"][0]
                if job.resolve().parent != root or folder.resolve().parent != output or not folder.name.startswith("v"):
                    raise ValueError("作品位置无效。")
                video, cover, _ = work_files(folder / "manifest.json")
                file = cover if query.get("cover") else video
                if video and file:
                    self.media(file)
                else:
                    self.send(404, {"error": "作品文件不存在。"})
            elif url.path == "/asset":
                path = library.folder(query["id"][0])
                name = c.load_json(path / "record.json")["file"] if query.get("original") else "thumb.jpg"
                self.media(path / name)
            elif url.path == "/api/state":
                self.send(200, public_state(find_job(query["job"][0])))
            elif url.path == "/agent-file":
                job = find_job(query["job"][0])
                relative = query["path"][0]
                if not any(artifact["path"] == relative for event in recorded_events(job)
                           if event.get("type") == "result" for artifact in event.get("artifacts", [])):
                    raise ValueError("该文件未作为任务结果交付。")
                self.media(result_attachment(job, relative))
            elif url.path == "/chat-file":
                job = find_job(query["job"][0])
                file = (job / query["path"][0]).resolve()
                roots = [job / "input", job / "work/ui_attachments", job / "work/overlays"]
                if (not any(file.is_relative_to(root.resolve()) for root in roots) or not file.is_file()
                        or file.suffix.lower() not in ATTACHMENT_EXTENSIONS):
                    raise ValueError("附件文件无效。")
                self.media(file)
            elif url.path == "/api/history-plan":
                job = find_job(query["job"][0])
                revision = query["revision"][0]
                if not re.fullmatch(r"r\d{3,}", revision):
                    raise ValueError("方案版本无效。")
                folder = job / "work/preproduction" / revision
                if not (folder / "presented.json").is_file() and not any(
                        event.get("type") == "result" and event.get("stage") == "plans"
                        and event.get("revision") == revision for event in recorded_events(job)):
                    raise ValueError("该方案未在对话中展示。")
                stored = c.load_json(folder / "proposal.json")
                self.send(200, presentations(stored["candidate"]))
            elif url.path in {"/api/history-output", "/history-media"}:
                job = find_job(query["job"][0])
                version, stage = query["version"][0], query["stage"][0]
                if not re.fullmatch(r"v\d{3,}", version) or stage not in {"preview", "review", "done"}:
                    raise ValueError("作品版本无效。")
                media, cover = history_output(job, version, stage)
                if not media:
                    self.send(404, {"error": "历史预览文件已清理。"})
                elif url.path == "/api/history-output":
                    publish = media.with_name("publish.txt")
                    response = {"is_image": media.suffix == ".png", "cover": bool(cover),
                                "publish": publish.read_text(encoding="utf-8") if publish.is_file() else ""}
                    if stage == "preview":
                        plan = c.load_json(c.version_paths(job, version)["work"] / "plan.json")
                        if plan.get("format") == "hyperframes":
                            live = (state_path(job).is_file() and read(job).get("stage") == "preview"
                                    and read(job).get("version") == version)
                            studio = archived_studio(job, version, prefer_live=live)
                            if studio:
                                response.update(studio_preview={"url": studio["url"],
                                                "running": bool(studio.get("running"))}, is_image=False, cover=False)
                    self.send(200, response)
                elif query.get("cover"):
                    if cover:
                        self.media(cover)
                    else:
                        self.send(404, {"error": "没有历史封面。"})
                else:
                    self.media(media)
            elif url.path == "/media":
                job = find_job(query["job"][0])
                state = read(job)
                if state.get("stage") not in {"preview", "review", "done"} or not state.get("version"):
                    raise ValueError("当前对话没有作品。")
                media = next((path for path in history_output(job, state["version"], state["stage"], prefer_live=True)
                              if path and path.name == query["name"][0]), None)
                if not media and state.get("stage") == "preview" and query["name"][0] == "preview_cover.png":
                    paths = c.version_paths(job, state["version"])
                    plan = c.load_json(paths["work"] / "plan.json")
                    candidate = paths["output"] / "preview_cover.png"
                    media = candidate if plan.get("format") == "hyperframes" and candidate.is_file() else None
                if not media:
                    raise ValueError("媒体与当前任务版本不一致。")
                self.media(media)
            else:
                self.send(404, {"error": "页面不存在"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (Exception, SystemExit) as exc:
            self.send(400, {"error": str(exc)})

    def media(self, path):
        size = path.stat().st_size
        start, end = 0, size - 1
        header = self.headers.get("Range")
        if header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
            if match and (match[1] or match[2]):
                start = int(match[1]) if match[1] else max(0, size - int(match[2]))
                end = min(end, int(match[2])) if match[1] and match[2] else end
            if not match or not (match[1] or match[2]) or not 0 <= start <= end < size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(206 if header else 200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0])
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if header:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining:
                chunk = stream.read(min(remaining, 1024**2))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_POST(self):
        global LAST_TAB
        locked = False
        try:
            if not self.same_host():
                self.send(403, {"error": "请从本机应用页面操作"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            url = urlsplit(self.path)
            beacon_token = parse_qs(url.query).get("token", [""])[0] if url.path == "/api/tab" else ""
            if not secrets.compare_digest(self.headers.get("X-Local-Token", "") or beacon_token, TOKEN):
                if 0 < length <= (MAX_VIDEO if url.path == "/api/upload" else 25600):
                    self.receive(length)
                self.send(403, {"error": "页面会话已过期，请刷新工作台后再试。", "code": "session_expired"})
                return
            if url.path == "/api/tab":
                if not 0 < length <= 1024:
                    raise ValueError("会话请求无效。")
                request = json.loads(self.rfile.read(length))
                tab = request["tab"]
                if not isinstance(tab, str) or len(tab) > 64:
                    raise ValueError("会话编号无效。")
                with TAB_LOCK:
                    LAST_TAB = time.monotonic()
                    if request.get("closed"):
                        TABS.pop(tab, None)
                    else:
                        TABS[tab] = LAST_TAB
                self.send(200, {})
                return
            if url.path == "/api/library-upload":
                if not 0 < length <= MAX_VIDEO:
                    raise ValueError("请选择不超过 2 GB 的素材。")
                record = library.store_upload(self, parse_qs(url.query).get("filename", [""])[0], length)
                LABELS.put(record["id"])
                self.send(202, record)
                return
            if url.path in {"/api/custom-model", "/api/custom-model-test"}:
                if not 0 < length <= 16384:
                    raise ValueError("模型配置内容无效。")
                data = json.loads(self.rfile.read(length))
                handle = custom_models.test_connection if url.path.endswith("-test") else custom_models.save
                self.send(200, handle(data))
                return
            if url.path == "/api/library-delete":
                if not 0 < length <= 25600:
                    raise ValueError("删除请求无效。")
                data = json.loads(self.rfile.read(length))
                if not BUSY.acquire(blocking=False):
                    raise ValueError("工作台正在识别或制作素材，请完成后再删除。")
                locked = True
                self.send(200, library.delete_selection(data.get("assets")))
                return
            if url.path == "/api/shutdown":
                if not 0 <= length <= 25600:
                    raise ValueError("退出请求无效。")
                self.receive(length)
                if not BUSY.acquire(blocking=False):
                    raise ValueError("任务仍在处理，请完成后再退出。")
                try:
                    self.send(200, {})
                finally:
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if url.path == "/api/present":
                if not 0 < length <= 25600:
                    raise ValueError("请求内容无效。")
                data = json.loads(self.rfile.read(length))
                job = find_job(data.pop("job"))
                if read(job)["busy"]:
                    raise ValueError("请等待项目完成当前步骤。")
                action(job, "present", data)
                self.send(200, {})
                return
            if not BUSY.acquire(blocking=False):
                raise ValueError("已有处理任务正在运行，请稍后。")
            locked = True
            if url.path == "/api/upload":
                query = parse_qs(url.query)
                job, kind, payload = self.upload(query, length)
                start(job, kind, payload)
                locked = False
                self.send(202, {"job": job.name})
            elif url.path.startswith("/api/"):
                if not 0 < length <= 25600:
                    raise ValueError("请求内容无效。")
                data = json.loads(self.rfile.read(length))
                job = find_job(data.pop("job"))
                kind = url.path.removeprefix("/api/")
                if kind not in CHAT_ACTIONS:
                    raise ValueError("未知的界面操作。")
                data.pop("attachments", None)
                start(job, kind, data)
                locked = False
                self.send(202, {})
            else:
                raise ValueError("未知操作。")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (Exception, SystemExit) as exc:
            self.send(400, {"error": str(exc)})
        finally:
            if locked:
                BUSY.release()

    def receive(self, length, stream=None):
        while length:
            chunk = self.rfile.read(min(length, 1024**2))
            if not chunk:
                raise ValueError("素材传输中断，请重新选择。")
            if stream is not None:
                stream.write(chunk)
            length -= len(chunk)

    def upload(self, query, length):
        existing_job = find_job(query["job"][0]) if "job" in query else None
        if existing_job:
            kind = query.get("kind", [""])[0]
            details = json.loads(query.get("details", ["{}"])[0])
            if kind not in CHAT_ACTIONS:
                raise ValueError("未知的界面操作。")
            details = {key: details[key] for key in ("model", "effort", "revision", "selected", "show_again") if key in details}
        files = json.loads(query["files"][0]) if "files" in query else []
        if not isinstance(files, list) or len(files) > 12:
            raise ValueError("一次最多上传 12 个附件。")
        selected = {}
        for item in files:
            if isinstance(item, str):
                if item in selected:
                    raise ValueError("同一素材库项目只能选一次。")
                path = library.folder(item)
                record = c.load_json(path / "record.json")
                selected[item] = (record["name"], path / record["file"])
                continue
            if (not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                    or type(item[1]) is not int or not 0 < item[1] <= MAX_VIDEO):
                raise ValueError("每件素材须非空且不超过 2 GB。")
            if Path(item[0]).suffix.lower() not in ATTACHMENT_EXTENSIONS:
                raise ValueError("请选择项目支持的图片、GIF、视频或音频。")
        if sum(item[1] for item in files if isinstance(item, list)) != length:
            raise ValueError("素材传输不完整，请重新选择。")
        idea = query.get("idea", [""])[0].strip()
        if len(idea) > 2000:
            raise ValueError("想法请控制在 2000 字以内。")
        if not idea and not files:
            raise ValueError("请输入消息或添加素材。")
        model = workbench_model(query.get("model", [""])[0], query.get("effort", [""])[0])
        if files:
            first = files[0]
            first_name = selected[first][0] if isinstance(first, str) else first[0]
        else:
            first_name = "新任务"
        requested_topic = query.get("topic", [""])[0]
        topic = c.sanitize_topic(requested_topic or Path(first_name).stem)[:56]
        if not existing_job and not files and not requested_topic:
            topic += "-" + secrets.token_hex(3)
        root = c.JOBS_DIR
        root.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="ui-upload-", dir=root) as folder:
            uploads = []
            transfers = []
            used = set()
            for index, entry in enumerate(files, 1):
                existing = isinstance(entry, str)
                name, location = selected[entry] if existing else entry
                extension = location.suffix.lower() if existing else Path(name).suffix.lower()
                stem = c.sanitize_topic(Path(name).stem)[:72] or "素材"
                filename = stem + extension
                while filename.casefold() in used:
                    filename = f"{index}-{filename}"
                used.add(filename.casefold())
                source = Path(folder) / filename
                if existing:
                    shutil.copy2(location, source)
                else:
                    with source.open("xb") as stream:
                        self.receive(location, stream)
                    if extension in {*IMAGE_EXT, ".mp4"}:
                        uploads.append((source.name, name))
                transfers.append((source.name, name))
            agent.ensure_ready(model)
            job = existing_job or c.create_job(topic)
            target = job / "work/ui_attachments" / secrets.token_hex(12)
            attachments = []
            if transfers:
                target.parent.mkdir(exist_ok=True)
                Path(folder).replace(target)
                attachments = [{"name": name, "path": (target / filename).relative_to(job).as_posix()}
                               for filename, name in transfers]
            if existing_job:
                details.update(message=idea, attachments=attachments)
                return job, kind, details
            save(job, busy=False, version=None, error="", codex_model=model)
            c.save_json(job / "work/ui_intake.json", {"idea": idea, "sources": [], "attachments": attachments})
            for asset in library.register_uploads([(target / filename, name) for filename, name in uploads]):
                if LABELS:
                    LABELS.put(asset)
        return job, "generate", {"message": idea, "attachments": attachments}



def main():
    global LABELS
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        if not args.desktop:
            raise
        from urllib.request import urlopen
        url = f"http://127.0.0.1:{args.port}/"
        try:
            with urlopen(url + "api/health", timeout=2) as response:
                if json.load(response).get("app") != "short-video-workbench":
                    raise ValueError("工作台服务标识不匹配。")
        except (OSError, ValueError):
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0, "工作台端口被占用。如果旧版命令窗口还开着，请关闭它，再双击启动。", "短视频工作台", 0x30,
            )
            return
        webbrowser.open(url)
        return
    with server:
        LABELS = library.LabelQueue(BUSY)
        for asset in library.catalog():
            if asset["status"] in {"queued", "labeling"}:
                LABELS.put(asset["id"])
        def watch_tabs():
            while True:
                time.sleep(1)
                now = time.monotonic()
                with TAB_LOCK:
                    for tab, stamp in list(TABS.items()):
                        if now - stamp > 90:
                            TABS.pop(tab)
                    expired = LAST_TAB and not TABS and now - LAST_TAB > 5
                    if expired and not LABELS.queue.unfinished_tasks and BUSY.acquire(blocking=False):
                        break
            server.shutdown()
        threading.Thread(target=watch_tabs, daemon=True).start()
        for path in c.JOBS_DIR.glob("*/work/ui_state.json"):
            job = path.parent.parent
            state = read(job)
            if state.get("busy"):
                save(job, busy=False, error="上次处理已中断。")
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"短视频工作台已启动 {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()


if __name__ == "__main__":
    main()
