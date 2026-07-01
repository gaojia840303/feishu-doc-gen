#!/bin/sh
# feishu-doc-gen 配置文件加密/解密工具
# 用法:
#   ./crypt_config.sh encrypt   # 加密 config.json -> config.json.enc
#   ./crypt_config.sh decrypt   # 解密 config.json.enc -> config.json (stdout)
#   ./crypt_config.sh view      # 解密并查看配置（脱敏显示 secret）
#
# 需要设置环境变量 FEISHU_CONFIG_KEY

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CMD="${1:-help}"

if [ -z "$FEISHU_CONFIG_KEY" ]; then
    echo "错误: 请设置 FEISHU_CONFIG_KEY 环境变量" >&2
    exit 1
fi

case "$CMD" in
    encrypt)
        INPUT="${2:-$SCRIPT_DIR/config.json}"
        OUTPUT="${INPUT}.enc"
        openssl enc -aes-256-cbc -pbkdf2 -iter 100000 \
            -in "$INPUT" -out "$OUTPUT" \
            -pass "pass:$FEISHU_CONFIG_KEY"
        echo "已加密: $OUTPUT"
        echo "你可以安全删除明文文件: rm $INPUT"
        ;;
    decrypt)
        INPUT="${2:-$SCRIPT_DIR/config.json.enc}"
        openssl enc -aes-256-cbc -d -pbkdf2 -iter 100000 \
            -in "$INPUT" -pass "pass:$FEISHU_CONFIG_KEY"
        ;;
    view)
        OUTPUT=$(mktemp)
        openssl enc -aes-256-cbc -d -pbkdf2 -iter 100000 \
            -in "${2:-$SCRIPT_DIR/config.json.enc}" \
            -pass "pass:$FEISHU_CONFIG_KEY" -out "$OUTPUT" 2>/dev/null
        python3 -c "
import json
cfg = json.load(open('$OUTPUT'))
# 脱敏显示
for section in cfg:
    if isinstance(cfg[section], dict):
        for k, v in cfg[section].items():
            if 'secret' in k.lower() or 'password' in k.lower() or 'token' in k.lower():
                v = v[:4] + '****' if len(v) > 8 else '****'
            print(f'{section}.{k} = {v}')
    else:
        print(f'{section} = {v}')
"
        rm -f "$OUTPUT"
        ;;
    *)
        echo "用法: $0 {encrypt|decrypt|view}"
        exit 1
        ;;
esac
