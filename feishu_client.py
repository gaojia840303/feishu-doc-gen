"""
飞书项目 → 飞书文档 集成客户端（零外部依赖，仅用 Python 标准库）

支持：
1. 飞书项目 Plugin 认证
2. 查询工作项详情 + 字段元数据
3. 飞书文档创建 + Block 写入 + Sheet 表格嵌入 + quote_container
"""
import base64, io, json, os, time, logging
from typing import Any, Optional
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

logger = logging.getLogger("feishu_client")


def _first_existing_path(paths: list[str]) -> Optional[str]:
    for path in paths:
        expanded = os.path.expandvars(os.path.expanduser(path))
        if os.path.exists(expanded):
            return expanded
    return None


def _column_name(index: int) -> str:
    if index < 1:
        raise ValueError("column index must be 1-based")
    name = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def _request(method: str, url: str, headers: dict = None,
             body: Any = None, timeout: int = 30) -> Any:
    """通用 HTTP 请求（使用 urllib）"""
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    hdrs = headers or {}
    if body is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=hdrs,
                  method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"HTTP {e.code} 请求 {method} {url} 失败: {err_body}")
    except URLError as e:
        raise RuntimeError(f"网络错误: {e.reason}")


def _request_bytes(method: str, url: str, headers: dict = None,
                   body: Any = None, timeout: int = 30) -> tuple[bytes, dict]:
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    hdrs = headers or {}
    if body is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=hdrs, method=method)
    with urlopen(req, timeout=timeout) as resp:
        return resp.read(), dict(resp.headers.items())


def _load_meegle_config() -> dict:
    path = os.path.join(os.path.expanduser("~"), ".meegle", "config.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _current_meegle_profile(config: dict) -> tuple[str, dict]:
    profiles = config.get("profiles") or {}
    current = config.get("current") or "default"
    return current, profiles.get(current) or profiles.get("default") or {}


def _meegle_host(config: dict) -> str:
    _, profile = _current_meegle_profile(config)
    host = os.environ.get("MEEGLE_HOST") or profile.get("host") or "project.feishu.cn"
    return host.replace("https://", "").replace("http://", "").split("/", 1)[0]


def _meegle_access_token(config: dict) -> Optional[str]:
    token = os.environ.get("MEEGLE_USER_ACCESS_TOKEN")
    if token:
        return token
    current, profile = _current_meegle_profile(config)
    token = profile.get("user_access_token") or profile.get("access_token")
    if token:
        return token
    return _load_meegle_dpapi_token(current)


def _load_meegle_dpapi_token(profile_name: str) -> Optional[str]:
    if os.name != "nt":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt
        import winreg

        service = "meegle-cli"
        value_name = base64.urlsafe_b64encode(
            profile_name.encode("utf-8")).decode("ascii").rstrip("=")
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\MeegleCli\keychain\meegle-cli",
        ) as key:
            protected_b64, _ = winreg.QueryValueEx(key, value_name)
        protected = base64.b64decode(protected_b64)

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wt.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_byte))]

        in_buf = ctypes.create_string_buffer(protected)
        in_blob = DATA_BLOB(len(protected),
                            ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_byte)))
        entropy_bytes = (service + "\x00" + profile_name).encode("utf-8")
        entropy_buf = ctypes.create_string_buffer(entropy_bytes)
        entropy_blob = DATA_BLOB(len(entropy_bytes),
                                 ctypes.cast(entropy_buf, ctypes.POINTER(ctypes.c_byte)))
        out_blob = DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, ctypes.byref(entropy_blob),
            None, None, 0x1, ctypes.byref(out_blob))
        if not ok:
            return None
        try:
            raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        data = json.loads(raw.decode("utf-8"))
        return data.get("access_token")
    except Exception:
        return None


class FeishuProjectClient:
    """飞书项目 (Meegle) API 客户端"""

    def __init__(self, base_url: str, plugin_id: str, plugin_secret: str,
                 project_key: str, user_key: str):
        self.base_url = base_url.rstrip("/")
        self.plugin_id = plugin_id
        self.plugin_credential = plugin_secret
        self.project_key = project_key
        self.user_key = user_key
        self._token: Optional[str] = None
        self._token_expire_at: float = 0

    # ── 认证 ──────────────────────────────────────────────

    def _ensure_token(self) -> str:
        if self._token and time.time() < self._token_expire_at - 60:
            return self._token
        url = f"{self.base_url}/open_api/authen/plugin_token"
        body = _request("POST", url, body={
            "plugin_id": self.plugin_id,
            "plugin_secret": self.plugin_credential,
            "type": 0,
        }, timeout=15)
        err_code = body.get("error", {}).get("code", -1)
        if err_code != 0:
            raise RuntimeError(f"飞书项目认证失败: {body.get('error', {})}")
        self._token = body["data"]["token"]
        self._token_expire_at = time.time() + body["data"]["expire_time"]
        logger.info("飞书项目 plugin_token 已刷新")
        return self._token

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "X-Plugin-Token": self._ensure_token(),
            "X-User-Key": self.user_key,
        }

    # ── 工作项查询 ────────────────────────────────────────

    def get_work_item_type_meta(self, work_item_type_key: str) -> list:
        """获取工作项类型元数据（用于解析字段名含义）
        返回: list[dict], 每个元素含 field_key, field_name, field_type_key, options 等
        """
        url = (f"{self.base_url}/open_api/{self.project_key}"
               f"/work_item/{work_item_type_key}/meta")
        body = _request("GET", url, headers=self._headers(), timeout=15)
        if body.get("err_code") != 0:
            raise RuntimeError(f"获取字段元数据失败: {body}")
        return body.get("data", [])

    def query_work_items(self, work_item_type_key: str,
                         work_item_ids: list[int]) -> list[dict]:
        """批量查询工作项详情"""
        url = (f"{self.base_url}/open_api/{self.project_key}"
               f"/work_item/{work_item_type_key}/query")
        body = _request("POST", url, headers=self._headers(),
                        body={
                            "work_item_ids": work_item_ids,
                            "expand": {
                                "need_multi_text": True,
                                "need_user_detail": True,
                                "relation_fields_detail": True,
                            },
                        }, timeout=15)
        err_code = body.get("err_code", body.get("code", -1))
        if err_code != 0:
            raise RuntimeError(f"查询工作项失败: {body}")
        items = body.get("data", [])
        if not isinstance(items, list):
            items = list(items.values()) if isinstance(items, dict) else [items]

        # fields 是数组格式, 转成 {field_key: field_value} 字典
        for item in items:
            raw_fields = item.get("fields", [])
            if isinstance(raw_fields, list):
                fields_dict = {}
                for fd in raw_fields:
                    fk = fd.get("field_key", "")
                    if fk:
                        fields_dict[fk] = fd.get("field_value")
                        # 也保留 field_alias 作为 key
                        alias = fd.get("field_alias", "")
                        if alias and alias not in fields_dict:
                            fields_dict[alias] = fd.get("field_value")
                for mt in item.get("multi_texts", []) or []:
                    fk = mt.get("field_key", "")
                    fv = mt.get("field_value")
                    if fk and fv is not None:
                        fields_dict[fk] = fv
                item["fields"] = fields_dict
        return items


class MeegleProjectClient:
    """使用 Meegle CLI 查询飞书项目工作项，替代 FeishuProjectClient"""

    MEGGLE_CMD = "meegle"
    _FALLBACK_PATHS = [
        r"%USERPROFILE%\.codex\skills\meegle\bin\meegle.exe",
        "/home/gaojia/.claude/skills/meegle/meegle-cli",
    ]

    def __init__(self, project_key: str):
        import shutil
        self.meegle = shutil.which(self.MEGGLE_CMD)
        if not self.meegle:
            self.meegle = _first_existing_path(self._FALLBACK_PATHS)
        if not self.meegle:
            raise RuntimeError(f"meegle CLI 未安装，请确保 meegle 在 PATH 中或安装于已知路径")
        self.project_key = project_key

    def _run(self, args: list[str]) -> Any:
        import subprocess
        result = subprocess.run(
            [self.meegle] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError(f"meegle 失败: {result.stderr}")
        return json.loads(result.stdout)

    def get_work_item_type_meta(self, work_item_type_key: str) -> list[dict]:
        """获取字段元数据，返回格式同 FeishuProjectClient: [{field_key, field_name, field_type, ...}]"""
        all_fields = []
        page_num = 1
        while True:
            result = self._run([
                "workitem", "meta-fields",
                "--project-key", self.project_key,
                "--work-item-type", work_item_type_key,
                "--page-num", str(page_num),
            ])
            fields = result.get("list", [])
            for f in fields:
                all_fields.append({
                    "field_key": f.get("field_key", f.get("key", "")),
                    "field_name": f.get("field_name", f.get("name", "")),
                    "field_type": f.get("field_type", f.get("type", "")),
                })
            pagination = result.get("pagination", {})
            if not pagination.get("has_more"):
                break
            page_num += 1
        return all_fields

    def query_work_items(self, work_item_type_key: str,
                          work_item_ids: list[int]) -> list[dict]:
        """批量查询工作项，返回格式同 FeishuProjectClient:
        [{"id": ..., "name": ..., "fields": {field_key: field_value, ...}}]
        """
        items = []
        for wid in work_item_ids:
            item = self._fetch_single(wid)
            if item:
                items.append(item)
        return items

    def _fetch_single(self, work_item_id: int) -> dict | None:
        """获取单个工作项的全部字段（处理翻页）"""
        all_fields = []
        page_token = None
        attr = None

        # 第一页
        params = {"page_size": 200}
        if page_token:
            params["page_token"] = page_token
        args = [
            "workitem", "get",
            "--project-key", self.project_key,
            "--work-item-id", str(work_item_id),
            "--fields", '["_all"]',
            "--params", json.dumps(params),
        ]
        try:
            result = self._run(args)
        except RuntimeError as e:
            logger.warning("获取工作项 %s 失败: %s", work_item_id, e)
            return None

        attr = result.get("work_item_attribute", {})
        fields_batch = result.get("work_item_fields", [])
        all_fields.extend(fields_batch)

        pagination = result.get("pagination", {})
        while pagination.get("has_more"):
            next_token = pagination.get("next_page_token", "")
            if not next_token:
                break
            params["page_token"] = next_token
            args = [
                "workitem", "get",
                "--project-key", self.project_key,
                "--work-item-id", str(work_item_id),
                "--fields", '["_all"]',
                "--params", json.dumps(params),
            ]
            result = self._run(args)
            fields_batch = result.get("work_item_fields", [])
            all_fields.extend(fields_batch)
            pagination = result.get("pagination", {})

        # 转换为旧格式
        fields_dict = {}
        for f in all_fields:
            key = f.get("key", "")
            if key:
                fields_dict[key] = f.get("value")

        # name 从 attribute 获取
        item_name = attr.get("work_item_name", "") if attr else ""
        if "name" not in fields_dict and item_name:
            fields_dict["name"] = item_name

        return {
            "id": str(work_item_id),
            "name": item_name,
            "fields": fields_dict,
        }


class FeishuDocClient:
    """静态 Block 构建器"""

    BLOCK_TEXT = 2
    BLOCK_H1, BLOCK_H2, BLOCK_H3, BLOCK_H4, BLOCK_H5 = 3, 4, 5, 6, 7
    BLOCK_BULLET = 12
    BLOCK_QUOTE = 15
    BLOCK_DIVIDER = 22
    BLOCK_CALLOUT = 19

    @staticmethod
    def text_block(content: str,
                   bold: bool = False, color: Optional[int] = None) -> dict:
        style = {}
        if bold:
            style["bold"] = True
        if color is not None:
            style["text_color"] = color
        element = {"text_run": {"content": content}}
        if style:
            element["text_run"]["text_element_style"] = style
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [element]}}

    @staticmethod
    def linked_text_block(prefix: str, label: str, url: str) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [
                {"text_run": {"content": prefix}},
                {"text_run": {
                    "content": label,
                    "text_element_style": {
                        "link": {"url": url},
                        "text_color": 4,
                    },
                }},
            ]}}

    @staticmethod
    def heading_block(level: int, content: str) -> dict:
        block_type_map = {
            1: FeishuDocClient.BLOCK_H1, 2: FeishuDocClient.BLOCK_H2,
            3: FeishuDocClient.BLOCK_H3, 4: FeishuDocClient.BLOCK_H4,
            5: FeishuDocClient.BLOCK_H5,
        }
        bt = block_type_map.get(level, FeishuDocClient.BLOCK_H1)
        key = f"heading{level}"
        return {"block_type": bt, key: {
            "elements": [{"text_run": {"content": content}}]}}

    @staticmethod
    def bullet_block(content: str) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_BULLET, "bullet": {
            "elements": [{"text_run": {"content": content}}]}}

    @staticmethod
    def divider_block() -> dict:
        return {"block_type": FeishuDocClient.BLOCK_DIVIDER, "divider": {}}

    @staticmethod
    def quote_block(content: str) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_QUOTE, "quote": {
            "elements": [{"text_run": {"content": content}}]}}

    @staticmethod
    def label_block(key: str, value: str, color: Optional[int] = None) -> dict:
        style = {"bold": True}
        if color is not None:
            style["text_color"] = color
        text_elements = [
            {"text_run": {"content": key,
                          "text_element_style": style}},
            {"text_run": {"content": f": {value}"}},
        ]
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": text_elements}}

    @staticmethod
    def callout_block(content: str, color: int = 14) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_CALLOUT, "callout": {
            "elements": [{"text_run": {"content": content}}],
            "background_color": color}}

    @staticmethod
    def image_placeholder_block(label: str) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [{"text_run": {
                "content": f"[图片占位: {label}]",
                "text_element_style": {"text_color": 7, "italic": True}
            }}]}}

    @staticmethod
    def missing_field_block(field_name: str) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [
                {"text_run": {
                    "content": field_name,
                    "text_element_style": {"bold": True}}},
                {"text_run": {
                    "content": ": 【飞书项目缺失】",
                    "text_element_style": {"text_color": 1, "bold": True}}},
            ]}}

    @staticmethod
    def description_block(content: str) -> dict:
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [{"text_run": {
                "content": content,
                "text_element_style": {"italic": True}
            }}]}}

    @staticmethod
    def quote_container_block() -> dict:
        """引用容器 block（type 34，用于包裹带样式的提示文本，如"注："）"""
        return {"block_type": 34, "quote_container": {}}


class LarkCliDocClient:
    """使用 lark-cli (用户身份) 操作飞书文档，无需应用发布"""

    LARK_CLI = "lark-cli"
    _FALLBACK_PATHS = [
        r"%USERPROFILE%\.codex\skills\lark-shared\lark-cli.exe",
    ]

    def __init__(self):
        self._check_cli()

    @staticmethod
    def _check_cli():
        import shutil
        if shutil.which(LarkCliDocClient.LARK_CLI):
            return
        fallback = _first_existing_path(LarkCliDocClient._FALLBACK_PATHS)
        if fallback:
            LarkCliDocClient.LARK_CLI = fallback
            return
        if not fallback:
            raise RuntimeError("lark-cli 未安装")

    def _run(self, method: str, path: str, body: Any = None) -> dict:
        cmd = [self.LARK_CLI, "api", method, path, "--as", "user", "--format", "json"]
        if body is not None:
            cmd += ["--data", json.dumps(body, ensure_ascii=False)]
        import subprocess
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError(f"lark-cli 失败: {result.stderr}")
        output = json.loads(result.stdout)
        if output.get("code", 0) != 0:
            raise RuntimeError(f"飞书API错误: {output}")
        return output

    def create_document(self, title: str,
                        folder_token: Optional[str] = None) -> str:
        body = {"title": title}
        if folder_token:
            body["folder_token"] = folder_token
        result = self._run("POST", "/open-apis/docx/v1/documents", body)
        doc_id = result["data"]["document"]["document_id"]
        logger.info("已创建文档: %s (title=%s)", doc_id, title)
        return doc_id

    def clear_document(self, document_id: str) -> None:
        """Clear an existing document so generated content can be rewritten in place."""
        import subprocess
        cmd = [
            self.LARK_CLI, "docs", "+update",
            "--doc", document_id,
            "--mode", "overwrite",
            "--markdown", " ",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(f"清空文档失败: {result.stderr or result.stdout}")
        try:
            output = json.loads(result.stdout)
            if output.get("success") is False or output.get("error"):
                raise RuntimeError(output.get("error") or result.stdout)
        except json.JSONDecodeError:
            pass
        logger.info("已清空文档: %s", document_id)

    def add_blocks(self, document_id: str, block_id: str,
                   children: list[dict], index: int = -1) -> list[dict]:
        """向文档添加 blocks，返回创建的 block 列表（含 block_id）"""
        path = (f"/open-apis/docx/v1/documents/{document_id}"
                f"/blocks/{block_id}/children?document_revision_id=-1")
        all_created = []
        for i in range(0, len(children), 50):
            chunk = children[i:i + 50]
            body: dict[str, Any] = {"children": chunk}
            if index >= 0:
                body["index"] = index
            result = self._run("POST", path, body)
            created = result.get("data", {}).get("children", [])
            all_created.extend(created)
        return all_created

    def insert_sheet_table(self, document_id: str, parent_block_id: str,
                           rows: list[list[str]], index: int = -1,
                           table_options: Optional[dict] = None,
                           image_specs: Optional[list[dict]] = None,
                           project_key: Optional[str] = None,
                           work_item_id: Optional[str] = None,
                           work_item_type: Optional[str] = None) -> dict:
        """插入嵌入式电子表格（Sheet）并写入数据、样式和图片。"""
        table_options = table_options or {}
        image_specs = image_specs or []
        col_size = max(len(r) for r in rows) if rows else 2
        # 初始行列：Feishu 限制最大 9x9
        init_row_size = min(len(rows), 9)
        init_col_size = min(col_size, 9)
        sheet_block = {
            "block_type": 30,
            "sheet": {"row_size": init_row_size, "column_size": init_col_size}
        }
        path = (f"/open-apis/docx/v1/documents/{document_id}"
                f"/blocks/{parent_block_id}/children?document_revision_id=-1")
        body: dict[str, Any] = {"children": [sheet_block]}
        if index >= 0:
            body["index"] = index
        result = self._run("POST", path, body)
        created = result.get("data", {}).get("children", [])
        if not created:
            raise RuntimeError("创建表格 Sheet 失败")
        token = created[0].get("sheet", {}).get("token", "")
        if not token:
            raise RuntimeError("未获取到 Sheet token")

        parts = token.rsplit("_", 1)
        spr_token = parts[0]
        sheet_id = parts[1] if len(parts) > 1 else "Sheet1"

        last_col = _column_name(col_size)
        sheet_body = {
            "valueRange": {
                "range": f"{sheet_id}!A1:{last_col}{len(rows)}",
                "values": rows
            }
        }
        self._run("PUT", f"/open-apis/sheets/v2/spreadsheets/{spr_token}/values",
                  sheet_body)
        self._apply_sheet_table_options(
            spr_token, sheet_id, rows, col_size, table_options)
        if image_specs and project_key and work_item_id:
            self._write_sheet_images(
                spr_token, sheet_id, image_specs, project_key, work_item_id,
                work_item_type)
        elif image_specs:
            logger.warning("Table has image specs, but project/work item context is missing")
        logger.info("表格 Sheet 已创建并填充数据: %d 行", len(rows))
        return {
            "spreadsheet_token": spr_token,
            "sheet_id": sheet_id,
            "token": token,
            "block": created[0],
        }

    def _apply_sheet_table_options(self, spreadsheet_token: str, sheet_id: str,
                                   rows: list[list[str]], col_size: int,
                                   options: dict) -> None:
        """Apply visual table settings supported by Sheets v2 APIs."""
        if not rows:
            return
        if options.get("header_bold", True):
            self._apply_sheet_style(spreadsheet_token, sheet_id,
                                    f"A1:{_column_name(min(col_size, 9))}1", {
                "font": {"bold": True},
                "hAlign": 1,
                "vAlign": 1,
                "backColor": options.get("header_back_color", "#F2F3F5"),
            })
        if options.get("align_center", True):
            self._apply_sheet_style(spreadsheet_token, sheet_id,
                                    f"A1:{_column_name(min(col_size, 9))}{len(rows)}", {
                "hAlign": 1,
                "vAlign": 1,
                "foreColor": "#1F2329",
            })

        for merge_range in options.get("merges", []):
            try:
                self._run("POST", f"/open-apis/sheets/v2/spreadsheets/{spreadsheet_token}/merge_cells", {
                    "range": f"{sheet_id}!{merge_range}",
                    "mergeType": "MERGE_ALL",
                })
            except Exception as exc:
                logger.warning("合并单元格 %s 失败: %s", merge_range, exc)

        column_widths = options.get("column_widths")
        if isinstance(column_widths, int):
            self._set_sheet_dimension(
                spreadsheet_token, sheet_id, "COLUMNS", 1, col_size, column_widths)
        elif isinstance(column_widths, list):
            for idx, width in enumerate(column_widths, start=1):
                if width:
                    self._set_sheet_dimension(
                        spreadsheet_token, sheet_id, "COLUMNS", idx, idx, int(width))

        for row_num, height in (options.get("row_heights") or {}).items():
            try:
                row_index = int(row_num)
                self._set_sheet_dimension(
                    spreadsheet_token, sheet_id, "ROWS", row_index, row_index, int(height))
            except Exception as exc:
                logger.warning("设置行高 %s 失败: %s", row_num, exc)

    def _apply_sheet_style(self, spreadsheet_token: str, sheet_id: str,
                           range_a1: str, style: dict) -> None:
        try:
            self._run("PUT", f"/open-apis/sheets/v2/spreadsheets/{spreadsheet_token}/style", {
                "appendStyle": {
                    "range": f"{sheet_id}!{range_a1}",
                    "style": style,
                }
            })
        except Exception as exc:
            logger.warning("设置表格样式 %s 失败: %s", range_a1, exc)

    def _set_sheet_dimension(self, spreadsheet_token: str, sheet_id: str,
                             major_dimension: str, start_index: int,
                             end_index: int, fixed_size: int) -> None:
        try:
            self._run("PUT", f"/open-apis/sheets/v2/spreadsheets/{spreadsheet_token}/dimension_range", {
                "dimension": {
                    "sheetId": sheet_id,
                    "majorDimension": major_dimension,
                    "startIndex": start_index,
                    "endIndex": end_index,
                },
                "dimensionProperties": {"fixedSize": fixed_size},
            })
        except Exception as exc:
            logger.warning("设置 %s %s-%s 失败: %s",
                           major_dimension, start_index, end_index, exc)

    def _write_sheet_images(self, spreadsheet_token: str, sheet_id: str,
                            image_specs: list[dict], project_key: str,
                            work_item_id: str,
                            work_item_type: Optional[str] = None) -> None:
        import shutil, subprocess, tempfile
        tmp_dir = tempfile.mkdtemp(prefix="feishu_sheet_img_")
        try:
            for idx, spec in enumerate(image_specs, start=1):
                image_url = spec.get("url")
                cell = spec.get("cell")
                if not image_url or not cell:
                    continue
                file_path = os.path.join(
                    tmp_dir, f"{idx:02d}_{spec.get('field', 'image')}.jpg")
                try:
                    download_info = self.download_image(
                        project_key, str(spec.get("work_item_id", work_item_id)), image_url, file_path,
                        spec.get("uuid"), work_item_type)
                    file_path, detected_ext = self._normalize_sheet_image_file(
                        file_path, tmp_dir)
                    file_name = download_info.get("name") or os.path.basename(file_path)
                    name_root, name_ext = os.path.splitext(file_name)
                    # Meegle can return "." or a misleading extension. Sheet upload
                    # validates the real bytes, so keep the visible name aligned too.
                    if not name_ext or name_ext.lower() != detected_ext:
                        file_name = f"{name_root or spec.get('field', 'image')}{detected_ext}"
                    cmd = [
                        self.LARK_CLI, "sheets", "+write-image",
                        "--spreadsheet-token", spreadsheet_token,
                        "--sheet-id", sheet_id,
                        "--range", cell,
                        "--image", os.path.basename(file_path),
                        "--name", file_name,
                    ]
                    proc = subprocess.run(
                        cmd, cwd=tmp_dir, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=60)
                    if proc.returncode != 0:
                        raise RuntimeError(proc.stderr or proc.stdout)
                    logger.info("已写入表格图片 %s -> %s", spec.get("field", ""), cell)
                except Exception as exc:
                    logger.warning("写入表格图片 %s -> %s 失败: %s",
                                   spec.get("field", ""), cell, exc)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _normalize_sheet_image_file(
        self, file_path: str, allowed_dir: str
    ) -> tuple[str, str]:
        """Normalize an image downloaded into the current temporary directory."""
        source_path = os.path.realpath(file_path)
        allowed_root = os.path.realpath(allowed_dir)
        try:
            common_root = os.path.commonpath([source_path, allowed_root])
        except ValueError as exc:
            raise ValueError("image path is outside the temporary directory") from exc
        if os.path.normcase(common_root) != os.path.normcase(allowed_root):
            raise ValueError("image path is outside the temporary directory")

        with open(source_path, "rb") as src:
            image_bytes = src.read()
        head = image_bytes[:16]
        if head.startswith(b"\xff\xd8\xff"):
            ext = ".jpg"
        elif head.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = ".png"
        elif head.startswith((b"GIF87a", b"GIF89a")):
            ext = ".gif"
        elif head.startswith(b"RIFF") and head[8:12] == b"WEBP":
            ext = ".webp"
        else:
            return source_path, os.path.splitext(source_path)[1] or ".jpg"

        if ext == ".webp":
            png_path = os.path.splitext(source_path)[0] + ".png"
            from PIL import Image
            with Image.open(io.BytesIO(image_bytes)) as image:
                image.save(png_path, "PNG")
            return png_path, ".png"

        normalized_path = os.path.splitext(source_path)[0] + ext
        if normalized_path != source_path:
            os.replace(source_path, normalized_path)
        return normalized_path, ext

    def insert_table(self, document_id: str, parent_block_id: str,
                     rows: list[list[str]], column_widths: list[int] = None) -> None:
        self.insert_sheet_table(document_id, parent_block_id, rows)

    def insert_quote_with_text(self, document_id: str, parent_block_id: str,
                                text: str) -> None:
        """插入 quote_container（type 34）并包裹一段文本"""
        container_block = {"block_type": 34, "quote_container": {}}
        result = self.add_blocks(document_id, parent_block_id, [container_block])
        if result:
            container_id = result[0].get("block_id", "")
            text_block = FeishuDocClient.text_block(text)
            self.add_blocks(document_id, container_id, [text_block])

    # ── 图片支持 ────────────────────────────────────────────

    def download_image(self, project_key: str, work_item_id: str,
                       clean_url: str, output_path: str,
                       image_uuid: Optional[str] = None,
                       work_item_type: Optional[str] = None) -> dict:
        """使用 meegle CLI 下载附件图片到本地"""
        import shutil, subprocess
        try:
            return self._download_image_via_meegle_mcp(
                project_key, work_item_id, clean_url, output_path)
        except Exception as exc:
            logger.warning("Meegle MCP image download failed; falling back: %s", exc)
        meegle = (shutil.which("meegle")
                  or _first_existing_path(MeegleProjectClient._FALLBACK_PATHS))
        if meegle:
            result = subprocess.run(
                [meegle, "attachment", "+download", clean_url,
                 "--project-key", project_key,
                 "--work-item-id", str(work_item_id),
                 "--output", output_path, "--overwrite"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            if result.returncode == 0:
                return json.loads(result.stdout)
            logger.warning("meegle 下载图片失败，改用直连下载: %s",
                           result.stderr or result.stdout)

        if image_uuid and work_item_type:
            try:
                return self._download_image_via_plugin_cli(
                    project_key, work_item_type, work_item_id, image_uuid, output_path)
            except Exception as exc:
                logger.warning("plugin CLI image download failed; falling back: %s", exc)

        req = Request(clean_url, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": f"https://project.feishu.cn/{project_key}/sku/detail/{work_item_id}",
        })
        with urlopen(req, timeout=30) as resp:
            data = resp.read()
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "wb") as f:
            f.write(data)
        return {
            "name": os.path.basename(output_path),
            "size": len(data),
            "url": clean_url,
        }

    def _download_image_via_plugin_cli(self, project_key: str, work_item_type: str,
                                       work_item_id: str, image_uuid: str,
                                       output_path: str) -> dict:
        import subprocess

        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
        cfg = {}
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        pc = cfg.get("feishu_project", {})
        plugin_id = pc.get("plugin_id")
        plugin_secret = pc.get("plugin_secret")
        user_key = pc.get("user_key")
        base_url = pc.get("base_url", "https://project.feishu.cn")
        if not (plugin_id and plugin_secret and user_key):
            raise RuntimeError("plugin profile config missing")

        npx = _first_existing_path([
            r"%ProgramFiles%\nodejs\npx.cmd",
            r"%ProgramFiles(x86)%\nodejs\npx.cmd",
        ]) or "npx"
        profile = "codex-docgen"
        init_cmd = [
            npx, "--yes", "meegle-cli", "auth", "init",
            "--target-profile", profile,
            "--plugin-id", plugin_id,
            "--plugin-secret", plugin_secret,
            "--base-url", base_url,
            "--default-user-key", user_key,
        ]
        init_proc = subprocess.run(
            init_cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)
        if init_proc.returncode != 0:
            raise RuntimeError(init_proc.stderr or init_proc.stdout)

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        dl_cmd = [
            npx, "--yes", "meegle-cli", "--profile", profile,
            "attachment", "download",
            "--project-key", project_key,
            "--type-key", work_item_type,
            "--id", str(work_item_id),
            "--uuid", image_uuid,
            "--out", output_path,
        ]
        dl_proc = subprocess.run(
            dl_cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120)
        if dl_proc.returncode != 0:
            raise RuntimeError(dl_proc.stderr or dl_proc.stdout)
        return {
            "name": os.path.basename(output_path),
            "size": os.path.getsize(output_path),
            "url": image_uuid,
        }

    def _download_image_via_meegle_mcp(self, project_key: str, work_item_id: str,
                                       clean_url: str, output_path: str) -> dict:
        cfg = _load_meegle_config()
        host = _meegle_host(cfg)
        auth_key = _meegle_access_token(cfg)
        if not auth_key:
            raise RuntimeError("Meegle token not found; run meegle auth login")

        _current, profile = _current_meegle_profile(cfg)
        auth_header = (os.environ.get("MEEGLE_ACCESS_TOKEN_HEADER")
                       or profile.get("access_token_header") or "")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "meegle-cli",
        }
        if auth_header:
            headers[auth_header] = token
        else:
            headers["Authorization"] = "Bearer " + token

        rpc_body = {
            "jsonrpc": "2.0",
            "id": int(time.time() * 1000),
            "method": "tools/call",
            "params": {
                "name": "get_download_url",
                "arguments": {
                    "project_key": project_key,
                    "work_item_id": str(work_item_id),
                    "file_url": clean_url,
                },
            },
        }
        resp = _request(
            "POST", f"https://{host}/mcp_server/v1",
            headers=headers, body=rpc_body, timeout=30)
        if resp.get("error"):
            raise RuntimeError(resp["error"])
        pre = self._unwrap_mcp_tool_data(resp.get("result", {}))
        download_url = pre.get("download_url")
        sign = pre.get("sign", "")
        if not download_url:
            raise RuntimeError("get_download_url response missing download_url")

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        part_count = 1
        if pre.get("is_multipart") and isinstance(pre.get("multipart"), dict):
            part_count = int(pre["multipart"].get("part_count") or 1)
        partial = output_path + ".partial"
        total_size = 0
        file_name = os.path.basename(output_path)
        try:
            with open(partial, "wb") as sink:
                for part_index in range(part_count):
                    url = download_url.replace(":part_number", str(part_index))
                    url = url.replace("{part_number}", str(part_index))
                    data, resp_headers = _request_bytes(
                        "GET", url, headers={"X-Meego-File-Sign": sign}, timeout=60)
                    echoed = (resp_headers.get("X-Meego-File-Sign")
                              or resp_headers.get("x-meego-file-sign"))
                    if sign and echoed and echoed.lower() != sign.lower():
                        raise RuntimeError("download response sign mismatch")
                    sink.write(data)
                    total_size += len(data)
                    cd = resp_headers.get("Content-Disposition", "")
                    if "filename=" in cd:
                        file_name = cd.split("filename=", 1)[1].strip('" ')
            os.replace(partial, output_path)
        except Exception:
            try:
                os.remove(partial)
            except OSError:
                pass
            raise

        return {"name": file_name, "size": total_size, "url": clean_url}

    @staticmethod
    def _unwrap_mcp_tool_data(result: dict) -> dict:
        texts = []
        for entry in result.get("content", []) or []:
            if entry.get("type") == "text" and entry.get("text"):
                text = entry["text"]
                if not text.startswith("log_id:") and not text.startswith("logid:"):
                    texts.append(text)
        if not texts:
            return {}
        data = json.loads(texts[0])
        return data if isinstance(data, dict) else {}

    def create_image_block(self, document_id: str, parent_block_id: str,
                           file_path: str, file_name: str) -> str:
        """用 lark-cli 的文档媒体封装插入图片，返回 block_id。"""
        file_dir = os.path.dirname(os.path.abspath(file_path))
        file_basename = os.path.basename(file_path)
        cmd = [
            self.LARK_CLI, "docs", "+media-insert",
            "--doc", document_id,
            "--file", f".\\{file_basename}",
            "--type", "image",
            "--caption", file_name,
            "--align", "center",
        ]
        import subprocess
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            cwd=file_dir,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"插入图片失败: {proc.stderr or proc.stdout}")
        decoder = json.JSONDecoder()
        out, _ = decoder.raw_decode(proc.stdout.lstrip())
        if not out.get("ok"):
            raise RuntimeError(f"插入图片失败: {out.get('error', {})}")
        return out.get("data", {}).get("block_id", "")
