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

## 补丁语言字段（R18 补丁必看）

同一款游戏常按语言分别发布 R18 补丁（日文原版 / 英化 / 中文化），装错版本会白装。配置里用
`language` 标明语言，程序在安装 `r18` 分类补丁前会核对一次：

- 补丁级 `"language": "japanese"`：该补丁适用的游戏语言。也认 `日文`、`jp`、`zh-TW` 等写法，
  留空或写 `multi` 表示不限定，不参与核对。
- 补丁级 `"requireLanguage": true`：让**非 r18 分类**的补丁也参与核对。典型场景是日文原版游戏的
  汉化包——游戏语言不是日文时装上去等于白装，就给它加上这个字段（配合 `"language": "japanese"`）。
- 游戏级 `"language": "tchinese"`：手工声明游戏语言，仅在读不到 Steam 记录时兜底。
- 程序读取顺序：`appmanifest_<APPID>.acf` 的 `UserConfig.language` /
  `MountedConfig.language` → `userdata/<账号>/config/localconfig.vdf` 的
  `Software/Valve/Steam/apps/<APPID>/Language` → 配置里的游戏级 `language`。
- 不一致时弹出提示，写明游戏当前语言与补丁适用语言，由用户选「仍然继续安装」或
  「跳过这些补丁」；补丁没写 `language`、或游戏语言读不到时不弹窗，只在日志里记一句。

没写 `requireLanguage` 时，非 R18 分类的补丁（语言包、MOD、修复）不参与核对，避免打扰。

## 分卷补丁（`parts`）

有些补丁包超过单文件上限，发布时切成分卷（`.7z.001` / `.7z.002` …）。配置里用 `parts`
按顺序列出各卷，用户点一次「下载并安装」即可：

```json
"url": "https://.../KillerIsDead_CHS_CHT_v1.5.2.7z.001",
"parts": [
  "https://.../KillerIsDead_CHS_CHT_v1.5.2.7z.001",
  "https://.../KillerIsDead_CHS_CHT_v1.5.2.7z.002"
],
"sha256": "<合并后成品的 sha256>"
```

- `url` 与 `parts[0]` 保持一致；只写 `parts` 时自动取首卷当主地址，`url` 不在 `parts` 里会被补到最前。
- 程序逐卷下载 → 按 `parts` 顺序拼成 `xxx.7z`（首卷去掉 `.001` 后缀）→ 校验 `sha256`
  （校验的是**合并后的成品**）→ 解压安装。合并成功后各分卷会删掉，只留成品。
- 勾选「复用」时，已存在且校验通过的成品直接复用，不会重下各卷。
- `altUrls` 仍然只表示「内容相同的镜像」，别把分卷写进 `altUrls`，否则会被当成备用镜像逐条重试。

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
