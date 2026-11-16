# 配置目录说明

## 配置数据不进仓库

本目录里以数字命名的 `<APPID>.json` 是补丁库实际数据，**不纳入 git 仓库**。
它们只由维护者在本机保存，并在每次发版时随安装包一起分发：

- Windows：`SteamPatchLibrary-windows-x64-v<版本>.7z` 完整包、`dist/SteamPatchLibrary.exe`
  同级的 `config/` 目录；
- SteamOS / Linux：`tar.gz` 与 `AppImage` 内的 `usr/share/steampatchlibrary/config/`。

客户端**不再从代码仓库远程同步配置**。程序只读安装位置旁/数据目录里的 `config/`，
想增删补丁直接改本机对应文件即可，改完在设置里点「重新扫描游戏库」生效。

## 仓库里保留什么

- `_template.json`：字段写法与完整示例（占位地址，不会被程序当作游戏加载，
  文件名以下划线开头，`ConfigStore` 会跳过）；
- `README.md`：本说明。

`.gitignore` 里的 `config/[0-9]*.json` 保证实际数据不会被误提交；模板与说明不受影响。

## 维护流程

1. 在本机 `config/` 新增或编辑 `<APPID>.json`，字段照 `_template.json` 写；
   本地可先用 `tools/e2e_test.py` / `tools/smoke_test.py` 做校验。
2. 发版时由打包脚本自动把本机 `config/` 注入产物：
   - `python build.py` → `dist/config/`
   - `python tools/make_win_package.py` → 7z 完整包
   - `python steamos/build_steamos.py --package --appimage` → Linux 包
3. Windows 完整包上传后，GitLab CI 的 `build-steamos` 会从该发布包中解出配置，
   注入 SteamOS 产物后再打包（CI 不依赖仓库里的配置文件）。

> 注意：git **历史提交**里仍留有早期版本的配置数据，本说明只保证当前分支不再包含。
> 如需从历史中彻底清除，需要单独做历史重写（会影响 tag、Release 与已发布资产）。

## 备份

实际配置只在维护者本机，请自行定期备份整个 `config/` 目录。
本机快照示例：`build_cache/config-backup-<日期>.7z`（被 gitignore 忽略，不入库）。

也可以直接在程序里用「设置 → 导出配置包」把全部 `<APPID>.json` 打成 ZIP；
「导入配置包」从 ZIP / 7z / tar.gz 等压缩包恢复，会自动跳过已有的补丁，
同一 APPID 只追加新补丁（去重按补丁 id / 下载地址 / 名称）。导入时被修改的原配置
备份到 `config/_import_backup/<时间戳>/`，该目录被 gitignore 忽略，也不会被程序当成配置加载。

只分享一款游戏时，用游戏条目 / 详情区的纯白「📤」生成一行混淆字符串，对方在顶栏
「📥」里粘贴导入。导入同样写入本目录并按备份 → 原子替换的流程处理，**同一个 APPID 取补丁并集**：
只按补丁 id / 下载地址 / `localFile` 判重（同名不同地址视为新补丁），本机游戏名、备注与
旧补丁全部保留，重复导入不会翻倍。当前分享串是 `SPL2.` 开头（专属紧凑序列化 +
自适应无损压缩 + 校验和派生的扰乱 + 自定义 83 进制字符表），比旧 `SPL1.` 的 base64
短约 20%，且标准解码器解不出；旧串仍可导入。只做混淆、不是加密，详见仓库根 `README.md`。
