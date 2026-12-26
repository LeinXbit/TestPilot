from __future__ import annotations

import base64
import json
import logging
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import Settings
from backend.targets.base import FixturePreparationError, TargetAdapter

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

ENDPOINTS: list[dict[str, Any]] = [
    {
        "method": "GET",
        "path": "/health",
        "description": "服务健康检查，无需鉴权；响应体是 JSON 字符串 \"ok\"",
        "auth": "none",
        "request_body": None,
        "success": '200 "ok"',
        "errors": [],
        "safe_mutating": False,
        "response_kind": "text",
    },
    {
        "method": "POST",
        "path": "/base/captcha",
        "description": "生成登录验证码，无需鉴权；返回 captchaId、picPath、captchaLength、openCaptcha",
        "auth": "none",
        "request_body": {},
        "success": "200 {code:0, data:{captchaId, picPath, captchaLength, openCaptcha}, msg}",
        "errors": [],
        "safe_mutating": False,
    },
    {
        "method": "POST",
        "path": "/base/login",
        "description": "管理员登录。业务错误仍返回 HTTP 200，但响应体 code=7；成功时 code=0 且 data.token 存在。必须提供有效 captchaId+captcha 和正确 username/password。",
        "auth": "none",
        "request_body": {"username": "string", "password": "string", "captcha": "string", "captchaId": "string"},
        "success": "200 {code:0, data:{token, user}, msg:'登录成功'}",
        "errors": [
            {"http_status": 200, "code": 7, "error_code": "CAPTCHA_ERROR", "message": "验证码错误"},
            {"http_status": 200, "code": 7, "error_code": "INVALID_CREDENTIALS", "message": "用户名不存在或者密码错误"},
        ],
        "safe_mutating": False,
    },
    {
        "method": "GET",
        "path": "/user/getUserInfo",
        "description": "获取当前登录用户信息；需要请求头 x-token: <JWT>；无 token 或 token 无效时返回 HTTP 401 且响应体 code=7",
        "auth": "x-token",
        "request_body": None,
        "success": "200 {code:0, data:{userInfo:{...}}, msg}",
        "errors": [{"http_status": 401, "code": 7, "error_code": "UNAUTHORIZED", "message": "未登录或非法访问，请登录"}],
        "safe_mutating": False,
    },
    {
        "method": "POST",
        "path": "/user/getUserList",
        "description": "分页查询用户列表；需要请求头 x-token: <JWT>；请求体 {page, pageSize}；成功返回 code=0 且 data.list/data.total",
        "auth": "x-token",
        "request_body": {"page": 1, "pageSize": 2},
        "success": "200 {code:0, data:{list:[...], total:int}, msg}",
        "errors": [{"http_status": 401, "code": 7, "error_code": "UNAUTHORIZED", "message": "未登录或非法访问，请登录"}],
        "safe_mutating": False,
    },
]

ERROR_CODES = ["CAPTCHA_ERROR", "INVALID_CREDENTIALS", "UNAUTHORIZED"]


class GinVueAdminAdapter(TargetAdapter):
    key = "gin_vue_admin"
    name = "Gin-Vue-Admin"
    description = "本地 gin-vue-admin v3 管理后台（Go + Gin + Vue），通过真实登录、鉴权与用户接口验证测试闭环。"
    auth_scheme = "x-token"
    auth_header = "x-token"

    @property
    def default_base_url(self) -> str:
        from backend.config import get_settings

        return get_settings().gin_vue_admin_base_url

    def endpoints(self, settings: Settings) -> list[dict[str, Any]]:
        return ENDPOINTS

    def error_codes(self, settings: Settings) -> list[str]:
        return ERROR_CODES

    def placeholder_aliases(self, settings: Settings) -> dict[str, str]:
        return {
            "captcha": "captcha:valid1",
            "captcha_code": "captcha:valid1",
            "captchaId": "captcha_id:valid1",
            "captcha_id": "captcha_id:valid1",
            "captcha:invalid": "captcha:wrong",
            "captchaId:invalid": "captcha_id:invalid",
            "captcha_id:invalid": "captcha_id:invalid",
            "token": "token:admin",
            "admin_token": "token:admin",
            "username": "gva:username",
            "password": "gva:password",
            "wrong_password": "gva:wrong_password",
        }

    def placeholder_catalog(self, settings: Settings) -> list[dict[str, str]]:
        return [
            {"placeholder": "{{token:admin}}", "meaning": "管理员预登录后获得的 JWT（请求头 x-token 使用）"},
            {"placeholder": "{{token:invalid}}", "meaning": "无效 JWT 字符串"},
            {"placeholder": "{{gva:username}}", "meaning": "管理员用户名 admin"},
            {"placeholder": "{{gva:password}}", "meaning": "管理员正确密码"},
            {"placeholder": "{{gva:wrong_password}}", "meaning": "错误的管理员密码"},
            {"placeholder": "{{captcha:valid1}}", "meaning": "一组尚未使用的有效验证码答案（用于正常登录用例）"},
            {"placeholder": "{{captcha_id:valid1}}", "meaning": "与 {{captcha:valid1}} 配对的 captchaId"},
            {"placeholder": "{{captcha:valid2}}", "meaning": "另一组尚未使用的有效验证码答案（用于错误密码用例）"},
            {"placeholder": "{{captcha_id:valid2}}", "meaning": "与 {{captcha:valid2}} 配对的 captchaId"},
            {"placeholder": "{{captcha:wrong}}", "meaning": "错误验证码答案（6 位数字字符串）"},
            {"placeholder": "{{captcha_id:invalid}}", "meaning": "不存在的 captchaId"},
        ]

    # ------------------------------------------------------------------ captcha
    @staticmethod
    def _ocr_captcha(image_bytes: bytes) -> list[str]:
        try:
            import ddddocr
            from PIL import Image
            import io
        except Exception as exc:  # noqa: BLE001
            raise FixturePreparationError(
                "gin-vue-admin 预登录需要识别数字验证码，请先安装依赖：pip install ddddocr pillow"
            ) from exc

        candidates: list[str] = []
        # Prefer beta=False in the fallback OCR path; it was more accurate on GVA's digit captcha.
        img = Image.open(io.BytesIO(image_bytes))
        for beta in (False, True):
            try:
                ocr = ddddocr.DdddOcr(show_ad=False, beta=beta)
                processed = img.resize((img.width * 2, img.height * 2)) if beta is False else img
                text = "".join(ch for ch in ocr.classification(processed) if ch.isalnum()).lower()
                if text and text not in candidates:
                    candidates.append(text)
            except Exception:  # noqa: BLE001
                continue
        return candidates

    @staticmethod
    def _redis_get(redis_url: str, key: str) -> str:
        """Minimal RESP GET so we can read GVA's Redis-backed captcha answer deterministically."""
        try:
            parsed = urlparse(redis_url or "")
            host = parsed.hostname or "127.0.0.1"
            port = int(parsed.port or 6379)
            db = int((parsed.path or "/0").strip("/") or 0)
            payload = bytearray()
            if parsed.password:
                args = [b"AUTH", parsed.password.encode()]
                if parsed.username:
                    args.insert(1, parsed.username.encode())
                payload += f"*{len(args)}\r\n".encode()
                for arg in args:
                    payload += f"${len(arg)}\r\n".encode() + arg + b"\r\n"
            if db:
                payload += b"*2\r\n$6\r\nSELECT\r\n" + f"${len(str(db))}\r\n{db}\r\n".encode()
            key_bytes = key.encode()
            payload += b"*2\r\n$3\r\nGET\r\n" + f"${len(key_bytes)}\r\n".encode() + key_bytes + b"\r\n"
            with socket.create_connection((host, port), timeout=1.5) as sock:
                sock.sendall(bytes(payload))
                reader = sock.makefile("rb")
                while True:
                    line = reader.readline()
                    if not line:
                        return ""
                    if line.startswith(b"$"):
                        size = int(line[1:].strip() or -1)
                        if size < 0:
                            return ""
                        data = reader.read(size + 2)
                        return data[:size].decode("utf-8", errors="replace")
                    if line.startswith(b"-"):
                        return ""
        except Exception:  # noqa: BLE001 - Redis is an optional deterministic shortcut
            return ""

    def _fetch_captcha(self, client: httpx.Client, settings: Settings) -> tuple[str, str, int]:
        response = client.post("/base/captcha", json={})
        if response.status_code != 200:
            raise FixturePreparationError(f"captcha endpoint HTTP {response.status_code}")
        payload = response.json()
        if payload.get("code") != 0:
            raise FixturePreparationError(f"captcha endpoint returned {payload}")
        data = payload.get("data") or {}
        captcha_id = str(data.get("captchaId") or "")
        pic_path = str(data.get("picPath") or "")
        length = int(data.get("captchaLength") or 6)
        if not captcha_id or "," not in pic_path:
            raise FixturePreparationError("captcha response missing captchaId/picPath")
        # Preferred: gin-vue-admin running with Redis cache stores the exact answer under CAPTCHA_<id>.
        exact = self._redis_get(settings.redis_url, f"CAPTCHA_{captcha_id}")
        if exact:
            return captcha_id, exact, length
        # Fallback: OCR the captcha image when GVA uses its in-memory cache.
        image_bytes = base64.b64decode(pic_path.split(",", 1)[1])
        candidates = self._ocr_captcha(image_bytes)
        if not candidates:
            raise FixturePreparationError("captcha OCR returned no candidates")
        matched = next((c for c in candidates if len(c) == length), candidates[0])
        return captcha_id, matched, length

    def _login(self, client: httpx.Client, username: str, password: str, settings: Settings, max_attempts: int = 10) -> str:
        last_error = ""
        for attempt in range(1, max_attempts + 1):
            captcha_id, code, _ = self._fetch_captcha(client, settings)
            response = client.post(
                "/base/login",
                json={"username": username, "password": password, "captcha": code, "captchaId": captcha_id},
            )
            try:
                payload = response.json()
            except Exception:  # noqa: BLE001
                last_error = f"attempt {attempt}: non-JSON login response HTTP {response.status_code}"
                continue
            if response.status_code == 200 and payload.get("code") == 0:
                token = (payload.get("data") or {}).get("token")
                if token:
                    return str(token)
            last_error = f"attempt {attempt}: code={payload.get('code')} msg={payload.get('msg')} ocr={code!r}"
        raise FixturePreparationError(f"gin-vue-admin 预登录失败（已尝试 {max_attempts} 次）：{last_error}")

    def prepare_fixtures(self, base_url: str, settings: Settings) -> dict[str, str]:
        base_url = base_url.rstrip("/")
        headers = {"User-Agent": "TestPilot-Fixture/0.2"}
        try:
            with httpx.Client(base_url=base_url, timeout=max(settings.request_timeout_s, 10.0), headers=headers, follow_redirects=False) as client:
                token = self._login(client, settings.gin_vue_admin_username, settings.gin_vue_admin_password, settings)
                fresh: list[tuple[str, str]] = []
                for _ in range(8):
                    if len(fresh) >= 2:
                        break
                    captcha_id, code, length = self._fetch_captcha(client, settings)
                    if len(code) == length and code.isdigit():
                        fresh.append((captcha_id, code))
                if len(fresh) < 2:
                    raise FixturePreparationError("无法准备两组未消费的有效验证码夹具")
        except FixturePreparationError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FixturePreparationError(f"gin-vue-admin unreachable at {base_url}: {exc}") from exc

        mapping = {
            "username:admin": settings.gin_vue_admin_username,
            "password:admin": settings.gin_vue_admin_password,
            "gva:username": settings.gin_vue_admin_username,
            "gva:password": settings.gin_vue_admin_password,
            "gva:wrong_password": "wrong-password-000",
            "token:admin": token,
            "token:invalid": "invalid.jwt.token",
            "captcha:valid1": fresh[0][1],
            "captcha_id:valid1": fresh[0][0],
            "captcha:valid2": fresh[1][1],
            "captcha_id:valid2": fresh[1][0],
            "captcha:wrong": "000000" if fresh[0][1] != "000000" else "111111",
            "captcha_id:invalid": "invalid-captcha-id",
        }
        return mapping

    def discover(self, settings: Settings) -> dict[str, Any]:
        swagger_path = Path(settings.gin_vue_admin_swagger_path)
        summary: dict[str, Any] = {
            "supported": True,
            "mode": "openapi_swagger",
            "source": str(swagger_path),
            "available": False,
            "operations": 0,
            "selected": [f"{item['method']} {item['path']}" for item in ENDPOINTS],
            "verified": [],
            "missing": [],
        }
        if not swagger_path.exists():
            summary["error"] = "swagger file not found"
            return summary
        try:
            doc = json.loads(swagger_path.read_text(encoding="utf-8"))
            paths = doc.get("paths") or {}
            operations = 0
            for methods in paths.values():
                if isinstance(methods, dict):
                    operations += sum(1 for method in methods if method.lower() in {"get", "post", "put", "patch", "delete"})
            summary["available"] = True
            summary["operations"] = operations
            verified: list[str] = []
            missing: list[str] = []
            infra: list[str] = []
            for item in ENDPOINTS:
                label = f"{item['method']} {item['path']}"
                path_item = paths.get(item["path"])
                if isinstance(path_item, dict) and item["method"].lower() in {k.lower() for k in path_item}:
                    verified.append(label)
                elif item["path"] == "/health":
                    infra.append(label)
                else:
                    missing.append(label)
            summary["verified"] = verified
            summary["infra"] = infra
            summary["missing"] = missing
            return summary
        except Exception as exc:  # noqa: BLE001
            summary["error"] = str(exc)[:300]
            return summary

    def sample_requirement(self, settings: Settings) -> str:
        path = PROJECT_ROOT / "sample_docs" / "gin_vue_admin_requirement.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""