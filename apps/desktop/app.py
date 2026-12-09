'''
Function:
    MusicDL Desktop —— 基于 musicdl 的桌面客户端
Notes:
    - 搜索/下载全部在子线程里跑，主界面不会假死
    - 下载目录默认落在 用户音乐目录/musicdl，可在界面上改
'''

import os
import sys
import json
import time
import tempfile
import requests
import traceback
from PyQt5 import QtCore
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QIcon, QFont
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QLineEdit, QPushButton, QCheckBox, QComboBox,
    QTableWidget, QTableWidgetItem, QAbstractItemView, QGridLayout, QHBoxLayout,
    QVBoxLayout, QProgressBar, QMessageBox, QFileDialog, QHeaderView, QGroupBox
)

from musicdl import musicdl
from musicdl.modules.utils.misc import IOUtils, sanitize_filepath


APP_NAME = 'MusicDL 桌面版'
APP_VERSION = '2.14.3'
LIB_VERSION = getattr(musicdl, '__version__', 'dev')

SOURCES = [
    ('QQMusicClient', 'QQ音乐'),
    ('NeteaseMusicClient', '网易云'),
    ('MiguMusicClient', '咪咕'),
    ('KuwoMusicClient', '酷我'),
    ('KugouMusicClient', '酷狗'),
    ('QianqianMusicClient', '千千'),
]

COLUMNS = ['#', '歌手', '歌名', '大小', '时长', '专辑', '来源']


def default_music_dir():
    '''优先落在系统音乐目录，拿不到就退回当前目录'''
    candidates = []
    try:
        from PyQt5.QtCore import QStandardPaths
        candidates.append(QStandardPaths.writableLocation(QStandardPaths.MusicLocation))
    except Exception:
        pass
    candidates.append(os.path.join(os.path.expanduser('~'), 'Music'))
    for c in candidates:
        if c and os.path.isdir(c):
            return os.path.normpath(os.path.join(c, 'musicdl'))
    return os.path.normpath(os.path.join(os.path.expanduser('~'), 'musicdl'))


_RUNTIME_DIR = None


def runtime_dir():
    '''musicdl 内部工作目录（搜索中间产物）。

    库默认用 relativel 的 'musicdl_outputs'，安装版的工作目录在
    %LOCALAPPDATA%\\Programs\\MusicDL 下不可写，会抛 WinError 5。
    这里固定给一个绝对可写路径，并作为进程 cwd 兜底所有相对路径写入。
    '''
    global _RUNTIME_DIR
    if _RUNTIME_DIR:
        return _RUNTIME_DIR
    if getattr(sys, 'frozen', False):
        roots = [os.environ.get('LOCALAPPDATA'), tempfile.gettempdir(), os.path.expanduser('~')]
    else:
        roots = [os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                 tempfile.gettempdir()]
    for root in roots:
        if not root:
            continue
        path = os.path.normpath(os.path.join(root, 'MusicDL' if getattr(sys, 'frozen', False) else '.runtime', 'runtime'))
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


class SearchWorker(QThread):
    finished_ok = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, sources, keyword, work_dir=None, parent=None):
        super().__init__(parent)
        self.sources = sources
        self.keyword = keyword
        self.work_dir = work_dir or runtime_dir()

    def run(self):
        try:
            # work_dir 必须显式给绝对路径，否则库会往进程 cwd 里写，安装版下没有权限
            cfg = {source: {'work_dir': self.work_dir} for source in self.sources}
            client = musicdl.MusicClient(music_sources=self.sources, init_music_clients_cfg=cfg)
            results = client.search(keyword=self.keyword)
            self.finished_ok.emit(results)
        except Exception:
            self.failed.emit(traceback.format_exc())


class DownloadWorker(QThread):
    progress = pyqtSignal(int, str)      # percent, message
    failed = pyqtSignal(str)
    finished_ok = pyqtSignal(list)

    def __init__(self, tracks, save_dir, parent=None):
        super().__init__(parent)
        self.tracks = tracks
        self.save_dir = save_dir

    def run(self):
        saved, skipped = [], []
        total = len(self.tracks)
        try:
            IOUtils.touchdir(self.save_dir)
            for idx, song in enumerate(self.tracks, start=1):
                name = '%s - %s' % (song.get('singers', '未知'), song.get('song_name', '未知'))
                self.progress.emit(int((idx - 1) / total * 100), '正在下载 (%d/%d) %s' % (idx, total, name))
                url = song.get('download_url')
                if not (isinstance(url, str) and url.startswith('http')):
                    skipped.append('%s (该源需要额外解密链路)' % name)
                    continue
                song.work_dir = self.save_dir
                target = song.save_path
                headers = song.get('default_download_headers') or {}
                with requests.get(url, headers=headers, stream=True, timeout=60, verify=False) as resp:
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
                                self.progress.emit(min(pct, 99), '正在下载 %s  %d%%' % (name, int(done / total_size * 100)))
                saved.append(target)
            msg = '全部完成，成功 %d 首' % len(saved)
            if skipped:
                msg += '，跳过 %d 首' % len(skipped)
            self.progress.emit(100, msg)
            self.finished_ok.emit(saved)
        except Exception:
            self.failed.emit(traceback.format_exc())


class MusicDLWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('%s  v%s' % (APP_NAME, APP_VERSION))
        icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'icon.ico')
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(1080, 640)

        self.records = []
        self.search_worker = None
        self.download_worker = None
        self.save_dir = default_music_dir()

        self.build_ui()

    # ---------------- UI ----------------
    def build_ui(self):
        # 搜索源
        src_box = QGroupBox('搜索源')
        src_layout = QHBoxLayout()
        self.checkboxes = []
        for key, label in SOURCES:
            cb = QCheckBox(label)
            cb.setChecked(key in ('QQMusicClient', 'NeteaseMusicClient', 'MiguMusicClient'))
            cb.setProperty('client_key', key)
            self.checkboxes.append(cb)
            src_layout.addWidget(cb)
        src_layout.addStretch(1)
        src_box.setLayout(src_layout)

        # 关键词
        self.input_keyword = QLineEdit()
        self.input_keyword.setPlaceholderText('输入歌名、歌手，回车开始搜索')
        self.input_keyword.returnPressed.connect(self.do_search)
        self.btn_search = QPushButton('搜索')
        self.btn_search.setFixedWidth(90)
        self.btn_search.clicked.connect(self.do_search)

        kw_layout = QHBoxLayout()
        kw_layout.addWidget(self.input_keyword, 1)
        kw_layout.addWidget(self.btn_search)

        # 保存目录
        self.lbl_dir = QLabel(self.save_dir)
        self.lbl_dir.setTextInteractionFlags(Qt.TextSelectableByMouse)
        btn_dir = QPushButton('更改目录')
        btn_dir.setFixedWidth(90)
        btn_dir.clicked.connect(self.choose_dir)
        btn_open = QPushButton('打开目录')
        btn_open.setFixedWidth(90)
        btn_open.clicked.connect(self.open_dir)
        dir_layout = QHBoxLayout()
        dir_layout.addWidget(QLabel('保存到:'))
        dir_layout.addWidget(self.lbl_dir, 1)
        dir_layout.addWidget(btn_dir)
        dir_layout.addWidget(btn_open)

        # 结果表
        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        header.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.table.doubleClicked.connect(self.do_download)

        # 底部
        self.bar = QProgressBar()
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.lbl_status = QLabel('就绪')
        self.btn_download = QPushButton('下载选中')
        self.btn_download.setFixedWidth(110)
        self.btn_download.clicked.connect(self.do_download)
        bottom = QHBoxLayout()
        bottom.addWidget(self.lbl_status, 1)
        bottom.addWidget(self.bar, 1)
        bottom.addWidget(self.btn_download)

        grid = QVBoxLayout()
        grid.addWidget(src_box)
        grid.addLayout(kw_layout)
        grid.addLayout(dir_layout)
        grid.addWidget(self.table, 1)
        grid.addLayout(bottom)
        self.setLayout(grid)

        self.setStyleSheet('''
            QTableWidget { font-size: 13px; }
            QHeaderView::section { background: #2f6fed; color: white; padding: 6px; border: none; }
            QPushButton { padding: 5px 10px; }
            QPushButton#primary { background: #2f6fed; color: white; border-radius: 4px; }
        ''')
        self.btn_search.setObjectName('primary')
        self.btn_download.setObjectName('primary')

    # ---------------- 行为 ----------------
    def choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, '选择保存目录', self.save_dir)
        if d:
            self.save_dir = d
            self.lbl_dir.setText(d)

    def open_dir(self):
        IOUtils.touchdir(self.save_dir)
        if sys.platform.startswith('win'):
            os.startfile(self.save_dir)
        else:
            import subprocess
            subprocess.Popen(['xdg-open', self.save_dir])

    def selected_sources(self):
        return [cb.property('client_key') for cb in self.checkboxes if cb.isChecked()]

    def do_search(self):
        keyword = self.input_keyword.text().strip()
        if not keyword:
            QMessageBox.information(self, '提示', '先输入关键词')
            return
        sources = self.selected_sources()
        if not sources:
            QMessageBox.information(self, '提示', '至少勾选一个搜索源')
            return
        self.table.setRowCount(0)
        self.records = []
        self.btn_search.setEnabled(False)
        self.btn_download.setEnabled(False)
        self.bar.setValue(0)
        self.lbl_status.setText('正在搜索 %d 个源，请稍候...' % len(sources))
        self.search_worker = SearchWorker(sources, keyword)
        self.search_worker.finished_ok.connect(self.on_search_done)
        self.search_worker.failed.connect(self.on_search_failed)
        self.search_worker.start()

    def on_search_done(self, results):
        self.btn_search.setEnabled(True)
        self.btn_download.setEnabled(True)
        rows = []
        for source, tracks in (results or {}).items():
            for t in tracks or []:
                rows.append(t)
        self.records = rows
        self.table.setRowCount(len(rows))
        for i, t in enumerate(rows):
            values = [str(i + 1), t.get('singers', ''), t.get('song_name', ''), t.get('file_size', ''),
                      t.get('duration', ''), t.get('album', ''), t.get('source', '')]
            for c, v in enumerate(values):
                item = QTableWidgetItem(str(v))
                if c != 2:
                    item.setTextAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
                self.table.setItem(i, c, item)
        self.lbl_status.setText('共找到 %d 首' % len(rows))

    def on_search_failed(self, err):
        self.btn_search.setEnabled(True)
        self.btn_download.setEnabled(True)
        self.lbl_status.setText('搜索失败')
        QMessageBox.critical(self, '搜索失败', err[-1200:])

    def do_download(self):
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if not rows:
            QMessageBox.information(self, '提示', '先在列表里选中要下载的歌')
            return
        tracks = [self.records[r] for r in rows]
        self.btn_download.setEnabled(False)
        self.btn_search.setEnabled(False)
        self.download_worker = DownloadWorker(tracks, self.save_dir)
        self.download_worker.progress.connect(self.on_progress)
        self.download_worker.finished_ok.connect(self.on_download_done)
        self.download_worker.failed.connect(self.on_download_failed)
        self.download_worker.start()

    def on_progress(self, pct, msg):
        self.bar.setValue(pct)
        self.lbl_status.setText(msg)

    def on_download_done(self, saved):
        self.btn_download.setEnabled(True)
        self.btn_search.setEnabled(True)
        QMessageBox.information(self, '下载完成', '已保存 %d 首到:\n%s' % (len(saved), self.save_dir))

    def on_download_failed(self, err):
        self.btn_download.setEnabled(True)
        self.btn_search.setEnabled(True)
        self.bar.setValue(0)
        self.lbl_status.setText('下载中断')
        QMessageBox.critical(self, '下载出错', err[-1200:])


def install_excepthook():
    '''未捕获异常落日志 + 弹窗，避免“点了没反应”'''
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


def run_selftest():
    '''无界面自检：跑一次真实搜索，把结果写到文件里，用于验证打包产物'''
    report = {'cwd': os.getcwd(), 'runtime_dir': runtime_dir(), 'frozen': bool(getattr(sys, 'frozen', False))}
    try:
        cfg = {'MiguMusicClient': {'work_dir': runtime_dir()}}
        client = musicdl.MusicClient(music_sources=['MiguMusicClient'], init_music_clients_cfg=cfg)
        results = client.search(keyword='晴天')
        tracks = [t for tracks in (results or {}).values() for t in (tracks or [])]
        report['ok'] = True
        report['count'] = len(tracks)
        report['sample'] = [{'song_name': t.get('song_name'), 'singers': t.get('singers'),
                             'download_url': str(t.get('download_url'))[:80]} for t in tracks[:3]]
    except Exception:
        report['ok'] = False
        report['error'] = traceback.format_exc()
    out = os.path.join(runtime_dir(), 'selftest.json')
    with open(out, 'w', encoding='utf-8') as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    return 0 if report.get('ok') else 1


def main():
    # 先切到可写目录：库里有相对路径写入，安装版的 exe 目录是只读的
    try:
        os.chdir(runtime_dir())
    except Exception:
        pass
    if '--selftest' in sys.argv:
        sys.exit(run_selftest())
    install_excepthook()
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont('Microsoft YaHei', 9))
    win = MusicDLWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
