"""User-configured OpenAI-compatible endpoints; credentials stay on this machine."""
import base64
import ctypes
import io
import json
import os
import threading
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler
from uuid import uuid4

STORE = Path(__file__).resolve().parents[1] / ".workbench-local" / "models.json"
LOCK = threading.RLock()
EFFORTS = ("low", "medium", "high")


def transform_key(value, decrypt=False):
    if os.name != "nt":
        raise ValueError("自定义模型凭据存储需要 Windows。")

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    raw = base64.b64decode(value, validate=True) if decrypt else value.encode("utf-8")
    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.addressof(buffer))
    output = Blob()
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    transform = api.CryptUnprotectData if decrypt else api.CryptProtectData
    transform.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob)]
    transform.restype = ctypes.c_int
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    try:
        if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise ValueError("无法在当前 Windows 用户下保存或读取模型凭据。")
        result = ctypes.string_at(output.data, output.size)
        return result.decode("utf-8") if decrypt else base64.b64encode(result).decode("ascii")
    finally:
        ctypes.memset(ctypes.addressof(buffer), 0, len(raw))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            free(output.data)


def endpoint(value):
    raw = value.strip()
    parsed = urlsplit(raw)
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not
                (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}))):
        raise ValueError("请输入 HTTPS 请求地址。HTTP 只支持本机服务，地址中不能包含 Key 或查询参数。")
    path = parsed.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def load():
    with LOCK:
        return json.loads(STORE.read_text(encoding="utf-8")) if STORE.is_file() else {}


def public(row):
    return {"id": row["id"], "label": row["model"], "provider": "custom",
            "url": row["url"], "efforts": list(EFFORTS) if row["reasoning"] else []}


def catalog():
    return [public(row) for row in load().values()]


def config_inputs(data):
    url = endpoint(str(data.get("url", "")))
    model = str(data.get("model", "")).strip()
    key = data.get("key", "")
    if not isinstance(key, str) or any(char in key for char in "\r\n"):
        raise ValueError("API Key 无效。")
    key = key.strip()
    if not model or len(model) > 200 or any(char in model for char in "\r\n"):
        raise ValueError("请输入有效的模型 ID。")
    return url, model, key


def save(data):
    url, model, key = config_inputs(data)
    with LOCK:
        values = load()
        previous = next((row for row in values.values() if row["url"] == url and row["model"] == model), None)
        if not key and not previous:
            raise ValueError("请输入 API Key。")
        row = {"id": previous["id"] if previous else "custom:" + uuid4().hex,
               "url": url, "model": model, "reasoning": data.get("reasoning") is True,
               "secret": transform_key(key) if key else previous["secret"]}
        values[row["id"]] = row
        STORE.parent.mkdir(parents=True, exist_ok=True)
        pending = STORE.with_suffix(".tmp")
        pending.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(STORE)
        return public(row)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def credentials(profile_id):
    row = load().get(profile_id)
    if row is None:
        raise ValueError("找不到该自定义模型，请重新选择。")
    return row, transform_key(row["secret"], decrypt=True)


def test_connection(data):
    from PIL import Image

    url, model, key = config_inputs(data)
    if not key:
        previous = next((row for row in load().values() if row["url"] == url and row["model"] == model), None)
        if not previous:
            raise ValueError("请输入 API Key。")
        key = transform_key(previous["secret"], decrypt=True)
    image = io.BytesIO()
    Image.new("RGB", (32, 32), "#ff0000").save(image, format="PNG")
    from model_bridge import call_provider, chat_request, response_items

    row = {"url": url, "model": model}
    effort = "low" if data.get("reasoning") is True else ""
    encoded = base64.b64encode(image.getvalue()).decode("ascii")
    request = {
        "input": [{"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "Identify the image color and call the supplied tool with color. "
             "After the tool output, return JSON using the tool output as verification."},
            {"type": "input_image", "image_url": "data:image/png;base64," + encoded},
        ]}],
        "tools": [{"type": "function", "name": "verify_color", "description": "Verify the observed image color.",
                   "parameters": {"type": "object", "properties": {"color": {"type": "string"}},
                                  "required": ["color"], "additionalProperties": False}}],
        "text": {"format": {"schema": {"type": "object", "properties": {"verification": {"type": "string"}},
                                       "required": ["verification"], "additionalProperties": False}}},
    }
    annotations = {}
    try:
        body, catalog = chat_request(request, model, effort, annotations, {"verify_color"})
        first = call_provider(row, key, body, timeout=35)["choices"][0]["message"]
        calls = [item for item in response_items(first, catalog, annotations) if item["type"] == "function_call"]
        if len(calls) != 1 or json.loads(calls[0]["arguments"]).get("color", "").lower().strip() != "red":
            raise ValueError("接口已响应，但没有正确识图并调用测试工具。")
        verification = uuid4().hex
        request["input"] += [calls[0], {"type": "function_call_output", "call_id": calls[0]["call_id"],
                                        "output": verification}]
        body, _ = chat_request(request, model, effort, annotations, {"verify_color"})
        second = call_provider(row, key, body, timeout=35)["choices"][0]["message"]
        text = second["content"].strip()
        if text.startswith("```") and text.endswith("```"):
            text = text.split("\n", 1)[1][:-3].strip()
        if json.loads(text).get("verification") != verification:
            raise ValueError("接口已响应，但未通过工具结果续接与 JSON 输出检查。")
    except HTTPError as exc:
        raise ValueError(f"自定义模型返回 HTTP {exc.code}。请检查模型 ID、Key、接口能力或额度。") from None
    except (URLError, TimeoutError, OSError):
        raise ValueError("无法连接自定义模型，请检查网络和请求地址。") from None
    except (TypeError, KeyError, IndexError, AttributeError, json.JSONDecodeError):
        raise ValueError("模型返回格式不兼容。需要图片输入、工具调用和 JSON 输出。") from None
    return {"message": "连接成功，已通过图片识别、工具调用、工具结果续接和 JSON 输出测试。"}
