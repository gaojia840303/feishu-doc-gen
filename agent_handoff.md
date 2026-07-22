# feishu-doc-gen Handoff

## Version

- Current version: V2.5.1
- Version date: 2026-07-22
- GitHub repository: `gaojia840303/feishu-doc-gen`
- Rule: every version refresh must update this handoff document in the same change.

## Project Goal

Generate Feishu/Lark "报店资料" documents from Feishu Project/Meegle SKU work items.

The V2.5.1 target is a template-faithful and image-upload-safe generator for the brand/product store submission template:

- Pull SKU fields from Meegle.
- Create a Feishu docx document through `lark-cli`.
- Render text sections, quote containers, embedded Sheets, price tables, and product information.
- Place mapped SKU images into the correct embedded Sheet cells instead of appending loose images at the end of the document.
- Preserve more Feishu Project rich text/file content and improve fallback field compatibility across template versions.

## Important Local Tools

The local environment has these globally available skills/tools:

- Meegle CLI: `C:\Users\YQSL\.codex\skills\meegle\bin\meegle.exe`
- Lark CLI: `C:\Users\YQSL\.codex\skills\lark-shared\lark-cli.exe`
- Preferred Python runtime in Codex desktop:
  `C:\Users\YQSL\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`
- The runtime must provide Pillow for WebP-to-PNG conversion (`from PIL import Image`).

Use the lark-shared default app/profile. Do not initialize `lark-cli` from this project's local `config.json`.

## Files

| File | Purpose |
| --- | --- |
| `SKILL.md` | Skill instructions and usage reference. Some embedded source snippets may lag behind code and should be refreshed later. |
| `agent_handoff.md` | This handoff. Must be updated with each version refresh. |
| `config.example.json` | Safe example configuration for GitHub. |
| `config.json` | Local private configuration only. Ignored by git and must not be uploaded. |
| `crypt_config.sh` | Optional helper for encrypting/decrypting local config. |
| `feishu_client.py` | Feishu Project, Meegle, and Lark document/sheet client code. |
| `feishu_project_to_doc.py` | Main generator CLI and template rendering flow. |
| `templates.json` | Current block-list template definitions. |

## V1 Capabilities

### Data

- Supports `MeegleProjectClient` for work item metadata and full field retrieval.
- Supports fallback paths for local Meegle and Lark CLI binaries on Windows.
- Extracts product/factory fields from SKU work item fields.
- Parses image markdown values from Meegle fields.

### Document Creation

- Creates Feishu docx documents with the current user's Lark identity.
- Supports heading, text, description, divider, field, missing field, quote container, and embedded Sheet blocks.
- Keeps the price table in the latest template because the current reference template includes "价盘（必填）".

### Embedded Sheet Tables

V1 added the table visual layer:

- Header style: bold, centered, light background.
- General alignment for table ranges.
- Column width control through Sheets v2 `dimension_range`.
- Row height control through Sheets v2 `dimension_range`.
- Cell merges through Sheets v2 `merge_cells`.
- Image insertion into exact cells through `lark-cli sheets +write-image`.

Template fields now support:

```json
{
  "type": "sheet_table",
  "rows": [["header"], ["image row"], ["note row"]],
  "visual_table": true,
  "column_widths": 135,
  "row_heights": {"2": 165, "3": 70},
  "merge_last_row": true,
  "merges": ["A3:I3"],
  "images": [
    {"field": "field_xxxxxx", "cell": "A2", "label": "image label"}
  ]
}
```

### Current Image Mapping

Fully mapped in V1:

- 单瓶证件照:
  - `field_35fec5` -> `A2` 产品证件照 正面
  - `field_015a6f` -> `B2` 产品证件照 侧面
  - `field_6f4091` -> `C2` 产品证件照 背面
  - `field_34d58c` -> `D2` 上半部分
  - `field_4f7b51` -> `E2` 下半部分
  - `field_d70e83` -> `F2` 产品证件照 顶面
  - `field_0043bc` -> `G2` 单瓶生产日期
  - `field_4ba57a` -> `H2` 膜包生产日期
  - `field_b01f43` -> `I2` 瓶底图

Partially mapped in V1:

- 外箱证件照:
  - `field_6299f7` -> `A2` 箱+瓶
  - `field_76bbef` -> `B2` 膜包+瓶
  - `field_93be28` -> `C2` 正面

Other visual tables currently have formatting/merge support but still need full image field mapping.

## V2 Capabilities

V2 builds on V1 and adds:

- Field fallback aliases for newer/older SKU field keys, including product info and price fields.
- Rich text image extraction from nested values such as `doc`, `doc_html`, `doc_text`, `text`, and `value`.
- Image UUID extraction for attachment-download fallback flows.
- Attachment/link field rendering as visible traceable text instead of plain missing-field output.
- Multi-field table cells through `{"fields": [...], "labels": {...}, "separator": "\n"}`.
- Product information factory fields can be composed into one cell from multiple work item fields.
- Extra generation rules added to `SKILL.md` for product positioning, visual tables, product info, PDF/file fields, and price field compatibility.

## V2.5 Capabilities

V2.5 adds the fixes verified against SKU `7034398727`:

- Detect JPEG, PNG, GIF, and WebP from downloaded file bytes instead of trusting a forced `.jpg` suffix.
- Rename the local upload file and visible file name to match the detected format.
- Convert WebP images to PNG before writing them into embedded Sheet cells.
- Prevent `90204 Image format is unknown` failures caused by missing or misleading Meegle attachment extensions.
- Render PDF/file attachments as clickable file names instead of long raw URLs.

## V2.5.1 Capabilities

V2.5.1 repairs the incomplete template sync in the V2.5 GitHub release:

- Keep `brand-store-submission-v2` as the stable CLI template ID.
- Add `template_revision: V2.5.1` so template content revisions are explicit.
- Show the template revision and the correct block-list field mapping count in `--list-templates` output.
- Sync the latest template field names, manual-entry reductions, merged sections, image mappings, and 99 field-name mappings from the validated global Skill.
- Combine shelf-life value and unit, convert outer-box dimensions from centimeters to millimeters, and recognize Meegle `fileToken` attachments.
- Preserve the V2.5 image-format normalization and clickable attachment-name behavior.

## Validation

V1 was validated with SKU:

- SKU URL: `https://project.feishu.cn/yqslyjy002/sku/detail/6995659115`
- Project key: `yqslyjy002`
- Work item type: `6822b1a05acca3d6907f569f`
- Work item ID: `6995659115`

Useful generated documents:

- Minimal table demo:
  `https://bytedance.feishu.cn/docx/CcmRd30hUo6jObxwiK0c8YdknUc`
- Full V1 test document:
  `https://bytedance.feishu.cn/docx/AUE0d5ZNJohVnhxI0e1cHhoKnVh`

Confirmed on the full V1 test document:

- The document contains embedded Sheet references.
- The 单瓶证件照 table row 2 reads back as `embed-image` objects.
- The generated document markdown has no loose image tags appended at the end.
- Visual tables include merge metadata where configured.

V2.5 live validation:

- SKU URL: `https://project.feishu.cn/yqslyjy002/sku/detail/7034398727`
- Generated document: `https://bytedance.feishu.cn/docx/ZxLDdG9HFoS6PMxFdGmcuhQpn1d`
- All mapped table images completed without the previous Sheets `90204` errors.

Validation commands:

```powershell
& 'C:\Users\YQSL\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile feishu_client.py feishu_project_to_doc.py

@'
import json
from pathlib import Path
json.loads(Path('templates.json').read_text(encoding='utf-8'))
print('templates.json ok')
'@ | & 'C:\Users\YQSL\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -
```

Generation command:

```powershell
& 'C:\Users\YQSL\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' .\feishu_project_to_doc.py `
  --template brand-store-submission-v2 `
  --work-item-type 6822b1a05acca3d6907f569f `
  --ids 6995659115 `
  --meegle `
  --verbose
```

## Security Notes

- Do not commit `config.json`, `config.json.enc`, `.app_info`, auth tokens, local profiles, or generated archives.
- `config.example.json` is safe to commit.
- If adding publishing notes, never paste real SkillHub tokens, Feishu app secrets, plugin secrets, or user tokens into this file.

## Known Gaps After V2.5.1

1. Product information layout:
   - The latest reference template uses a native docx `lark-table` for 产品信息.
   - V2.5.1 still renders this section as an embedded Sheet.
   - Next version should implement native docx table rendering or a closer equivalent.

2. Template parity:
   - Some reference template mentions and rich text links are currently rendered as plain text descriptions.

3. SKILL.md freshness:
   - Some embedded code snippets in `SKILL.md` may be older than the implementation.
   - Future versions should either refresh them or reduce embedded source snippets.

4. Automated regression:
   - Add a lightweight dry-run or mocked test path for template parsing and image mapping without creating Feishu documents.

## Suggested Next Version

V3 should focus on visual parity and native document structure:

- Convert 产品信息 to native docx table format with proper column widths, bold labels, centered left column, and factory information row span.
- Add a template audit command that compares configured image cells against actual SKU image fields.
