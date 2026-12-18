"""Persistent local asset catalog and serial vision labeling."""
import math
import queue
import re
import shutil
import threading
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

import agent_gateway as agent
import shot_review
from probe_media import IMAGE_EXT, probe, summarize

c = agent.c

STORE = agent.ROOT / "asset-library"
LABEL_PROMPT = Path(__file__).with_name("asset_labels.md")


def folder(asset):
    if not re.fullmatch(r"[a-f0-9]{32}", asset):
        raise ValueError("无效素材编号。")
    path = (STORE / asset).resolve()
    if not path.is_relative_to(STORE.resolve()) or not (path / "record.json").is_file():
        raise ValueError("素材不存在。")
    return path


def catalog():
    records = []
    for path in STORE.glob("*/record.json"):
        if not re.fullmatch(r"[a-f0-9]{32}", path.parent.name):
            continue
        try:
            records.append(c.load_json(path))
        except FileNotFoundError:
            continue
    return sorted(records, key=lambda row: row["created"], reverse=True)


def delete_selection(assets):
    if not isinstance(assets, list) or not assets or any(not isinstance(asset, str) for asset in assets):
        raise ValueError("请先勾选要删除的素材。")
    root = STORE.resolve()
    if root != STORE.absolute() or STORE.is_symlink() or STORE.is_junction():
        raise ValueError("素材库目录异常，已取消删除。")
    targets = []
    for asset in dict.fromkeys(assets):
        path = folder(asset)
        expected = root / asset
        if path != expected or expected.is_symlink() or expected.is_junction():
            raise ValueError("素材目录异常，已取消删除。")
        record = c.load_json(path / "record.json")
        if record.get("id") != asset:
            raise ValueError("素材编号不一致，已取消删除。")
        targets.append((asset, path, record["name"]))
    deleted, failed = [], []
    for asset, path, name in targets:
        try:
            shutil.rmtree(path)
            deleted.append(asset)
        except OSError:
            failed.append({"id": asset, "name": name})
    return {"deleted": deleted, "failed": failed}


def save(path, record):
    draft = path / "record.tmp"
    c.save_json(draft, record)
    draft.replace(path / "record.json")


def register_uploads(uploads):
    known = catalog()
    added = []
    for source, name in uploads:
        fingerprint = c.file_fingerprint(source)
        key = fingerprint["sha256"]
        if any(row["size"] == fingerprint["size"] and Path(row["file"]).suffix == source.suffix
               and (row.get("sha256") or c.file_fingerprint(folder(row["id"]) / row["file"])["sha256"]) == key
               for row in known):
            continue
        asset = uuid4().hex
        path = STORE / asset
        path.mkdir(parents=True)
        filename = "original" + source.suffix
        try:
            shutil.copy2(source, path / filename)
            record = {"id": asset, "name": Path(name).name, "file": filename, "sha256": key,
                      "type": "video" if source.suffix == ".mp4" else "image", "size": fingerprint["size"],
                      "created": c.shanghai_now().isoformat(), "status": "queued"}
            save(path, record)
        except Exception:
            (path / filename).unlink(missing_ok=True)
            (path / "record.tmp").unlink(missing_ok=True)
            path.rmdir()
            raise
        known.append(record)
        added.append(asset)
    return added


def clean_labels(result):
    labels = {}
    for field in ("people", "scenes"):
        values = result[field]
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError("Codex 未返回有效的标签。")
        labels[field] = list(dict.fromkeys(value.strip() for value in values if value.strip()))
    return labels


def store_upload(handler, name, length):
    ext = Path(name).suffix.lower()
    if ext not in {*IMAGE_EXT, ".mp4"}:
        handler.receive(length)
        raise ValueError("请选择 MP4 或 JPG、PNG、WebP、BMP。")
    asset = uuid4().hex
    path = STORE / asset
    path.mkdir(parents=True)
    source = path / ("original" + ext)
    with source.open("wb") as stream:
        handler.receive(length, stream)
    record = {"id": asset, "name": Path(name).name, "file": source.name,
              "type": "video" if ext == ".mp4" else "image", "size": source.stat().st_size,
              "created": c.shanghai_now().isoformat(), "status": "queued"}
    save(path, record)
    return record


def inspect(path):
    record = c.load_json(path / "record.json")
    source = path / record["file"]
    images = []
    if record["type"] == "image":
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original)
            width, height = image.size
            image.thumbnail((540, 540))
            image.convert("RGB").save(path / "thumb.jpg")
        duration = None
        images.append(path / "thumb.jpg")
    else:
        info = summarize(source, probe(source))
        width, height, duration = info["width"], info["height"], info["duration_sec"]
        if not width or not height or not duration:
            raise ValueError("无法读取此视频。")
        for index, fraction in enumerate((0.15, 0.5, 0.85)):
            frame = path / ("thumb.jpg" if index == 0 else f"frame-{index}.jpg")
            shot_review._extract(source, frame, duration * fraction)
            images.append(frame)
    gcd = math.gcd(width, height)
    record.update(ratio=f"{width // gcd}:{height // gcd}", duration=duration, status="labeling")
    save(path, record)
    (path / "work").mkdir(exist_ok=True)
    result = agent.label(path, LABEL_PROMPT.read_text(encoding="utf-8"), images)
    record.update(clean_labels(result))
    record["status"] = "ready"
    save(path, record)


class LabelQueue:
    def __init__(self, processing_lock):
        self.lock = processing_lock
        self.queue = queue.Queue()
        threading.Thread(target=self.work, daemon=True).start()

    def work(self):
        while True:
            asset = self.queue.get()
            try:
                with self.lock:
                    try:
                        path = folder(asset)
                    except ValueError:
                        # A queued upload can be removed before labeling starts.
                        continue
                    try:
                        inspect(path)
                    except Exception as exc:
                        record = c.load_json(path / "record.json")
                        save(path, {**record, "status": "failed", "error": str(exc)[:300]})
            finally:
                self.queue.task_done()

    def put(self, asset):
        self.queue.put(asset)
