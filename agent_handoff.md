# feishu-doc-gen Handoff

## Version

- Current version: V2.5.3
- Version date: 2026-07-23
- GitHub repository: `gaojia840303/feishu-doc-gen`
- Rule: every version refresh must update this handoff document in the same change.

## Project Goal

Generate Feishu/Lark "报店资料" documents from Feishu Project/Meegle SKU work items.

The V2.5.3 target is a template-faithful, image-upload-safe, and explicitly documented generator for the brand/product store submission template:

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

V2.5.1 repaired the incomplete template sync in the V2.5 GitHub release:

- Kept `brand-store-submission-v2` as the stable CLI template ID.
- Added an independent `template_revision` for template-content tracking.
- Synced the validated 78-block template and 99 field mappings.
- Added shelf-life value/unit composition, centimeter-to-millimeter outer-box
  dimensions, and Meegle `fileToken` attachment recognition.
- Preserved V2.5 image-format normalization and clickable attachment names.

## V2.5.2 Capabilities

V2.5.2 adds **multi-SKU document generation** — the main feature of this release:

### Multi-SKU Mode (`--multi-sku`)

Generate a single comparison document from multiple SKU work items instead of separate documents per SKU:

- **CLI flag**: `--multi-sku` activates the multi-SKU rendering pipeline.
- **Title**: Uses brand name (field_16b2a6) in "品牌名称 - 报店资料" format.
- **Field blocks**: Each `field` block expands to a label + N text blocks (one per SKU), prefixed with SKU name.
- **Data tables** (产品定位, 产品信息): Field column + N SKU value columns with dynamically calculated column widths (`_calc_col_widths()` based on CJK character count, range 80-400px).
- **Visual tables** (产品视觉): Prepends "SKU名称" column, creates N image rows (one per SKU), shifts all image cell references accordingly.
- **Price tables** (价盘): Header row preserved + N data rows (one per SKU), sequence numbers incremented.
- **Structural blocks** (h1, h2, text, description, divider, empty, quote_container): Shared once across all SKUs.
- **Shared field** (产品手册, field_1b4e81): Rendered once as shared clickable links, not duplicated per SKU.
- **`--doc-id`**: Supported in multi-SKU mode for overwriting existing documents.
- **Per-spec image download**: `_write_sheet_images()` supports `work_item_id` per image spec for correct attachment download per SKU.
- **Column width calculation**: `_calc_col_widths(rows, min_w=80, max_w=400)` computes pixel widths based on content (CJK chars × 14px + 30 padding).

### Transformed Code in V2.5.2

| Function | Purpose |
|---|---|
| `build_multi_sku_field_blocks()` | Build per-SKU field text blocks |
| `_transform_data_table()` | Expand data tables to N SKU columns with dynamic widths |
| `_transform_visual_table()` | Add SKU column + N image rows, shift cell refs |
| `_transform_price_table()` | Header + N data rows |
| `_calc_col_widths()` | Dynamic column width calculation |
| `_shift_cell_ref()` | Shift cell references by column/row delta |
| `_col_letter_to_index()` / `_index_to_col_letter()` | Column letter <-> index conversion |
| `build_item_name()` | Extract SKU display name |

### Other Changes in V2.5.2

- Retains the existing `plugin_secret` constructor keyword for caller compatibility.
- Uses the neutral `多SKU` title prefix when no brand is supplied.
- **`clear_document()`**: Uses the installed lark-cli interface (`docs +update --mode overwrite --markdown " "`).
- **`linked_text_block()`**: Renamed from `link_block()`, supports prefix text before clickable link.
- **`templates.json`**: Added `template_revision: "V2.5.2"` field.
- Preserves V2.5 image-format normalization (JPEG/PNG/GIF/WebP detection, WebP→PNG conversion) and clickable attachment-name behavior.

## V2.5.3 Security Clarification

V2.5.3 is a security-hardening and manifest-clarification release. It does not
change `templates.json`; the independent template content revision remains
`V2.5.2`.

- Restricts image normalization to files inside the current generation task's
  temporary directory.
- Decodes WebP from in-memory bytes instead of passing a filesystem path to
  Pillow.
- Declares required Feishu/Meegle network access in `SKILL.md`.
- Documents the exact environment variables read by the skill:
  `MEEGLE_HOST`, `MEEGLE_USER_ACCESS_TOKEN`, and
  `MEEGLE_ACCESS_TOKEN_HEADER`.
- Declares the skill license as `Proprietary`.
- Keeps all single-SKU, multi-SKU, image upload, and document overwrite
  behavior unchanged.

## Validation

V2.5.3 release validation:

- Official `skills-ref validate` passes when the release files are placed in a
  standard `feishu-doc-gen` directory.
- The bundled Codex `quick_validate.py` used on 2026-07-23 does not yet accept
  the standard top-level `compatibility` field; keep the field because
  SkillHub/Cisco uses it to recognize declared network access.
- Image-path boundary rejection and in-memory WebP-to-PNG conversion pass.
- Multi-SKU table/image transformation, plugin initialization, and lark-cli
  overwrite arguments pass offline regression tests.
- `templates.json` remains revision `V2.5.2` with 78 blocks and 99 mappings.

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
- Network access is required only for configured Feishu/Meegle services and attachment downloads used by document generation.
- The code reads only the three explicitly documented Meegle environment variables and does not enumerate the process environment.
- Sheet image normalization rejects paths outside the task-specific temporary directory.

## Known Gaps After V2.5.3

1. Product information layout:
   - The latest reference template uses a native docx `lark-table` for 产品信息.
   - V2.5.3 still renders this section as an embedded Sheet.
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
