# SteamPatchLibrary · 补丁库

> by Grandisoft

一个 Windows 桌面工具：按 **APPID** 读取独立配置目录里的补丁地址，自动下载、解压、备份并安装到 Steam 游戏目录。界面仿 Steam 客户端深色风格，左侧游戏列表、右侧头图与安装区。

![界面预览（一般向模式）](assets/preview_general.png)

## 下载

项目主仓库：**https://gitlab.com/wknet1988/steampatchlibrary**

到 [Releases](https://gitlab.com/wknet1988/steampatchlibrary/-/releases) 下载 `SteamPatchLibrary-windows-x64-v<版本>.7z`（约 56 MB），
解压到任意目录即可运行，免安装。

> 2026-11 起仓库由 GitHub 迁到 GitLab，客户端的版本检查与发布脚本都改走 GitLab。
> 补丁库配置**不再放进代码仓库**，只在每次 Release 时随安装包分发（详见「配置库」）。

包里是**主程序 + 全部 2771 款游戏配置 + 本项目 README**，7z 极限压缩（LZMA2 + BCJ + 固实块）。
开箱就是完整补丁库，离线也能直接用；程序只读安装位置旁的 `config/`，不会再向仓库拉取，也不会覆盖你改过的文件。

除 Windows 主程序 exe 外，发布产物文件名统一带平台与版本：
`SteamPatchLibrary-<平台>-<架构>-v<版本>.<后缀>`。
`windows-x64` 是 Windows 完整包（`.7z`），`linux-x64` 是 SteamOS / Linux 版
（`.AppImage` 单文件、`.tar.gz` 目录版、`-src.tar.gz` 源码包）。
**Windows 主程序按约定固定叫 `SteamPatchLibrary.exe`，不带平台与版本号**：它就是程序本体名，
自更新按这个名字覆盖、快捷方式也靠它；Linux 版本体同样固定叫 `SteamPatchLibrary`。

## 功能

- **游戏库列表**：按 APPID 扫描 `config/`，异步抓取头图（本地 → Steam → SteamDB → 第三方有序回退），滚动可视区优先加载。Grandisoft 官方（绿勾「官方认证」）提供的补丁排在整库最前，其余按游戏名。
- **首屏懒加载**：启动时只建前 20 个列表项，10 秒后再按每批 60 项补齐其余，避免上千项一次性建项拖慢启动；搜索 / 手动重扫时一次性建全。
- **补丁卡片**：显示类型、分类、版本、说明、状态；官方认证 / 厂商认证徽标，海外源自动标「可能需要代理网络」。
- **安装流程**：下载 → 校验 → 解压 → 备份原文件 → 写入游戏目录；失败可回滚。安装前自动备份到 `backups/<appid>/<patch_id>/<时间戳>/`。
- **手动下载源**：百度网盘、Google Drive、MEGA、金山文档、论坛帖子页等非直链来源，一键「复制链接 + 打开资源页」，下载后通过「选择文件并安装」归档到 `downloads/<APPID>/` 再走统一安装队列。
- **脚本安装型包**：只把压缩包解到指定子目录，并在日志与完成提示里写明需要用户手动运行的 `install.cmd` / 安装器。
- **内容模式三档**：`一般向` / `全部` / `R18 Only`，按游戏级 `r18` 标记整款隐藏，补丁级 `category` 只影响徽标与筛选。
- **补丁语言核对**：安装前读取游戏当前语言（Steam 清单 `UserConfig.language` → `userdata` 里的 `localconfig.vdf` → 配置里手工声明的 `language`），与补丁声明的 `language` 比对；不一致时弹出提示，由你选择「仍然继续安装」或「跳过这些补丁」。读不到语言、或补丁没声明语言时不打扰。默认只核对 R18 补丁；其它补丁（例如日文原版游戏的汉化包）在配置里写 `requireLanguage: true` 即可同样拦截。
- **界面简繁切换**：内置字表的本地转换（零依赖、零联网），切换即时生效；选择写入 `settings.json`，下次启动沿用（首次启动按系统语言取初值）。
- **关于与赞助**：「关于」页展示版本、GitLab 项目地址与 Gamediso 宣传位（`https://gitlab.com/wknet1988/gamediso`，仓库筹备中），右下角「赞助」按钮打开赞助页 —— 支付宝 / 微信收款码（只保留二维码本体，无广告、不强制）与 PayPal 链接。
- **本地添加向导**：选补丁文件 + 自动识别 APPID / 游戏名 / 头图，生成或追加配置文件。
- **配置随安装包分发（不再远程同步）**：每次 Release 的完整包里自带全部配置，客户端只读本机 `config/`，不再向代码仓库请求配置清单或文件；想增删补丁直接改本机 JSON，再点「重新扫描游戏库」即可，详见下方「配置库」。
- **配置包导入 / 导出**：设置里两个按钮，导出把全部 `<APPID>.json` 打成 ZIP 便于备份或分享；导入支持 ZIP / 7z / RAR / tar(.gz/.bz2/.xz) / 单份 JSON，**自动跳过已有的补丁**（按补丁 id、下载地址、名称判定），同一 APPID 只追加新补丁，全程离线、不联网。
- **单款游戏分享**：详情操作行的纯白「📤」按钮，把这一款的配置变成一行混淆字符串（小窗里提示「可以把这段字符串用于分享。」）；顶栏「设置」左侧的「📥」按钮粘贴导入。**同一个 APPID 导入时取补丁并集**：保留本机游戏名、备注与旧补丁，只追加新补丁；重复判定只看 id / 下载地址 / 本地文件，同名但下载点不同的补丁不会被吞掉，重复导入不会翻倍。全程离线，只混淆不加密。
- **版本检查与自我更新**：启动时查询 GitLab Release，发现新版本弹窗提示（含更新说明），确认后自动下载 → 校验体积与 SHA256 → 替换程序 → 自动重启；可「跳过此版本」，也可在设置里关掉自动检查或手动「检查更新」。

## 配置库

补丁库由维护者在本机整理，**只在每次 Release 时随安装包分发**（当前 **2771 款 Steam 游戏、4439 条补丁条目**）。仓库里只保留 `config/_template.json` 字段模板与 `config/README.md` 说明，实际 `<APPID>.json` 不入库、也不被客户端远程拉取。多数条目来自厂商官方渠道（Shiravune `patch.moe`、Kagura Games、akaeroCore、072 Project、Saikey Studios、otaku-plan 等），其余为社区汉化（moyu.moe 鲲 Galgame 补丁库、CodeBay、其乐、3DM、游侠网、游民星空、金山文档等），配置里逐条写明来源、网盘链接与提取码。

> Saikey Studios 的「Steam 去码补丁」由官网在浏览器里选语言、现场组装 ZIP 后下载，没有静态直链；这类条目登记为手动下载源，卡片上是「复制链接并打开下载页」→ 手动下载 ZIP →「选择文件并安装」。ZIP 内是 `.exe` 安装向导，程序把它解压到游戏目录下的 `SaikeyPatch_<编号>` 子目录（不覆盖游戏文件），再按 `postNote` 提示手动运行安装器。按用户要求，Steam Demo Patch 试玩补丁一律不收。

> 从 [moyu.moe](https://www.moyu.moe/galgame) 收录的条目用 VNDB 发行版的 Steam 外链反查 APPID：只在 VNDB 明确挂了 Steam 版、且 APPID 通过商店接口复核后才收；映射不到的（纯日文原版 PC 游戏）一律跳过。

> 从 [游侠网汉化补丁](https://patch.ali213.net/hanhua/) 收录的条目：APPID 只认 Steam 商店「唯一精确名称匹配 + appdetails 确认游戏本体」，拿不准一律不收；下载直链取自游侠「点击查找资源地址」给出的第三方镜像，只有实测能返回压缩包文件头的才入库（详情页与手动下载方式写在 `notes` 里）。同款游戏的多版本补丁只留最新一条。游侠汉化多面向 PC 硬盘版，**不保证适用于 Steam 正版**，安装前请核对版本，覆盖前程序会自动备份。

> 从 [游民星空下载中心](https://down.gamersky.com/oth/updata/) 收录的汉化补丁：APPID 取自详情页标注的 Steam 商店链接，新建配置前再用 Steam header 图复核，无效的一律丢弃；页面没标 Steam 链接的（约占四分之一）、详情页已下架下载入口的老资源、主机 / 手机平台汉化都不收。同一个汉化只留最新版本。该站**不提供直链**，补丁包挂在夸克 / 城通 / 百度网盘上，收录时已把详情页「本地下载」各通道解析成最终的网盘分享地址写进配置（城通的历史域名 `545c.com` / `474b.com` 一律改写成正牌 `ctfile.com` 的分享地址，并按详情页简介补上 `?p=` 访问密码），卡片上因此和其它网盘补丁一样是「复制链接并打开下载页」，直接打开网盘取件即可，取回补丁包后再「选择文件并安装」。链接带提取码的一律拼进 URL（百度、夸克 `?pwd=`，城通 `?p=`，天翼 `?code=`），省得再手抄一遍。通道全部失效（迅雷快传、QQ 旋风等已停服）的老资源整条剔除。2020 年以前发布的补丁多半只对应当时的游戏版本，描述里已加兼容提醒。

- 直链优先：能直接 HTTP 下载的走下载队列；网盘 / 论坛帖走「复制链接并打开下载页 + 选择文件并安装」。
- 想只看正常向内容，切到「一般向」档即可整款隐藏成人游戏；「全部」档不做任何过滤。
- 配置就是普通 JSON，随意增删改；文件名即 APPID，`_` 开头的文件会被跳过。
- **远程配置同步已永久停用**：`src/settings.py` 的 `config_sync_allowed()` 是恒 `False` 的网络硬闸，
  自动与手动入口一律拦下，程序不会请求配置清单、也不会下载配置；设置里该勾选框标注「已停用」并禁用，
  「立即同步配置」按钮整个隐藏。旧 `settings.json` 中的 `auto_sync_configs` 仍照常读写，只是不再生效。
  这样既避免公开仓库集中托管第三方补丁索引，也避免客户端批量遍历仓库文件被平台风控判为滥用。
  `src/repo_sync.py` 只保留纯函数供回归测试与历史兼容，不要再接线。
- **维护方式**：配置只在维护者本机的 `config/` 目录里维护，发版时由 `build.py`、
  `tools/make_win_package.py`、`steamos/build_steamos.py` 自动注入产物；GitLab CI 构建 SteamOS 包时
  会从本次 Release 已上传的 Windows 7z 完整包里解出配置再打包，因此 CI 同样不依赖仓库里的配置。
  详见 [`config/README.md`](config/README.md)。

### 配置包（离线备份 / 分享）

设置 →「导出配置包」把本机 `config/` 里全部 `<APPID>.json` 原样打进一个 ZIP（根目录
`manifest.json` 记录格式版本、程序版本、游戏数与补丁数；`_template.json` 等下划线开头的文件
不导出）。把 ZIP 发给别人，对方点设置 →「导入配置包」即可：

- 导入支持 `.zip` / `.7z` / `.rar` / `.tar` / `.tar.gz` / `.tgz` / `.tar.bz2` / `.tar.xz`
  与单份 `.json`；压缩包里的 JSON 平铺或放在任意层子目录都能识别，只读「纯数字文件名」
  的配置，其余文件（manifest、说明、`__MACOSX` 等）忽略。7z / RAR 需要本机 7-Zip。
- **去重粒度是补丁，不是配置文件**：本地没有该 APPID 就整份写入；已有则保留本地的游戏名、
  备注等字段与全部旧补丁，只把不重复的补丁追加进 `patches`。重复判定用补丁 `id`、
  所有下载地址（含 `altUrls`）、`名称 + 分类`，任一命中就跳过；包内自身重复的条目也会去掉。
- 被修改的原配置先备份到 `config/_import_backup/<时间戳>/`，写入走临时文件 + 原子替换；
  导入完自动重新扫描游戏库。格式、体积、ZIP 路径穿越与字段合法性都做了防护，
  坏文件逐个跳过并在结果里列出，不会影响其它配置。
- 纯离线功能：不访问仓库、不下载配置，与已停用的远程配置同步互不相干。

### 分享单款游戏（混淆字符串）

比整个 ZIP 更轻的分享方式，适合「只发这一款游戏」：

- 点游戏详情操作行或左侧条目最右侧的纯白「📤」→ 弹出小窗，里面是 `SPL2.<8 位校验和>.<密文>`
  格式的一行字符串，提示语固定为「可以把这段字符串用于分享。」，带「复制到剪贴板」按钮。
- 对方复制后点顶栏「设置」左侧的「**+**」→ 粘贴 →「导入」。空白 / 换行 / 前后说明文字都会自动忽略，
  一次粘多段也能全部识别；改一个字符、截断、版本不符、字段非法都会被校验挡下并给出原因。
- **专属混淆 + 可逆压缩，不是标准 base64，也不是加密**：`src/config_share.py` 用四步生成密文——
  ① 专属紧凑二进制序列化（高频字段名 1 字节字典、字符串池引用、zigzag varint，不再编 JSON 文本）；
  ② zlib / bz2 / lzma 三种无损压缩都试一遍取最短，首字节记录算法；
  ③ 以 `校验和 = sha256(压缩载荷)[:8]` 为种子生成 keystream，逐字节异或后做一次可逆位置置换；
  ④ 用打乱过的专属 83 字符表做进制转换（排除 `.` 和说明文字常见标点）。
  肉眼读不到网址与备注，在线 base64 解码器也解不出内容；但任何人都能用本程序还原，
  别用它传敏感信息。实测同款配置的分享串比旧 `SPL1`（JSON→zlib→异或→base64）短约 **20%**，
  例如 1389 → 1103 字符、2626 → 2147 字符。旧 `SPL1` 字符串仍可导入（只读兼容）。
- 导入复用 `config_bundle.import_entries()` 的备份与原子写，唯一差别是
  `match_names=False`：重复判定只用补丁 `id` / 全部下载地址 / `localFile`，**同一 APPID 取补丁并集**，
  本机游戏级字段（名称、头图、备注）保留，重复导入无任何改动；导入完自动重新扫描游戏库。
- 回归测试 `tools/config_share_test.py`（69 项）覆盖专属编解码、三种压缩算法往返、非标准编码、防篡改、压缩炸弹、v1 兼容、并集合并、纯白图标与主窗口两个按钮的接线。

## 自动更新

- 启动后先查一次 GitLab Releases API（`?order_by=released_at&sort=desc&per_page=1`）；失败时退到仓库根的 `version.json`（`/-/raw/main/`），再退 Repository Files API 读同一份文件，全部不可达就安静跳过。仓库还没有任何 Release 时视为「暂无新版本」，不报错、不弹窗。
- **只有检测到「对应平台」的新版本才提示**：版本号要大于当前版本，且该版本必须发布有本平台可下载的安装包，两个条件缺一不可。别的平台发了新版（哪怕版本号更高）只写一行日志，不弹窗、不记「跳过此版本」。对话框显示更新说明，并提供「打开发布页」「稍后提醒」「跳过此版本」「立即更新」。
- 安装包按**平台**挑：资产名里带 `windows` / `win64` / `linux` / `appimage` 之类的标识时以标识为准，别的平台直接跳过；没带标识的老资产退回按扩展名判定（`.7z` 优于 `.exe`，而裸 `.exe` 只给 Windows）。所以 Release 上同时挂 Windows 与 Linux 产物时，不会因为资产在列表里的先后顺序挑错包。
- 「立即更新」优先下载 Release 里的 **7z 完整包**（`SteamPatchLibrary-windows-x64-v<版本>.7z`，优先，体积更小），就地解出主程序后再走替换流程；Release 里没有 7z 时退回裸 `SteamPatchLibrary.exe`。下载文件会核对体积、SHA256（GitHub 资产读 `digest`，GitLab 资产读发布说明里的 `SPL_META` 块，由 `tools/release.py` 写入）与文件头（exe 认 `MZ`、7z 认自己的魔数），解出来的 exe 再核一次 `MZ`，全部通过才动手。解包只取主程序，配置不会被整包覆盖。
- 下载支持断点续传，任何一个源拿到的都是同一个文件，校验不过一律丢弃。
  GitLab 直链直接下载；只有仍指向 GitHub 的历史资产才按 **官方直链 → 加速镜像**
  （`gh-proxy.com` / `ghproxy.net` / `ghfast.top`）回退 —— 这些是 GitHub 专用镜像，
  套在 `gitlab.com` 地址上只会 404。
- 替换由一个临时系统脚本完成：**等当前进程退出 → 覆盖 exe（带重试）→ 启动新版本 → 清理临时文件**。脚本按 UTF-8 BOM 写盘，安装路径含中文也不会乱码；失败时日志留在 `%TEMP%\SteamPatchLibrary-update-*\update.log`。
- 只对**单文件 exe** 生效；源码运行与 `--onedir` 目录形态只提示去发布页手动下载。配置文件、`downloads/`、`backups/` 均不受影响。

### 发布（维护者）

1. `python tools/bump_version.py --patch` 升版本 → `python build.py` 重建 exe →
   `python tools/make_win_package.py` 生成 7z（必须 `-m0=BCJ`，py7zr 才能解）。
   **本机 `config/` 是当前配置的唯一来源**，这两个脚本会把它注入 exe 同级目录与 7z 完整包。
2. **先 commit + push**，保证 Release 的 tag 落在含新版本号的提交上。
3. `python tools/release.py --package dist/xxx.7z --notes 说明.md`：
   需要 GitLab Personal Access Token（scope `api` + `write_repository`），
   经 `--token` 或环境变量 `GITLAB_TOKEN` 传入。脚本**先**把包上传到 Generic Package Registry，
   **再**创建 tag / Release 并挂 asset link，同时重写 `version.json`。
   > 顺序不能反：tag 会触发 CI 的 `build-steamos`，该 job 从刚上传的 7z 里解出配置注入 Linux 包
   > （仓库里没有配置）。7z 没先上传，CI 会直接因「配置数量异常」失败，不会产出空配置的包。
4. CI 跑完后把 AppImage / tar.gz 回拷到本机 `dist/`，
   用 `python tools/release.py --attach vX.Y.Z --with-linux` 补挂 Linux 资产。
5. 提交推送脚本改写的 `version.json`。

> Git 凭据管理器里那份 `oauth2` 令牌**只能用于 `git push`**，调 API 会返回
> `403 insufficient_scope`；发版必须另建 PAT。若选择「暂不上包」，`version.json`
> 里的包地址留空，客户端不会弹可用的升级提示，也不会误下载 404 页面。
- 「跳过此版本」记在 `settings.json` 的 `skipped_version`，同一版本不再弹窗，出更高版本时照常提示。

#### 只改配置库：发「仅配置包」（不升版本号）——**当前已停用，代码留着备用**

> 2026-11-18 起回到「只发完整包」的旧机制：`src/updater.py::CONFIG_UPDATE_ENABLED = False`。
> 客户端不再识别、下载、提示任何 `_config` 包；发布脚本在开关关闭时会拒绝执行（`--force` 可强行发布）。
> 要恢复整条通道：把那个开关改成 `True`，随下一个完整版发出去即可——别的代码、脚本都不用动。
> `tools/updater_test.py` 会显式打开开关，保证备用逻辑一直是可用的（共 77 项，含停用态回归）。

下面是通道启用时的行为与用法（停用期间仅作说明）：

新增收录、修链接、改游戏名这类**不动程序**的改动，不用重打 exe、也不用重跑 CI 打 Linux 包：

```bash
python tools/config_release.py --notes 说明.md            # 自动 fix1、fix2…递增
python tools/config_release.py --fix 2 --notes 说明.md    # 指定修订号
python tools/config_release.py --dry-run                  # 只打包 + 打印计划
```

- 版本号写成 `1.2.0_fix1`（`version.env` 不动），比较语义 `1.2.0 < 1.2.0_fix1 < 1.3.0`。
- 产物 `SteamPatchLibrary_config_v1.2.0_fix1.7z`，只含 `config/` 与 `cache/headers/`，
  **全平台通用**（文件名带 `_config` 是客户端的识别标记）。
- 客户端行为：检测到后下载、校验体积 + SHA256，**就地覆盖配置目录并刷新列表，不替换程序、不重启**；
  旧文件备份到 `backups/config-update-<时间戳>/`，用户自建/导入的配置不会被动。
- 只对**同一主版本**的客户端生效：1.1.9 的用户仍会被引导去下 1.2.0 完整包
  （`fetch_latest` 会往前翻 Release，`version.json` 的 `full` 块是兜底）。
- 这条 Release 里会**一并挂上基版本三个完整包的链接**（不重传，只加 asset link）：
  ≤1.2.0 的客户端只认 Release 列表第一条、也不认识 `_config`，否则会把配置 7z 当完整包
  下载、解压找不到 exe 而报「更新失败」。老客户端因此照旧升到 1.2.0，新客户端仍优先拿配置包。
- 已应用的配置包版本记在 `cache/config_version.json`，所以同一个 fix 不会反复提示；
  SteamOS 端的播种也会避开它，不会用安装包里的旧配置把新配置盖回去。

## 快速开始

```bash
pip install -r requirements.txt
python main.py
```

打包单文件 exe：

```bash
python build.py            # 产出 dist/SteamPatchLibrary.exe（不带平台与版本号）
python build.py --onedir   # 目录形式，启动更快
```

`config/` 与 exe 同级，是**用户数据**，位于打包产物之外，可直接编辑。

版本号只有一处来源：仓库根的 [`version.env`](version.env)（`APP_VERSION=x.y.z`）。打包时自动嵌进程序，
界面「关于」、更新器、`tools/release.py` 全部读它——**代码里不再写死版本号**。
改版本用 `python tools/bump_version.py --patch`（或 `--minor` / `--major` / 直接给 `1.2.0`）。

## 配置格式

`config/<APPID>.json`，文件名即 APPID；以 `_` 开头的文件会被跳过（模板用）。完整示例见 [`config/_template.json`](config/_template.json)。

```json
{
  "appid": "367520",
  "name": "游戏名",
  "header": "",
  "installDir": "",
  "r18": false,
  "notes": "",
  "patches": [
    {
      "id": "language-pack",
      "name": "简体中文语言包",
      "type": "archive",
      "category": "language",
      "url": "https://example.com/patch.zip",
      "localFile": "",
      "target": "",
      "stripRoot": true,
      "backup": true,
      "enabled": true
    }
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `type` | `archive` 自动解压直装；`installer` 下载后由用户执行安装向导 |
| `category` | `language` / `r18` / `other`，仅影响徽标与筛选 |
| `url` / `localFile` | 网络地址与本地文件至少一个；「复用」勾选时优先本地、其次已下载副本 |
| `target` | 解压到游戏目录下的独立子文件夹，避免污染根目录 |
| `stripRoot` | 压缩包只含一层根目录时自动剥掉 |
| `backup` | 安装前备份被覆盖的文件，支持回滚 |
| `sha256` | 可选校验值；分卷补丁校验的是合并后的成品 |
| `parts` | 分卷压缩包（`.7z.001` / `.002` …）的各卷地址数组；写 2 项以上时点一次「下载并安装」就逐卷下载并自动合并，`url` 与 `parts[0]` 一致即可 |
| `needsProxy` | 强制提示「可能需要代理网络」 |
| `postNote` | 安装后提示用户手动执行的下一步 |
| 游戏级 `r18` | 游戏本体为成人内容，一般向档下整款隐藏 |
| 补丁级 `language` | 补丁适用的游戏语言（`japanese` / `schinese` / `tchinese` / `english` 等，也认 `日文`、`jp`、`zh-TW` 等写法）。装 **R18 补丁**前会与游戏当前语言比对，不一致就弹窗询问；留空表示不限定 |
| 补丁级 `requireLanguage` | 写 `true` 时，非 R18 分类的补丁（如日文原版游戏的汉化包）在安装前也做同样的语言核对 |
| 游戏级 `language` | 手工声明游戏语言，Steam 清单里读不到语言时用它兜底（非 Steam 安装、清单无该字段时有用） |

## 目录结构

```
src/            核心逻辑（download/install/备份回滚/头图/配置解析）
src/ui/         PySide6 界面（主窗口、卡片、对话框、简繁 i18n）
tools/          冒烟测试、端到端测试、打包核验与各来源的收录脚本
config/         本机补丁库配置（不入库；仓库只保留 `_template.json` 与 `README.md`）
version.env     版本号唯一来源（`APP_VERSION=x.y.z`，代码与打包脚本都读它）
version.json    最新版本信息（自动更新查版本时的兜底来源，由 tools/release.py 生成）
assets/         图标、7z 二进制、界面截图
sign.py         打包后代码签名（可选）
```

## 说明与免责

- 本程序**不提供任何补丁文件**，只负责按配置下载、解压、备份与安装；随安装包分发的 `config/` 是「去哪找、怎么装」的记录，补丁版权归原作者与发布方所有。
- 请自行确认所使用补丁的合法性与授权范围，尊重游戏厂商与汉化作者的版权；下载与安装行为由使用者自行决定并承担后果。
- 含成人内容的条目仅面向成年用户，请遵守所在地法律法规；不想看到这些内容，把内容模式切到「一般向」即可整款隐藏。
- 配置来自公开渠道的人工整理，可能随来源失效而失效；失效条目欢迎反馈（配置不入库、PR 不适用，维护者会随下次发版一并更新）。

## SteamOS / Linux 版

SteamOS 版目前由 CI 在真正的 Linux 上构建（PyInstaller 不支持交叉编译）：

- **AppImage**：`SteamPatchLibrary-linux-x64-v<版本>.AppImage`（约 78 MB）——
  单文件，`chmod +x` 后双击即可，**不需要装 libfuse2**（打包时用的静态 runtime），
  也不需要 Python / PySide6。用户数据放在 `~/.local/share/SteamPatchLibrary/`。
- **目录版**：`SteamPatchLibrary-linux-x64-v<版本>.tar.gz`，解压后跑 `./install-desktop.sh`。

数据目录若因曾用 `sudo` 启动而属了 root，启动时会抛 `[Errno 13]`（Python 3.11 的
`Path.stat()` 对 EACCES 不吞异常）。程序启动时会做一次真实写入探针：目录不可用就
自动回退到 `~/.local/share/SteamPatchLibrary` → `~/SteamPatchLibrary-data` → 临时目录，
并在日志写 `[警告]`；全都不可用时弹中文修复指引，不再让 bootloader 只报一行
`[PYI-xxx:ERROR]`。可用 `bash steamos/fix_deck_permissions.sh --apply` 诊断并修复，
或临时用 `XDG_DATA_HOME="$HOME/spl-data" ./xxx.AppImage` 换一个全新数据目录验证。

外置 SD 卡若以 root 身份挂载（路径形如 `/run/media/root/SteamLibrary`），是另一条
`[Errno 13]` 来源：启动扫描游戏库时 `os.stat()` 抛 EACCES，安装补丁往该库复制文件时
也会失败。程序现在会对每个游戏库做「可 stat + 可列目录」检查，跳过无权访问的库并在
日志写 `[Steam] 已跳过不可访问的游戏库：…`，不会再让窗口显示前就崩。根治是把库改成
当前用户所有：

```bash
sudo chown -R deck:deck /run/media/root/SteamLibrary
chmod -R u+rwX /run/media/root/SteamLibrary
```

诊断可执行 `bash steamos/fix_deck_permissions.sh`（自动列出 `/run/media`、`/media`、
`/mnt` 下的所有游戏库），或只查一个库：
`bash steamos/fix_deck_permissions.sh --game-dir /run/media/root/SteamLibrary`。

产物在 GitLab **CI/CD → Pipelines** 的 `build-steamos` 任务里下载（`.gitlab-ci.yml`）；
v1.1.7 起 AppImage 与 tar.gz 也会挂到 Release 附件，CI Job artifacts 仍保留一份。
这两份 Linux 包只供手动下载，客户端不会拿它们自更新（`parse_release` 只认 `.7z` / `.exe`）。
想自己编译：`bash steamos/install_appimage.sh`（Linux / Deck 桌面模式，一条命令出 AppImage 并装好启动器）。

Windows 版保持原样，SteamOS 版是**另外一份构建**：主要业务代码仍共用 `src/`，
`steamos/ui/deck_window.py` 继续继承共享主窗口（结构不动），差异只在：

- `steamos/ui/linux_profile.py` —— Linux **体系内**跨平台画像：游戏/桌面模式、KDE/GNOME、
  Wayland/X11、Flatpak/AppImage、分辨率与只读根；**不做 Windows 兼容**，因为 Windows UI 是单独一套。
- `steamos/ui/deck_theme.py` / `deck_window.py` —— 字体、QSS、尺寸与触控外观。
- `steamos/platform_shim.py` —— 运行时替换 7 个 Windows 专属的系统交互函数。
- `steamos/deps.py` —— 缺依赖时**自动安装**：Python 包建 venv 并重启，7-Zip / 中文字体 /
  `xdg-open` / 剪贴板 / Qt xcb 库按发行版自动补齐，失败给提示且不阻塞启动。
- `steamos/install_appimage.sh` + `steamos/packaging/` —— **AppImage 安装时自动编译**：
  一条命令完成依赖安装 → PyInstaller 编译 ELF → 组装 AppDir → 打出单文件 AppImage → 安装桌面启动器。

SteamOS 版不复制一份 `src/`：业务代码两个平台共用，差异都收在 `steamos/`
（自检会核对 `src/`、`main.py`、`build.py` 没有夹带 Linux 专属改动）。

PyInstaller 不支持跨平台编译，Windows 上编不出 Linux ELF，请用以下任一方式产出：

```bash
bash steamos/install_appimage.sh           # 一键：自动编译 + AppImage + 启动器（推荐）
bash steamos/build_linux.sh --package      # 只要原生 ELF + tar.gz
python -m steamos.deps --check             # 只读检查依赖与当前 Linux 画像（不安装）
python tools/verify_steamos.py             # 构建链自检（Windows/Linux 都能跑，38 项）
```

也可以推送 `steamos/` 或 `src/` 的改动触发 `.gitlab-ci.yml` 里的 `build-steamos` 任务，
或在 GitLab **CI/CD → Pipelines** 手动运行，从 Job artifacts 下载
`SteamPatchLibrary-linux-x64-v<版本>`。`.github/workflows/build-steamos.yml`
作为旧构建配方保留在仓库里，GitHub 上已不再执行。
详见 [`steamos/README.md`](steamos/README.md)。
