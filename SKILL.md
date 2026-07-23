---
name: feishu-doc-gen
description: 从飞书项目（Meegle）抓取工作项字段值，按模板排版生成飞书文档。支持 Sheet 嵌入表格、quote_container 引用样式容器、图片嵌入。
license: Proprietary
compatibility: Requires Python 3, Pillow, lark-cli, meegle, and network access to configured Feishu and Meegle service endpoints.
metadata:
  checks:
    - python3 -c 'import json, os, subprocess, shutil; from PIL import Image'
  requires:
    bins:
      - python3
      - lark-cli
---

# feishu-doc-gen Skill

Current version: V2.5.3

从飞书项目（Meegle）工作项实例中抓取字段值，按预设模板排版，生成飞书文档。支持单SKU和多SKU对比模式。

---

## 一、概述

### 做什么

输入飞书项目的一个工作项 ID（SKU、需求、缺陷等），自动：
1. 调用飞书项目 API 查询工作项的所有字段值
2. 按 `templates.json` 中定义的排版模板组织内容
3. 调用飞书文档 API 创建格式化的飞书文档（支持 Sheet 嵌入表格、quote_container、**图片嵌入**）
4. 返回文档链接

### 架构

```
用户输入（工作项 ID + 模板名）
     │
     ▼
feishu_project_to_doc.py  ← 主入口
     │
     ├── feishu_client.py           ← API 客户端（WebP 转换使用 Pillow）
     │   ├── FeishuProjectClient    → 飞书项目 Open API（Plugin 认证）
     │   ├── MeegleProjectClient    → Meegle CLI 桥接（用户身份，推荐）
     │   └── LarkCliDocClient       → lark-cli 桥接（用户身份，无需应用发布）
     │       ├── add_blocks()           → 添加文本 blocks（自动分批 50/批）
     │       ├── insert_sheet_table()   → 创建嵌入式 Sheet 表格并填充数据
     │       ├── insert_quote_with_text() → 创建 quote_container（type 34）并包裹文本
     │       ├── download_image()       → 通过 meegle CLI 下载附件图片到本地
     │       └── create_image_block()   → 三步：创建占位块 → 上传 → replace_image
     │
     ├── config.json             ← 飞书凭证配置
     └── templates.json          ← 字段排版模板（支持 block_list 格式）
```

### 模板格式

支持两种格式：

**新版 block_list（推荐）**：
```json
{
  "format": "block_list",
  "blocks": [
    {"type": "h1", "content": "章节标题"},
    {"type": "h2", "content": "子标题"},
    {"type": "text", "content": "普通文本"},
    {"type": "description", "content": "斜体说明文字"},
    {"type": "empty"},
    {"type": "quote_container", "content": "提示文本（带引用框样式）"},
    {"type": "missing_field", "label": "字段名"},
    {"type": "sheet_table", "rows": [
      [{"value": "静态文本"}, {"field": "field_key"}, null]
    ]}
  ]
}
```

**block_list 支持的 type**：
| type | 说明 | API 交互 |
|------|------|----------|
| h1 / h2 | 标题 | 普通 block（批量 flush） |
| text | 普通文本 | 普通 block（批量 flush） |
| description | 斜体说明文字 | 普通 block（批量 flush） |
| empty | 空行（用于间距） | 普通 block（批量 flush） |
| divider | 分割线 | 普通 block（批量 flush） |
| missing_field | 飞书项目缺失字段标记 | 普通 block（批量 flush） |
| callout | 高亮块 | 普通 block（批量 flush） |
| quote_container | 引用样式容器（内部包裹 text block） | **两步 API**：创建容器 → 添加子文本 |
| sheet_table | 嵌入式电子表格 | **两步 API**：创建 Sheet → PUT 数据 |

**cell 格式（用于 sheet_table 中）**：
- `{"value": "固定文本"}` — 静态文本
- `{"field": "field_key"}` — 自动填充 Feishu 项目字段值；字段不存在则标记【飞书项目缺失】；字段存在但值为空则留空
- `null` — 空单元格

**旧版 sections 格式（向后兼容）**：
```json
{
  "sections": [
    {
      "heading": "章节标题",
      "type": "list",
      "fields": ["field_key1", "field_key2"]
    },
    {
      "heading": "表格章节",
      "type": "table",
      "fields": [["field_key", "显示名"]]
    }
  ]
}
```

---

## 二、前置条件

### 2.1 飞书项目凭证（插件认证）

1. 进入飞书项目后台 → **插件管理** → **创建插件**（名称随意，如 "doc-gen"）
2. 获取 `plugin_id`、`plugin_secret`
3. 获取 `user_key`：点击自己头像，复制用户 ID
4. 获取 `project_key`：从项目 URL 提取
5. 在项目设置中将插件安装到该项目

### 2.2 飞书文档凭证

**推荐方式：lark-cli**
- 安装 `lark-cli` 工具并完成飞书登录
- 文档操作以用户身份执行，无需应用发布

### 2.3 安全与网络边界

- 网络访问仅用于查询配置的飞书项目/Meegle 服务、下载工作项附件以及创建和更新飞书文档。
- 仅读取 `MEEGLE_HOST`、`MEEGLE_USER_ACCESS_TOKEN`、`MEEGLE_ACCESS_TOKEN_HEADER` 三个明确命名的环境变量，不遍历或采集其他环境变量。
- 图片只从当前生成任务创建的临时目录读取；路径在解析前必须通过临时目录边界校验。
- 不读取 `.env`、SSH Key、浏览器凭据或其他系统敏感文件，不向第三方服务发送本地文件。

---

## 三、文件结构

```
~/.claude/skills/feishu-doc-gen/
├── feishu_client.py               # API 客户端库
├── feishu_project_to_doc.py        # 主入口脚本
├── config.json                    # 凭证配置
├── templates.json                 # 字段排版模板
├── SKILL.md                       # 技能文档
├── agent_handoff.md               # 项目 Handoff 文档
└── crypt_config.sh                # 配置文件加解密脚本
```

Skill 注册（`~/.claude/settings.json`）：
```json
{
  "skills": {
    "feishu-doc": {
      "name": "feishu-doc",
      "description": "从飞书项目抓取工作项字段值，按模板排版生成飞书文档",
      "prompt": "..."
    }
  }
}
```

---

## 四、使用方式

### 4.1 命令行

```bash
# 列出可用模板
python3 feishu_project_to_doc.py --list-templates

# 单SKU模式：生成一篇文档
python3 feishu_project_to_doc.py \
  --template brand-store-submission-v2 \
  --work-item-type 6822b1a05acca3d6907f569f \
  --ids 7019266583

# 批量模式：多个ID生成多篇独立文档
python3 feishu_project_to_doc.py \
  --template brand-store-submission-v2 \
  --work-item-type 6822b1a05acca3d6907f569f \
  --ids 7019266583,7019266584,7019266585

# 多SKU对比模式：多个ID生成一篇对比文档（V2.5.2+）
python3 feishu_project_to_doc.py \
  --template brand-store-submission-v2 \
  --work-item-type 6822b1a05acca3d6907f569f \
  --ids 7019266583,7019266584,7019266585 \
  --multi-sku

# 覆盖已有文档（多SKU模式同样支持）
python3 feishu_project_to_doc.py \
  --template brand-store-submission-v2 \
  --work-item-type 6822b1a05acca3d6907f569f \
  --ids 7019266583,7019266584,7019266585 \
  --multi-sku --doc-id DocToken
```

### 4.2 多SKU对比模式

`--multi-sku` 参数将多个 SKU 数据渲染到**一篇文档**中，各章节以对比形式展示：

| 章节类型 | 转换方式 |
|----------|----------|
| 标题/文本/分割线/引用容器 | 只出现一次，共享 |
| 字段块 (field) | 展开为"标签 + N行(SKU1值, SKU2值, ...)" |
| 数据表 (产品定位/产品信息) | 字段列 + N个SKU值列，列宽自动适应内容 |
| 图片表 (产品视觉) | 追加"SKU名称"列 + N个图片行（每SKU一行） |
| 价盘表 | 表头保留 + N个数据行（每SKU一行） |
| 产品手册 | 共享显示为可点击链接，不按SKU重复 |

文档标题自动使用品牌名称格式（如"好自在 - 报店资料"）。

### 4.3 Claude Code 对话中

直接自然语言：贴飞书项目链接 + "生成报店资料" 即可。

---

## 五、涉及的 API

| 用途 | 方法 | 路径 |
|------|------|------|
| plugin 认证 | POST | `/open_api/authen/plugin_token` |
| 获取字段元数据 | GET | `/open_api/{project}/work_item/{type}/meta` |
| 查询工作项 | POST | `/open_api/{project}/work_item/{type}/query` |
| 创建文档 | POST | `/open-apis/docx/v1/documents` |
| 添加文本 blocks | POST | `/open-apis/docx/v1/documents/{id}/blocks/{id}/children` |
| 创建 Sheet 表格 | POST | `/open-apis/docx/v1/documents/{id}/blocks/{id}/children` (block_type 30) |
| 填充 Sheet 数据 | PUT | `/open-apis/sheets/v2/spreadsheets/{token}/values` |
| 创建 quote_container | POST | `/open-apis/docx/v1/documents/{id}/blocks/{id}/children` (block_type 34) + 子 text |
| 上传图片 | POST | `/open-apis/drive/v1/medias/upload_all`（parent_type=docx_image, parent_node=block_id） |
| 替换图片 | PATCH | `/open-apis/docx/v1/documents/{id}/blocks/{block_id}?document_revision_id=-1`（replace_image） |

### Block 类型参考

| 类型 | 值 | 说明 |
|------|---|------|
| text | 2 | 普通段落 |
| heading1-5 | 3-7 | 标题 |
| bullet | 12 | 无序列表 |
| quote | 15 | 引用 |
| callout | 19 | 高亮块 |
| divider | 22 | 分割线 |
| image | 27 | 图片 |
| sheet | 30 | 嵌入式电子表格（max 9 row/col 创建，API 自动扩展） |
| quote_container | 34 | 引用样式容器（含子 text block） |

---

## 六、工作项类型 Key 发现

运行：`python3 feishu_project_to_doc.py --list-views --work-item-type story`
在输出中找 `work_item_relation.work_item_type_key`。

---

## 七、常见问题

| 问题 | 解决方案 |
|------|----------|
| "Check Token Perm Failed" | 插件未安装到项目 |
| "WorkItem Not Found" | 工作项 ID 或类型不正确 |
| "the max value is 9" (row/col_size) | 已自动处理：创建时用 min(9)，通过 API 扩展 |
| "text_color is optional [1-7]" | 颜色值超出范围，只支持 1-7 |
| "Access denied" (docx) | 使用 lark-cli 模式绕过 |
| 字段值为空 vs 字段缺失 | 用 meta 区分：meta 中有 → 留空；meta 中无 → 【飞书项目缺失】 |
| 图片嵌入 "relation mismatch" (1770013) | upload 的 parent_node 必须是图片占位块的 block_id，不是文档 ID |
| "cannot open file" (lark-cli 上传) | `--file` 只接受相对路径；需用 `subprocess.run(cwd=file_dir)` + 传 basename |
| 图片嵌入失败 | 不阻塞文档生成（仅打 warning log）；检查 meegle CLI 是否已 auth login |
| WebP 图片转换失败 | 确认当前 Python 环境已安装 Pillow（`from PIL import Image`） |
| meegle: command not found | 二进制在 `~/.claude/skills/meegle/meegle-cli`，可添加软链到 PATH |

---

## 八、导出部署

1. 创建目录 `~/.claude/skills/feishu-doc-gen/`
2. 复制 `feishu_client.py`、`feishu_project_to_doc.py`
3. 创建 `config.json` 和 `templates.json`
4. 在 `~/.claude/settings.json` 注册 skill
5. 安装 `lark-cli` 并登录
6. 验证：`python3 feishu_project_to_doc.py --list-templates`

---

## 九、完整源代码

> 以下源代码为关键片段，完整最新版本以文件系统中的实际文件为准。

### 9.1 feishu_client.py

```python
"""
飞书项目 → 飞书文档 集成客户端（零外部依赖，仅用 Python 标准库）

支持：
1. 飞书项目 Plugin 认证
2. 查询工作项详情 + 字段元数据
3. 飞书文档创建 + Block 写入 + Sheet 表格嵌入 + quote_container
"""
import json, os, time, logging, shutil, subprocess
from typing import Any, Optional
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

logger = logging.getLogger("feishu_client")


def _request(method: str, url: str, headers: dict = None,
             body: Any = None, timeout: int = 30) -> Any:
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    hdrs = headers or {}
    if body is not None and "Content-Type" not in hdrs:
        hdrs["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=hdrs, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"HTTP {e.code} 请求 {method} {url} 失败: {err_body}")
    except URLError as e:
        raise RuntimeError(f"网络错误: {e.reason}")


class FeishuProjectClient:
    def __init__(self, base_url, plugin_id, plugin_secret, project_key, user_key):
        self.base_url = base_url.rstrip("/")
        self.plugin_id = plugin_id
        self.plugin_credential = plugin_secret
        self.project_key = project_key
        self.user_key = user_key
        self._token = None
        self._token_expire_at = 0

    def _ensure_token(self) -> str:
        if self._token and time.time() < self._token_expire_at - 60:
            return self._token
        url = f"{self.base_url}/open_api/authen/plugin_token"
        resp = _request("POST", url, body={
            "plugin_id": self.plugin_id, "plugin_secret": self.plugin_credential, "type": 0,
        }, timeout=15)
        err_code = resp.get("error", {}).get("code", -1)
        if err_code != 0:
            raise RuntimeError(f"飞书项目认证失败: {resp.get('error', {})}")
        self._token = resp["data"]["token"]
        self._token_expire_at = time.time() + resp["data"]["expire_time"]
        return self._token

    def get_work_item_type_meta(self, work_item_type_key):
        url = (f"{self.base_url}/open_api/{self.project_key}"
               f"/work_item/{work_item_type_key}/meta")
        resp = _request("GET", url, headers=self._headers(), timeout=15)
        if resp.get("err_code") != 0:
            raise RuntimeError(f"获取字段元数据失败: {resp}")
        return resp.get("data", [])

    def query_work_items(self, work_item_type_key, work_item_ids):
        url = (f"{self.base_url}/open_api/{self.project_key}"
               f"/work_item/{work_item_type_key}/query")
        resp = _request("POST", url, headers=self._headers(),
                        body={"work_item_ids": work_item_ids}, timeout=15)
        err_code = resp.get("err_code", resp.get("code", -1))
        if err_code != 0:
            raise RuntimeError(f"查询工作项失败: {resp}")
        items = resp.get("data", [])
        if not isinstance(items, list):
            items = list(items.values()) if isinstance(items, dict) else [items]
        for item in items:
            raw_fields = item.get("fields", [])
            if isinstance(raw_fields, list):
                fields_dict = {}
                for fd in raw_fields:
                    fk = fd.get("field_key", "")
                    if fk:
                        fields_dict[fk] = fd.get("field_value")
                        alias = fd.get("field_alias", "")
                        if alias and alias not in fields_dict:
                            fields_dict[alias] = fd.get("field_value")
                item["fields"] = fields_dict
        return items


class FeishuDocClient:
    """静态 Block 构建器"""

    BLOCK_TEXT = 2
    BLOCK_H1, BLOCK_H2, BLOCK_H3 = 3, 4, 5
    BLOCK_DIVIDER = 22
    BLOCK_CALLOUT = 19

    @staticmethod
    def text_block(content, bold=False, color=None):
        style = {}
        if bold: style["bold"] = True
        if color is not None: style["text_color"] = color
        element = {"text_run": {"content": content}}
        if style: element["text_run"]["text_element_style"] = style
        return {"block_type": FeishuDocClient.BLOCK_TEXT,
                "text": {"elements": [element]}}

    @staticmethod
    def heading_block(level, content):
        bt_map = {1: 3, 2: 4, 3: 5}
        bt = bt_map.get(level, 3)
        key = f"heading{level}"
        return {"block_type": bt,
                key: {"elements": [{"text_run": {"content": content}}]}}

    @staticmethod
    def divider_block():
        return {"block_type": FeishuDocClient.BLOCK_DIVIDER, "divider": {}}

    @staticmethod
    def label_block(key, value, color=None):
        style = {"bold": True}
        if color is not None: style["text_color"] = color
        return {"block_type": FeishuDocClient.BLOCK_TEXT,
                "text": {"elements": [
                    {"text_run": {"content": key, "text_element_style": style}},
                    {"text_run": {"content": f": {value}"}},
                ]}}

    @staticmethod
    def description_block(content):
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [{"text_run": {
                "content": content, "text_element_style": {"italic": True}}}]}}

    @staticmethod
    def missing_field_block(field_name):
        return {"block_type": FeishuDocClient.BLOCK_TEXT, "text": {
            "elements": [
                {"text_run": {"content": field_name, "text_element_style": {"bold": True}}},
                {"text_run": {"content": ": 【飞书项目缺失】",
                              "text_element_style": {"text_color": 1, "bold": True}}},
            ]}}

    @staticmethod
    def quote_container_block():
        """引用容器（type 34），包裹带样式的提示文本"""
        return {"block_type": 34, "quote_container": {}}


class LarkCliDocClient:
    """使用 lark-cli (用户身份) 操作飞书文档"""

    LARK_CLI = "lark-cli"

    def __init__(self):
        if not shutil.which(self.LARK_CLI):
            raise RuntimeError("lark-cli 未安装")

    def _run(self, method, path, body=None):
        cmd = [self.LARK_CLI, "api", method, path, "--as", "user", "--format", "json"]
        if body is not None:
            cmd += ["--data", json.dumps(body, ensure_ascii=False)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError(f"lark-cli 失败: {result.stderr}")
        output = json.loads(result.stdout)
        if output.get("code", 0) != 0:
            raise RuntimeError(f"飞书API错误: {output}")
        return output

    def create_document(self, title, folder_token=None):
        body = {"title": title}
        if folder_token: body["folder_token"] = folder_token
        result = self._run("POST", "/open-apis/docx/v1/documents", body)
        return result["data"]["document"]["document_id"]

    def add_blocks(self, document_id, block_id, children, index=-1):
        """添加 blocks，返回创建的 block 列表"""
        path = (f"/open-apis/docx/v1/documents/{document_id}"
                f"/blocks/{block_id}/children?document_revision_id=-1")
        all_created = []
        for i in range(0, len(children), 50):
            chunk = children[i:i + 50]
            body = {"children": chunk}
            if index >= 0: body["index"] = index
            result = self._run("POST", path, body)
            created = result.get("data", {}).get("children", [])
            all_created.extend(created)
        return all_created

    def insert_sheet_table(self, document_id, parent_block_id, rows, index=-1):
        """插入嵌入式电子表格（Sheet）并写入数据"""
        col_size = max(len(r) for r in rows) if rows else 2
        init_row_size = min(len(rows), 9)
        init_col_size = min(col_size, 9)
        sheet_block = {
            "block_type": 30,
            "sheet": {"row_size": init_row_size, "column_size": init_col_size}
        }
        path = (f"/open-apis/docx/v1/documents/{document_id}"
                f"/blocks/{parent_block_id}/children?document_revision_id=-1")
        body = {"children": [sheet_block]}
        if index >= 0: body["index"] = index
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
        last_col = chr(64 + col_size)
        sheet_body = {
            "valueRange": {
                "range": f"{sheet_id}!A1:{last_col}{len(rows)}",
                "values": rows
            }
        }
        self._run("PUT", f"/open-apis/sheets/v2/spreadsheets/{spr_token}/values",
                  sheet_body)

    def insert_quote_with_text(self, document_id, parent_block_id, text):
        """插入 quote_container（type 34）并包裹一段文本"""
        container_block = {"block_type": 34, "quote_container": {}}
        result = self.add_blocks(document_id, parent_block_id, [container_block])
        if result:
            container_id = result[0].get("block_id", "")
            text_block = FeishuDocClient.text_block(text)
            self.add_blocks(document_id, container_id, [text_block])
```

### 9.2 feishu_project_to_doc.py（核心函数）

```python
def resolve_field_display(field_value):
    """字段值转可读文本（空值返回 ""）"""
    if field_value is None:
        return ""
    if isinstance(field_value, str):
        return field_value if field_value else ""
    if isinstance(field_value, (int, float)):
        return str(field_value)
    if isinstance(field_value, bool):
        return "是" if field_value else "否"
    if isinstance(field_value, list):
        parts = []
        for item in field_value:
            if isinstance(item, dict):
                for key in ("name", "display_name", "text", "label", "value"):
                    if key in item:
                        parts.append(str(item[key]))
                        break
                else:
                    parts.append(str(item))
            else:
                parts.append(str(item))
        return ", ".join(parts) if parts else ""
    if isinstance(field_value, dict):
        for key in ("name", "display_name", "text", "label", "value"):
            if key in field_value:
                return str(field_value[key])
        return json.dumps(field_value, ensure_ascii=False)
    return str(field_value)


def resolve_cell(cell, fields, valid_field_keys=None):
    """解析表格单元格：静态文本/字段引用/空值/缺失标记"""
    if cell is None:
        return ""
    if isinstance(cell, str):
        return cell
    if isinstance(cell, dict):
        if "field" in cell:
            fk = cell["field"]
            if fk in fields:
                return resolve_field_display(fields[fk])
            elif valid_field_keys and fk in valid_field_keys:
                return ""
            else:
                return f"【飞书项目缺失: {fk}】"
        if "value" in cell:
            return str(cell["value"])
        return str(cell)
    return str(cell)


def build_blocks_from_item(item, template, field_mapping):
    """block_list 格式构建文档 blocks（不含 sheet_table / quote_container）"""
    blocks = []
    fields = item.get("fields", {}) or {}
    for blk in template.get("blocks", []):
        btype = blk.get("type", "")
        if btype == "h1":
            blocks.append(FeishuDocClient.heading_block(1, blk["content"]))
        elif btype == "h2":
            blocks.append(FeishuDocClient.heading_block(2, blk["content"]))
        elif btype == "text":
            blocks.append(FeishuDocClient.text_block(blk["content"]))
        elif btype == "description":
            blocks.append(FeishuDocClient.description_block(blk["content"]))
        elif btype == "empty":
            blocks.append(FeishuDocClient.text_block(""))
        elif btype == "missing_field":
            blocks.append(FeishuDocClient.missing_field_block(blk["label"]))
    return blocks
```

### 9.3 主循环（含 quote_container 支持）

```python
all_meta_keys = set(meta_idx.keys())
batch = []
for blk in template.get("blocks", []):
    btype = blk.get("type", "")
    if btype in ("table", "sheet_table"):
        if batch:
            doc_client.add_blocks(doc_id, doc_id, batch)
            batch = []
        table_rows = build_sheet_table_rows(blk, fields, field_mapping, all_meta_keys)
        if table_rows:
            doc_client.insert_sheet_table(doc_id, doc_id, table_rows)
    elif btype == "quote_container":
        # 两步 API：先刷新文本批次，再创建容器+子文本
        if batch:
            doc_client.add_blocks(doc_id, doc_id, batch)
            batch = []
        doc_client.insert_quote_with_text(doc_id, doc_id, blk["content"])
    else:
        built = build_blocks_from_item(item, {"blocks": [blk]}, field_mapping)
        batch.extend(built)
if batch:
    doc_client.add_blocks(doc_id, doc_id, batch)
```

---

## 十、版本历史

| 版本 | 日期 | 变更 |
|------|------|------|
| 1.0 | 2026-06 | 初版：sections 格式，文本 blocks |
| 2.0 | 2026-06 | **block_list 格式**：支持 Sheet 嵌入表格、per-cell 字段引用、callout/图片占位、表格精确定位、空值 vs 缺失区分 |
| 2.1 | 2026-06 | **quote_container**：支持 type 34 引用样式容器；**empty**：空行间距；替换 dividers 为 empty 以匹配模板；价盘表头 SKU名称 修正 |
| 2.2 | 2026-06 | **图片嵌入**：meegle 下载 → 上传占位块 → replace_image 三步 pipeline；MeegleProjectClient 替代 Plugin API 认证；工厂信息智能拆分 |
| 2.5 | 2026-07 | **表格图片格式修复**：按文件真实字节识别 JPEG/PNG/GIF/WebP，统一上传文件名扩展名，并将 WebP 转为 PNG，解决 Sheets `90204 Image format is unknown`；附件名称改为可点击链接 |
| 2.5.1 | 2026-07 | **模板同步修复**：保留 `brand-store-submission-v2` 稳定调用 ID，新增并展示独立 `template_revision`；同步新版字段名称、删减结构、99 项字段映射、保质期/尺寸组合和 `fileToken` 附件识别 |
| 2.5.2 | 2026-07 | **多SKU对比模式**（本版核心新增）： |
| | | - `--multi-sku` 参数：多个SKU生成一篇对比文档，各章节以对比形式展示 |
| | | - field块：展开为标签 + 每SKU一行文本 |
| | | - 数据表（产品定位/产品信息）：字段列 + N个SKU值列，列宽自动适应 |
| | | - 图片表（产品视觉）：加SKU名称列 + N个图片行，单元格引用自动偏移 |
| | | - 价盘表：保留表头 + N个数据行 |
| | | - 结构块（标题/分割线等）：共享只出现一次 |
| | | - 产品手册（field_1b4e81）：共享可点击链接 |
| | | - 文档标题自动使用品牌名称格式 |
| | | - `--doc-id` 支持覆盖已有文档（多SKU模式可用） |
| | | - `clear_document()` 使用当前 lark-cli 接口（`--mode overwrite --markdown " "`） |
| | | - `linked_text_block()` 支持前缀文本+可点击链接 |
| | | - `_write_sheet_images()` 支持 per-spec `work_item_id` |
| | | - `templates.json` 新增 `template_revision` 标识 |
| | | - 保留 V2.5 全部能力（图片格式检测、WebP→PNG、附件链接） |
| 2.5.3 | 2026-07 | **安全说明版**：限制图片解析路径位于当前临时目录，WebP 改为内存解码；声明必需网络访问、固定环境变量边界和 Proprietary 许可证；不改变模板与文档生成行为 |

### 2026-07 报店资料生成规则补充

- `brand-store-submission-v2` 是稳定模板调用 ID，不随 Skill 发布版本变化；模板内容修订以 `templates.json` 顶层 `template_revision` 为准。
- 第一部分「产品定位与品类市场表现」中，若存在第二层标题，第二层才是要填值的字段；一级标题只作为结构标题。
- 第二部分「产品视觉」中，尺寸图和标签展开图表格结构相同，但字段需区分映射：尺寸图使用“尺寸图-*”，标签展开图使用“标签展开图-*”。
- 价盘表头使用“系列名称”和“69码”，详情单图使用“口味（详情单图）”；必须使用对应的新字段 key，不能继续引用旧的“系列特性/产品条码/口味”映射。
- 第四部分「产品信息」保留 23 行结构；工厂名称、生产许可证、产地、工厂地址、执行标准、配料表、注意事项、整车箱数等字段保留标签但留空，供人工填写。
- 保质期由“保质日期 + 保质日期单位”组合；外箱尺寸由长、宽、高厘米字段乘以 10 后组合成毫米值。
- 第五部分以后按新版模板删减和合并：型检/出厂/营养成分报告合并，工厂资质合并为统一说明，删除重复的小标题。
- 飞书项目富文本图片需要查询时打开 `expand.need_multi_text`，从 `doc/doc_html` 里提取图片 `src` 和 `uuid`。下载优先使用 Meegle MCP `get_download_url`；若用户授权过期，可使用 plugin-only `meegle-cli attachment download --uuid` 兜底。
- `sheet_table.images` 的图片应写入对应表格单元格；不要把模板内已映射图片统一追加到文档末尾。
- 若用户要求在同一个 demo 文档上迭代，使用 `--doc-id <docx_token>` 覆盖写入已有文档；不要重复创建测试文档。
- 飞书项目 PDF/文件附件字段不要写成 `missing_field`，应配置为 `field` block；生成时以“附件名 + 飞书项目 URL”写入正文，至少保证报店资料可追溯。
- PDF/文件附件在飞书文档里应优先渲染成“可点击文件名”，不要把长下载 URL 展开显示在正文里，避免破坏报店资料视觉。
- 价盘字段需兼容新旧字段 key：P201/P202/P203/P101/P102/P103/P104 以及 P205/P301 都要从飞书项目取值，不能因为旧模板 key 不匹配就判定缺失。
