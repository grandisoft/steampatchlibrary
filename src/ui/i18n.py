"""界面简繁切换：内置字表 + 全局文本钩子（最简实现，零第三方依赖、零联网）。

三个要点：

1. **转换**：内置一份「简体 → 繁体」的字符对照表 `_PAIRS`（每组左右两侧逐字对应），
   运行时用 `str.translate` 逐字替换。不做分词、不做词义消歧——「干 / 台 / 里 / 复」
   这类多义字按界面上的常见用法各取一个；少数高频词（复制 / 复杂 …）另列整词例外，
   免得出现「復制」这种明显错字。
2. **接入**：`install()` 把 QLabel / QPushButton / QAction / QComboBox / setWindowTitle /
   日志 append 等文本 setter 包一层，写入时把简体原文留在对象上（`_i18n_apply`），
   真正显示的是转换后的文本。所以业务代码一行都不用改，之后新增的 setText 也自动生效。
3. **切换**：`refresh()` 遍历注册过的对象，一律**从简体原文重算**。
   原文恒定是简体，因此繁 → 简 → 繁 不会层层漂移。

只转换界面文案；`QLineEdit.setText`（用户输入 / 配置值）和 `QTableWidgetItem.setText`
（文件名等数据）刻意不接管，避免把数据本身改掉。
"""
from __future__ import annotations

import weakref

from ..settings import DEFAULT_LANGUAGE, LANG_HANS, LANG_HANT, VALID_LANGUAGES

LANG_LABELS = {LANG_HANS: "简", LANG_HANT: "繁"}

# 简体串 / 繁体串逐字对应，长度必须一致（_build() 会校验，长度不符只截断并记入 _WARNINGS）
_PAIRS: tuple[tuple[str, str], ...] = (
    ("补戏载装动录档选", "補戲載裝動錄檔選"),
    ("链页图会与标复后", "鏈頁圖會與標復後"),
    ("个头开认写压来内", "個頭開認寫壓來內"),
    ("库条并类请败归户", "庫條並類請敗歸戶"),
    ("对为径盘备这证导", "對為徑盤備這證導"),
    ("当过择区务缩优络", "當過擇區務縮優絡"),
    ("关资线点隐侧无设", "關資線點隱側無設"),
    ("没缓单级于数发视", "沒緩單級於數發視"),
    ("读该体从别记换实", "讀該體從別記換實"),
    ("见绿队顺滚结两厂", "見綠隊順滾結兩廠"),
    ("试进须运续让扫验", "試進須運續讓掃驗"),
    ("确错误识执题钮说", "確錯誤識執題鈕說"),
    ("旧调简带绝联处启", "舊調簡帶絕聯處啟"),
    ("测继统栏经纯盖汉", "測繼統欄經純蓋漢"),
    ("还项贴响声术态览", "還項貼響聲術態覽"),
    ("浏检连断杂锁删间", "瀏檢連斷雜鎖刪間"),
    ("懒语办帮击菜单错", "懶語辦幫擊菜單錯"),
    ("员议讲认识义问答", "員議講認識義問答"),
    ("软苹果脑存储备驱", "軟蘋果腦存儲備驅"),
    ("蓝红黄绿黑白灰颜", "藍紅黃綠黑白灰顏"),
    ("主题进度条队列等", "主題進度條隊列等"),
    ("待完成功失败重取游迹拟", "待完成功失敗重取遊跡擬"),
    ("消确按文件夹路径", "消確按文件夾路徑"),
    ("选择拖放缩解包密", "選擇拖放縮解包密"),
    ("码校验删除清空重", "碼校驗刪除清空重"),
    ("置默认恢复检查更", "置默認恢復檢查更"),
    ("新提示信息帮助文", "新提示信息幫助文"),
    ("档说明详情简体繁", "檔說明詳情簡體繁"),
    ("转换界面库列表搜", "轉換界面庫列表搜"),
    ("索筛排序头截图预", "索篩排序頭截圖預"),
    ("览滚动网络代理端", "覽滾動網絡代理端"),
    ("协议认证连超时原", "協議認證連超時原"),
    ("速剩余间份回滚恢", "速剩餘間份回滾恢"),
    ("复始权限管运退闭", "復始權限管運退閉"),
    ("启日志面板标签页", "啟日誌面板標籤頁"),
    ("签支持赞助捐赠反", "籤支持贊助捐贈反"),
    ("馈版权声明许可条", "饋版權聲明許可條"),
    ("款禁止转载分享传", "款禁止轉載分享傳"),
    ("播仅供学习交流使", "播僅供學習交流使"),
    ("用请勿商业途违者", "用請勿商業途違者"),
    ("自负提取码址粘", "自負提取碼址粘"),
    ("贴型号规格尺寸分", "貼型號規格尺寸分"),
    ("辨率画质音效存档", "辨率畫質音效存檔"),
    ("读角色装备技任务", "讀角色裝備技任務"),
    ("地图关卡战斗剧动", "地圖關卡戰鬥劇動"),
    ("画字幕配音修复汉", "畫字幕配音修復漢"),
    ("化组作者发布日期", "化組作者發布日期"),
    ("推荐收藏关注订阅", "推薦收藏關注訂閱"),
    ("评论赞轨闪创龙国", "評論贊軌閃創龍國"),
    ("战纪传侠剑兽将机", "戰紀傳俠劍獸將機"),
    ("团师军骑士气灵幻", "團師軍騎士氣靈幻"),
    ("梦境车轮转输键锋", "夢境車輪轉輸鍵鋒"),
    ("镇针门问题顾预频", "鎮針門問題顧預頻"),
    ("额风飞马鸟鱼长万", "額風飛馬鳥魚長萬"),
    ("几个们么谈话让", "幾個們麼談話讓"),
    ("显示设备摄麦扬桌", "顯示設備攝麥揚桌"),
    ("面快速图标系统台", "面快速圖標系統臺"),
    ("鼠键盘输入剪贴板", "鼠鍵盤輸入剪貼板"),
    ("进程服务防火墙杀", "進程服務防火牆殺"),
    ("毒安全浏览器网页", "毒安全瀏覽器網頁"),
    ("释放筛选框拖拽线", "釋放篩選框拖拽線"),
    ("程队列唯一位置类", "程隊列唯一位置類"),
    ("型空闲忙静默娱乐", "型空閒忙靜默娛樂"),
    ("龙腾虎跃经典传奇", "龍騰虎躍經典傳奇"),
    ("恶灵古堡生化危机", "惡靈古堡生化危機"),
    ("最终幻想勇者斗黑", "最終幻想勇者鬥黑"),
    ("暗之魂血源诅咒巫", "暗之魂血源詛咒巫"),
    ("师赛博朋克辐射变", "師賽博朋克輻射變"),
    # 下面几组由「系统 NLS 表 vs 本表」逐字比对补出来的漏字（界面文案里确实会用到）
    ("丢严临争产仓伤册决况", "丟嚴臨爭產倉傷冊決況"),
    ("准划则刚剥历参双吗唤", "準劃則剛剝歷參雙嗎喚"),
    ("围圆坏块坛宽尔尝尽层", "圍圓壞塊壇寬爾嘗盡層"),
    ("属幂应异张弹强总悬扩", "屬冪應異張彈強總懸擴"),
    ("护报拦挂挡挤损据撑暂", "護報攔掛擋擠損據撐暫"),
    ("构样横残毁毕汇溃滤状", "構樣橫殘毀畢匯潰濾狀"),
    ("独环现离种积称稳紧约", "獨環現離種積稱穩緊約"),
    ("纬纳绘给绪维综编缘脏", "緯納繪給緒維綜編緣臟"),
    ("脚脱节获触计讯访词询", "腳脫節獲觸計訊訪詞詢"),
    ("责账费赖辑边达迁远适", "責賬費賴輯邊達遷遠適"),
    ("逻遗钩销锯镜阀阶际随", "邏遺鉤銷鋸鏡閥階際隨"),
    ("难顶领驻齿龄里", "難頂領駐齒齡裡"),
)

# 整词例外：先整体替换，避免逐字转换后的错字（复 → 復 / 複 之争）
_TRAD_WORDS: tuple[tuple[str, str], ...] = (
    ("复制", "複製"),
    ("复数", "複數"),
    ("复选", "複選"),
    ("复杂", "複雜"),
    ("复合", "複合"),
    ("重复", "重複"),
    # 多义字按词定：签默认走「籤」（标签 / 页签），签名单独走「簽」；
    # 赞默认走「贊」（赞助），点赞 / 按赞走「讚」
    ("签名", "簽名"),
    ("点赞", "點讚"),
    ("按赞", "按讚"),
    ("备注", "備註"),
    ("向导", "嚮導"),
)

_WARNINGS: list[str] = []


def _build() -> tuple[dict[int, str], dict[int, str]]:
    s2t: dict[str, str] = {}
    t2s: dict[str, str] = {}
    for simp, trad in _PAIRS:
        if len(simp) != len(trad):
            _WARNINGS.append(f"对照表长度不一致：{simp} / {trad}")
        for a, b in zip(simp, trad):
            if a == b:
                continue          # 同形字不入表，省得白跑一趟 translate
            if a in s2t and s2t[a] != b:
                _WARNINGS.append(f"重复映射：{a} -> {s2t[a]} / {b}")
                continue
            s2t[a] = b
            t2s.setdefault(b, a)
    return (
        {ord(k): v for k, v in s2t.items()},
        {ord(k): v for k, v in t2s.items()},
    )


_S2T, _T2S = _build()
_TRAD_WORD_MAP = dict(_TRAD_WORDS)
_SIMP_WORD_MAP = {v: k for k, v in _TRAD_WORDS}

_language = DEFAULT_LANGUAGE
_installed = False
# WeakSet：控件销毁后自动出列，切换语言时不必手工清理
_registry: "weakref.WeakSet" = weakref.WeakSet()


# ------------------------------------------------------------------ 转换
def to_trad(text: str) -> str:
    """简体 → 繁体（逐字替换 + 少量整词例外）。"""
    if not text or text.isascii():
        return text
    for simp, trad in _TRAD_WORDS:
        if simp in text:
            text = text.replace(simp, trad)
    return text.translate(_S2T)


def to_simp(text: str) -> str:
    """繁体 → 简体（字表反向）。"""
    if not text or text.isascii():
        return text
    for trad, simp in _SIMP_WORD_MAP.items():
        if trad in text:
            text = text.replace(trad, simp)
    return text.translate(_T2S)


def convert(text: str) -> str:
    """按当前语言转换。简体模式下原样返回——源码字面量本来就是简体，
    不做反向转换，免得多义繁体字（例如数据里的游戏名）被改坏。"""
    return to_trad(text) if _language == LANG_HANT else text


def current() -> str:
    return _language


def is_traditional() -> bool:
    return _language == LANG_HANT


# ------------------------------------------------------------------ 注册 / 刷新
def _register(obj, apply_fn, key: str = "text") -> None:
    """给对象挂一个「按原文重设」的回调。

    同一个控件可能被多个 setter 注册（文本 / 提示 / 标题），所以按 key 分槽，
    否则后注册的会把先注册的覆盖掉。日志的 append 也用固定 key，反复追加不会
    把列表撑大。
    """
    try:
        slots = getattr(obj, "_i18n_apply", None)
        if not isinstance(slots, dict):
            slots = {}
            obj._i18n_apply = slots
        slots[key] = apply_fn
        _registry.add(obj)
    except (AttributeError, TypeError):     # 少数 C++ 包装对象不允许挂属性
        pass


def refresh() -> None:
    """把所有注册过的对象按简体原文重设一遍（切换语言时调用）。"""
    for obj in list(_registry):
        slots = getattr(obj, "_i18n_apply", None)
        if not isinstance(slots, dict):
            continue
        for apply_fn in list(slots.values()):
            try:
                apply_fn()
            except RuntimeError:            # 底层 C++ 对象已销毁
                continue


def set_language(lang: str, refresh_ui: bool = True) -> None:
    global _language
    if lang not in VALID_LANGUAGES:
        lang = DEFAULT_LANGUAGE
    if lang == _language:
        return
    _language = lang
    if refresh_ui:
        refresh()


# ------------------------------------------------------------------ 打补丁
def _patch_text_setter(cls, method: str = "setText") -> None:
    """QLabel / QPushButton / QAction 一类只有「一个字符串」的文本设置方法。

    QGroupBox 用的是 setTitle 而不是 setText，所以方法名可配。
    """
    orig = getattr(cls, method)

    def setter(self, text, *args, **kwargs):
        src = "" if text is None else str(text)
        wref = weakref.ref(self)

        def apply() -> None:
            obj = wref()
            if obj is not None:
                orig(obj, convert(src))

        _register(self, apply, method)
        return orig(self, convert(src), *args, **kwargs)

    setter.__name__ = method
    setter.__doc__ = orig.__doc__
    setattr(cls, method, setter)


def _patch_ctor(cls, setter: str = "setText", arg_index: int = 0) -> None:
    """接管「构造时就带文本」的写法：QLabel("设置") / QPushButton("关于")。

    这类写法走的是 C++ 构造函数，不会经过 Python 的 setText，所以单独包一层 __init__：
    把第 arg_index 个字符串参数转换后传下去，同时按原文登记，切换语言时能重设。
    """
    orig = cls.__init__

    def __init__(self, *args, **kwargs):
        src = None
        if len(args) > arg_index and isinstance(args[arg_index], str):
            src = args[arg_index]
            args = args[:arg_index] + (convert(src),) + args[arg_index + 1:]
        orig(self, *args, **kwargs)
        if src is not None:
            wref = weakref.ref(self)

            def apply() -> None:
                obj = wref()
                if obj is not None:
                    # 走 patch 后的 setter：它会按当前语言重新转换并刷新注册信息
                    getattr(obj, setter)(src)

            _register(self, apply, setter)

    __init__.__doc__ = orig.__doc__
    cls.__init__ = __init__


def _patch_placeholder() -> None:
    from PySide6.QtWidgets import QLineEdit

    orig = QLineEdit.setPlaceholderText

    def setPlaceholderText(self, text):              # noqa: N802
        src = "" if text is None else str(text)
        wref = weakref.ref(self)

        def apply() -> None:
            obj = wref()
            if obj is not None:
                orig(obj, convert(src))

        _register(self, apply, "placeholder")
        return orig(self, convert(src))

    QLineEdit.setPlaceholderText = setPlaceholderText


def _patch_window_title() -> None:
    from PySide6.QtWidgets import QWidget

    orig = QWidget.setWindowTitle
    orig_tip = QWidget.setToolTip

    def setWindowTitle(self, text):                  # noqa: N802
        src = "" if text is None else str(text)
        wref = weakref.ref(self)

        def apply() -> None:
            obj = wref()
            if obj is not None:
                orig(obj, convert(src))

        _register(self, apply, "title")
        return orig(self, convert(src))

    def setToolTip(self, text):                      # noqa: N802
        src = "" if text is None else str(text)
        wref = weakref.ref(self)

        def apply() -> None:
            obj = wref()
            if obj is not None:
                orig_tip(obj, convert(src))

        _register(self, apply, "tip")
        return orig_tip(self, convert(src))

    QWidget.setWindowTitle = setWindowTitle
    QWidget.setToolTip = setToolTip


def _patch_combo() -> None:
    from PySide6.QtWidgets import QComboBox

    orig_add = QComboBox.addItem
    orig_insert = QComboBox.insertItem
    orig_set_item = QComboBox.setItemText
    orig_clear = QComboBox.clear

    def _sources(combo) -> list:
        items = getattr(combo, "_i18n_items", None)
        if items is None:
            items = [""] * combo.count()
            combo._i18n_items = items
        return items

    def _bind(combo) -> None:
        wref = weakref.ref(combo)

        def apply() -> None:
            obj = wref()
            if obj is None:
                return
            for i, src in enumerate(getattr(obj, "_i18n_items", [])):
                if i < obj.count():
                    orig_set_item(obj, i, convert(src))

        _register(combo, apply, "combo")

    def addItem(self, *args):                        # noqa: N802
        if args and isinstance(args[0], str):
            src = args[0]
            idx = self.count()
            result = orig_add(self, convert(src), *args[1:])
            items = _sources(self)
            if len(items) <= idx:
                items.extend([""] * (idx + 1 - len(items)))
            items[idx] = src
            _bind(self)
            return result
        return orig_add(self, *args)

    def insertItem(self, *args):                     # noqa: N802
        # insertItem(index, text[, userData])：仅处理第二个参数是字符串的形式
        if len(args) >= 2 and isinstance(args[1], str):
            index, src = args[0], args[1]
            result = orig_insert(self, index, convert(src), *args[2:])
            items = _sources(self)
            items.insert(index, src)
            _bind(self)
            return result
        return orig_insert(self, *args)

    def setItemText(self, index, text):              # noqa: N802
        src = "" if text is None else str(text)
        items = _sources(self)
        if 0 <= index < len(items):
            items[index] = src
        _bind(self)
        return orig_set_item(self, index, convert(src))

    def clear(self):                                 # noqa: N802
        self._i18n_items = []
        return orig_clear(self)

    QComboBox.addItem = addItem
    QComboBox.insertItem = insertItem
    QComboBox.setItemText = setItemText
    QComboBox.clear = clear


def _patch_log_view() -> None:
    """日志控件：逐行保存简体原文，切换语言时整块重排。"""
    from PySide6.QtWidgets import QPlainTextEdit, QTextEdit

    def make_append(orig, plain: bool):
        def append(self, text, *args, **kwargs):      # noqa: N802
            src = "" if text is None else str(text)
            lines = getattr(self, "_i18n_lines", None)
            if lines is None:
                # 首次接管时把已有内容当成原文收进来
                existing = self.toPlainText()
                lines = existing.split("\n") if existing else []
                self._i18n_lines = lines
            lines.append(src)
            wref = weakref.ref(self)

            def apply() -> None:
                obj = wref()
                if obj is None:
                    return
                data = getattr(obj, "_i18n_lines", [])
                obj.setPlainText("\n".join(convert(x) for x in data))
                bar = obj.verticalScrollBar()
                bar.setValue(bar.maximum())

            _register(self, apply, "log")
            return orig(self, convert(src), *args, **kwargs)

        return append

    def make_clear(orig):
        def clear(self):                              # noqa: N802
            self._i18n_lines = []
            return orig(self)

        return clear

    QTextEdit.append = make_append(QTextEdit.append, plain=False)
    QPlainTextEdit.appendPlainText = make_append(QPlainTextEdit.appendPlainText, plain=True)
    QTextEdit.clear = make_clear(QTextEdit.clear)
    QPlainTextEdit.clear = make_clear(QPlainTextEdit.clear)


def _patch_header_labels() -> None:
    from PySide6.QtWidgets import QTableWidget

    orig = QTableWidget.setHorizontalHeaderLabels

    def setHorizontalHeaderLabels(self, labels):     # noqa: N802
        src = list(labels or [])
        wref = weakref.ref(self)

        def apply() -> None:
            obj = wref()
            if obj is not None:
                orig(obj, [convert(x) for x in src])

        _register(self, apply, "header")
        return orig(self, [convert(x) for x in src])

    QTableWidget.setHorizontalHeaderLabels = setHorizontalHeaderLabels


def install(language: str = DEFAULT_LANGUAGE) -> None:
    """安装全局文本钩子（幂等）。必须在创建界面之前调用。"""
    global _installed, _language
    if language in VALID_LANGUAGES:
        _language = language
    if _installed:
        return

    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import (
        QCheckBox,
        QGroupBox,
        QLabel,
        QPushButton,
        QRadioButton,
        QToolButton,
    )

    for cls in (QLabel, QPushButton, QCheckBox, QRadioButton, QToolButton, QAction):
        _patch_text_setter(cls)
    _patch_text_setter(QGroupBox, "setTitle")
    # 构造函数带文本的写法（QLabel("设置") 这类在源码里占绝大多数）
    for cls in (QLabel, QPushButton, QCheckBox, QRadioButton, QAction):
        _patch_ctor(cls)
    _patch_ctor(QGroupBox, "setTitle")
    _patch_placeholder()
    _patch_window_title()
    _patch_combo()
    _patch_log_view()
    _patch_header_labels()
    _installed = True
