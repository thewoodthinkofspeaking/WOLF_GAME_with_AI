"""Small synchronous OpenAI-compatible client; run calls outside the GUI thread.

Only this module knows about HTTP.  The game engine must still validate model
actions: model output is conversation data, never authority over game state.
"""
from __future__ import annotations

import base64
import copy
import io
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx


class LLMError(RuntimeError):
    """User-readable error that never contains API credentials or server bodies."""


class _RetryableReply(LLMError):
    """A completed HTTP response with no usable final answer; retry once."""


def _extract_reply(response: httpx.Response, *, json_mode: bool) -> str:
    try:
        data = response.json()
        choice = data["choices"][0]
        message = choice["message"]
        if not isinstance(choice, dict) or not isinstance(message, dict):
            raise TypeError()
    except (ValueError, TypeError, KeyError, IndexError):
        raise LLMError("模型服务返回了无法识别的回复，请确认 API 地址提供 Chat Completions 接口。") from None

    reason = choice.get("finish_reason")
    if reason == "length":
        raise LLMError("模型回复超过长度限制，未收到完整正文。请缩短问题或使用非思考模型后重试。")
    if reason in ("aborted", "insufficient_system_resource"):
        raise _RetryableReply("模型服务中断了本次生成，重试后仍未完成，请稍后重新发送。")
    if reason == "content_filter":
        raise LLMError("模型服务未提供可展示的内容，请调整问题后重试。")
    if reason == "tool_calls" or message.get("tool_calls"):
        raise LLMError("模型返回了工具调用，本次未收到文字回复，请检查模型设置。")

    content = message.get("content")
    if isinstance(content, str):
        text = content.strip()
    elif isinstance(content, list):
        # Some compatible providers return typed text blocks. Never show their
        # reasoning blocks or turn arbitrary objects into user-visible strings.
        text = "".join(part["text"] for part in content
                       if isinstance(part, dict) and part.get("type") in ("text", "output_text")
                       and isinstance(part.get("text"), str)).strip()
    elif content is None:
        text = ""
    else:
        raise LLMError("模型正文的格式无法识别，请检查服务商的 Chat Completions 兼容性。")
    if text:
        return text
    if message.get("reasoning_content"):
        error = "模型只返回了内部推理，没有最终正文。请检查是否使用了非思考模型或关闭思考模式。"
    else:
        error = "模型服务返回了空回复，重试后仍未收到正文，请重新发送。"
    if json_mode:
        raise _RetryableReply(error)
    raise LLMError(error)


def image_part(path: Path) -> dict[str, Any]:
    """Encode a local image as a <=5 MiB JPEG, with EXIF rotation and size cap.

    Image files remain local until the caller explicitly submits the resulting
    message to ``chat``. Metadata is not copied into the encoded image.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    path = Path(path)
    try:
        if path.stat().st_size > 40 * 1024 * 1024:
            raise LLMError("图片文件超过 40 MB，请先缩小后再上传。")
        with Image.open(path) as original:
            if original.width * original.height > 30_000_000:
                raise LLMError("图片分辨率过大，请先缩小到 3000 万像素以内。")
            original.load()
            image = ImageOps.exif_transpose(original)
            image.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=85, optimize=True)
            data = output.getvalue()
            if len(data) > 5 * 1024 * 1024:
                raise LLMError("压缩后的图片超过 5 MB，请选择更小的图片。")
    except LLMError:
        raise
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise LLMError("无法读取图片，请选择有效的 PNG、JPEG 或 WebP 图片。") from None
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def _message_text(message: dict[str, Any]) -> str:
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text", "")) for part in content if part.get("type") == "text")
    return ""


class LLMClient:
    """Config needs base_url/api_key/model/vision_model/timeout/demo_mode attrs.

    ``transport`` is optional and intended for deterministic httpx.MockTransport
    tests. A new HTTP client per request avoids sharing closed clients across GUI
    workers. Text history is bounded to the first system message plus the latest
    24 messages; image bytes are included only in the latest user message.
    """

    def __init__(self, config: Any, *, transport: httpx.BaseTransport | None = None):
        self.config = config
        self.transport = transport

    @property
    def is_demo(self) -> bool:
        return bool(getattr(self.config, "demo_mode", False)) or not str(getattr(self.config, "api_key", "")).strip()

    def chat(self, messages: list[dict[str, Any]], *, model: str | None = None, json_mode: bool = False, max_tokens: int = 600) -> str:
        if not messages:
            raise LLMError("消息为空，请先输入文字、语音或图片。")
        prepared = self._prepare_messages(messages)
        if self.is_demo:
            return self._demo_response(prepared)
        base_url = str(self.config.base_url).strip().rstrip("/")
        try:
            parsed = urlsplit(base_url)
        except ValueError:
            raise LLMError("API 地址格式无效，请填写完整的 http 或 https 服务地址。") from None
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise LLMError("API 地址格式无效，请填写完整的 http 或 https 服务地址。")
        endpoint = base_url if parsed.path.endswith("/chat/completions") else base_url + "/chat/completions"
        contains_image = any(
            isinstance(message.get("content"), list)
            and any(part.get("type") == "image_url" for part in message["content"])
            for message in prepared
        )
        selected_model = model or (getattr(self.config, "vision_model", "") if contains_image else "") or self.config.model
        payload: dict[str, Any] = {"model": selected_model, "messages": prepared, "stream": False, "max_tokens": int(max_tokens)}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
            # DeepSeek requires the instruction as well as response_format.
            if not any("json" in _message_text(message).lower() for message in prepared):
                prepared.insert(0, {"role": "system", "content": "请只返回一个有效的 JSON 对象。"})
        if parsed.hostname == "api.deepseek.com":
            payload["thinking"] = {"type": "disabled"}
        for attempt in range(2):
            try:
                with httpx.Client(timeout=float(self.config.timeout), transport=self.transport) as client:
                    response = client.post(endpoint, headers={"Authorization": f"Bearer {str(self.config.api_key).strip()}"}, json=payload)
            except httpx.TimeoutException:
                raise LLMError("模型回复超时，请稍后重试，或在设置中增加超时时间。") from None
            except httpx.RequestError:
                raise LLMError("无法连接模型服务，请检查网络与 API 地址。") from None
            if response.status_code in (401, 403):
                raise LLMError("模型服务拒绝访问，请检查 API Key 和账号权限。")
            if response.status_code == 402:
                raise LLMError("模型账户余额不足，请检查服务商账户。")
            if response.status_code == 429:
                raise LLMError("模型服务请求过于频繁，请稍候再试。")
            if response.status_code >= 500:
                raise LLMError("模型服务暂时不可用，请稍后重试。")
            if not response.is_success:
                raise LLMError(f"模型服务返回错误（HTTP {response.status_code}），请检查模型名称、图片支持及参数。")
            try:
                return _extract_reply(response, json_mode=json_mode)
            except _RetryableReply as error:
                if attempt == 1:
                    raise LLMError(str(error)) from None

        raise LLMError("本次未收到模型回复，请重新发送。")

    @staticmethod
    def _prepare_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        prepared = copy.deepcopy(messages)
        first_system = prepared[0] if prepared[0].get("role") == "system" else None
        if len(prepared) > 25:
            prepared = ([first_system] if first_system else []) + prepared[-24:]
        last_user = next((index for index in range(len(prepared) - 1, -1, -1) if prepared[index].get("role") == "user"), -1)
        for index, message in enumerate(prepared):
            content = message.get("content")
            if isinstance(content, list) and index != last_user:
                message["content"] = [part for part in content if part.get("type") != "image_url"]
                if not message["content"]:
                    message["content"] = "[之前的一张图片，本轮不重复上传]"
        return prepared

    @staticmethod
    def _demo_response(messages: list[dict[str, Any]]) -> str:
        last_user = next((message for message in reversed(messages) if message.get("role") == "user"), {})
        text = _message_text(last_user)
        has_image = isinstance(last_user.get("content"), list) and any(part.get("type") == "image_url" for part in last_user["content"])
        if has_image:
            answer = "【本地演示】图片已载入；当前没有调用视觉模型，因此我还不能判断图片内容。配置 API Key 后可询问图片。"
            emotion = "thinking"
        elif "狼人杀" in text:
            answer = "【本地演示】想开一局狼人杀吗？点击“开一局狼人杀”即可体验六人教学局；当前 AI 使用明确标注的演示策略。"
            emotion = "happy"
        elif any(word in text for word in ("难过", "伤心", "累", "压力")):
            answer = "【本地演示】听起来你有些累，先休息一会儿吧。我在这里陪你；这条回复来自本地示例规则。"
            emotion = "sad"
        else:
            answer = "【本地演示】你好，我是鲸鱼娘！你可以输入文字、点击录音或选择图片。设置 API Key 后就能使用真实模型对话啦。"
            emotion = "happy"
        return json.dumps({"text": answer, "emotion": emotion}, ensure_ascii=False)

    image_part = staticmethod(image_part)
