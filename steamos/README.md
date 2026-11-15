# SteamPatchLibrary · SteamOS 版

> Windows 版保留在原仓库根，SteamOS 版是**另外一份构建**：主要业务代码共享，
> `SteamDeckWindow` 继续继承共享主窗口（结构不动），差异只在适配层与少量平台胶水。

## 架构约定

| 层 | 位置 | 说明 |
|---|---|---|
| 共享业务代码 | `../src/` | 原封不动，Windows 主程序也在用。下载、安装、备份回滚、配置解析、网盘识别、更新检查全在这里 |
| 平台胶水 | `platform_shim.py` + `platform_utils.py` | 运行时替换 7 个 Windows 专属的系统交互函数，不写回磁盘 |
| UI 差异（结构不动） | `ui/deck_window.py` + `ui/deck_theme.py` | 仍继承 `src/ui/main_window.py`；只换字体栈、QSS、尺寸与触控行为 |
| **Linux 体系内画像** | `ui/linux_profile.py` | 只适配 Linux 内部差异，**不兼容也不判断 Windows**（Windows UI 是单独一套） |
| **依赖自动安装** | `deps.py` | 缺 Python 包 / 7-Zip / 字体 / 系统工具时自动补齐，失败给提示且不阻塞启动 |
| **AppImage 一键安装** | `install_appimage.sh` + `packaging/build_appimage.sh` + `packaging/AppRun` | 安装时自动编译：依赖 → ELF → AppImage → 桌面启动器 |
| 构建链 | `build_steamos.py` / `build_linux.sh` / `../.gitlab-ci.yml` | 在 Linux 上产出 ELF + tar.gz + AppImage（旧配方 `../.github/workflows/build-steamos.yml` 仅作参考） |

`steamos/` 下**没有** `src/` 副本。`main.py` 把仓库根加进 `sys.path` 后直接 `import src.*`，所以两个版本共用一份逻辑；改了共享代码，两边一起受益。

被替换的点（都在 `platform_shim.apply()`）：

| 共享模块 | 原因 |
|---|---|
| `steam.find_steam_path` | 原版只查注册表和 `C:\Program Files`，Linux 上永远找不到 Steam |
| `steam.parse_library_folders` | 追加 Steam Deck 的 microSD 库（`/run/media/*`） |
| `sevenzip.find_7zip` | 原 PATH 列表只有 `7za/7z`，补上官方 Linux 静态版 `7zzs/7zz` |
| `netdisk.open_resource_page` | 原版用 `os.startfile()`，Linux 没有这个 API |
| `netdisk.copy_to_clipboard` | PowerShell / `clip.exe` 回退换成 Qt + `wl-copy` / `xclip` |
| `installer.launch_installer` | `.exe` 走 Wine，ELF 补可执行位，`shlex` 改 posix 规则 |
| `updater.can_self_update` | 禁止把 Windows 的 `.exe` 更新包下载并替换 Linux 主程序 |

## Linux 体系内跨平台（不兼容 Windows）

用户约定：Windows 版 UI 单独一套，因此 `ui/linux_profile.py` 里**没有 Windows profile、
没有 `IS_WINDOWS` 分支**，只按 Linux 内部的运行环境生成画像 `LinuxProfile`：

| 维度 | 检测来源 | 适配结果 |
|---|---|---|
| 发行版 | `/etc/os-release` + DMI 产品名 | SteamOS / Arch / Debian·Ubuntu / Fedora / openSUSE / Alpine → 决定包管理器与系统包名 |
| 会话 | `XDG_CURRENT_DESKTOP`、`WAYLAND_DISPLAY`、gamescope 标记 | 游戏模式自动全屏 + 触控优先；桌面模式按可用区域自适应窗口尺寸 |
| 显示协议 | `XDG_SESSION_TYPE` / `WAYLAND_DISPLAY` / `DISPLAY` | Wayland 让 Qt 自选插件并补 `XDG_RUNTIME_DIR`；纯 X11 显式 `xcb` |
| 桌面环境 | `XDG_CURRENT_DESKTOP` | KDE / GNOME / XFCE 的菜单间距与 QSS 细节；gamescope 加宽分隔条 |
| 分发形态 | `FLATPAK_ID` / `APPIMAGE` / `sys.frozen` / `SNAP` | 沙箱不改宿主系统；冻结版优先用随包 7-Zip |
| 屏幕与缩放 | Qt `primaryScreen().availableGeometry()` | 窗口按可用区域取 96%/92%（不再写死 1240×730）；掌机放大点击目标并启用惯性滚动，字号统一 9/10pt |
| 只读根 | `/proc/mounts` 中 `/` 的 `ro` 标志 | 标注状态；安装系统包时临时 `steamos-readonly disable`，装完恢复 |

`detect_linux_profile(app)` 检测，`preconfigure_qt()` 在创建 `QApplication` **之前**设置 Qt 环境变量，
`apply_linux_profile(window, profile)` 只改外观（尺寸、最小尺寸、全屏、字号、触控滚动），
`deck_theme.profile_qss(profile)` 生成随画像变化的 QSS 覆盖规则。业务控件结构完全不动。

`apply_linux_layout(window, profile)` 再按真实窗口尺寸重排内部几何，解决「窗口能开、但布局挤爆」：

* 侧栏标题行需要 398px 而侧栏只有 320px 时，把三档开关（一般向 / 全部 / R18 Only）
  拆到独立一行，避免被压成 13px 后文字全截断；
* 详情头图原来写死 460×215，视口变窄后调 `resize_to()` 等比缩小，不会横向溢出；
* 运行日志高度改由 QSS 按屏幕高度锁定（84–150px）——QSS 的 `min-height` 会覆盖
  `setFixedHeight`，只在代码里设高度会被布局压到 44px；
* 内容边距随窗口在 26/22 与 16/14 之间切换；窗口变窄时让出顶栏的「PATCH LIBRARY」，
  保住 Steam 徽标与右侧按钮；
* `SteamDeckWindow.resizeEvent` 每次尺寸变化都重算上述几何，拉窗口不会错位。

手动覆盖（排查显示问题时用）：

```bash
STEAMPATCH_SESSION=game|desktop        # 强制游戏 / 桌面模式
STEAMPATCH_TOUCH=1|0                  # 强制触控优先
STEAMPATCH_FULLSCREEN=1|0             # 强制全屏 / 窗口
STEAMPATCH_QPA_PLATFORM=wayland|xcb   # 强制 Qt 平台插件
```

## 依赖自动安装

`deps.py` 纯标准库，在导入 PySide6 **之前**运行；Linux 之外直接跳过（不是 Windows 兼容层）。

| 层级 | 检测 | 自动动作 / 回退 |
|---|---|---|
| Python 包 | `importlib.util.find_spec`：PySide6 / requests / py7zr / PySocks / certifi | 源码运行缺包 → 建 `steamos/.venv` 装 `requirements.txt` → 用新解释器重启一次（只重启一次，环境变量防循环）；冻结版已内置，跳过 |
| 7-Zip | 随包 `bin/` → `PATH` 的 `7zzs/7zz/7z/7za/7zr` | 按发行版装 `p7zip`；仍缺则下载官方 Linux 静态版 `7zzs` 到 `~/.local/bin` 并加入 PATH（无需 root） |
| 系统工具 / 字体 | `xdg-open`、`wl-copy/xclip/xsel`、`fc-list :lang=zh`、xcb 运行库 | `sudo -n` 非交互安装 `xdg-utils` / `wl-clipboard` / `noto-fonts-cjk` / xcb 库；失败只给可复制的手动命令 |
| SteamOS 只读根 | `/proc/mounts` 的 `ro` 标志 | 安装前 `steamos-readonly disable`，安装后 `enable`；无法解除则给提示而不强改系统 |
| Flatpak / AppImage | `FLATPAK_ID` / `APPIMAGE` | 沙箱内不改动宿主系统，交由沙箱运行时自带依赖 |

系统依赖在**后台线程**补齐，结果由主线程 `QTimer` 轮询后写入启动日志，绝不阻塞窗口显示。
支持的 Linux 包管理器：`pacman` / `apt` / `dnf` / `zypper` / `apk`。

```bash
python -m steamos.deps --check    # 只读检查依赖 + 当前 Linux 画像，输出 JSON，不安装
python -m steamos.deps            # 立即补齐缺失依赖

# 开关
STEAMPATCH_NO_AUTO_DEPS=1         # 完全禁用自动安装
STEAMPATCH_NO_SUDO=1              # 只提示、不提权
STEAMPATCH_7Z_URL=https://...     # 自定义静态 7-Zip 下载地址（离线环境）
```

## 为什么 Windows 开发机上编不出来

PyInstaller **不支持跨平台编译**：Windows 上只能产出 `.exe`，Linux 的 ELF 必须在 Linux 上构建。
当前开发机也没有可用的 WSL / Docker，因此这里提供的是完整构建链，产物由以下任一方式生成：

```bash
# 方式 A：Steam Deck 桌面模式 / 任意 Linux x86_64 机器（推荐，一键自动编译 + 打 AppImage）
bash steamos/install_appimage.sh
bash steamos/install_appimage.sh --rebuild       # 强制重新编译

# 方式 A'：只要原生 ELF + tar.gz，不打 AppImage
bash steamos/build_linux.sh --package
python steamos/build_steamos.py --package --appimage   # 依赖已装好时一次出全部产物

# 方式 B：GitLab CI（不用自己准备 Linux 机器）
# 推送 steamos/ 或 src/ 的改动会自动触发 .gitlab-ci.yml 的 build-steamos 任务；
# 也可在 CI/CD → Pipelines 手动运行，构建完从 Job artifacts 下载 .AppImage 与 .tar.gz。
# v1.1.7 起 Release 也挂这两份 Linux 包（文件名带 linux-x64），CI artifacts 仍保留一份。
# .github/workflows/build-steamos.yml 是旧 GitHub 配方，保留作参考，已不再执行。
#
# 配置库不进仓库：CI 的 build-steamos 会先从本次 Release 已上传的
# SteamPatchLibrary-windows-x64-v<版本>.7z（Generic Package）里解出 <APPID>.json 注入 config/，
# 再执行 build_steamos.py。所以发版必须「先上传 Windows 完整包，再建 tag 触发 CI」，
# 否则 job 会因配置数量不足直接失败，不会产出空配置的包。
# 仓库里只有 config/_template.json 模板，详见 ../config/README.md。
```

`build_linux.sh` 会在 `steamos/.venv` 建虚拟环境、装 `requirements.txt`，再调 PyInstaller。
SteamOS 是只读文件系统，把仓库放在 `/home/deck/` 下即可正常建 venv；只有装系统包才需要
`sudo steamos-readonly disable`（运行时 `deps.py` 会临时自动处理）。

## AppImage：安装时自动编译

`install_appimage.sh` 是给最终用户的一条命令：不需要预先编译、不需要 root、不改动仓库根的 Windows 版源码。

| 步骤 | 执行者 | 产出 |
|---|---|---|
| 1 · 依赖安装 | `build_linux.sh` | `steamos/.venv` + `requirements.txt` |
| 2 · 编译 | `build_steamos.py --package` | `dist/SteamPatchLibrary/SteamPatchLibrary`（Linux ELF）+ 配置库 + tar.gz |
| 3 · 组装 AppDir | `packaging/build_appimage.sh` | ELF + `_internal/` + `AppRun` + .desktop + 图标；`config/`、`assets/` 作为只读种子放进 `usr/share/steampatchlibrary/` |
| 4 · 打包 | `appimagetool` + 静态 runtime（首次自动下载） | `dist/SteamPatchLibrary-linux-x64-v<版本>.AppImage` |
| 5 · 安装 | `install_appimage.sh` | `~/Applications/SteamPatchLibrary.AppImage` + `~/.local/share/applications/SteamPatchLibrary.desktop` + 图标 |

`packaging/build_appimage.sh` 也能单独运行：发现 ELF 不存在就**自动调用编译链**，
`--rebuild` 强制重编译，`--no-build` 只打包；`build_steamos.py --appimage` 则在编译完成后直接打包。
CI 用 `APPIMAGE_EXTRACT_AND_RUN=1` 兼容没有 `/dev/fuse` 的容器，并把 `.AppImage` 一起上传。

### squashfs 只读与用户数据

共享主窗口把 `config/`、`downloads/`、`cache/`、`backups/`、`settings.json` 都写在程序目录，
而 AppImage 挂载点不可写。`packaging/AppRun` 因此设置：

- `STEAMPATCH_APPDIR` —— AppImage 挂载点（只读种子来源）
- `STEAMPATCH_DATA_DIR` —— `${XDG_DATA_HOME:-$HOME/.local/share}/SteamPatchLibrary`（可写）
- `PATH` 加入 `usr/bin`（让随包的 `7zzs` 能被 `shutil.which` 找到）

`steamos/main.py::app_root()` 首次启动把 `config/` 与 `assets/` 播种到可写目录并建好三个缓存目录；
**已有内容不会被覆盖**（用户改过的配置会保留），只有目录被清空时才重新播种。
想恢复出厂配置：删除 `$XDG_DATA_HOME/SteamPatchLibrary/config` 后重新启动。

AppImage 运行时 `APPDIR`/`APPIMAGE` 环境变量会被设置，因此 `deps.py` 识别为沙箱：
不改动宿主系统，7-Zip 缺了只下载静态版到 `~/.local/bin`；Linux 画像也会标记 `packaging=appimage`。

打包时通过 `--runtime-file` 使用 **type2-runtime 的静态 runtime**，而不是 appimagetool 的默认
runtime —— 后者动态链接 `libfuse2`，而 SteamOS 3 默认没装这个库，双击会直接报错退出。
静态 runtime 把 FUSE 客户端静态编进去，Deck 上 `chmod +x` 后双击即可运行，无需装任何系统包。
若运行环境连 `/dev/fuse` 设备都没有（部分容器/精简系统），用
`./SteamPatchLibrary-linux-x64-v<版本>.AppImage --appimage-extract-and-run` 解包运行。
自检可用 `./xxx.AppImage --appimage-offset` 确认挂载点偏移是否正常。

## 产物

```
steamos/dist/SteamPatchLibrary/
├── SteamPatchLibrary          # ELF 主程序（不带后缀）
├── config/                    # 全部游戏配置，用户可直接编辑
├── assets/icon.png
├── bin/7z 或 7zzs             # 若构建机装了 7-Zip，会一并带上
├── cache/ downloads/ backups/
├── run.sh
└── install-desktop.sh         # 装到 ~/.local/share/applications/
```

`build_steamos.py --package` 另外产出 `SteamPatchLibrary-linux-x64-v<版本>.tar.gz`；
加 `--appimage`（或运行 `install_appimage.sh` / `packaging/build_appimage.sh`）
再产出单文件 `SteamPatchLibrary-linux-x64-v<版本>.AppImage` —— 它本身就是 Linux 可执行程序，
`chmod +x` 后直接运行，无需安装依赖。

## 在 Steam Deck 上运行

1. **推荐**：桌面模式执行 `bash steamos/install_appimage.sh`，脚本自动编译并装好 AppImage 启动器；
   或把下载好的 `SteamPatchLibrary-linux-x64-v<版本>.AppImage` 加可执行位后直接运行。
2. 若用目录版：解压到 `/home/deck/SteamPatchLibrary/`，运行 `./install-desktop.sh`。
3. 应用菜单里搜 **SteamPatchLibrary**；也可以把它（AppImage 或 ELF）作为「非 Steam 游戏」加入 Steam，在游戏模式里启动。
4. 游戏模式会自动识别 gamescope 并全屏；也可用 `STEAMPATCH_FULLSCREEN=1` 强制。
5. 首次启动会自动检查并补齐依赖，日志里会显示 `[画像]` 与 `[依赖]` 两行；
   中文字体 / 7-Zip 缺了会自动装，装不了会给出可复制的手动命令，不影响程序启动。
   AppImage 版的用户数据在 `~/.local/share/SteamPatchLibrary/`。
6. 手动兜底：字体 `sudo pacman -S noto-fonts-cjk`；7-Zip `sudo pacman -S p7zip`
   （或 `yay -S 7zip` 得到 `7zzs`）。没装时会自动回退到 `py7zr`（只能解 7z，RAR 需要 7-Zip）。

## [Errno 13] 与 root 挂载的 SD 卡

Steam Deck 上外置存储正常应挂在 `/run/media/<卷标>`。若出现
`/run/media/root/SteamLibrary`，说明这块卡是在 root 会话里挂载的（例如用 `sudo`
挂载、或在 root 身份的桌面会话里插卡），库和里面的游戏目录都可能属 `root:root`。
此时有两个独立的故障点：

1. **启动期**：CI 用 Python 3.11，`pathlib.py:1013` 的 `Path.stat()` 不忽略 EACCES。
   扫描 `libraryfolders.vdf` 或 `/run/media/*` 时对这类路径调 `exists()` 会直接抛
   `PermissionError`，窗口还没显示就退出（旧版表现为 `[PYI-xxx:ERROR]`）。
2. **安装期**：往该库的游戏目录复制补丁文件同样会 `[Errno 13]`。

程序侧的兜底在 `platform_utils.py` 的 `safe_stat` / `safe_is_dir` / `can_list_dir`，
`platform_shim.py::_parse_library_folders` 会逐个过滤掉访问不了的库并记入
`skipped_libraries()`，启动日志里给出 `[Steam] 已跳过不可访问的游戏库：…`；
`main.py` 的数据目录写入探针与自动回退是另一套独立机制。根治仍是改属主：

```bash
bash steamos/fix_deck_permissions.sh                       # 只诊断，不改文件
sudo chown -R deck:deck /run/media/root/SteamLibrary
chmod -R u+rwX /run/media/root/SteamLibrary
```

脚本还会自动遍历 `/run/media`、`/media`、`/mnt` 下的每个游戏库，检查「能否列目录 +
能否写入」；只查某一个库用 `--game-dir <路径>`。Steam 自带库若也不可访问，
`~/.local/share/Steam` 的数据目录问题用 `--apply` 修。

## 与 Windows 版的行为差异

| | Windows 版 | SteamOS 版 |
|---|---|---|
| 主程序 | `SteamPatchLibrary.exe` | `SteamPatchLibrary`（ELF） |
| UI | 单独一套 | 继承共享主窗口骨架 + Linux 画像适配层 |
| Steam 目录 | 注册表 + `libraryfolders.vdf` | `~/.local/share/Steam`、Flatpak、microSD + VDF |
| 浏览器 / 剪贴板 | `os.startfile` / PowerShell | `QDesktopServices` / `xdg-open`、`wl-copy` / `xclip` |
| 字体 | Segoe UI / 微软雅黑 | Noto Sans CJK（画像决定字号 9/10pt，触控只放大点击目标） |
| 7-Zip | 内置 `bin/7z.exe` | 系统 `7zzs/7z`（构建时随包带一份，运行时可自动装静态版） |
| `.exe` 安装包 | 直接运行 | 有 Wine 则经 Wine 运行，否则明确提示改用 zip/7z 补丁 |
| 自动更新 | 下载 7z 完整包 + PowerShell 替换 | **禁用**，提示到发布页手动下载 Linux 包 |
| 依赖安装 | `requirements.txt` / `build.py` | **运行时自动按需安装** |
| 代码签名 | `sign.py` | 无（Linux 不需要） |

**给 Proton 版 Windows 游戏打补丁**：自动探测定位的是 Steam 库里的游戏目录。
如果补丁要写进 Proton 前缀，请在该游戏配置的 `installDir` 里直接写绝对路径，例如
`/home/deck/.local/share/Steam/steamapps/compatdata/<APPID>/pfx/drive_c/Program Files (x86)/Game/`。

## 自检

```bash
python tools/verify_steamos.py
```

会检查 Windows 主程序源码未被改动、`steamos/` 没有 `src/` 副本、全部 Python 语法、
平台胶水替换点、**UI 结构未变**、**7 种 Linux 画像变体**、**依赖自动安装接口与兜底路径**、
**入口引导顺序**、**AppImage 打包链（含 `bash -n` 脚本语法与 CI 上传）**、
**AppImage 用户数据播种实测**、配置库 JSON，并实测 shim 生效。CI 构建前会自动跑一遍。
当前 **38 项 0 失败 0 跳过**（含 root 挂载游戏库触发 EACCES 时的容错实测）。
报告写到 `tools/steamos_verify.json`，
汇总页写到 `steamos/steamos_summary.html`。
