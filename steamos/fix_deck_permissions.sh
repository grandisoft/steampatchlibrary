#!/usr/bin/env bash
# 诊断 / 修复 SteamPatchLibrary 在 SteamOS / Linux 上的 [Errno 13] Permission denied
#
# 背景：
#   * 程序把 config/、downloads/、cache/、backups/、settings.json 写在「数据目录」里。
#   * AppImage 的 squashfs 挂载点是只读的，AppRun 会把数据目录指到
#     ${XDG_DATA_HOME:-$HOME/.local/share}/SteamPatchLibrary；tar.gz 目录版则直接写在
#     解压目录里。两者一旦属主不是当前用户（常见于曾用 sudo 启动、或 root 解压），
#     写 settings.json / 建缓存目录就会抛 [Errno 13]。
#   * 从 Windows 拷贝过来的 AppImage 会丢可执行位，直接运行会报 Permission denied。
#   * SD 卡若以 root 身份挂载，游戏库会出现在 /run/media/root/SteamLibrary：
#     启动扫描游戏库时 os.stat() 抛 EACCES，安装补丁时复制文件也会 [Errno 13]。
#     本脚本会逐个列出外置游戏库并检查「能否列目录 + 能否写入」。
#   * CI 用 Python 3.11：pathlib.py:1013 是 Path.stat() 里的 os.stat()。
#     mkdir(exist_ok=True) / exists() / is_dir() 内部都要走它，而 3.11 的
#     _ignore_error 不忽略 EACCES，所以「能看见目录但没执行位」同样会崩。
#     本脚本因此除了写入探针，还检查 stat 与上级目录链的执行位。
#
# 用法：
#   bash fix_deck_permissions.sh                                  # 只诊断，不改任何文件
#   bash fix_deck_permissions.sh --apply                          # 修复用户数据目录权限
#   bash fix_deck_permissions.sh --dir ~/SteamPatchLibrary --apply   # 顺带修 tar.gz 解压目录
#   bash fix_deck_permissions.sh --appimage ~/Downloads/SteamPatchLibrary*.AppImage --apply
#   bash fix_deck_permissions.sh --game-dir ~/.local/share/Steam/steamapps/common/游戏名  # 只诊断安装目标
#   bash fix_deck_permissions.sh --game-dir /run/media/root/SteamLibrary               # 诊断 root 挂载的 SD 卡库
#   （不加参数时也会自动列出 /run/media、/media、/mnt 下的全部游戏库）
#
# 安全约定：只碰 SteamPatchLibrary 自己的数据目录 / 指定的 --dir / 指定的 AppImage；
# 不递归删除、不动系统目录、不自动提权。属主是 root 时会打印需要手动执行的 sudo 命令。
set -euo pipefail

APPLY=0
APP_DIR=""
APP_IMAGE=""
GAME_DIR=""

usage() {
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        --apply)   APPLY=1; shift ;;
        --dir)     APP_DIR="${2:-}"; shift 2 ;;
        --appimage) APP_IMAGE="${2:-}"; shift 2 ;;
        --game-dir) GAME_DIR="${2:-}"; shift 2 ;;
        -h|--help) usage ;;
        *) echo "未知参数：$1" >&2; exit 2 ;;
    esac
done

if [ -n "$APP_DIR" ] && [ ! -d "$APP_DIR" ]; then
    echo "--dir 指向的目录不存在：$APP_DIR" >&2
    exit 2
fi
if [ -n "$GAME_DIR" ] && [ ! -d "$GAME_DIR" ]; then
    echo "--game-dir 指向的目录不存在：$GAME_DIR" >&2
    exit 2
fi

DATA_DIR="${STEAMPATCH_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/SteamPatchLibrary}"
# 某些容器 / 精简环境里组名解析不出来（id -gn 会失败），退回数字 GID；
# tr 去掉可能混进来的换行/回车，避免把提示文字撑成多行
USER_NAME="$(id -un 2>/dev/null)" || USER_NAME="$(whoami)"
GROUP_NAME="$(id -gn 2>/dev/null)" || GROUP_NAME="$(id -g)"
USER_NAME="$(printf '%s' "$USER_NAME" | tr -d '\r\n')"
GROUP_NAME="$(printf '%s' "$GROUP_NAME" | tr -d '\r\n')"
ME="$USER_NAME:$GROUP_NAME"
ISSUES=0
FIXES=0

say() { printf '%s\n' "$*"; }
note_issue() { ISSUES=$((ISSUES + 1)); say "  [问题] $*"; }
note_fix()   { FIXES=$((FIXES + 1));  say "  [已修] $*"; }

# 用真实写入探针判断可写性（test -w 在只读挂载 / ACL 下会误报）
probe_writable() {
    local d="$1" probe
    [ -d "$d" ] || return 1
    probe="$(mktemp "$d/.spl_perm_probe.XXXXXX" 2>/dev/null)" || return 1
    # 某些环境（Git Bash + 实时防护）删临时文件会卡住；给个上限，
    # 探针文件的清理结果不影响「能不能写」这个判断
    if command -v timeout >/dev/null 2>&1; then
        timeout 3 rm -f "$probe" 2>/dev/null || true
    else
        rm -f "$probe" 2>/dev/null || true
    fi
    return 0
}

owner_uid() {
    stat -c '%u' "$1" 2>/dev/null || stat -f '%u' "$1" 2>/dev/null || echo ''
}

owner_mode() {
    local p="$1"
    if stat -c '%U:%G %a' "$p" 2>/dev/null; then
        return
    fi
    stat -f '%Su:%Sg %Lp' "$p" 2>/dev/null || echo '? ?'
}

report_dir() {
    local d="$1" label="$2" allow_fix="${3:-1}"
    say ""
    say "== $label =="
    say "  路径：$d"
    if [ ! -e "$d" ]; then
        say "  状态：不存在（首次启动会自动创建，可先跳过）"
        return
    fi
    local om mode ouid
    om="$(owner_mode "$d")"
    mode="${om##* }"
    ouid="$(owner_uid "$d")"
    say "  属主/权限：$om"
    if probe_writable "$d"; then
        say "  写入探针：通过"
    else
        note_issue "目录不可写 —— 程序在这里建目录/写文件就会抛 [Errno 13]"
    fi
    # Python 3.11 的 Path.stat()（pathlib.py:1013）对 EACCES 不吞异常；
    # 上级目录缺 x 位时，即使目标目录本身可写，exists()/is_dir() 也会崩
    if ! stat "$d" >/dev/null 2>&1; then
        note_issue "stat 失败 —— 上级目录可能缺执行位，Path.stat() 会抛 [Errno 13]"
    fi
    local parent hops=0 next
    parent="$(dirname "$d")"
    # 加层数上限：某些环境（WSL / Git Bash 的盘符路径）dirname "/" 会返回自身
    while [ "$parent" != "/" ] && [ "$parent" != "." ] && [ "$hops" -lt 12 ]; do
        if [ -d "$parent" ] && [ ! -x "$parent" ]; then
            note_issue "上级目录 $parent 缺执行位(x) —— 需要 chmod u+x \"$parent\""
            break
        fi
        next="$(dirname "$parent")"
        [ "$next" = "$parent" ] && break
        parent="$next"
        hops=$((hops + 1))
    done
    # 按 uid 比较，别按名字（组名解析失败会误报）
    if [ -n "$ouid" ] && [ "$ouid" != "$(id -u)" ]; then
        note_issue "属主 uid=$ouid，当前用户 uid=$(id -u)（多半是曾用 sudo 启动或用 root 解压）"
        say "  需要手动执行：sudo chown -R \"$ME\" \"$d\""
    fi
    if [ "$allow_fix" -eq 1 ] && [ "$APPLY" -eq 1 ]; then
        # 只给当前用户补读写/执行位，不动 group/other，也不改系统目录
        if chmod -R u+rwX "$d" 2>/dev/null; then
            note_fix "已对 $d 执行 chmod -R u+rwX"
        else
            say "  chmod 失败，请按上面的 sudo chown 命令处理后重试"
        fi
    fi
}

say "==================== SteamPatchLibrary 权限诊断 ===================="
say "时间      ：$(date '+%Y-%m-%d %H:%M:%S')"
say "当前用户  ：$ME  (uid=$(id -u))"
say "HOME      ：$HOME"
say "XDG_DATA_HOME：${XDG_DATA_HOME:-(未设置)}"
say "运行模式  ：$([ "$APPLY" -eq 1 ] && echo '修复 (--apply)' || echo '仅诊断 (加 --apply 才会改文件)')"

# ---- 1. AppImage 数据目录 ------------------------------------------------
report_dir "$DATA_DIR" "AppImage 用户数据目录" 1

say ""
say "  关键子项："
for name in settings.json config cache downloads backups assets; do
    p="$DATA_DIR/$name"
    if [ -e "$p" ]; then
        om="$(owner_mode "$p")"
        printf '    %-16s %s\n' "$name" "$om"
        case "$name" in
            settings.json)
                if [ -f "$p" ] && ! probe_writable "$(dirname "$p")"; then
                    note_issue "settings.json 所在目录不可写（切换简繁会写这个文件）"
                fi
                ;;
        esac
    else
        printf '    %-16s %s\n' "$name" "(不存在)"
    fi
done

# ---- 2. tar.gz 目录版 ----------------------------------------------------
if [ -n "$APP_DIR" ]; then
    report_dir "$APP_DIR" "tar.gz 解压目录（--dir）" 1
    say ""
    say "  关键子项："
    for name in settings.json config cache downloads backups run.sh install-desktop.sh; do
        p="$APP_DIR/$name"
        if [ -e "$p" ]; then
            printf '    %-20s %s\n' "$name" "$(owner_mode "$p")"
        else
            printf '    %-20s %s\n' "$name" "(不存在)"
        fi
    done
    elf="$APP_DIR/SteamPatchLibrary"
    if [ -f "$elf" ]; then
        if [ -x "$elf" ]; then
            say "  主程序可执行位：有"
        else
            note_issue "主程序没有可执行位：$elf"
            if [ "$APPLY" -eq 1 ]; then chmod +x "$elf" && note_fix "已 chmod +x 主程序"; fi
        fi
    fi
else
    say ""
    say "== tar.gz 目录版 =="
    say "  未指定 --dir，跳过。若你用的是解压目录版，请加：--dir /实际/解压/路径"
fi

# ---- 3. AppImage 可执行位 ------------------------------------------------
say ""
say "== AppImage 可执行位 =="
if [ -z "$APP_IMAGE" ]; then
    # 当前目录 / ~/Downloads / ~/Applications 里找一份最新的
    for d in "." "$HOME/Downloads" "$HOME/Applications" "$HOME"; do
        [ -d "$d" ] || continue
        found="$(ls -1t "$d"/SteamPatchLibrary*.AppImage 2>/dev/null | head -1 || true)"
        if [ -n "$found" ]; then APP_IMAGE="$found"; break; fi
    done
fi
if [ -n "$APP_IMAGE" ] && [ -f "$APP_IMAGE" ]; then
    say "  文件：$APP_IMAGE"
    say "  属主/权限：$(owner_mode "$APP_IMAGE")"
    if [ -x "$APP_IMAGE" ]; then
        say "  可执行位：有"
    else
        note_issue "没有可执行位 —— 直接 ./xxx.AppImage 会报 Permission denied"
        if [ "$APPLY" -eq 1 ]; then
            chmod +x "$APP_IMAGE" && note_fix "已 chmod +x $APP_IMAGE"
        else
            say "  需执行：chmod +x \"$APP_IMAGE\""
        fi
    fi
    # exFAT / NTFS 上 chmod 无效，提示换 ext4 位置
    fs="$(df -T "$APP_IMAGE" 2>/dev/null | awk 'NR==2{print $2}')"
    if [ -n "$fs" ]; then say "  所在文件系统：$fs"; fi
    case "$fs" in
        exfat|vfat|ntfs|fuseblk)
            note_issue "文件系统 $fs 不保存 Unix 可执行位，chmod 可能无效；请把 AppImage 放到 /home/deck 下的 ext4 目录"
            ;;
    esac
else
    say "  未找到 AppImage（可用 --appimage /路径/xxx.AppImage 指定）"
fi

# ---- 4. 安装补丁的目标游戏目录（只读诊断，绝不修改）-----------------------
if [ -n "$GAME_DIR" ]; then
    say ""
    say "== 目标游戏目录（安装补丁时复制文件的落点）=="
    say "  路径：$GAME_DIR"
    say "  属主/权限：$(owner_mode "$GAME_DIR")"
    if probe_writable "$GAME_DIR"; then
        say "  写入探针：通过（安装补丁不应因权限失败）"
    else
        note_issue "游戏目录不可写 —— 安装补丁复制文件时会抛 [Errno 13]"
        say "  常见原因：SD 卡挂载为只读、游戏目录属 root、或位于只读分区。"
        say "  建议把游戏库移到 ext4 可写位置；本脚本不会改动游戏目录。"
    fi
    mount_line="$(awk -v p="$(cd "$GAME_DIR" && pwd -P)" \
        'index(p, $2)==1 {print $2, $4}' /proc/mounts 2>/dev/null | tail -1 || true)"
    [ -n "$mount_line" ] && say "  最近挂载点：$mount_line"
fi

# ---- 4b. 外置 / SD 卡游戏库（只读诊断，绝不修改）-------------------------
# /run/media/root/SteamLibrary 里的 "root" 就是挂载者用户名，不是 Steam 用户名。
# 这类库既会让启动期的 Path.stat() 抛 EACCES，也会让安装补丁时复制文件失败。
say ""
say "== 外置存储游戏库（/run/media、/media、/mnt）=="
found_ext_lib=0
for base in /run/media /media /mnt; do
    [ -d "$base" ] || continue
    for child in "$base"/*; do
        [ -d "$child" ] || continue
        for lib in "$child/SteamLibrary" "$child"; do
            [ -d "$lib" ] || continue
            found_ext_lib=1
            say "  $lib：$(owner_mode "$lib")"
            if ! ls "$lib" >/dev/null 2>&1; then
                note_issue "$lib 无法列出内容 —— 启动扫描游戏库时 Path.stat() 会抛 EACCES"
                say "    建议：sudo chown -R $ME \"$lib\" && chmod -R u+rwX \"$lib\""
            elif probe_writable "$lib"; then
                say "    写入探针：通过"
            else
                note_issue "$lib 不可写 —— 装在这个库里的游戏安装补丁会报 [Errno 13]"
                say "    建议：sudo chown -R $ME \"$lib\" && chmod -R u+rwX \"$lib\""
            fi
        done
    done
done
if [ "$found_ext_lib" -eq 0 ]; then
    say "  未发现外置游戏库（本项不适用）"
fi

# ---- 5. 系统环境 ---------------------------------------------------------
say ""
say "== 环境 =="
user_bin="$HOME/.local/bin"
say "  ~/.local/bin（后台下载 7zzs 会写这里）：$(if [ -e "$user_bin" ]; then owner_mode "$user_bin"; else echo '(不存在，会自动创建)'; fi)"
if [ -d "$user_bin" ] && ! probe_writable "$user_bin"; then
    note_issue "~/.local/bin 不可写，7-Zip 静态版自动安装会失败（不致命，但解压功能可能缺失）"
fi
ro_usr="$(awk '$2=="/usr"{print $4}' /proc/mounts 2>/dev/null | head -1)"
if [ -n "$ro_usr" ]; then say "  /usr 挂载选项：$ro_usr"; fi
say "  FUSE：$(if [ -e /dev/fuse ]; then echo '/dev/fuse 存在'; else echo '缺失（本包用静态 runtime，不依赖 FUSE）'; fi)"

# ---- 结论 ----------------------------------------------------------------
say ""
say "==================== 结论 ===================="
if [ "$ISSUES" -eq 0 ]; then
    say "未发现权限问题。若仍报 [Errno 13]，多半发生在「安装补丁」阶段："
    say "检查目标游戏目录是否可写（SD 卡只读 / 目录属 root）。"
    say "请把完整报错或程序日志贴回来，我会按具体路径继续定位。"
else
    say "发现 $ISSUES 处疑似问题。"
    if [ "$APPLY" -eq 0 ]; then
        say "加 --apply 重跑可自动修复可执行位与用户位；属主为 root 的仍需按上面提示执行 sudo chown。"
    else
        say "已自动修复 $FIXES 处；属主为 root 的项目请按上面提示执行 sudo chown 后再启动。"
    fi
    say ""
    say "若一时没有 sudo，可用这条「换一个全新的数据目录」立刻验证（AppImage 适用）："
    say "  XDG_DATA_HOME=\"\$HOME/spl-data\" ./SteamPatchLibrary-linux-x64-v1.1.5.AppImage"
    say "注意：AppRun 会无条件覆盖 STEAMPATCH_DATA_DIR，所以要改的是 XDG_DATA_HOME。"
    say "能正常启动 = 确实是旧数据目录权限问题；新目录是空的，配置会重新播种。"
fi
say ""
say "若启动时终端出现 [PYI-<数字>:ERROR] Failed to execute script 'main' due to"
say "unhandled exception!，说明 Python 层有未捕获异常（常见就是这里的 Errno 13）。"
say "traceback 最内层若是 pathlib.py, line 1013，那是 Python 3.11 Path.stat() 里的"
say "os.stat()：mkdir(exist_ok=True) / exists() / is_dir() 都会走它，EACCES 不被吞。"
say "旧构建会直接崩；带「数据目录权限加固」的新构建会先做写入探针，不可用时自动"
say "回退到可写目录并在日志写 [警告]，实在找不到才弹中文修复指引。"
say "===================================================================="
