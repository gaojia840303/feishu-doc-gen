#!/usr/bin/env python3
"""
飞书项目工作项 → 飞书文档 生成工具

用法:
  python3 feishu_project_to_doc.py --list-views
  python3 feishu_project_to_doc.py --list-views --work-item-type story
  python3 feishu_project_to_doc.py --template story-doc --ids <ID>
  python3 feishu_project_to_doc.py --list-templates
"""
import argparse, json, logging, os, re, sys, tempfile
from typing import Any, Optional

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from feishu_client import (
    FeishuProjectClient, MeegleProjectClient, LarkCliDocClient, FeishuDocClient,
)

logger = logging.getLogger("feishu_doc_gen")


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_config(path: str) -> dict:
    """加载配置文件，支持 .enc 加密文件。

    优先级: path.enc (加密) > path (明文)。
    加密文件使用 FEISHU_CONFIG_KEY 环境变量解密。
    """
    enc_path = path + ".enc"
    if os.path.exists(enc_path):
        import subprocess as _subprocess
        key = os.environ.get("FEISHU_CONFIG_KEY")
        if not key:
            raise ValueError(
                "加密配置文件 %s 需要设置 FEISHU_CONFIG_KEY 环境变量" % enc_path)
        result = _subprocess.run(
            ["openssl", "enc", "-aes-256-cbc", "-d", "-pbkdf2",
             "-iter", "100000", "-in", enc_path, "-pass", "pass:%s" % key],
            capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            raise ValueError("解密失败: %s" % result.stderr.strip())
        return json.loads(result.stdout)
    return load_json(path)


def get_proj_client(config: dict, use_meegle: bool = False) -> FeishuProjectClient | MeegleProjectClient:
    if use_meegle:
        project_key = config.get("project_key", "")
        if not project_key:
            pc = config.get("feishu_project", {})
            project_key = pc.get("project_key", "")
        return MeegleProjectClient(project_key=project_key)
    pc = config["feishu_project"]
    return FeishuProjectClient(
        base_url=pc["base_url"],
        plugin_id=pc["plugin_id"],
        plugin_secret=pc["plugin_secret"],
        project_key=pc["project_key"],
        user_key=pc["user_key"],
    )


def get_doc_client(config: dict) -> LarkCliDocClient:
    return LarkCliDocClient()


def build_meta_index(meta_list: list[dict]) -> dict[str, str]:
    """从 meta 列表构建 field_key -> field_name 的索引"""
    idx = {}
    for fd in meta_list:
        k = fd.get("field_key", "")
        n = fd.get("field_name", k)
        if k:
            idx[k] = n
    return idx


def _get_field(fields: dict, fk: str) -> Any:
    """获取字段值，支持【临时-】前缀容错匹配和整合字段智能拆分"""
    # 保质期由日期值和单位组合，例如 12 + M -> 12个月。
    if fk == "field_b6fb24":
        shelf_life = fields.get("field_b6fb24")
        if shelf_life is not None:
            unit = fields.get("field_31b244")
            display_val = resolve_field_display(shelf_life)
            if unit is not None:
                unit_str = str(unit).strip()
                unit_map = {
                    "M": "个月", "Y": "年", "D": "天",
                    "month": "个月", "year": "年", "day": "天",
                }
                return f"{display_val}{unit_map.get(unit_str, unit_str)}"
            return display_val

    # 外箱尺寸由厘米字段换算成毫米，并按长*宽*高组合。
    if fk == "field_92b28e":
        dimensions = [
            fields.get("field_1f1126"),
            fields.get("field_f7947b"),
            fields.get("field_9e0c8d"),
        ]
        if all(value is not None and str(value).strip() for value in dimensions):
            try:
                return "*".join(str(int(float(str(value)) * 10)) for value in dimensions)
            except (ValueError, TypeError):
                pass
        return ""

    if fk in fields:
        return fields[fk]
    # 尝试加"临时-"前缀
    prefixed = "临时-" + fk
    if prefixed in fields:
        logger.debug("字段 '%s' 通过前缀匹配到 '%s'", fk, prefixed)
        return fields[prefixed]
    # 尝试从 field key 中移除"临时-"前缀
    if fk.startswith("临时-"):
        stripped = fk[3:]
        if stripped in fields:
            logger.debug("字段 '%s' 通过去前缀匹配到 '%s'", fk, stripped)
            return fields[stripped]
    # 整合字段智能拆分：从 field_26492f（工厂综合信息）中提取
    factory_field = fields.get("field_26492f")
    if factory_field and isinstance(factory_field, str):
        parsed = _parse_factory_info(factory_field)
        if fk in parsed:
            logger.debug("字段 '%s' 从整合工厂信息中提取", fk)
            return parsed[fk]
    # 字段别名回退：包装材质用内包装替代
    if fk == "field_449974" and fields.get("field_e7f6e1"):
        logger.debug("字段 'field_449974' 回退到内包装 'field_e7f6e1'")
        return fields["field_e7f6e1"]
    fallback_fields = {
        "field_5e61d5": "field_10c3f7",  # 产品品类
        "field_35a342": "field_6fc930",  # 配料表/原料清单
        "field_8cd215": "field_682285",  # 工厂名称/受委托方
        "field_9a7d33": "field_fe360a",  # 储存温度
        "field_b6f9dd": "field_77233e",  # 毛重
        "field_e28ef0": "field_a23901",  # 金蝶编码
        "field_e947e6": "field_4e758d",  # 箱条码/69码
        "field_b6fb24": "field_edb7cc",  # 保质期
        "field_449974": "field_83a800",  # 包装材质
        "field_e832ca": "field_275004",  # P201
        "field_00092d": "field_c86476",  # P202
        "field_877e0c": "field_7636ae",  # P203
        "field_97958f": "field_e056b8",  # P102
        "field_ee4a0d": "field_28ad1e",  # P103
        "field_243683": "field_60f842",  # P104
    }
    fallback_key = fallback_fields.get(fk)
    if fallback_key and fields.get(fallback_key):
        logger.debug("字段 '%s' 回退到 '%s'", fk, fallback_key)
        return fields[fallback_key]
    return None


def _parse_factory_info(text: str) -> dict:
    """从整合的工厂信息字段中拆分出 工厂名称/工厂地址/生产许可证/产地"""
    result = {}
    lines = text.split('\n')
    factory_names = []
    addresses = []
    licenses = []
    origins = []

    for line in lines:
        line = line.strip()
        # 匹配 "● 受委托方：XXX（工厂代码：XX）"
        m = re.match(r'[●\-]\s*受委托方[：:]\s*(.+?)(?:[（(]|$)', line)
        if m:
            factory_names.append(m.group(1).strip())
            continue
        # 匹配 "- XXX（工厂代码：XX）"
        m = re.match(r'[●\-]\s*(.+?)[（(]工厂代码', line)
        if m:
            factory_names.append(m.group(1).strip())
            continue
        # 匹配 "自有工厂："
        if '自有工厂' in line:
            continue
        # 匹配 "● 地址：XXX"
        m = re.match(r'[●\-]\s*地址[：:]\s*(.+)', line)
        if m:
            addresses.append(m.group(1).strip())
            continue
        # 匹配 "● 食品生产许可证编号：XXX"
        m = re.match(r'[●\-]\s*食品生产许可证编号[：:]\s*(.+)', line)
        if m:
            licenses.append(m.group(1).strip())
            continue
        # 匹配 "● 产地：XXX"
        m = re.match(r'[●\-]\s*产地[：:]\s*(.+)', line)
        if m:
            origins.append(m.group(1).strip())
            continue
        # 裸行：如果没有匹配到上述模式，可能是地址行
        if line and not line.startswith('●') and not line.startswith('-'):
            if any(kw in line for kw in ['路', '街', '道', '区', '省', '市', '县', '镇']):
                addresses.append(line.strip())

    # 对于没有 "●" 标记的纯文本格式（如 SKU 6995460404）
    if not factory_names and not licenses and not origins:
        for line in lines:
            line = line.strip()
            if not line:
                continue
            if any(kw in line for kw in ['路', '街', '道', '区', '省', '市', '县', '镇']):
                addresses.append(line)

    if factory_names:
        result["field_8cd215"] = "；".join(factory_names)  # 工厂名称
    if addresses:
        result["field_5b7103"] = "；".join(addresses)  # 工厂地址
    if licenses:
        result["field_d0221d"] = "；".join(licenses)  # 生产许可证
    if origins:
        result["field_480c21"] = "；".join(origins)  # 产地
    return result


_IMAGE_URL_RE = re.compile(r'!\[\]\(https?://[^)]+\)')


def _extract_image_urls(value: Any) -> list[str]:
    """从字段值中提取图片 URL"""
    if not value:
        return []
    text = str(value)
    return _IMAGE_URL_RE.findall(text)


def _strip_image_markdown(text: str) -> str:
    """去除 markdown 图片标记，保留纯文本"""
    return _IMAGE_URL_RE.sub('', text).strip()


def _extract_clean_download_url(value: Any) -> Optional[str]:
    """从字段值中提取干净的图片下载 URL

    输入: ![](https://project.feishu.cn/.../TOKEN)<!-- UUID -->\n
    输出: https://project.feishu.cn/.../TOKEN
    """
    if not value:
        return None
    if isinstance(value, list):
        for item in value:
            clean = _extract_clean_download_url(item)
            if clean:
                return clean
        return None
    if isinstance(value, dict):
        if value.get("url"):
            return str(value["url"])
        for key in ("doc", "doc_html", "doc_text", "text", "value"):
            clean = _extract_clean_download_url(value.get(key))
            if clean:
                return clean
        return None
    m = re.search(r'!\[\]\((https?://[^)]+)\)', str(value))
    if m:
        return m.group(1)
    m = re.search(r'"src"\s*:\s*"(https?://[^"]+)"', str(value))
    if m:
        return m.group(1).replace("\\/", "/")
    m = re.search(r'\bsrc=["\'](https?://[^"\']+)["\']', str(value))
    if m:
        return m.group(1)
    return None


def _extract_image_uuid(value: Any) -> Optional[str]:
    if not value:
        return None
    if isinstance(value, list):
        for item in value:
            uuid = _extract_image_uuid(item)
            if uuid:
                return uuid
        return None
    if isinstance(value, dict):
        for key in ("uuid", "doc", "doc_html", "doc_text", "text", "value"):
            if key == "uuid" and value.get(key):
                return str(value[key])
            uuid = _extract_image_uuid(value.get(key))
            if uuid:
                return uuid
        return None
    m = re.search(r'"uuid"\s*:\s*"([0-9A-Fa-f-]{20,})"', str(value))
    if m:
        return m.group(1)
    m = re.search(r'\buuid=["\']([0-9A-Fa-f-]{20,})["\']', str(value))
    if m:
        return m.group(1)
    return None


def _embed_image_field(doc_client: LarkCliDocClient, doc_id: str,
                        project_key: str, work_item_id: str,
                        label: str, image_url: str) -> None:
    """下载图片并嵌入到文档中（完整 pipeline）"""
    tmp_dir = tempfile.mkdtemp(prefix="feishu_img_")
    try:
        # 从 URL 中提取文件名
        url_path = image_url.rstrip("=").split("/")[-1][:20] or "image"
        ext = ".jpg"
        tmp_path = os.path.join(tmp_dir, f"{url_path}{ext}")

        # 第 1 步: meegle 下载
        download_info = doc_client.download_image(
            project_key, str(work_item_id), image_url, tmp_path)
        file_name = download_info.get("name", f"{url_path}{ext}")

        # 第 2~4 步: 创建占位块 → 上传到占位块 → replace_image
        doc_client.create_image_block(doc_id, doc_id, tmp_path, file_name)

        logger.info("已嵌入图片: %s", label)
    except Exception as e:
        logger.warning("嵌入图片 '%s' 失败: %s", label, e)
    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


def resolve_field_display(field_value: Any) -> str:
    """把字段值转成可读文本，支持 JSON doc、HTML 等复杂格式"""
    if field_value is None:
        return ""
    if isinstance(field_value, str):
        if not field_value:
            return ""
        # 如果只是纯图片 URL，返回空
        cleaned = _strip_image_markdown(field_value)
        if cleaned:
            return cleaned
        return ""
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
        # 尝试提取有意义的内容
        for key in ("doc_text", "text", "name", "display_name", "label", "value"):
            if key in field_value and field_value[key]:
                return str(field_value[key])
        return json.dumps(field_value, ensure_ascii=False)
    return str(field_value)


def extract_file_links(field_value: Any) -> list[tuple[str, str]]:
    """Extract file/link display pairs from Meegle file and URL fields."""
    links: list[tuple[str, str]] = []
    if not field_value:
        return links
    if isinstance(field_value, str):
        if field_value.startswith(("http://", "https://")):
            return [("链接", field_value)]
        return links
    if isinstance(field_value, list):
        for item in field_value:
            links.extend(extract_file_links(item))
        return links
    if isinstance(field_value, dict):
        file_token = field_value.get("fileToken") or field_value.get("file_token")
        if file_token:
            name = (
                field_value.get("name")
                or field_value.get("display_name")
                or field_value.get("file_name")
                or "附件"
            )
            url = (
                "https://project.feishu.cn/goapi/v5/platform/file/stream/download/"
                f"{file_token}"
            )
            return [(str(name), url)]
        url = field_value.get("url") or field_value.get("link")
        name = (
            field_value.get("name")
            or field_value.get("display_name")
            or field_value.get("title")
            or field_value.get("file_name")
            or "附件"
        )
        if url:
            return [(str(name), str(url))]
        for key in ("value", "text", "doc_text"):
            links.extend(extract_file_links(field_value.get(key)))
        return links
    return links


def build_field_value_blocks(label: str, raw_value: Any, display: str) -> list[dict]:
    """Build text blocks for scalar, attachment, and link fields."""
    links = extract_file_links(raw_value)
    if links:
        blocks = [FeishuDocClient.label_block(label, "")]
        for name, url in links:
            blocks.append(FeishuDocClient.linked_text_block("- ", name, url))
        return blocks
    return [FeishuDocClient.label_block(label, display)]


def build_blocks_from_sections(
    item: dict,
    template: dict,
    field_mapping: dict[str, str],
    color_map: dict[str, int],
) -> list[dict]:
    """旧版 sections 格式构建文档 blocks"""
    blocks: list[dict] = []
    fields = item.get("fields", {}) or {}
    item_id = item.get("id", "")
    item_title = (fields.get("name") or item.get("name")
                  or fields.get("title") or item.get("title", ""))

    blocks.append(FeishuDocClient.heading_block(
        1, f"#{item_id} {item_title}" if item_id else item_title))
    blocks.append(FeishuDocClient.divider_block())

    for section in template.get("sections", []):
        heading = section.get("heading", "")
        section_type = section.get("type", "list")
        field_keys = section.get("fields", [])

        if heading:
            blocks.append(FeishuDocClient.heading_block(2, heading))

        if section_type == "table":
            for item_def in field_keys:
                if isinstance(item_def, list) and len(item_def) >= 2:
                    fk, label = item_def[0], item_def[1]
                else:
                    fk = item_def
                    label = field_mapping.get(fk, fk)
                raw_value = fields.get(fk)
                display = resolve_field_display(raw_value)
                color = color_map.get(fk, None)
                blocks.append(FeishuDocClient.label_block(
                    label, display, color=color))
        else:
            for fk in field_keys:
                raw_value = fields.get(fk)
                display = resolve_field_display(raw_value)
                label = field_mapping.get(fk, fk)
                color = color_map.get(fk, None)
                blocks.append(FeishuDocClient.label_block(
                    label, display, color=color))
        blocks.append(FeishuDocClient.text_block(""))
    return blocks


def build_blocks_from_item(
    item: dict,
    template: dict,
    field_mapping: dict[str, str],
) -> list[dict]:
    """根据模板 block_list 构建文档 blocks（新版 block_list 格式）"""
    blocks: list[dict] = []
    fields = item.get("fields", {}) or {}

    block_list = template.get("blocks", [])
    for blk in block_list:
        btype = blk.get("type", "")

        if btype == "h1":
            blocks.append(FeishuDocClient.heading_block(1, blk["content"]))

        elif btype == "h2":
            blocks.append(FeishuDocClient.heading_block(2, blk["content"]))

        elif btype == "text":
            blocks.append(FeishuDocClient.text_block(blk["content"]))

        elif btype == "description":
            blocks.append(FeishuDocClient.description_block(blk["content"]))

        elif btype == "divider":
            blocks.append(FeishuDocClient.divider_block())

        elif btype == "callout":
            blocks.append(FeishuDocClient.callout_block(blk["content"]))

        elif btype == "missing_field":
            blocks.append(FeishuDocClient.missing_field_block(blk["label"]))

        elif btype == "field":
            fk = blk["key"]
            label = blk.get("label", field_mapping.get(fk, fk))
            raw_value = _get_field(fields, fk)
            display = resolve_field_display(raw_value)
            # 检测是否包含图片 URL
            img_urls = _extract_image_urls(raw_value)
            if img_urls and not display:
                # 纯图片字段，跳过（主循环会自动嵌入真实图片）
                pass
            else:
                blocks.extend(build_field_value_blocks(label, raw_value, display))

        elif btype == "empty":
            blocks.append(FeishuDocClient.text_block(""))

    return blocks


def build_table_rows_from_template(
    table_def: dict,
    fields: dict,
    field_mapping: dict[str, str],
) -> list[list[str]]:
    """从 table block 定义构建表格行数据（两列：label, value）"""
    rows: list[list[str]] = []
    for row_def in table_def.get("rows", []):
        label = row_def[0] if len(row_def) > 0 else ""
        field_key = row_def[1] if len(row_def) > 1 else None
        if field_key and field_key in fields:
            value = resolve_field_display(fields[field_key])
        elif field_key:
            value = f"【飞书项目缺失: {field_key}】"
        else:
            value = "【飞书项目缺失】"
        rows.append([label, value])
    return rows


def resolve_cell(cell: Any, fields: dict, valid_field_keys: set = None) -> str:
    """解析单个表格单元格的内容
    valid_field_keys: 工作项类型中实际存在的字段 key 集合（用于区分缺失 vs 空值）
    支持: 静态文本、字段引用、图片 URL 检测
    """
    if cell is None:
        return ""
    if isinstance(cell, str):
        return cell
    if isinstance(cell, dict):
        if "fields" in cell:
            parts = []
            labels = cell.get("labels") or {}
            separator = cell.get("separator", "\n")
            for fk in cell.get("fields", []):
                raw = _get_field(fields, fk)
                display = resolve_field_display(raw)
                if display:
                    label = labels.get(fk, "")
                    parts.append(f"{label}{display}" if label else display)
            return separator.join(parts)
        if "field" in cell:
            fk = cell["field"]
            raw = _get_field(fields, fk)
            if raw is not None:
                # 如果字段值是图片 URL，提取纯文本部分不包含图片标记
                display = resolve_field_display(raw)
                return display
            elif valid_field_keys and fk in valid_field_keys:
                return ""
            else:
                return f"【飞书项目缺失: {fk}】"
        if "value" in cell:
            return str(cell["value"])
        return str(cell)
    return str(cell)


def build_sheet_table_rows(
    table_def: dict,
    fields: dict,
    _field_mapping: dict[str, str],
    valid_field_keys: set = None,
) -> list[list[str]]:
    """从 sheet_table block 定义构建表格行，支持每单元格独立字段引用"""
    rows: list[list[str]] = []
    for row_def in table_def.get("rows", []):
        if isinstance(row_def, list):
            rows.append([resolve_cell(cell, fields, valid_field_keys) for cell in row_def])
    return rows


def build_sheet_table_image_specs(table_def: dict, fields: dict) -> list[dict]:
    """Build image write tasks from template image mappings."""
    specs: list[dict] = []
    for image_def in table_def.get("images", []):
        field_key = image_def.get("field")
        cell = image_def.get("cell")
        if not field_key or not cell:
            continue
        raw = _get_field(fields, field_key)
        clean_url = _extract_clean_download_url(raw)
        if clean_url and clean_url.startswith("http"):
            specs.append({
                "field": field_key,
                "cell": cell,
                "url": clean_url,
                "uuid": _extract_image_uuid(raw),
                "label": image_def.get("label", field_key),
            })
        else:
            logger.warning("图片字段 %s 没有可下载图片，跳过单元格 %s", field_key, cell)
    return specs


def build_sheet_table_options(table_def: dict, rows: list[list[str]]) -> dict:
    """Extract formatting options from a sheet_table definition."""
    option_keys = {
        "merges", "column_widths", "row_heights", "header_bold",
        "header_back_color", "align_center",
    }
    options = {key: table_def[key] for key in option_keys if key in table_def}
    if table_def.get("visual_table"):
        options.setdefault("column_widths", 135)
        options.setdefault("row_heights", {"2": 165})
    if table_def.get("merge_last_row") and rows:
        col_count = max(len(row) for row in rows) if rows else 1
        last_row = len(rows)
        options.setdefault("merges", [])
        options["merges"].append(f"A{last_row}:{_column_name_local(col_count)}{last_row}")
    return options


def collect_template_image_fields(template: dict) -> set[str]:
    fields: set[str] = set()
    for block in template.get("blocks", []):
        for image_def in block.get("images", []):
            field_key = image_def.get("field")
            if field_key:
                fields.add(field_key)
    return fields


def _column_name_local(index: int) -> str:
    if index < 1:
        raise ValueError("column index must be 1-based")
    name = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


# ── Multi-SKU 辅助函数 ─────────────────────────────────────

def _col_letter_to_index(col_str: str) -> int:
    """Convert column letter(s) to 1-based index. A=1, B=2, ..., Z=26, AA=27."""
    idx = 0
    for ch in col_str:
        idx = idx * 26 + (ord(ch) - ord('A') + 1)
    return idx


def _index_to_col_letter(index: int) -> str:
    """Convert 1-based index to column letter(s). 1=A, 2=B, ..., 27=AA."""
    result = ""
    while index:
        index, rem = divmod(index - 1, 26)
        result = chr(65 + rem) + result
    return result


def _shift_cell_ref(cell: str, col_delta: int, row_delta: int) -> str:
    """Shift a cell reference like 'A2' by col_delta columns and row_delta rows."""
    m = re.match(r'^([A-Z]+)(\d+)$', cell)
    if not m:
        return cell
    col = _col_letter_to_index(m.group(1)) + col_delta
    row = int(m.group(2)) + row_delta
    return f"{_index_to_col_letter(col)}{row}"


def build_item_name(item: dict) -> str:
    """Extract a human-readable SKU name from a work item."""
    fields = item.get("fields", {}) or {}
    name = (fields.get("name") or item.get("name")
            or fields.get("title") or item.get("title", ""))
    item_id = item.get("id", "")
    return name if name else f"#{item_id}"


def build_multi_sku_field_blocks(blk: dict, items: list[dict],
                                  item_names: list[str],
                                  field_mapping: dict[str, str]) -> list[dict]:
    """Build blocks for a field block in multi-SKU mode.
    Returns: [label_block(label, ""), text_block("SKU1: val1"), text_block("SKU2: val2"), ...]
    """
    fk = blk["key"]
    label = blk.get("label", field_mapping.get(fk, fk))
    blocks = [FeishuDocClient.label_block(label, "")]
    for item, sku_name in zip(items, item_names):
        fields = item.get("fields", {}) or {}
        raw_value = _get_field(fields, fk)
        img_urls = _extract_image_urls(raw_value)
        if img_urls and not resolve_field_display(raw_value):
            blocks.append(FeishuDocClient.text_block(f"  {sku_name}: (图片)"))
        else:
            display = resolve_field_display(raw_value)
            text = f"  {sku_name}: {display}" if display else f"  {sku_name}: (无)"
            blocks.append(FeishuDocClient.text_block(text))
    return blocks


def _build_sku_header_row(n: int) -> list[str]:
    """Build an empty row of N cells for per-SKU column headers."""
    return [""] * n


def _transform_price_table(table_def: dict, items: list[dict],
                            all_meta_keys: set[str],
                            item_names: list[str]) -> tuple:
    """Transform price table (价盘): header + N data rows (one per SKU)."""
    original_rows = table_def.get("rows", [])
    if not original_rows:
        return [], [], {}

    new_rows = []
    # Header row: keep as-is
    def _resolve_str(cell):
        if isinstance(cell, dict):
            return str(cell.get("value", ""))
        return str(cell) if cell is not None else ""
    new_rows.append([_resolve_str(c) for c in original_rows[0]])

    # Data rows: duplicate per SKU, increment sequence number
    seq = 0
    for row in original_rows[1:]:
        for item in items:
            fields = item.get("fields", {}) or {}
            new_row = []
            for ci, cell in enumerate(row):
                if isinstance(cell, dict):
                    if "field" in cell:
                        new_row.append(resolve_cell(cell, fields, all_meta_keys))
                    elif ci == 0 and "value" in cell:
                        seq += 1
                        new_row.append(str(seq))
                    else:
                        new_row.append(str(cell.get("value", "")))
                else:
                    new_row.append(str(cell) if cell is not None else "")
            new_rows.append(new_row)

    return new_rows, [], {}


def _calc_col_widths(rows: list[list[str]], min_w: int = 80, max_w: int = 400) -> list[int]:
    """Calculate column widths based on content length."""
    ncols = max(len(r) for r in rows) if rows else 1
    widths = []
    for ci in range(ncols):
        max_chars = 0
        for row in rows:
            if ci < len(row):
                cell_len = sum(2 if ord(c) > 127 else 1 for c in row[ci])
                max_chars = max(max_chars, cell_len)
        px = max_chars * 14 + 30  # ~14px per CJK char, 30px padding
        widths.append(max(min_w, min(px, max_w)))
    return widths


def _transform_data_table(table_def: dict, items: list[dict],
                           all_meta_keys: set[str],
                           item_names: list[str]) -> tuple:
    """Transform data tables: expand field-reference columns into N columns (one per SKU).
    产品定位, 产品信息 etc.
    """
    original_rows = table_def.get("rows", [])
    if not original_rows:
        return [], [], {}

    n = len(items)
    # Find which columns contain field references
    field_cols: set[int] = set()
    for row in original_rows:
        for ci, cell in enumerate(row):
            if isinstance(cell, dict) and "field" in cell:
                field_cols.add(ci)

    new_rows = []
    # First row: keep labels, expand field columns with SKU name headers
    first_row = []
    for ci, cell in enumerate(original_rows[0]):
        if ci in field_cols:
            first_row.extend(item_names)
        else:
            cval = resolve_cell(cell, {}, all_meta_keys)
            first_row.append(cval)
    new_rows.append(first_row)

    # Data rows: keep label cells, expand field values per SKU
    for row in original_rows[1:]:
        new_row = []
        for ci, cell in enumerate(row):
            if isinstance(cell, dict) and "field" in cell:
                for item in items:
                    fields = item.get("fields", {}) or {}
                    new_row.append(resolve_cell(cell, fields, all_meta_keys))
            elif isinstance(cell, dict):
                new_row.append(str(cell.get("value", "")))
            else:
                new_row.append(str(cell) if cell is not None else "")
        new_rows.append(new_row)

    # Calculate column widths
    col_widths = _calc_col_widths(new_rows)
    options = {"column_widths": col_widths, "align_center": False,
               "header_bold": True, "header_back_color": "#F2F3F5"}

    return new_rows, [], options


def _transform_visual_table(table_def: dict, items: list[dict],
                             field_mapping: dict[str, str],
                             all_meta_keys: set[str],
                             item_names: list[str]) -> tuple:
    """Transform visual/image tables: add SKU名称 column, N image rows, shifted cell refs."""
    original_rows = table_def.get("rows", [])
    if not original_rows:
        return [], [], {}

    n = len(items)

    # Find image row indices (contiguous null-value rows after header)
    image_start = 1
    image_end = image_start
    for ri in range(1, len(original_rows)):
        row = original_rows[ri]
        if all(cell is None or (isinstance(cell, str) and not cell.strip()) for cell in row):
            image_end = ri + 1
        else:
            break

    # Build new rows
    new_rows = []
    # Header: prepend SKU名称
    header = ["SKU名称"]
    for cell in original_rows[0]:
        cval = resolve_cell(cell, {}, all_meta_keys) if isinstance(cell, dict) else str(cell) if cell else ""
        header.append(cval)
    new_rows.append(header)

    # Image rows: one per SKU
    for sku_idx, (item, name) in enumerate(zip(items, item_names)):
        sku_row = [name]
        for cell in original_rows[image_start]:
            sku_row.append("")  # image cells stay empty; filled via image_specs
        new_rows.append(sku_row)

    # Note rows: kept once, shifted down
    for ri in range(image_end, len(original_rows)):
        note_row = [""]  # SKU名称 col empty for notes
        for cell in original_rows[ri]:
            cval = resolve_cell(cell, {}, all_meta_keys) if isinstance(cell, dict) else str(cell) if cell else ""
            note_row.append(cval)
        new_rows.append(note_row)

    # Transform images specs
    new_images = []
    orig_image_row_1based = image_start + 1  # header is row 1, first image row is row 2
    col_shift = 1  # SKU名称 column added at index 0
    for image_def in table_def.get("images", []):
        field_key = image_def.get("field")
        cell_ref = image_def.get("cell")
        label = image_def.get("label", field_key)
        if not field_key or not cell_ref:
            continue
        for sku_idx, (item, name) in enumerate(zip(items, item_names)):
            fields = item.get("fields", {}) or {}
            raw = _get_field(fields, field_key)
            clean_url = _extract_clean_download_url(raw)
            if clean_url and clean_url.startswith("http"):
                new_cell = _shift_cell_ref(cell_ref, col_shift, sku_idx)
                new_images.append({
                    "field": field_key,
                    "cell": new_cell,
                    "url": clean_url,
                    "uuid": _extract_image_uuid(raw),
                    "label": f"{name}-{label}",
                    "work_item_id": str(item.get("id", "")),
                })

    # Transform row_heights
    new_row_heights = {}
    for row_num_str, height in (table_def.get("row_heights") or {}).items():
        ri = int(row_num_str) - 1  # 0-based
        if ri >= image_start:
            # Shift note rows down by n-1
            new_ri = ri + n - (image_end - image_start)
            new_row_heights[str(new_ri + 1)] = height
        else:
            new_row_heights[row_num_str] = height
    # Add image rows heights
    orig_img_height = (table_def.get("row_heights") or {}).get(str(orig_image_row_1based), 165)
    for sku_idx in range(n):
        new_row_heights[str(orig_image_row_1based + sku_idx)] = orig_img_height

    # Transform merges
    new_merges = []
    row_shift = n - (image_end - image_start)
    for merge_str in table_def.get("merges", []):
        m = re.match(r'^([A-Z]+)(\d+):([A-Z]+)(\d+)$', merge_str)
        if m:
            sc, sr, ec, er = m.groups()
            start_row, end_row = int(sr), int(er)
            # Merge is on image rows or note rows?
            if start_row >= orig_image_row_1based and end_row < orig_image_row_1based + (image_end - image_start):
                pass  # skip image-row merges; each SKU row stands alone
            else:
                ns = start_row + row_shift
                ne = end_row + row_shift
                new_merges.append(
                    f"{_index_to_col_letter(_col_letter_to_index(sc) + col_shift)}{ns}"
                    f":{_index_to_col_letter(_col_letter_to_index(ec) + col_shift)}{ne}"
                )
    # Also merge notes row if merge_last_row
    if table_def.get("merge_last_row") and new_rows:
        col_count = max(len(r) for r in new_rows)
        last_row = len(new_rows)
        new_merges.append(f"A{last_row}:{_index_to_col_letter(col_count)}{last_row}")

    # Build options
    options = {}
    if new_row_heights:
        options["row_heights"] = new_row_heights
    col_widths = table_def.get("column_widths")
    # Prepend SKU名称 column width
    orig_cols = len(original_rows[0]) if original_rows else 1
    if isinstance(col_widths, int):
        options["column_widths"] = [100] + [col_widths] * orig_cols
    elif isinstance(col_widths, list):
        options["column_widths"] = [100] + list(col_widths)
    else:
        options["column_widths"] = [100] + [120] * orig_cols
    if new_merges:
        options["merges"] = new_merges
    options["header_bold"] = True
    options["header_back_color"] = "#F2F3F5"
    options["align_center"] = True

    return new_rows, new_images, options


def transform_blocks_for_multi_sku(
    blocks: list[dict], items: list[dict],
    field_mapping: dict[str, str],
    all_meta_keys: set[str],
    item_names: list[str],
) -> list[dict]:
    """Transform template block_list for multi-SKU rendering.
    Returns transformed blocks with private keys _blocks, _rows, _image_specs, _table_options.
    """
    result: list[dict] = []
    for blk in blocks:
        btype = blk.get("type", "")
        tb = dict(blk)  # shallow copy

        if btype in ("h1", "h2", "text", "description", "divider", "empty", "callout"):
            tb["_blocks"] = [build_blocks_from_item(
                items[0] if items else {}, {"blocks": [blk]}, field_mapping)[0]]

        elif btype == "missing_field":
            tb["_blocks"] = [FeishuDocClient.missing_field_block(blk["label"])]

        elif btype == "field":
            fk = blk.get("key", "")
            if fk == "field_1b4e81":
                # 产品手册是通用文件，只取第一个 SKU，保留超链接
                tb["_blocks"] = build_blocks_from_item(
                    items[0], {"blocks": [blk]}, field_mapping)
            else:
                tb["_blocks"] = build_multi_sku_field_blocks(blk, items, item_names, field_mapping)

        elif btype in ("table", "sheet_table"):
            is_visual = blk.get("visual_table", False) or bool(blk.get("images"))
            if is_visual:
                rows, img_specs, opts = _transform_visual_table(
                    blk, items, field_mapping, all_meta_keys, item_names)
                tb["_rows"] = rows
                tb["_image_specs"] = img_specs
                tb["_table_options"] = opts
            else:
                # Check if price table: first row has "序号"
                is_price = False
                for cell in blk.get("rows", [[]])[0]:
                    if isinstance(cell, dict) and cell.get("value") == "序号":
                        is_price = True
                        break
                if is_price:
                    rows, img_specs, opts = _transform_price_table(
                        blk, items, all_meta_keys, item_names)
                else:
                    rows, img_specs, opts = _transform_data_table(
                        blk, items, all_meta_keys, item_names)
                tb["_rows"] = rows
                tb["_image_specs"] = img_specs
                tb["_table_options"] = opts

        elif btype == "quote_container":
            tb["content"] = blk["content"]

        result.append(tb)
    return result


def list_available_templates(templates_data: dict):
    templates = templates_data.get("templates", [])
    if not templates:
        print("没有可用的模板。")
        return
    template_revision = templates_data.get("template_revision", "未标记")
    field_mapping = templates_data.get("_comment_field_mapping", {})
    print(f"\n可用模板 ({len(templates)} 个):")
    print(f"模板内容修订: {template_revision}（模板名为稳定调用 ID）")
    print(f"{'模板名':<20} {'工作项类型':<15} {'说明':<30}")
    print("-" * 65)
    for t in templates:
        name = t.get("name", "?")
        wtype = t.get("work_item_type", "?")
        label = t.get("label", "")
        sections = t.get("sections", [])
        field_count = sum(len(s.get("fields", [])) for s in sections)
        if not sections and t.get("format") == "block_list":
            field_count = len(field_mapping)
        print(f"{name:<20} {wtype:<15} {label:<30} ({field_count} 个字段)")
    print()

    color_map = templates_data.get("color_map", {})
    print("字段映射表:")
    for eng, chn in sorted(field_mapping.items()):
        has_color = " ★" if eng in color_map else ""
        print(f"  {eng:<20} → {chn}{has_color}")


def cmd_list_views(config: dict, work_item_type: Optional[str]):
    """查询视图列表，列出工作项"""
    proj = get_proj_client(config)
    types_to_check = [work_item_type] if work_item_type else ["story", "issue", "version"]

    for wtype in types_to_check:
        print(f"\n=== 工作项类型: {wtype} ===")
        try:
            meta = proj.get_work_item_type_meta(wtype)
            meta_idx = build_meta_index(meta)
            print(f"  字段数: {len(meta_idx)}")
        except Exception as e:
            print(f"  ❌ 获取元数据失败: {e}")
            continue

        # 尝试查几条记录验证字段名
        for sid in [1, 2, 3]:
            try:
                items = proj.query_work_items(wtype, [sid])
                for item in items:
                    item_id = item.get("id", "?")
                    fields = item.get("fields", {}) or {}
                    name = fields.get("name", "(无名称)")
                    print(f"\n  ➜ #{item_id} {name}")
                    # 显示前 10 个字段
                    count = 0
                    for fk, fv in fields.items():
                        if count >= 10:
                            break
                        fname = meta_idx.get(fk, fk)
                        display = resolve_field_display(fv)
                        print(f"      {fk} ({fname}): {display[:60]}")
                        count += 1
            except Exception:
                pass  # 这个 ID 不存在，跳过

    print()


def main():
    parser = argparse.ArgumentParser(
        description="飞书项目工作项 → 飞书文档 生成工具")
    parser.add_argument("--template", "-t", help="模板名称")
    parser.add_argument("--work-item-type", "-w",
                        help="工作项类型 (story/issue/version)")
    parser.add_argument("--ids", "-i", help="工作项 ID，逗号分隔")
    parser.add_argument("--multi-sku", action="store_true",
                        help="多 SKU 模式：所有 SKU 合并到一篇文档，各章节对比陈列")
    parser.add_argument("--doc-id", default=None,
                        help="复用并覆盖写入已有飞书 docx 文档 ID（仅支持单个工作项）")
    parser.add_argument("--config", "-c", default=None, help="配置文件路径")
    parser.add_argument("--templates", "-tf", default=None, help="模板文件路径")
    parser.add_argument("--list-templates", action="store_true",
                        help="列出所有可用模板")
    parser.add_argument("--list-views", action="store_true",
                        help="列出视图中的工作项（发现可用 ID）")
    parser.add_argument("--meegle", action="store_true",
                        help="使用 meegle CLI 获取数据（替代飞书项目 API）")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    args = parser.parse_args()

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=level,
                        format="%(asctime)s [%(levelname)s] %(message)s")

    config_path = args.config or os.path.join(_SCRIPT_DIR, "config.json")
    templates_path = args.templates or os.path.join(_SCRIPT_DIR, "templates.json")

    try:
        templates_data = load_json(templates_path)
    except FileNotFoundError:
        logger.error("模板文件不存在: %s", templates_path)
        sys.exit(1)

    if args.list_templates:
        list_available_templates(templates_data)
        return

    try:
        config = load_config(config_path)
    except FileNotFoundError:
        logger.error("配置文件不存在: %s", config_path)
        sys.exit(1)

    if args.list_views:
        cmd_list_views(config, args.work_item_type)
        return

    if not args.template or not args.ids:
        logger.error("请指定模板 (--template) 和工作项 IDs (--ids)")
        sys.exit(1)

    templates = templates_data.get("templates", [])
    template = next((t for t in templates if t["name"] == args.template), None)
    if not template:
        logger.error("未找到模板 '%s'。可用: %s",
                      args.template, [t["name"] for t in templates])
        sys.exit(1)

    work_item_type = args.work_item_type or template.get("work_item_type", "")
    if not work_item_type:
        logger.error("未指定工作项类型 (--work-item-type)")
        sys.exit(1)

    try:
        ids = [int(x.strip()) for x in args.ids.split(",") if x.strip()]
    except ValueError:
        logger.error("工作项 ID 必须为数字，以逗号分隔")
        sys.exit(1)

    logger.info("使用模板: %s (%s)", args.template, template.get("label", ""))
    logger.info("工作项类型: %s, IDs: %s", work_item_type, ids)

    logger.info("正在初始化数据客户端...")
    if args.meegle:
        logger.info("使用 Meegle CLI 模式")
        proj_client = get_proj_client(config, use_meegle=True)
    else:
        try:
            proj_client = get_proj_client(config)
        except Exception:
            logger.info("FeishuProjectClient 不可用，尝试 Meegle CLI...")
            proj_client = get_proj_client(config, use_meegle=True)
    doc_client = get_doc_client(config)

    logger.info("正在获取字段元数据...")
    meta_list: list[dict] = []
    try:
        meta_list = proj_client.get_work_item_type_meta(work_item_type)
        logger.info("获取到 %d 个字段定义", len(meta_list))
    except Exception as e:
        logger.warning("获取字段元数据失败(将使用原始字段名): %s", e)

    meta_idx = build_meta_index(meta_list)

    logger.info("正在查询工作项详情...")
    try:
        items = proj_client.query_work_items(work_item_type, ids)
    except Exception as e:
        logger.error("查询工作项失败: %s", e)
        sys.exit(1)

    if not items:
        logger.warning("未找到任何工作项")
        sys.exit(0)
    if args.doc_id and len(items) != 1 and not args.multi_sku:
        logger.error("--doc-id 覆盖模式仅支持单个工作项")
        sys.exit(1)

    logger.info("获取到 %d 个工作项", len(items))

    # 构建字段映射: 先用 meta 的真实字段名，再用注释映射覆盖
    field_mapping: dict[str, str] = meta_idx.copy()
    comment_mapping = templates_data.get("_comment_field_mapping", {})
    field_mapping.update(comment_mapping)

    # 只保留模板涉及的字段
    template_fields = set()
    for s in template.get("sections", []):
        for fk in s.get("fields", []):
            if isinstance(fk, list):
                template_fields.add(fk[0])
            else:
                template_fields.add(fk)
    # 对于 block_list 模板，也收集 block 中的 field key 用于映射
    if template.get("format") == "block_list":
        for blk in template.get("blocks", []):
            if blk.get("type") == "field" and "key" in blk:
                template_fields.add(blk["key"])
    field_mapping = {k: v for k, v in field_mapping.items()
                     if k in template_fields}

    color_map: dict[str, int] = templates_data.get("color_map", {})
    defaults = config.get("defaults", {})
    folder_token = defaults.get("folder_token", "") or None
    title_template = (template.get("doc_title_template")
                      or defaults.get("doc_title_template")
                      or "{work_item_type} #{id} {title}")
    project_key_for_img = config.get("project_key", "")
    if not project_key_for_img:
        pc = config.get("feishu_project", {})
        project_key_for_img = pc.get("project_key", "")
    template_image_fields = collect_template_image_fields(template)

    # 检查是否为新版 block_list 格式
    is_block_format = template.get("format") == "block_list"

    docs = []

    if args.multi_sku:
        # ── Multi-SKU 模式：一篇文档对比所有 SKU ──────────────
        item_names = [build_item_name(it) for it in items]
        # 以品牌名称作为标题；缺少品牌时使用中性标题
        first_fields = items[0].get("fields", {}) or {}
        brand = resolve_field_display(first_fields.get("field_16b2a6", "")) or ""
        brand_part = brand.strip() if brand.strip() else "多SKU"
        doc_title = "%s - 报店资料" % brand_part
        logger.info("多 SKU 模式，文档标题: %s", doc_title)

        if args.doc_id:
            doc_id = args.doc_id
            logger.info("复用已有文档并覆盖内容: %s", doc_id)
            doc_client.clear_document(doc_id)
        else:
            doc_id = doc_client.create_document(doc_title, folder_token)

        if is_block_format:
            all_meta_keys = set(meta_idx.keys())
            transformed = transform_blocks_for_multi_sku(
                template.get("blocks", []), items, field_mapping,
                all_meta_keys, item_names)
            batch: list[dict] = []
            for blk in transformed:
                btype = blk.get("type", "")
                if btype in ("table", "sheet_table"):
                    if batch:
                        doc_client.add_blocks(doc_id, doc_id, batch)
                        batch = []
                    table_rows = blk.get("_rows", [])
                    if table_rows:
                        image_specs = blk.get("_image_specs", [])
                        table_options = blk.get("_table_options", {})
                        doc_client.insert_sheet_table(
                            doc_id, doc_id, table_rows,
                            table_options=table_options,
                            image_specs=image_specs,
                            project_key=project_key_for_img,
                            work_item_id=str(items[0].get("id", "")),
                            work_item_type=work_item_type,
                        )
                elif btype == "quote_container":
                    if batch:
                        doc_client.add_blocks(doc_id, doc_id, batch)
                        batch = []
                    doc_client.insert_quote_with_text(doc_id, doc_id, blk["content"])
                else:
                    built = blk.get("_blocks", [])
                    batch.extend(built)
            if batch:
                doc_client.add_blocks(doc_id, doc_id, batch)

        doc_url = f"https://bytedance.feishu.cn/docx/{doc_id}"
        logger.info("文档生成完成: %s", doc_url)

        # 嵌入所有 SKU 的 unmapped 图片
        import shutil
        has_meegle = (
            shutil.which("meegle")
            or os.path.exists(os.path.expandvars(
                r"%USERPROFILE%\.codex\skills\meegle\bin\meegle.exe"))
            or os.path.exists("/home/gaojia/.claude/skills/meegle/meegle-cli")
        )
        if has_meegle and template.get("append_unmapped_images", False):
            embed_count = 0
            for item in items:
                fields = item.get("fields", {}) or {}
                item_id = item.get("id", "")
                for fk in fields:
                    if fk in template_image_fields:
                        continue
                    raw = fields[fk]
                    clean_url = _extract_clean_download_url(raw)
                    if clean_url and clean_url.startswith("http"):
                        label = field_mapping.get(fk, fk)
                        logger.info("正在嵌入图片字段 '%s' (SKU #%s)...", label, item_id)
                        _embed_image_field(
                            doc_client, doc_id,
                            project_key_for_img, item_id,
                            label, clean_url)
                        embed_count += 1
            if embed_count > 0:
                logger.info("本文档共嵌入 %d 张图片", embed_count)

        docs.append(("multi_sku", doc_url))

    else:
        # ── 单 SKU 模式：每个工作项生成独立文档 ──────────────
        for item in items:
            try:
                fields = item.get("fields", {}) or {}
                item_id = item.get("id", "")
                item_title = (fields.get("name") or item.get("name")
                              or fields.get("title") or item.get("title", "") or "无标题")

                doc_title = title_template.format(
                    work_item_type=work_item_type,
                    id=item_id,
                    title=item_title,
                    item_name=item_title,
                )

                if args.doc_id:
                    doc_id = args.doc_id
                    logger.info("复用已有文档并覆盖内容: %s", doc_id)
                    doc_client.clear_document(doc_id)
                else:
                    doc_id = doc_client.create_document(doc_title, folder_token)

                if is_block_format:
                    # 新版：逐块处理，表格插入到正确位置
                    # 构建有效字段 key 集合（来自 meta）
                    all_meta_keys = set(meta_idx.keys())
                    block_list = template.get("blocks", [])
                    batch: list[dict] = []
                    for idx, blk in enumerate(block_list):
                        btype = blk.get("type", "")
                        if btype in ("table", "sheet_table"):
                            # 先刷入当前批次
                            if batch:
                                doc_client.add_blocks(doc_id, doc_id, batch)
                                batch = []
                            # 再插入表格
                            table_rows = build_sheet_table_rows(
                                blk, fields, field_mapping, all_meta_keys)
                            if table_rows:
                                image_specs = build_sheet_table_image_specs(blk, fields)
                                table_options = build_sheet_table_options(blk, table_rows)
                                doc_client.insert_sheet_table(
                                    doc_id, doc_id, table_rows,
                                    table_options=table_options,
                                    image_specs=image_specs,
                                    project_key=project_key_for_img,
                                    work_item_id=str(item_id),
                                    work_item_type=work_item_type,
                                )
                        elif btype == "quote_container":
                            # 需要两步 API 交互：先创建容器，再添加子 block
                            if batch:
                                doc_client.add_blocks(doc_id, doc_id, batch)
                                batch = []
                            doc_client.insert_quote_with_text(doc_id, doc_id, blk["content"])
                        else:
                            built = build_blocks_from_item(
                                item, {"blocks": [blk]}, field_mapping)
                            batch.extend(built)
                    # 刷入最后一批
                    if batch:
                        doc_client.add_blocks(doc_id, doc_id, batch)
                else:
                    # 旧版兼容
                    blocks = build_blocks_from_sections(
                        item, template, field_mapping, color_map)
                    doc_client.add_blocks(doc_id, doc_id, blocks)

                doc_url = f"https://bytedance.feishu.cn/docx/{doc_id}"
                logger.info("文档生成完成: %s", doc_url)

                # 图片嵌入：扫描所有字段中的图片 URL 并嵌入到文档末尾
                import shutil
                has_meegle = (
                    shutil.which("meegle")
                    or os.path.exists(os.path.expandvars(
                        r"%USERPROFILE%\.codex\skills\meegle\bin\meegle.exe"))
                    or os.path.exists("/home/gaojia/.claude/skills/meegle/meegle-cli")
                )
                if has_meegle and template.get("append_unmapped_images", False):
                    embed_count = 0
                    for fk in fields:
                        if fk in template_image_fields:
                            continue
                        raw = fields[fk]
                        clean_url = _extract_clean_download_url(raw)
                        if clean_url and clean_url.startswith("http"):
                            label = field_mapping.get(fk, fk)
                            logger.info("正在嵌入图片字段 '%s' ...", label)
                            _embed_image_field(
                                doc_client, doc_id,
                                project_key_for_img, item_id,
                                label, clean_url)
                            embed_count += 1
                    if embed_count > 0:
                        logger.info("本文档共嵌入 %d 张图片", embed_count)
                docs.append((item_id, doc_url))
            except Exception as e:
                logger.error("生成文档失败 (item %s): %s", item.get("id"), e)

    print("\n" + "=" * 60)
    print("文档生成完成!")
    print("=" * 60)
    for item_id, url in docs:
        print(f"  #{item_id} → {url}")
    print(f"\n共生成 {len(docs)} 篇文档")


if __name__ == "__main__":
    main()
