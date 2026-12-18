"""Discover the models exposed by the user's authenticated local Codex CLI."""
import json
import re
import subprocess
import threading
import time

import agent_gateway as agent
import custom_models

_lock = threading.Lock()
_cache = None
_checked_at = 0


def _discover():
    with subprocess.Popen(
        [agent.codex_executable(), "app-server", "--listen", "stdio://"],
        cwd=agent.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as child:
        deadline = threading.Timer(12, child.kill)
        deadline.start()
        next_id = 0

        def send(method, params, *, notification=False):
            nonlocal next_id
            request = {"method": method, "params": params}
            if not notification:
                next_id += 1
                request["id"] = next_id
            child.stdin.write(json.dumps(request) + "\n")
            child.stdin.flush()
            if notification:
                return None
            for line in child.stdout:
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if reply.get("id") == next_id:
                    if "error" in reply:
                        raise ValueError(f"Codex 未能返回 {method}。")
                    return reply["result"]
            raise ValueError("未能读取本机 Codex 模型列表。")

        try:
            send("initialize", {"clientInfo": {"name": "short_video_workbench", "version": "0.1.0"}})
            send("initialized", {}, notification=True)
            models = {}
            cursor = None
            default = None
            while True:
                params = {"limit": 100}
                if cursor:
                    params["cursor"] = cursor
                page = send("model/list", params)
                for item in page["data"]:
                    model = item.get("model")
                    if model and not item.get("hidden"):
                        levels = [level["reasoningEffort"] for level in item.get("supportedReasoningEfforts", [])
                                  if isinstance(level, dict) and level.get("reasoningEffort")]
                        models[model] = {"id": model, "label": item.get("displayName") or model,
                                         "provider": "codex", "efforts": levels}
                        if item.get("isDefault"):
                            default = model
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            try:
                config = send("config/read", {"cwd": str(agent.ROOT)})
                default = config.get("config", {}).get("model") or default
            except ValueError:
                default = None
            options = [row for model, row in models.items()
                       if (match := re.match(r"^gpt-(\d+)(?:[.\-]|$)", model)) and int(match[1]) >= 6]
            effective = models.get(default) or ({"id": default, "label": default, "efforts": []} if default else None)
            return {"models": options, "default": effective}
        finally:
            deadline.cancel()
            child.kill()


def catalog():
    global _cache, _checked_at
    with _lock:
        if _cache is None or time.monotonic() - _checked_at > 300:
            _cache = _discover()
            _checked_at = time.monotonic()
        return _cache


def available():
    try:
        result = catalog()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        result = {"models": [], "default": None, "codex_unavailable": True}
    return {**result, "custom": custom_models.catalog()}


def resolve_choice(model, effort=""):
    if not isinstance(effort, str):
        raise ValueError("思考强度无效。")
    if model == "" and effort == "":
        return None
    if not isinstance(model, str) or len(model) > 120:
        raise ValueError("模型选择无效。")
    if model.startswith("custom:"):
        choices = custom_models.catalog()
    else:
        result = catalog()
        if model == "":
            item = result["default"]
            if not item or effort not in item["efforts"]:
                raise ValueError("CLI 默认模型不支持该思考强度。")
            return {"id": "", "label": "沿用 CLI 默认", "provider": "codex", "effort": effort}
        choices = result["models"]
    for item in choices:
        if item["id"] == model:
            if effort and effort not in item["efforts"]:
                raise ValueError("此模型不支持所选思考强度。")
            return {"id": item["id"], "label": item["label"], "provider": item["provider"], "effort": effort}
    raise ValueError("所选模型当前不可用，请重新选择。")
