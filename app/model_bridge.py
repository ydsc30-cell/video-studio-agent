"""Transport adapter for Codex Responses and user-configured Chat Completions."""
import json
import secrets
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from uuid import uuid4

import custom_models

LOCAL_TOOLS = {"exec_command", "write_stdin", "shell_command", "shell", "view_image", "apply_patch"}


def call_provider(row, key, body, *, timeout=180):
    request = Request(row["url"], json.dumps(body).encode("utf-8"),
                      {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with build_opener(custom_models.NoRedirect()).open(request, timeout=timeout) as upstream:
        return json.load(upstream)

def tool_catalog(tools, permitted=LOCAL_TOOLS):
    catalog = {}
    for spec in tools:
        namespace = spec["name"] if spec["type"] == "namespace" else None
        for tool in spec["tools"] if namespace else [spec]:
            if tool["type"] not in {"function", "custom"} or tool["name"] not in permitted:
                continue
            alias = f"tool_{len(catalog)}"
            catalog[alias] = (namespace, tool)
    return catalog


def content_parts(parts):
    if isinstance(parts, str):
        return parts
    content = []
    for part in parts:
        if part["type"] in {"input_text", "output_text"}:
            content.append({"type": "text", "text": part["text"]})
        elif part["type"] == "input_image":
            content.append({"type": "image_url", "image_url": {"url": part["image_url"]}})
    return content


def chat_request(request, model, effort, annotations, permitted=LOCAL_TOOLS):
    catalog = tool_catalog(request.get("tools", []), permitted)
    aliases = {(namespace, tool["name"]): alias for alias, (namespace, tool) in catalog.items()}
    messages = []
    if request.get("instructions"):
        messages.append({"role": "system", "content": request["instructions"]})
    schema = request.get("text", {}).get("format", {}).get("schema")
    if schema:
        messages.append({"role": "system", "content": "最终回复必须是符合此 JSON Schema 的对象，不要使用代码块：\n"
                         + json.dumps(schema, ensure_ascii=False)})
    items = request.get("input", [])
    if isinstance(items, str):
        items = [{"type": "message", "role": "user", "content": items}]
    pending = None
    outputs = []
    images = []

    def flush_outputs():
        messages.extend(outputs)
        outputs.clear()
        if images:
            messages.append({"role": "user", "content": [
                {"type": "text", "text": "Images returned by the preceding local tools:"}, *images]})
            images.clear()

    for item in items:
        kind = item.get("type", "message")
        if kind in {"function_call", "custom_tool_call"}:
            if pending is None or outputs:
                flush_outputs()
                pending = {"role": "assistant", "content": None, "tool_calls": []}
                messages.append(pending)
            name = item["name"]
            namespace = item.get("namespace")
            arguments = item.get("arguments", "") if kind == "function_call" else json.dumps({"input": item["input"]})
            call_id = item["call_id"]
            pending["tool_calls"].append({
                "id": call_id, "type": "function",
                "function": {"name": aliases.get((namespace, name), "previous_tool"), "arguments": arguments},
                **annotations.get(call_id, {}),
            })
        elif kind in {"function_call_output", "custom_tool_call_output"}:
            value = item.get("output", "")
            content = content_parts(value) if isinstance(value, list) else str(value)
            if isinstance(content, list):
                images.extend(part for part in content if part["type"] == "image_url")
                content = "\n".join(part["text"] for part in content if part["type"] == "text") or "See the attached image."
            outputs.append({"role": "tool", "tool_call_id": item["call_id"], "content": content})
        elif kind == "message":
            flush_outputs()
            pending = None
            role = "system" if item["role"] == "developer" else item["role"]
            content = content_parts(item.get("content", []))
            if content:
                messages.append({"role": role, "content": content})
    flush_outputs()
    body = {"model": model, "messages": messages}
    if catalog:
        tools = []
        for alias, (namespace, tool) in catalog.items():
            parameters = tool.get("parameters") or {"type": "object", "properties": {
                "input": {"type": "string"}}, "required": ["input"]}
            full_name = ".".join(filter(None, (namespace, tool["name"])))
            description = full_name + ": " + tool.get("description", "")
            tools.append({"type": "function", "function": {"name": alias, "description": description,
                                                            "parameters": parameters}})
        body["tools"] = tools
    if effort:
        body["reasoning_effort"] = effort
    return body, catalog


def response_items(message, catalog, annotations):
    if message.get("content"):
        yield {"id": "msg_" + uuid4().hex, "type": "message", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": message["content"], "annotations": []}]}
    for call in message.get("tool_calls") or []:
        name = call["function"]["name"]
        if name not in catalog:
            raise ValueError("模型调用了未提供的工具。")
        namespace, tool = catalog[name]
        call_id = call["id"]
        if "extra_content" in call:
            annotations[call_id] = {"extra_content": call["extra_content"]}
        arguments = call["function"]["arguments"]
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, ensure_ascii=False)
        item = {"id": "fc_" + uuid4().hex, "name": tool["name"], "call_id": call_id,
                "type": "function_call", "arguments": arguments, "status": "completed"}
        if namespace:
            item["namespace"] = namespace
        if tool["type"] == "custom":
            item["type"] = "custom_tool_call"
            item["input"] = json.loads(item.pop("arguments"))["input"]
        yield item


@contextmanager
def serve(row, key, effort="", annotations=None):
    token = secrets.token_urlsafe(24)
    if annotations is None:
        annotations = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, status, data, mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != f"/{token}/responses":
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 96 * 1024 * 1024:
                    raise ValueError("自定义模型请求大小无效。")
                body, catalog = chat_request(json.loads(self.rfile.read(length)), row["model"], effort, annotations)
                result = call_provider(row, key, body)
                choice = result["choices"][0]
                if choice.get("finish_reason") in {"content_filter", "length"}:
                    raise ValueError("模型输出被过滤或超出长度限制。")
                items = list(response_items(choice["message"], catalog, annotations))
                if not items:
                    raise ValueError("模型没有返回回复或工具调用。")
            except HTTPError as exc:
                self.problem(exc.code, f"自定义模型服务返回 HTTP {exc.code}，请检查接口、模型能力或额度。")
                return
            except (URLError, TimeoutError, OSError):
                self.problem(502, "无法连接自定义模型服务。")
                return
            except (TypeError, KeyError, ValueError, IndexError):
                self.problem(400, "自定义模型请求或返回格式不兼容，请运行模型配置中的测试。")
                return
            response = {"id": "resp_" + uuid4().hex, "status": "completed", "model": row["model"], "output": items}
            usage = result.get("usage") or {}
            response["usage"] = {"input_tokens": usage.get("prompt_tokens", 0),
                                 "output_tokens": usage.get("completion_tokens", 0),
                                 "total_tokens": usage.get("total_tokens", 0)}
            events = [("response.created", {"response": {**response, "status": "in_progress", "output": []}})]
            for index, item in enumerate(items):
                events.append(("response.output_item.done", {"output_index": index, "item": item}))
            events.append(("response.completed", {"response": response}))
            data = "".join(f"event: {kind}\ndata: " + json.dumps({"type": kind, "sequence_number": index, **payload})
                           + "\n\n" for index, (kind, payload) in enumerate(events))
            self.send(200, data.encode("utf-8"), "text/event-stream")

        def problem(self, status, message):
            self.send(status, json.dumps({"error": {"message": message, "type": "invalid_request_error"}}).encode("utf-8"))

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/{token}"
        finally:
            server.shutdown()
            thread.join()
