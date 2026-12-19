"""Web API 共用工具：统一响应与同步 HTTP 请求。"""

from __future__ import annotations

import json
import os
import socket
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from astrbot.api.web import json_response



class ApiBaseMixin:
    # (代理地址, 探测时刻, 是否可用)：避免每次市场请求都探一遍端口。
    _market_proxy_probe: tuple[str, float, bool] = ("", 0.0, False)

    @staticmethod
    def _ok(**data: Any):
        return json_response({"status": "ok", **data})

    def _market_proxy(self) -> str:
        """主题市场请求用的代理地址，空字符串表示直连/走环境变量。

        环境判断：配置 market_proxy 优先（默认本机 7890，PC 上是 mihomo
        旁路、手机/电脑上是 FlClash 混合端口）；已设 HTTP(S)_PROXY 环境
        变量时交给 urllib 默认处理；代理端口探不通就回退直连，旧环境
        没有本地代理时行为不变。
        """
        if any(
            os.environ.get(key)
            for key in ("https_proxy", "HTTPS_PROXY", "http_proxy", "HTTP_PROXY")
        ):
            return ""
        try:
            proxy = str(self._cfg("market_proxy", "http://127.0.0.1:7890") or "").strip()
        except Exception:
            proxy = "http://127.0.0.1:7890"
        if not proxy:
            return ""
        if "://" not in proxy:
            proxy = f"http://{proxy}"
        parsed = urllib.parse.urlparse(proxy)
        host, port = parsed.hostname, parsed.port
        if not host or not port:
            return ""
        cached_proxy, cached_at, cached_ok = self._market_proxy_probe
        now = time.time()
        if cached_proxy == proxy and now - cached_at < 60:
            return proxy if cached_ok else ""
        try:
            with socket.create_connection((host, port), timeout=0.5):
                ok = True
        except OSError:
            ok = False
        type(self)._market_proxy_probe = (proxy, now, ok)
        return proxy if ok else ""

    def _urlopen_market(self, req: urllib.request.Request, timeout: float):
        """打开市场请求：优先走本地代理，代理连不上时回退直连。"""
        proxy = self._market_proxy()
        if not proxy:
            return urllib.request.urlopen(req, timeout=timeout)
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError):
            # 代理中途挂了别让市场整个用不了，失效探测缓存后直连重试。
            type(self)._market_proxy_probe = (proxy, time.time(), False)
            direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            return direct.open(req, timeout=timeout)

    def _http_sync(
        self,
        url: str,
        method: str = "GET",
        token: str = "",
        body: Any = None,
        multipart: tuple[str, bytes] | None = None,
        timeout: float = 30.0,
    ) -> Any:
        headers = {"User-Agent": "astrbot-fish-house"}
        data = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if multipart is not None:
            boundary, payload = multipart
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
            data = payload
        elif body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._urlopen_market(req, timeout=timeout) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Type", "").startswith("application/json"):
                    return json.loads(raw.decode("utf-8"))
                return raw
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw.decode("utf-8"))
                message = payload.get("message") or payload.get("detail") or str(exc)
            except Exception:
                message = raw.decode("utf-8", "ignore")[:200] or str(exc)
            raise RuntimeError(f"HTTP {exc.code}: {message}") from exc

    @staticmethod
    def _multipart_file(filename: str, data: bytes) -> tuple[str, bytes]:
        boundary = "----fishhouse" + uuid.uuid4().hex
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/zip\r\n\r\n"
        ).encode("utf-8")
        tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
        return boundary, head + data + tail
