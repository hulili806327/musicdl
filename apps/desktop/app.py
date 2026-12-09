'''
Function:
    MusicDL 桌面版（深色界面，视觉对齐仓库自带 Web 播放器）
Notes:
    - 搜索是流式的：每个音源独立线程，谁先回来谁先上屏，不再被最慢的源拖住
    - 内置播放器（QtMultimedia），直链播不了时自动下载到本地缓存再播
    - 搜索 / 下载 / 封面加载都不占用 UI 线程
'''

import os
import sys
import json
import time
import queue
import threading
import tempfile
import traceback

import requests
import urllib3

from PyQt5.QtCore import (
    Qt, QThread, QTimer, QUrl, QObject, QRunnable, QThreadPool,
    QStandardPaths, pyqtSignal, QRectF
)
from PyQt5.QtGui import (
    QIcon, QFont, QPixmap, QImage, QPainter, QPainterPath, QColor,
    QLinearGradient, QBrush
)
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QAbstractItemView, QHBoxLayout, QVBoxLayout,
    QSlider, QMessageBox, QFileDialog, QHeaderView, QFrame
)
from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent

from musicdl import musicdl
from musicdl.modules.utils.misc import IOUtils, sanitize_filepath

urllib3.disable_warnings()

APP_NAME = 'MusicDL 桌面版'
APP_VERSION = '2.15.0'
LIB_VERSION = getattr(musicdl, '__version__', 'dev')

# ---------- 配色：取自 webplayer/static/style.css ----------
INK = '#14121b'
INK2 = '#1b1826'
INK3 = '#241f31'
INK4 = '#2d2740'
LINE = 'rgba(255,255,255,0.07)'
LINE2 = 'rgba(255,255,255,0.12)'
TEXT = '#ECE6F7'
MUTED = '#8a82a3'
MUTED2 = '#5f5879'
AMBER = '#FFB46B'
CORAL = '#FF6B9D'
MINT = '#5FE3C0'

# 每源抓多少首、单源多久放弃 —— 与 webplayer 一致
SEARCH_SIZE_PER_SOURCE = int(os.environ.get('MUSICDL_SEARCH_SIZE') or 8)
SOURCE_TIMEOUT = int(os.environ.get('MUSICDL_SOURCE_TIMEOUT') or 20)

SOURCES = [
    ('MiguMusicClient', '咪咕音乐', 'MIGU'),
    ('NeteaseMusicClient', '网易云音乐', 'NETEASE'),
    ('KuwoMusicClient', '酷我音乐', 'KUWO'),
    ('QQMusicClient', 'QQ音乐', 'QQ'),
    ('KugouMusicClient', '酷狗音乐', 'KUGOU'),
    ('QianqianMusicClient', '千千音乐', 'QIANQIAN'),
]
DEFAULT_SOURCES = ('MiguMusicClient', 'NeteaseMusicClient', 'KuwoMusicClient', 'QQMusicClient')
SHORT_LABEL = {k: s for k, _, s in SOURCES}
LONG_LABEL = {k: n for k, n, _ in SOURCES}

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')

COLUMNS = ['歌曲', '专辑', '时长', '大小', '来源']


# --------------------------------------------------------------------------
# 路径
# --------------------------------------------------------------------------
_RUNTIME_DIR = None


def runtime_dir():
    '''库内部工作目录（搜索中间产物），必须绝对可写 —— 安装目录是只读的'''
    global _RUNTIME_DIR
    if _RUNTIME_DIR:
        return _RUNTIME_DIR
    if getattr(sys, 'frozen', False):
        bases = [os.environ.get('LOCALAPPDATA'), tempfile.gettempdir(), os.path.expanduser('~')]
        name = 'MusicDL'
    else:
        bases = [os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                 tempfile.gettempdir()]
        name = '.runtime'
    for base in bases:
        if not base:
            continue
        path = os.path.normpath(os.path.join(base, name, 'runtime'))
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, '.write_probe')
            with open(probe, 'w', encoding='utf-8') as fp:
                fp.write('ok')
            os.remove(probe)
            _RUNTIME_DIR = path
            return path
        except Exception:
            continue
    _RUNTIME_DIR = tempfile.gettempdir()
    return _RUNTIME_DIR


def cache_dir():
    '''播放缓存：直链播不了时先落这里'''
    path = os.path.join(runtime_dir(), 'cache')
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        path = tempfile.gettempdir()
    return path


def default_music_dir():
    candidates = []
    try:
        candidates.append(QStandardPaths.writableLocation(QStandardPaths.MusicLocation))
    except Exception:
        pass
    candidates.append(os.path.join(os.path.expanduser('~'), 'Music'))
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            return os.path.normpath(os.path.join(candidate, 'musicdl'))
    return os.path.normpath(os.path.join(os.path.expanduser('~'), 'musicdl'))


# --------------------------------------------------------------------------
# 封面异步加载（worker 只造 QImage，QPixmap 留给 UI 线程）
# --------------------------------------------------------------------------
class _CoverSignals(QObject):
    loaded = pyqtSignal(str, QImage)


class _CoverTask(QRunnable):
    def __init__(self, url, signals):
        super().__init__()
        self.url = url
        self.signals = signals

    def run(self):
        try:
            resp = requests.get(self.url, timeout=12, verify=False,
                                headers={'User-Agent': UA})
            if resp.ok and resp.content:
                image = QImage()
                if image.loadFromData(resp.content):
                    self.signals.loaded.emit(self.url, image)
        except Exception:
            pass


class CoverLoader(QObject):
    loaded = pyqtSignal(str, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cache = {}
        self._pending = set()
        self._signals = _CoverSignals()
        self._signals.loaded.connect(self._on_loaded)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(6)

    def cached(self, url):
        return self._cache.get(url)

    def request(self, url):
        if not url or url in self._cache or url in self._pending:
            return
        self._pending.add(url)
        self._pool.start(_CoverTask(url, self._signals))

    def _on_loaded(self, url, image):
        self._pending.discard(url)
        self._cache[url] = image
        self.loaded.emit(url, image)


def rounded_pixmap(pixmap, size, radius=8):
    '''把图片裁成圆角'''
    if pixmap is None or pixmap.isNull():
        return None
    scaled = pixmap.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap((size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled)
    painter.end()
    return out


# --------------------------------------------------------------------------
# 搜索：每源独立线程，结果流式回传
# --------------------------------------------------------------------------
class SearchWorker(QThread):
    source_done = pyqtSignal(str, list, float)      # source, tracks, elapsed
    source_failed = pyqtSignal(str, str)            # source, message
    finished_all = pyqtSignal()

    def __init__(self, sources, keyword, work_dir, parent=None):
        super().__init__(parent)
        self.sources = list(sources)
        self.keyword = keyword
        self.work_dir = work_dir or runtime_dir()

    def run(self):
        out = queue.Queue()
        remaining = set(self.sources)

        def work(source):
            started = time.time()
            try:
                cfg = {source: {'work_dir': self.work_dir,
                                'search_size_per_source': SEARCH_SIZE_PER_SOURCE,
                                'disable_print': True}}
                client = musicdl.MusicClient(music_sources=[source], init_music_clients_cfg=cfg)
                results = client.search(keyword=self.keyword)
                tracks = [t for items in (results or {}).values() for t in (items or [])]
                out.put((source, tracks, time.time() - started, ''))
            except Exception:
                out.put((source, [], time.time() - started, traceback.format_exc()[-400:]))

        for source in self.sources:
            threading.Thread(target=work, args=(source,), daemon=True).start()

        deadline = time.time() + SOURCE_TIMEOUT
        while remaining:
            left = deadline - time.time()
            if left <= 0:
                for source in sorted(remaining):
                    self.source_failed.emit(source, '超过 %d 秒未返回，已跳过' % SOURCE_TIMEOUT)
                break
            try:
                source, tracks, elapsed, err = out.get(timeout=min(0.25, left))
            except queue.Empty:
                continue
            remaining.discard(source)
            if err:
                self.source_failed.emit(source, err)
            else:
                self.source_done.emit(source, tracks, elapsed)
        self.finished_all.emit()


# --------------------------------------------------------------------------
# 下载 / 播放缓存
# --------------------------------------------------------------------------
class DownloadWorker(QThread):
    progress = pyqtSignal(int, str)
    failed = pyqtSignal(str)
    finished_ok = pyqtSignal(list)

    def __init__(self, tracks, save_dir, parent=None):
        super().__init__(parent)
        self.tracks = tracks
        self.save_dir = save_dir

    def run(self):
        saved, skipped = [], []
        total = max(len(self.tracks), 1)
        try:
            IOUtils.touchdir(self.save_dir)
            for idx, song in enumerate(self.tracks, start=1):
                name = '%s - %s' % (song.get('singers', '未知'), song.get('song_name', '未知'))
                self.progress.emit(int((idx - 1) / total * 100),
                                   '正在下载 (%d/%d) %s' % (idx, total, name))
                url = song.get('download_url')
                if not (isinstance(url, str) and url.startswith('http')):
                    skipped.append('%s（该源需要额外解密链路）' % name)
                    continue
                song.work_dir = self.save_dir
                target = song.save_path
                headers = dict(song.get('default_download_headers') or {})
                headers.setdefault('User-Agent', UA)
                with requests.get(url, headers=headers, stream=True, timeout=90, verify=False) as resp:
                    resp.raise_for_status()
                    total_size = int(resp.headers.get('content-length') or 0)
                    done = 0
                    with open(target, 'wb') as fp:
                        for chunk in resp.iter_content(chunk_size=65536):
                            if not chunk:
                                continue
                            fp.write(chunk)
                            done += len(chunk)
                            if total_size:
                                pct = int(((idx - 1) + done / total_size) / total * 100)
                                self.progress.emit(min(pct, 99), '正在下载 %s  %d%%'
                                                   % (name, int(done / total_size * 100)))
                saved.append(target)
            msg = '全部完成，成功 %d 首' % len(saved)
            if skipped:
                msg += '，跳过 %d 首' % len(skipped)
            self.progress.emit(100, msg)
            self.finished_ok.emit(saved)
        except Exception:
            self.failed.emit(traceback.format_exc()[-1200:])


class CacheFetchWorker(QThread):
    '''播放兜底：整首下载到缓存目录再播'''
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, track, parent=None):
        super().__init__(parent)
        self.track = track

    def run(self):
        try:
            ext = (self.track.get('ext') or 'mp3').lstrip('.')
            ident = sanitize_filepath(str(self.track.get('identifier') or int(time.time() * 1000)))
            target = os.path.join(cache_dir(), '%s.%s' % (ident, ext))
            if os.path.exists(target) and os.path.getsize(target) > 1024:
                self.done.emit(target)
                return
            headers = dict(self.track.get('default_download_headers') or {})
            headers.setdefault('User-Agent', UA)
            partial = target + '.part'
            with requests.get(self.track['download_url'], headers=headers, stream=True,
                              timeout=90, verify=False) as resp:
                resp.raise_for_status()
                with open(partial, 'wb') as fp:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            fp.write(chunk)
            os.replace(partial, target)
            self.done.emit(target)
        except Exception:
            self.failed.emit(traceback.format_exc()[-400:])


# --------------------------------------------------------------------------
# 播放器
# --------------------------------------------------------------------------
class Player(QObject):
    state_changed = pyqtSignal(str, str)      # state, message
    position_changed = pyqtSignal(int, int)   # position_ms, duration_ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self.media = QMediaPlayer(self)
        self.media.setVolume(70)
        self.current = None
        self._fetch = None
        self._tried_local = False

        self.media.positionChanged.connect(
            lambda pos: self.position_changed.emit(pos, self.media.duration()))
        self.media.durationChanged.connect(
            lambda dur: self.position_changed.emit(self.media.position(), dur))
        self.media.stateChanged.connect(self._on_state)
        self.media.error.connect(self._on_error)

    # ---- 对外 ----
    def play_track(self, track):
        if not track:
            return
        self.current = track
        self._tried_local = False
        label = '%s - %s' % (track.get('singers', ''), track.get('song_name', ''))
        local = self._local_path(track)
        if local:
            self._play_file(local)
            return
        url = track.get('download_url')
        if isinstance(url, str) and url.startswith('http'):
            self.state_changed.emit('loading', '正在拉流：%s' % label)
            self.media.setMedia(QMediaContent(QUrl(url)))
            self.media.play()
        else:
            self._need_download('该源没有直链')

    def toggle(self):
        if self.media.state() == QMediaPlayer.PlayingState:
            self.media.pause()
        elif self.media.state() == QMediaPlayer.PausedState:
            self.media.play()
        elif self.current:
            self.play_track(self.current)

    def seek(self, ms):
        self.media.setPosition(int(ms))

    def set_volume(self, value):
        self.media.setVolume(int(value))

    def is_playing(self):
        return self.media.state() == QMediaPlayer.PlayingState

    # ---- 内部 ----
    def _local_path(self, track):
        ext = (track.get('ext') or 'mp3').lstrip('.')
        ident = sanitize_filepath(str(track.get('identifier') or ''))
        if not ident:
            return None
        path = os.path.join(cache_dir(), '%s.%s' % (ident, ext))
        return path if os.path.exists(path) and os.path.getsize(path) > 1024 else None

    def _play_file(self, path):
        self.media.setMedia(QMediaContent(QUrl.fromLocalFile(path)))
        self.media.play()
        self.state_changed.emit('loading', '正在打开本地缓存')

    def _need_download(self, reason):
        if not self.current or self._fetch is not None:
            return
        self.state_changed.emit('loading', '%s，正在缓存到本地…' % reason)
        self._fetch = CacheFetchWorker(self.current)
        self._fetch.done.connect(self._on_fetch_done)
        self._fetch.failed.connect(self._on_fetch_failed)
        self._fetch.start()

    def _on_fetch_done(self, path):
        self._fetch = None
        if self.current:
            self._play_file(path)

    def _on_fetch_failed(self, err):
        self._fetch = None
        self.state_changed.emit('error', '缓存失败：%s' % err.strip().splitlines()[-1][:120])

    def _on_error(self):
        message = self.media.errorString() or '未知错误'
        if not self._tried_local and self.current:
            self._tried_local = True
            self._need_download('直链播放失败（%s）' % message[:60])
        else:
            self.state_changed.emit('error', '播放失败：%s' % message[:120])

    def _on_state(self, state):
        if state == QMediaPlayer.PlayingState:
            self.state_changed.emit('playing', '')
        elif state == QMediaPlayer.PausedState:
            self.state_changed.emit('paused', '')


# --------------------------------------------------------------------------
# 品牌标识（五根跳动的柱子）
# --------------------------------------------------------------------------
class BrandMark(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(34, 30)
        self._phase = 0
        self._base = [0.55, 0.9, 0.35, 0.75, 0.5]
        timer = QTimer(self)
        timer.timeout.connect(self._tick)
        timer.start(110)

    def _tick(self):
        self._phase = (self._phase + 1) % 12
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        grad = QLinearGradient(0, 0, self.width(), 0)
        grad.setColorAt(0, QColor(AMBER))
        grad.setColorAt(1, QColor(CORAL))
        painter.setBrush(QBrush(grad))
        painter.setPen(Qt.NoPen)
        bar_w, gap = 5, 3
        for i, base in enumerate(self._base):
            wobble = 0.14 * ((self._phase + i * 2) % 6 - 3) / 3.0
            height = max(0.18, min(1.0, base + wobble))
            painter.drawRoundedRect(
                QRectF(i * (bar_w + gap), self.height() * (1 - height), bar_w, self.height() * height), 2, 2)


# --------------------------------------------------------------------------
# 歌曲单元格（封面 + 歌名 + 歌手）
# --------------------------------------------------------------------------
class TrackCell(QWidget):
    def __init__(self, track, loader, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.cover = QLabel(self)
        self.cover.setFixedSize(40, 40)
        self.cover.setStyleSheet('background:%s;border-radius:8px;' % INK3)

        title = QLabel(str(track.get('song_name') or '未知曲目'), self)
        title.setStyleSheet('color:%s;font-size:13.5px;' % TEXT)
        artist = QLabel(str(track.get('singers') or '未知艺人'), self)
        artist.setStyleSheet('color:%s;font-size:11.5px;' % MUTED)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(11)
        layout.addWidget(self.cover)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addStretch(1)
        texts.addWidget(title)
        texts.addWidget(artist)
        texts.addStretch(1)
        layout.addLayout(texts, 1)

        url = track.get('cover_url')
        if url:
            cached = loader.cached(url)
            if cached is not None:
                self.apply(cached)

    def apply(self, image):
        rounded = rounded_pixmap(QPixmap.fromImage(image), 40, 8)
        if rounded is not None:
            self.cover.setPixmap(rounded)


class BadgeLabel(QLabel):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(74, 22)
        self.setStyleSheet('color:%s;border:1px solid %s;border-radius:11px;'
                           'font-size:10px;letter-spacing:.5px;' % (MUTED, LINE2))


class SkipButton(QPushButton):
    '''上一首/下一首：自绘双三角，避免 ⏮ ⏭ 在部分字体下缺字形'''

    def __init__(self, direction, parent=None):
        super().__init__(parent)
        self.direction = direction      # -1 上一首，1 下一首
        self.setFixedSize(32, 32)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet('background: transparent; border: none;')
        self._hover = False

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(TEXT if self._hover else MUTED))
        center_x, center_y = self.width() / 2.0, self.height() / 2.0
        tri_w, tri_h, gap = 6.5, 11.0, 4.0
        for offset in (-gap / 2.0 - tri_w / 2.0, gap / 2.0 + tri_w / 2.0):
            base_x = center_x + offset
            tip_x = base_x + self.direction * tri_w / 2.0
            back_x = base_x - self.direction * tri_w / 2.0
            path = QPainterPath()
            path.moveTo(tip_x, center_y)
            path.lineTo(back_x, center_y - tri_h / 2.0)
            path.lineTo(back_x, center_y + tri_h / 2.0)
            path.closeSubpath()
            painter.drawPath(path)


# --------------------------------------------------------------------------
# 主窗口
# --------------------------------------------------------------------------
class MusicDLWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('%s  v%s' % (APP_NAME, APP_VERSION))
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'icon.ico')
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(1180, 720)
        self.setMinimumSize(900, 560)

        self.records = []
        self.search_worker = None
        self.download_worker = None
        self.save_dir = default_music_dir()
        self.playing_index = -1
        self.cover_cells = {}
        self.sources_pending = set()
        self.search_started = 0.0
        self._seeking = False
        self._pending_player_cover = None

        self.loader = CoverLoader(self)
        self.loader.loaded.connect(self._on_cover)
        self.player = Player(self)
        self.player.state_changed.connect(self.on_player_state)
        self.player.position_changed.connect(self.on_player_position)

        self.build_ui()
        self.apply_style()

    # ---------------- 界面 ----------------
    def build_ui(self):
        brand = QWidget()
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(13)
        brand_layout.addWidget(BrandMark())
        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        name = QLabel('声轨')
        name.setStyleSheet('color:%s;font-size:22px;font-weight:700;letter-spacing:3px;' % TEXT)
        sub = QLabel('SOUNDTRACK · powered by musicdl')
        sub.setStyleSheet('color:%s;font-size:10px;letter-spacing:.6px;' % MUTED)
        text_box.addWidget(name)
        text_box.addWidget(sub)
        brand_layout.addLayout(text_box)

        self.input_keyword = QLineEdit()
        self.input_keyword.setPlaceholderText('搜索歌曲、歌手…（回车开始）')
        self.input_keyword.setMinimumHeight(40)
        self.input_keyword.returnPressed.connect(self.do_search)

        self.btn_search = QPushButton('搜索')
        self.btn_search.setFixedSize(76, 40)
        self.btn_search.setObjectName('primary')
        self.btn_search.clicked.connect(self.do_search)

        self.btn_download = QPushButton('下载选中')
        self.btn_download.setFixedSize(96, 40)
        self.btn_download.clicked.connect(self.do_download)

        top = QHBoxLayout()
        top.setContentsMargins(26, 18, 26, 6)
        top.setSpacing(16)
        top.addWidget(brand)
        top.addStretch(1)
        top.addWidget(self.input_keyword, 3)
        top.addWidget(self.btn_search)
        top.addWidget(self.btn_download)

        chip_row = QHBoxLayout()
        chip_row.setContentsMargins(26, 0, 26, 8)
        chip_row.setSpacing(8)
        self.chips = []
        for key, label, _short in SOURCES:
            chip = QPushButton('●  %s' % label)
            chip.setCheckable(True)
            chip.setChecked(key in DEFAULT_SOURCES)
            chip.setProperty('client_key', key)
            chip.setObjectName('chip')
            chip.setCursor(Qt.PointingHandCursor)
            self.chips.append(chip)
            chip_row.addWidget(chip)
        chip_row.addStretch(1)
        self.lbl_hint = QLabel('就绪')
        self.lbl_hint.setStyleSheet('color:%s;font-size:11.5px;' % MUTED)
        chip_row.addWidget(self.lbl_hint)

        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(58)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        for col in (0, 1):
            header.setSectionResizeMode(col, QHeaderView.Stretch)
        for col in (2, 3, 4):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
        self.table.setColumnWidth(2, 90)
        self.table.setColumnWidth(3, 100)
        self.table.setColumnWidth(4, 100)
        self.table.doubleClicked.connect(lambda _index: self.play_selected())
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        self.p_cover = QLabel()
        self.p_cover.setFixedSize(52, 52)
        self.p_cover.setStyleSheet('background:%s;border-radius:10px;' % INK3)
        self.p_title = QLabel('未在播放')
        self.p_title.setStyleSheet('color:%s;font-size:13.5px;' % TEXT)
        self.p_artist = QLabel('选择一首歌开始')
        self.p_artist.setStyleSheet('color:%s;font-size:11.5px;' % MUTED)
        meta = QVBoxLayout()
        meta.setSpacing(3)
        meta.addStretch(1)
        meta.addWidget(self.p_title)
        meta.addWidget(self.p_artist)
        meta.addStretch(1)
        now = QHBoxLayout()
        now.setContentsMargins(26, 0, 0, 0)
        now.setSpacing(13)
        now.addWidget(self.p_cover)
        now.addLayout(meta, 1)

        self.btn_prev = SkipButton(-1)
        self.btn_prev.clicked.connect(lambda: self.step_track(-1))
        self.btn_play = QPushButton('▶')
        self.btn_play.setObjectName('playbtn')
        self.btn_play.setFixedSize(40, 40)
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_next = SkipButton(1)
        self.btn_next.clicked.connect(lambda: self.step_track(1))

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        self.lbl_pos = QLabel('0:00')
        self.lbl_dur = QLabel('0:00')
        for lbl in (self.lbl_pos, self.lbl_dur):
            lbl.setStyleSheet('color:%s;font-size:11px;' % MUTED)
            lbl.setFixedWidth(40)
            lbl.setAlignment(Qt.AlignCenter)

        progress = QHBoxLayout()
        progress.setSpacing(12)
        progress.addWidget(self.lbl_pos)
        progress.addWidget(self.slider, 1)
        progress.addWidget(self.lbl_dur)

        transport = QHBoxLayout()
        transport.setSpacing(6)
        transport.addStretch(1)
        transport.addWidget(self.btn_prev)
        transport.addWidget(self.btn_play)
        transport.addWidget(self.btn_next)
        transport.addStretch(1)

        center_box = QVBoxLayout()
        center_box.setSpacing(2)
        center_box.addLayout(transport)
        center_box.addLayout(progress)

        play_sel = QPushButton('播放选中')
        play_sel.setObjectName('primary')
        play_sel.setFixedSize(96, 36)
        play_sel.clicked.connect(self.play_selected)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(70)
        self.vol.setFixedWidth(90)
        self.vol.valueChanged.connect(self.player.set_volume)
        vol_label = QLabel('音量')
        vol_label.setStyleSheet('color:%s;font-size:11px;' % MUTED)
        right = QHBoxLayout()
        right.setContentsMargins(0, 0, 26, 0)
        right.setSpacing(12)
        right.addStretch(1)
        right.addWidget(vol_label)
        right.addWidget(self.vol)
        right.addWidget(play_sel)

        player_bar = QFrame()
        player_bar.setObjectName('playerbar')
        pb = QHBoxLayout(player_bar)
        pb.setContentsMargins(0, 10, 0, 10)
        pb.setSpacing(20)
        pb.addLayout(now, 3)
        pb.addLayout(center_box, 4)
        pb.addLayout(right, 3)

        self.lbl_dir = QLabel(self.save_dir)
        self.lbl_dir.setStyleSheet('color:%s;font-size:11px;' % MUTED2)
        dir_label = QLabel('保存到')
        dir_label.setStyleSheet('color:%s;font-size:11px;' % MUTED)
        btn_dir = QPushButton('更改目录')
        btn_dir.setObjectName('ghost')
        btn_dir.clicked.connect(self.choose_dir)
        btn_open = QPushButton('打开目录')
        btn_open.setObjectName('ghost')
        btn_open.clicked.connect(self.open_dir)
        dir_row = QHBoxLayout()
        dir_row.setContentsMargins(26, 4, 26, 8)
        dir_row.setSpacing(10)
        dir_row.addWidget(dir_label)
        dir_row.addWidget(self.lbl_dir, 1)
        dir_row.addWidget(btn_dir)
        dir_row.addWidget(btn_open)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(top)
        root.addLayout(chip_row)
        root.addWidget(self.table, 1)
        root.addLayout(dir_row)
        root.addWidget(player_bar)

    def apply_style(self):
        self.setObjectName('root')
        self.setStyleSheet('''
            QWidget#root { background: %(ink)s; }
            QWidget { color: %(text)s;
                      font-family: "Microsoft YaHei", "Segoe UI", sans-serif; }
            QLabel { background: transparent; }
            QPushButton { background: %(ink2)s; border: 1px solid %(line)s; border-radius: 12px;
                        color: %(text)s; font-size: 12.5px; padding: 0 14px; }
            QPushButton:hover { border-color: %(line2)s; }
            QHeaderView { background: transparent; border: none; }
            QTableCornerButton::section { background: transparent; border: none; }
            QAbstractScrollArea { background: transparent; border: none; }
            QLineEdit { background: %(ink2)s; border: 1px solid %(line)s; border-radius: 14px;
                        padding: 0 16px; color: %(text)s; font-size: 13.5px; }
            QLineEdit:focus { border: 1px solid %(line2)s; }
            QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                        stop:0 %(amber)s, stop:1 %(coral)s);
                        color: #1a1020; border: none; border-radius: 12px;
                        font-weight: 700; font-size: 13px; }
            QPushButton#chip { background: %(ink2)s; border: 1px solid %(line)s; border-radius: 16px;
                        padding: 6px 14px; color: %(muted)s; font-size: 12.5px; }
            QPushButton#chip:hover { color: %(text)s; border-color: %(line2)s; }
            QPushButton#chip:checked { background: %(ink4)s; border-color: %(mint)s; color: %(mint)s; }
            QPushButton#ghost { background: transparent; border: 1px solid %(line)s;
                        border-radius: 10px; padding: 5px 12px; color: %(muted)s; font-size: 11.5px; }
            QPushButton#ghost:hover { color: %(text)s; border-color: %(line2)s; }
            QPushButton#ctl { background: transparent; border: none; color: %(muted)s; font-size: 16px; }
            QPushButton#ctl:hover { color: %(text)s; }
            QPushButton#playbtn { background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                        stop:0 %(amber)s, stop:1 %(coral)s); color: #1a1020; border: none;
                        border-radius: 20px; font-size: 13px; font-weight: 700; }
            QTableWidget { background: transparent; border: none; font-size: 12.5px; }
            QTableWidget::item { border-bottom: 1px solid %(line)s; color: %(text)s; }
            QTableWidget::item:selected { background: %(ink4)s; color: %(text)s; }
            QHeaderView::section { background: transparent; color: %(muted2)s; border: none;
                        border-bottom: 1px solid %(line)s; padding: 8px 6px;
                        font-size: 11px; letter-spacing: .5px; }
            QFrame#playerbar { background: %(ink2)s; border-top: 1px solid %(line)s; }
            QSlider::groove:horizontal { height: 4px; background: %(ink4)s; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                        stop:0 %(amber)s, stop:1 %(coral)s); border-radius: 2px; }
            QSlider::handle:horizontal { background: %(coral)s; width: 11px; height: 11px;
                        margin: -4px 0; border-radius: 5px; }
            QScrollBar:vertical { background: transparent; width: 10px; }
            QScrollBar::handle:vertical { background: %(ink4)s; border-radius: 5px; min-height: 30px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        ''' % {'ink': INK, 'ink2': INK2, 'ink4': INK4, 'text': TEXT, 'muted': MUTED,
               'muted2': MUTED2, 'line': LINE, 'line2': LINE2, 'amber': AMBER,
               'coral': CORAL, 'mint': MINT})

    # ---------------- 行为 ----------------
    def selected_sources(self):
        return [c.property('client_key') for c in self.chips if c.isChecked()]

    def choose_dir(self):
        folder = QFileDialog.getExistingDirectory(self, '选择保存目录', self.save_dir)
        if folder:
            self.save_dir = folder
            self.lbl_dir.setText(folder)

    def open_dir(self):
        IOUtils.touchdir(self.save_dir)
        try:
            os.startfile(self.save_dir)
        except Exception:
            QMessageBox.information(self, '提示', self.save_dir)

    # ---- 搜索 ----
    def do_search(self):
        keyword = self.input_keyword.text().strip()
        if not keyword:
            QMessageBox.information(self, '提示', '先输入歌名或歌手')
            return
        sources = self.selected_sources()
        if not sources:
            QMessageBox.information(self, '提示', '至少勾选一个音源')
            return
        self.table.setRowCount(0)
        self.records = []
        self.cover_cells = {}
        self.btn_search.setEnabled(False)
        self.sources_pending = set(sources)
        self.search_started = time.time()
        self.lbl_hint.setText('正在搜索 %d 个音源…' % len(sources))

        self.search_worker = SearchWorker(sources, keyword, runtime_dir())
        self.search_worker.source_done.connect(self.on_source_done)
        self.search_worker.source_failed.connect(self.on_source_failed)
        self.search_worker.finished_all.connect(self.on_search_finished)
        self.search_worker.start()

    def on_source_done(self, source, tracks, elapsed):
        self.sources_pending.discard(source)
        for track in tracks:
            self.append_row(track)
        tail = ('还剩 %d 源' % len(self.sources_pending)) if self.sources_pending else '全部完成'
        self.lbl_hint.setText('%s %d 首 %.1fs · 共 %d 首 · %s'
                              % (LONG_LABEL.get(source, source), len(tracks), elapsed,
                                 len(self.records), tail))

    def on_source_failed(self, source, message):
        self.sources_pending.discard(source)
        detail = message.strip().splitlines()[-1][:60] if message else ''
        tail = ('还剩 %d 源' % len(self.sources_pending)) if self.sources_pending else ''
        self.lbl_hint.setText('%s 未返回（%s）%s' % (LONG_LABEL.get(source, source), detail, tail))

    def on_search_finished(self):
        self.btn_search.setEnabled(True)
        self.lbl_hint.setText('共 %d 首 · 用时 %.1fs' % (len(self.records), time.time() - self.search_started))

    def append_row(self, track):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setCellWidget(row, 0, TrackCell(track, self.loader))
        for col, key in ((1, 'album'), (2, 'duration'), (3, 'file_size')):
            item = QTableWidgetItem(str(track.get(key) or ''))
            item.setForeground(QColor(TEXT if col == 1 else MUTED))
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if col == 1
                                  else Qt.AlignHCenter | Qt.AlignVCenter)
            self.table.setItem(row, col, item)
        holder = QWidget()
        holder.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(BadgeLabel(SHORT_LABEL.get(str(track.get('source')), '—')), 0, Qt.AlignCenter)
        self.table.setCellWidget(row, 4, holder)

        self.records.append(track)
        url = track.get('cover_url')
        if url:
            self.cover_cells.setdefault(url, []).append(self.table.cellWidget(row, 0))
            cached = self.loader.cached(url)
            if cached is not None:
                self.table.cellWidget(row, 0).apply(cached)
            else:
                self.loader.request(url)

    def _on_cover(self, url, image):
        for cell in self.cover_cells.pop(url, []):
            try:
                cell.apply(image)
            except RuntimeError:
                continue
        if url == self._pending_player_cover:
            self._set_player_cover(image)

    # ---- 播放 ----
    def play_selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            QMessageBox.information(self, '提示', '先在列表里选一首')
            return
        self.play_index(rows[0])

    def play_index(self, index):
        if not (0 <= index < len(self.records)):
            return
        self.playing_index = index
        track = self.records[index]
        self.p_title.setText(str(track.get('song_name') or '未知曲目'))
        self.p_artist.setText(str(track.get('singers') or '未知艺人'))
        url = track.get('cover_url')
        self._pending_player_cover = url
        if url:
            image = self.loader.cached(url)
            if image is not None:
                self._set_player_cover(image)
            else:
                self.loader.request(url)
        else:
            self.p_cover.clear()
            self.p_cover.setStyleSheet('background:%s;border-radius:10px;' % INK3)
        self.player.play_track(track)
        self.table.selectRow(index)

    def _set_player_cover(self, image):
        rounded = rounded_pixmap(QPixmap.fromImage(image), 52, 10)
        if rounded is not None:
            self.p_cover.setPixmap(rounded)

    def toggle_play(self):
        if self.player.current is None:
            self.play_selected()
            return
        self.player.toggle()

    def step_track(self, delta):
        if not self.records:
            return
        if self.playing_index < 0:
            self.play_index(0)
            return
        self.play_index(max(0, min(len(self.records) - 1, self.playing_index + delta)))

    def on_player_state(self, state, message):
        if state == 'playing':
            self.btn_play.setText('❚❚')
            self.lbl_hint.setText('正在播放')
        elif state == 'paused':
            self.btn_play.setText('▶')
            self.lbl_hint.setText('已暂停')
        elif state == 'loading':
            self.btn_play.setText('▶')
            self.lbl_hint.setText(message)
        elif state == 'error':
            self.btn_play.setText('▶')
            self.lbl_hint.setText(message)
            QMessageBox.warning(self, '播放失败', message)

    def on_player_position(self, pos, dur):
        if not self._seeking:
            self.slider.setValue(int(pos / dur * 1000) if dur > 0 else 0)
        self.lbl_pos.setText(self._fmt(pos))
        self.lbl_dur.setText(self._fmt(dur))

    def _on_slider_pressed(self):
        self._seeking = True

    def _on_slider_released(self):
        self._seeking = False
        dur = self.player.media.duration()
        if dur > 0:
            self.player.seek(int(dur * self.slider.value() / 1000))

    @staticmethod
    def _fmt(ms):
        if not ms or ms < 0:
            return '0:00'
        seconds = int(ms / 1000)
        return '%d:%02d' % (seconds // 60, seconds % 60)

    def _on_selection_changed(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if len(rows) == 1 and self.playing_index < 0 and 0 <= rows[0] < len(self.records):
            track = self.records[rows[0]]
            self.p_title.setText(str(track.get('song_name') or '未知曲目'))
            self.p_artist.setText(str(track.get('singers') or '未知艺人'))

    # ---- 下载 ----
    def do_download(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            QMessageBox.information(self, '提示', '先在列表里选中要下载的歌')
            return
        self.btn_download.setEnabled(False)
        self.download_worker = DownloadWorker([self.records[r] for r in rows], self.save_dir)
        self.download_worker.progress.connect(lambda pct, msg: self.lbl_hint.setText(msg))
        self.download_worker.finished_ok.connect(self.on_download_done)
        self.download_worker.failed.connect(self.on_download_failed)
        self.download_worker.start()

    def on_download_done(self, saved):
        self.btn_download.setEnabled(True)
        self.lbl_hint.setText('已保存 %d 首到 %s' % (len(saved), self.save_dir))
        QMessageBox.information(self, '下载完成', '已保存 %d 首到:\n%s' % (len(saved), self.save_dir))

    def on_download_failed(self, err):
        self.btn_download.setEnabled(True)
        self.lbl_hint.setText('下载中断')
        QMessageBox.critical(self, '下载出错', err[-1200:])


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------
def install_excepthook():
    def hook(exc_type, exc_value, exc_tb):
        text = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log_path = os.path.join(runtime_dir(), 'crash.log')
        try:
            with open(log_path, 'a', encoding='utf-8') as fp:
                fp.write('[%s]\n%s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), text))
        except Exception:
            pass
        try:
            QMessageBox.critical(None, '程序出错', '%s\n\n日志：%s' % (text[-1200:], log_path))
        except Exception:
            pass
    sys.excepthook = hook


def build_app():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont('Microsoft YaHei', 9))
    return app


def run_selftest():
    '''无界面自检：搜索 + 播放首条结果，过程写进 selftest.json'''
    report = {'cwd': os.getcwd(), 'runtime_dir': runtime_dir(),
              'frozen': bool(getattr(sys, 'frozen', False)), 'steps': [], 'ok': False}
    app = build_app()
    state = {'tracks': [], 'search_cost': 0.0, 'play': {}}
    keep = {}       # Player / QTimer 必须留引用，否则函数返回后会被回收导致静默不播

    worker = SearchWorker(['MiguMusicClient'], '周杰伦', runtime_dir())

    def on_done(source, tracks, elapsed):
        state['tracks'].extend(tracks)
        state['search_cost'] = elapsed
        report['steps'].append('%s 返回 %d 首 %.1fs' % (source, len(tracks), elapsed))

    worker.source_done.connect(on_done)

    def after_search():
        if not state['tracks']:
            report['error'] = '搜索无结果'
            app.quit()
            return
        track = state['tracks'][0]
        report['first_track'] = {'song': track.get('song_name'), 'singers': track.get('singers'),
                                 'ext': track.get('ext'), 'cover': bool(track.get('cover_url'))}
        player = Player()
        player.play_track(track)
        started = time.time()

        def watch():
            pos, dur = player.media.position(), player.media.duration()
            state['play'] = {'pos': pos, 'dur': dur, 'state': player.media.state(),
                             'error': player.media.errorString()}
            if dur > 0 and pos > 1200:
                report['steps'].append('播放成功 时长 %.1fs' % (dur / 1000.0))
                report['ok'] = True
                app.quit()
            elif time.time() - started > 25:
                report['steps'].append('播放未出声: %s' % player.media.errorString())
                app.quit()

        timer = QTimer()
        timer.timeout.connect(watch)
        timer.start(400)
        keep['player'] = player
        keep['timer'] = timer
        QTimer.singleShot(28000, app.quit)

    worker.finished_all.connect(after_search)
    worker.start()
    keep['worker'] = worker
    QTimer.singleShot(45000, app.quit)
    app.exec_()
    report['play'] = state['play']
    out = os.path.join(runtime_dir(), 'selftest.json')
    with open(out, 'w', encoding='utf-8') as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    return 0 if report.get('ok') else 1


def main():
    try:
        os.chdir(runtime_dir())
    except Exception:
        pass
    if '--selftest' in sys.argv:
        sys.exit(run_selftest())
    install_excepthook()
    app = build_app()
    win = MusicDLWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
