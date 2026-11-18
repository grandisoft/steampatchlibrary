"""后台线程：下载+安装补丁、异步抓取游戏头图。UI 线程永不被阻塞。"""
from __future__ import annotations

import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..downloader import (
    DownloadCancelled,
    DownloadError,
    adopt_local_image,
    download,
    fetch_image,
    human_size,
    human_speed,
    resolve_local_path,
    sha256_file,
)
from ..archiveorg import resolve_direct_urls
from ..header_sources import HeaderCandidate
from ..installer import InstallError, install_archive
from .. import local_add, multipart, repo_sync, updater
from ..models import PatchEntry, PatchState
from ..netproxy import mirror_urls
from ..settings import Settings


class PatchWorker(QThread):
    """一次补丁安装任务。

    补丁包来源优先级（由界面「复用」开关控制）：
      勾选复用   -> localFile 本地文件 > downloads/<APPID>/ 已有副本 > 网络下载
      不勾选复用 -> 忽略本地文件与已有副本，强制从 url 重新下载
    """

    log = Signal(str)
    progress = Signal(int, str)              # 百分比, 状态文字
    state = Signal(str, str, str)            # patch.id, PatchState.value, 说明
    finished = Signal(bool, str)             # 是否成功, 结果摘要
    installer_ready = Signal(str, str)       # patch.id, 安装包路径（交给主线程弹确认框）

    def __init__(
        self,
        patch: PatchEntry,
        game_dir: Path,
        cache_root: Path,
        downloads_root: Path,
        *,
        reuse: bool = True,
        root: Path | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.patch = patch
        self.game_dir = Path(game_dir)
        self.cache_root = Path(cache_root)
        self.downloads_root = Path(downloads_root)
        self.root = Path(root) if root else self.downloads_root.parent
        self.reuse = reuse
        settings = Settings.load(self.root)
        self.proxies = settings.proxies()
        self.prefer_aria2 = settings.prefer_aria2
        self._cancel = threading.Event()
        self.result_summary = ""
        # installer 类型需要等用户在弹窗里做决定，才能结束任务并继续队列
        self.user_decision: threading.Event | None = None

    def cancel(self) -> None:
        self._cancel.set()
        if self.user_decision is not None:
            self.user_decision.set()
        self.log.emit("已请求取消，正在中止当前任务 …")

    @property
    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def _check_cancel(self) -> bool:
        return self._cancel.is_set()

    def _on_progress(self, done: int, total: int, speed: float) -> None:
        percent = int(done * 70 / total) if total else 0
        text = (f"下载中 {human_size(done)}"
                + (f" / {human_size(total)}" if total else "")
                + f"  ·  {human_speed(speed)}")
        self.progress.emit(min(percent, 70), text)

    def _part_progress(self, index: int, count: int):
        """把第 index 卷的进度映射到总进度条的 0~68% 区间里。"""
        span = 68 / max(count, 1)
        base = index * span

        def report(done: int, total: int, speed: float) -> None:
            ratio = (done / total) if total else 0
            percent = int(base + ratio * span)
            text = (f"下载分卷 {index + 1}/{count} · {human_size(done)}"
                    + (f" / {human_size(total)}" if total else "")
                    + f"  ·  {human_speed(speed)}")
            self.progress.emit(min(percent, 68), text)

        return report

    def _multipart_join_progress(self, count: int):
        def report(copied: int, total: int) -> None:
            ratio = (copied / total) if total else 1
            self.progress.emit(int(68 + ratio * 3), f"正在合并 {count} 个分卷 …")

        return report

    def _resolve_multipart(self, dest_dir: Path) -> tuple[Path, str]:
        """分卷补丁：逐卷下载 -> 合并成一个压缩包 -> 校验 SHA256。

        「复用」勾选时，已合并且校验通过的成品直接复用，不再重下各卷。
        """
        patch = self.patch
        count = len(patch.parts)
        force = not self.reuse
        base = multipart.joined_name(patch.parts)
        final_path = dest_dir / base

        if final_path.exists() and not force:
            if patch.sha256:
                self.log.emit("发现已合并的补丁包，正在校验 SHA256 …")
                if sha256_file(final_path, self._check_cancel).lower() == patch.sha256:
                    size = final_path.stat().st_size
                    self.progress.emit(70, f"已复用合并包 {final_path.name}（{human_size(size)}）")
                    self.log.emit(f"合并包校验通过，跳过下载（{human_size(size)}）")
                    return final_path, "已下载副本"
                self.log.emit("已合并的包校验不通过，重新下载各分卷")
                final_path.unlink(missing_ok=True)
            else:
                size = final_path.stat().st_size
                self.log.emit(f"发现已合并的补丁包，跳过下载（{human_size(size)}）")
                return final_path, "已下载副本"
        elif force and final_path.exists():
            final_path.unlink(missing_ok=True)

        self.log.emit(f"该补丁为分卷压缩包（共 {count} 卷），将逐卷下载后自动合并：{base}")
        part_paths: list[Path] = []
        for idx, url in enumerate(patch.parts):
            if self.is_cancelled:
                raise DownloadCancelled()
            name = multipart.part_name_from_url(url, idx)
            self.log.emit(f"[分卷 {idx + 1}/{count}] {name}")
            try:
                result = download(
                    url,
                    dest_dir,
                    progress_cb=self._part_progress(idx, count),
                    cancel_cb=self._check_cancel,
                    log_cb=self.log.emit,
                    filename_hint=name,
                    force=force,
                    proxies=self.proxies,
                    prefer_aria2=self.prefer_aria2,
                )
            except DownloadCancelled:
                raise
            except DownloadError as exc:
                raise DownloadError(
                    f"第 {idx + 1}/{count} 卷（{name}）下载失败：{exc}"
                ) from exc
            part_paths.append(result.path)

        missing = [p.name for p in part_paths if not p.is_file()]
        if missing:
            raise DownloadError("分卷下载不完整：" + "、".join(missing))

        self.progress.emit(68, f"正在合并 {count} 个分卷 …")
        try:
            size = multipart.join_files(
                part_paths,
                final_path,
                progress_cb=self._multipart_join_progress(count),
                cancel_cb=self._check_cancel,
                log_cb=self.log.emit,
            )
        except multipart.MultipartCancelled:
            raise DownloadCancelled()
        except multipart.MultipartError as exc:
            raise DownloadError(f"分卷合并失败：{exc}") from exc

        if patch.sha256:
            self.log.emit("正在校验合并包的 SHA256 …")
            actual = sha256_file(final_path, self._check_cancel).lower()
            if actual != patch.sha256:
                final_path.unlink(missing_ok=True)
                raise DownloadError(
                    "合并后的补丁包 SHA256 校验失败，文件已删除；"
                    "请检查各分卷是否完整、配置里的 sha256 是否正确"
                )

        # 各卷已无用，删掉省空间（用回滚/重下都不需要它们）
        for path in part_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self.log.emit(f"分卷已合并为 {final_path.name}（{human_size(size)}），各卷已清理")
        return final_path, "网络下载（分卷合并）"

    def _resolve_package(self, appid: str, dest_dir: Path) -> tuple[Path, str]:
        """确定本次使用的补丁包文件，返回 (路径, 来源说明)。"""
        patch = self.patch

        # Archive.org 条目页：先读条目文件清单，把真实补丁包直链放到下载队列最前。
        # 解析不到直链时不把 HTML 页面当补丁包下载，直接提示改用手动流程。
        archive_urls: list[str] = []
        if patch.is_archive_item:
            archive_urls = resolve_direct_urls(
                patch.url, proxies=self.proxies, log_cb=self.log.emit
            )
            if not archive_urls:
                raise DownloadError(
                    "无法自动取得 Archive.org 条目里的补丁包直链（网络不可达，"
                    "或该条目没有公开的压缩包文件）。\n"
                    "推荐在 DOWNLOAD OPTIONS → SHOW ALL 里查到真实文件名，把配置的 url "
                    "改成 https://archive.org/download/<条目ID>/<文件名> 这种单文件直链后重试；"
                    "也可点「复制链接并打开下载页」手动下载，再把本地包路径填进 localFile。"
                )

        # 非直链来源（云盘 / 官网补丁页）：下载到的只是网页，必须由用户手动取得补丁包
        if patch.is_netdisk:
            if patch.local_file:
                local = resolve_local_path(patch.local_file, self.root)
                if local is not None:
                    self.log.emit(f"复用本地补丁包：{local}")
                    if patch.sha256:
                        self.log.emit("正在校验本地文件 SHA256 …")
                        if sha256_file(local, self._check_cancel).lower() != patch.sha256:
                            raise DownloadError(f"本地文件 SHA256 校验失败：{local}")
                    size = local.stat().st_size
                    self.progress.emit(70, f"已复用本地文件 {local.name}（{human_size(size)}）")
                    return local, "本地文件"
            raise DownloadError(
                "该补丁没有公开直链，需要手动下载。请先点「复制链接并打开下载页」"
                "在网盘客户端、官网或金山文档下载页取得补丁包，再点「选择文件并安装」"
                "选中它（程序会自动归档到 downloads/<APPID>/），然后重试安装。"
            )

        if self.reuse and patch.local_file:
            local = resolve_local_path(patch.local_file, self.root)
            if local is not None:
                self.log.emit(f"复用本地补丁包：{local}")
                if patch.sha256:
                    self.log.emit("正在校验本地文件 SHA256 …")
                    if sha256_file(local, self._check_cancel).lower() != patch.sha256:
                        raise DownloadError(f"本地文件 SHA256 校验失败：{local}")
                size = local.stat().st_size
                self.progress.emit(70, f"已复用本地文件 {local.name}（{human_size(size)}）")
                return local, "本地文件"
            self.log.emit(
                f"[提醒] localFile 指向的文件不存在，改用网络下载：{patch.local_file}"
            )

        # 分卷压缩包：点一次按钮，逐卷下载后自动合并
        if patch.is_multipart:
            return self._resolve_multipart(dest_dir)

        if not patch.url:
            raise DownloadError(
                "没有可用的补丁包：未配置 url，且未勾选复用（或 localFile 文件不存在）"
            )

        self.log.emit(f"补丁包归档目录：{dest_dir}")
        urls = patch.all_urls
        if archive_urls:
            # 条目页本身是 HTML，不能当补丁包下载；只保留解析出的直链 + 显式备用地址
            urls = list(dict.fromkeys(
                archive_urls + [u for u in urls if u != patch.url]
            ))
        # 历史配置里仍有大量 GitHub Releases 直链：直连在部分网络下会被重置，
        # 追加镜像作为最后一道兜底（GitLab 链接不会套 GitHub 镜像），
        # 用户不必专程去设置里配代理。
        if patch.is_official:
            for original in list(urls):
                for mirrored in mirror_urls(original):
                    if mirrored not in urls:
                        urls.append(mirrored)
        last_exc: Exception | None = None
        for idx, u in enumerate(urls):
            # 主地址之后的备用地址：强制重新下载，避免跨镜像复用上一条残留的 .part 导致损坏
            try:
                if idx > 0:
                    self.log.emit(
                        f"[备用地址 {idx}/{len(urls) - 1}] 主地址不可用，改用：{u}"
                    )
                result = download(
                    u,
                    dest_dir,
                    progress_cb=self._on_progress,
                    cancel_cb=self._check_cancel,
                    log_cb=self.log.emit,
                    sha256=patch.sha256,
                    force=(idx > 0) or (not self.reuse),
                    proxies=self.proxies,
                    prefer_aria2=self.prefer_aria2,
                )
                if idx > 0:
                    self.log.emit("备用地址下载成功。")
                self.log.emit(f"补丁包已保存到：{result.path}")
                self.log.emit(f"提示：把该路径填入配置的 localFile，即可离线复用不再联网。")
                return result.path, "网络下载" if not result.reused_cache else "已下载副本"
            except DownloadError as exc:
                last_exc = exc
                self.log.emit(f"[备用地址 {idx + 1}] 失败：{exc}")
                continue
        raise DownloadError(
            f"所有下载地址（共 {len(urls)} 个）均失败：" + (str(last_exc) if last_exc else "未知错误")
        )

    def run(self) -> None:
        patch = self.patch
        pid = patch.id
        success = False
        summary = ""
        try:
            game = patch.game
            appid = game.appid if game else "unknown"
            dest_dir = self.downloads_root / appid
            dest_dir.mkdir(parents=True, exist_ok=True)

            self.state.emit(pid, PatchState.DOWNLOADING.value, "正在准备补丁包")
            self.log.emit(f"=== 开始处理补丁：{patch.name} ===")
            self.progress.emit(0, "准备补丁包 …")

            package, source_text = self._resolve_package(appid, dest_dir)
            if self.is_cancelled:
                raise DownloadCancelled()

            if patch.type.value == "installer":
                self.state.emit(pid, PatchState.WAITING_USER.value, "等待用户执行安装程序")
                self.progress.emit(100, "安装包已就绪，请在弹窗中确认运行")
                self.log.emit(f"安装包已就绪（来源：{source_text}），等待用户执行安装向导。")
                self.user_decision = threading.Event()
                self.installer_ready.emit(pid, str(package))
                # 主线程会弹出确认框，用户决定（或取消任务）后 set 这个事件
                self.user_decision.wait()
                if self.is_cancelled:
                    raise DownloadCancelled()
                self.state.emit(pid, PatchState.DONE.value, "已交由用户处理")
                success = True
                summary = f"安装包已就绪：{package.name}（{source_text}）"
            else:
                self.state.emit(pid, PatchState.INSTALLING.value, "正在解压安装")
                self.progress.emit(72, "正在解压并写入游戏目录 …")
                install_result = install_archive(
                    patch,
                    self.game_dir,
                    package,
                    self.cache_root,
                    log_cb=self.log.emit,
                    cancel_cb=self._check_cancel,
                )
                self.state.emit(pid, PatchState.DONE.value, "已安装")
                self.progress.emit(100, "安装完成")
                summary = (f"已安装 {install_result.files_written} 个文件"
                           + (f"，备份 {install_result.files_backed_up} 个" if install_result.backup_dir else "")
                           + f"（来源：{source_text}）")
                for warning in install_result.warnings:
                    self.log.emit(f"[提醒] {warning}")
                if patch.post_note:
                    summary += f"；下一步：{patch.post_note}"
                    self.log.emit(f"[下一步] {patch.post_note}")
                self.log.emit(f"=== 完成：{patch.name} · {summary} ===")
                success = True

        except DownloadCancelled:
            self.state.emit(pid, PatchState.IDLE.value, "已取消")
            self.progress.emit(0, "已取消")
            summary = "任务已取消"
            self.log.emit("=== 任务已取消 ===")
        except (DownloadError, InstallError, OSError) as exc:
            self.state.emit(pid, PatchState.ERROR.value, "失败")
            self.progress.emit(0, "出错")
            summary = str(exc)
            self.log.emit(f"[错误] {exc}")
        except Exception as exc:  # noqa: BLE001 - 兜底，避免后台线程静默崩溃
            self.state.emit(pid, PatchState.ERROR.value, "失败")
            self.progress.emit(0, "出错")
            summary = f"未预期的错误：{exc}"
            self.log.emit(f"[错误] {summary}")
            self.log.emit(traceback.format_exc(limit=6))
        finally:
            self.result_summary = summary
            self.finished.emit(success, summary)


class HeaderLoader(QThread):
    """异步获取头图，按 本地 → Steam → SteamDB → 其他第三方 逐级回退。

    两种模式：
      persistent=False（默认）  构造即排队，处理完 items 后结束，兼容一次性批量加载。
      persistent=True（界面用）  构造时只登记候选链、不排任何任务，线程常驻等待；
          主线程用 set_visible() 提交「当前可视区域的 APPID 顺序」，线程永远
          优先处理这批，滚动后新区域插到队首、旧区域降到队尾，非可视区游戏
          永远不发网络请求 —— 这就是列表头图的懒加载。
    """

    loaded = Signal(str, str, str)   # appid, 本地文件路径, 来源级别
    all_done = Signal()              # 队列清空（懒加载模式下每轮空闲都会触发）

    def __init__(
        self,
        items: list[tuple[str, list[HeaderCandidate], Path]],
        parent=None,
        proxies: dict | None = None,
        *,
        persistent: bool = False,
    ):
        super().__init__(parent)
        self.proxies = proxies or {}
        self._persistent = persistent
        self._cond = threading.Condition()
        self._stop = False
        self._plans: dict[str, tuple[list[HeaderCandidate], Path]] = {}
        self._cursor: dict[str, int] = {}      # 让位后下次从第几个候选继续
        self._order: list[str] = []            # 待处理顺序，可视区在前
        self._visible: set[str] = set()        # 最近一次可视区（含已完成的）
        self._done: set[str] = set()
        self._active: str | None = None
        self._idle_notified = False
        self.register(items, queue=not persistent)

    # ------------------------------------------------------------- 调度接口
    def register(
        self, items: list[tuple[str, list[HeaderCandidate], Path]], *, queue: bool = True
    ) -> None:
        """登记候选链；queue=False 表示只登记、不排队（等可视区调度）。"""
        with self._cond:
            for key, candidates, dest in items:
                if key in self._plans:
                    continue
                self._plans[key] = (list(candidates), Path(dest))
                self._cursor[key] = 0
                if queue and key not in self._done:
                    self._order.append(key)
            if queue and self._order:
                self._idle_notified = False
                self._cond.notify_all()

    def set_visible(self, appids: list[str]) -> None:
        """把当前可视区域的 APPID 顺序提到队首（可从 UI 线程安全调用）。"""
        with self._cond:
            self._visible = {k for k in appids if k in self._plans}
            wanted = [
                k for k in appids
                if k in self._plans and k not in self._done and k != self._active
            ]
            wanted_set = set(wanted)
            rest = [k for k in self._order if k not in wanted_set and k not in self._done]
            self._order = wanted + rest
            if wanted:
                self._idle_notified = False
                self._cond.notify_all()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()   # 唤醒空闲 wait，避免关闭窗口时干等

    def _take_locked(self) -> str | None:
        while self._order:
            key = self._order[0]
            if key in self._done or key == self._active or key not in self._plans:
                self._order.pop(0)
                continue
            return key
        return None

    def _should_yield(self, key: str) -> bool:
        """当前任务已滚出可视区、且队列里有可视区任务在等 —— 让出线程。"""
        if not self._persistent or key in self._visible:
            return False
        with self._cond:
            return any(k in self._visible for k in self._order)

    # ------------------------------------------------------------- 线程主体
    @staticmethod
    def _try(cand: HeaderCandidate, dest: Path, proxies: dict) -> Path | None:
        if cand.path is not None:
            return adopt_local_image(cand.path, dest)
        return fetch_image(cand.url, dest, proxies=proxies)

    def _process(self, key: str) -> bool:
        """处理一个任务，返回是否完成；False 表示让位、稍后继续。"""
        candidates, dest = self._plans[key]
        with self._cond:
            start = self._cursor.get(key, 0)
        for idx in range(start, len(candidates)):
            if self._stop:
                return True
            cand = candidates[idx]
            # 本地候选几乎零成本，先做完；只有网络候选才需要让位
            if cand.path is None and self._should_yield(key):
                with self._cond:
                    self._cursor[key] = idx
                return False
            try:
                path = self._try(cand, dest, self.proxies)
            except Exception:  # noqa: BLE001 - 单个来源失败继续下一个
                continue
            if path:
                if not self._stop:
                    self.loaded.emit(key, str(path), cand.level)
                return True
        return True

    def run(self) -> None:
        while True:
            idle_emit = False
            finish = False
            with self._cond:
                while True:
                    if self._stop:
                        finish = True
                        break
                    key = self._take_locked()
                    if key is not None:
                        self._order.remove(key)
                        self._active = key
                        self._idle_notified = False
                        break
                    if not self._persistent:
                        finish = True
                        idle_emit = True
                        break
                    if not self._idle_notified:
                        self._idle_notified = True
                        idle_emit = True
                    self._cond.wait()
            if idle_emit:
                self.all_done.emit()
            if finish:
                return

            completed = self._process(key)
            with self._cond:
                self._active = None
                if completed:
                    self._done.add(key)
                    self._cursor.pop(key, None)
                else:
                    self._order.append(key)   # 让位的任务降到队尾


class AddEntryWorker(QThread):
    """「本地添加」后台任务：反查 APPID → 刮削资料 → 归档补丁包 → 写配置。

    刮削要访问 Steam 商店，归档可能跨盘搬大文件，所以全部放到线程里，
    向导界面只显示日志与进度，不会被卡住。取消只发生在「写配置之前」，
    一旦开始归档就让它做完，避免出现半成品配置或丢包。
    """

    log = Signal(str)
    done = Signal(bool, str, str)   # 是否成功, 结果摘要, 最终 APPID

    def __init__(self, request: local_add.AddEntryRequest, parent=None):
        super().__init__(parent)
        self.request = request
        self.result: local_add.AddEntryResult | None = None
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()
        self.log.emit("已请求取消本地添加 …")

    @property
    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:
        logs: list[str] = []

        def emit(message: str) -> None:
            logs.append(message)
            self.log.emit(message)

        try:
            result = local_add.perform_add(
                self.request, log=emit, sink=logs, cancel_cb=self._cancel.is_set
            )
            self.result = result
            name = result.meta.name if result.meta else ""
            summary = (
                f"配置已{'追加到' if result.appended else '生成'} {result.config_path.name}；"
                f"新增 {result.added_count} 个补丁；游戏名：「{name}」"
                + ("；头图已刮削" if result.meta and result.meta.header_file else "")
            )
            self.done.emit(True, summary, result.appid)
        except local_add.AddEntryCancelled:
            self.done.emit(False, "已取消，未改动任何配置文件。", "")
        except (ValueError, OSError) as exc:
            self.log.emit(f"[错误] {exc}")
            self.done.emit(False, f"生成配置失败：{exc}", "")
        except Exception as exc:  # noqa: BLE001 - 兜底，避免后台线程静默崩溃
            self.log.emit(f"[错误] 未预期的错误：{exc}")
            self.log.emit(traceback.format_exc(limit=6))
            self.done.emit(False, f"生成配置失败：{exc}", "")


class RepoSyncWorker(QThread):
    """启动时 / 手动触发的配置库同步：从 GitLab 仓库补齐本地缺失的配置。

    只在后台跑，界面不受影响；网络不通时安静失败，只往日志写一行说明。
    只写本地没有的 APPID，已有配置一律不覆盖（可能被用户改过）。
    """

    log = Signal(str)
    progress = Signal(int, int)      # 已完成份数, 总份数
    done = Signal(bool, str, list)   # 是否成功, 结果摘要, 新增的 APPID 列表

    def __init__(self, config_dir: Path, proxies: dict | None = None, parent=None):
        super().__init__(parent)
        self.config_dir = Path(config_dir)
        self.proxies = proxies or {}
        self.result: repo_sync.SyncResult | None = None
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            result = repo_sync.sync_missing(
                self.config_dir,
                proxies=self.proxies,
                log=self.log.emit,
                progress=lambda done, total: self.progress.emit(done, total),
                cancel=self._cancel.is_set,
            )
        except Exception as exc:  # noqa: BLE001 - 线程里兜底，别静默崩掉
            self.log.emit(f"[配置同步] 未预期的错误：{exc}")
            self.log.emit(traceback.format_exc(limit=6))
            self.done.emit(False, f"配置同步失败：{exc}", [])
            return
        self.result = result
        self.done.emit(result.ok, result.message, list(result.fetched))


class UpdateCheckWorker(QThread):
    """查 Release 频道有没有新版本。启动时跑一次，用户手动点「检查更新」也走这里。"""

    log = Signal(str)
    done = Signal(bool, object, str, str)   # ok, ReleaseInfo|None, 来源, 提示

    def __init__(self, proxies: dict | None = None, parent=None, local: str = ""):
        super().__init__(parent)
        self.proxies = proxies or {}
        # 本机用于比较的版本号：程序版本与已应用的仅配置包版本取较新的那个
        self.local = local

    def run(self) -> None:
        try:
            result = updater.fetch_latest(self.proxies, local=self.local)
        except Exception as exc:  # noqa: BLE001 - 线程里兜底
            self.log.emit(f"[更新] 检查失败：{exc}")
            self.done.emit(False, None, "", f"检查更新失败：{exc}")
            return
        if not result.ok:
            self.log.emit(f"[更新] {result.message}")
        self.done.emit(result.ok, result.info, result.source, result.message)


class UpdateDownloadWorker(QThread):
    """下载新版本安装包：多源回退 + 断点续传，边下边报进度；取消就删掉半截文件。"""

    log = Signal(str)
    progress = Signal(int, int)
    done = Signal(bool, str, str)           # ok, 提示, 本地文件路径

    def __init__(self, info, target: Path, proxies: dict | None = None, parent=None):
        super().__init__(parent)
        self.info = info
        self.target = Path(target)
        self.proxies = proxies or {}
        self._cancel = threading.Event()
        self._last_emit = 0.0

    def cancel(self) -> None:
        self._cancel.set()

    def _emit_progress(self, done: int, total: int) -> None:
        # 限流：最多 12 次/秒，免得信号把 UI 线程灌满
        now = time.monotonic()
        if now - self._last_emit < 0.08 and done != total:
            return
        self._last_emit = now
        self.progress.emit(done, total)

    def run(self) -> None:
        try:
            path = updater.download_asset(
                self.info, self.target, self.proxies,
                progress=self._emit_progress, cancel=self._cancel.is_set,
                log=self.log.emit,
            )
        except updater.UpdateError as exc:
            self.done.emit(False, str(exc), "")
            return
        except Exception as exc:  # noqa: BLE001
            self.done.emit(False, f"更新包下载失败：{exc}", "")
            return
        kind = "配置包" if getattr(self.info, "is_config_only", False) else "安装包"
        self.done.emit(True, f"{kind}已下载并通过校验。", str(path))
