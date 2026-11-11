#!/usr/bin/env bash
# 从仓库根 version.env 读版本号 —— 产物文件名里那一段 `v<版本>` 的唯一来源。
#
# 用法（在被调用脚本里）：
#   . "$(dirname "${BASH_SOURCE[0]}")/version.sh"
#   VERSION="$(sp_version)" || exit 1
#
# 只认 `APP_VERSION=x.y.z` 这一行（也接受 `:` 分隔与引号），去掉 CRLF 与空白；
# 读不到就返回非 0，调用方应直接报错退出，别用空版本号去拼文件名。
sp_version() {
    local here file line
    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    file="$here/../../version.env"
    line="$(sed -n 's/^[[:space:]]*APP_VERSION[[:space:]]*[=:][[:space:]]*//p' "$file" 2>/dev/null | head -1)"
    line="${line%$'\r'}"
    line="${line%\"}"; line="${line#\"}"
    line="${line%\'}"; line="${line#\'}"
    line="${line//[[:space:]]/}"
    [ -n "$line" ] || return 1
    printf '%s' "$line"
}
