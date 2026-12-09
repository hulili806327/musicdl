'''
Function:
    MusicDL Server —— 一键把仓库自带的网页版播放器跑起来，供手机 App / 浏览器访问
Notes:
    - 默认监听 0.0.0.0:5555，同一 WiFi 下的手机可直接访问
    - 下载文件落在 用户音乐目录/musicdl/downloads，不会塞进临时目录
'''

import os
import sys
import socket
import tempfile
import importlib.util

PORT = int(os.environ.get('PORT', '5555'))


def runtime_dir():
    '''musicdl 内部工作目录（搜索中间产物），必须是绝对可写路径。

    库默认用相对路径 'musicdl_outputs'，一旦宿主目录只读就会抛 WinError 5。
    '''
    if getattr(sys, 'frozen', False):
        roots = [os.environ.get('LOCALAPPDATA'), tempfile.gettempdir(), os.path.expanduser('~')]
    else:
        roots = [os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                 tempfile.gettempdir()]
    for root in roots:
        if not root:
            continue
        path = os.path.normpath(os.path.join(
            root, 'MusicDL Server' if getattr(sys, 'frozen', False) else '.runtime', 'runtime'))
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, '.write_probe')
            with open(probe, 'w', encoding='utf-8') as fp:
                fp.write('ok')
            os.remove(probe)
            return path
        except Exception:
            continue
    return tempfile.gettempdir()


def base_dir():
    '''打包后从 _MEIPASS 取资源，源码运行取当前目录'''
    if getattr(sys, 'frozen', False):
        return os.path.join(sys._MEIPASS, 'webplayer')
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'webplayer')


def download_dir():
    try:
        music = os.path.join(os.path.expanduser('~'), 'Music')
        root = music if os.path.isdir(music) else os.path.expanduser('~')
    except Exception:
        root = os.path.abspath('.')
    path = os.path.normpath(os.path.join(root, 'musicdl', 'downloads'))
    os.makedirs(path, exist_ok=True)
    return path


def lan_ip():
    '''拿本机在局域网里的地址（UDP 连接不发包，只是让系统选路）'''
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        return s.getsockname()[0]
    except Exception:
        return '127.0.0.1'
    finally:
        s.close()


def load_webplayer():
    app_py = os.path.join(base_dir(), 'app.py')
    if not os.path.exists(app_py):
        raise SystemExit('找不到网页播放器资源: %s' % app_py)
    spec = importlib.util.spec_from_file_location('musicdl_webplayer', app_py)
    module = importlib.util.module_from_spec(spec)
    sys.modules['musicdl_webplayer'] = module
    spec.loader.exec_module(module)
    # 把下载目录从临时目录改到持久目录
    module.DOWNLOAD_DIR = download_dir()
    os.makedirs(module.DOWNLOAD_DIR, exist_ok=True)
    return module.app


def banner():
    ip = lan_ip()
    line = '=' * 58
    print(line)
    print('  MusicDL Server 已启动')
    print('  本机访问:   http://127.0.0.1:%d' % PORT)
    print('  手机访问:   http://%s:%d' % (ip, PORT))
    print('  下载目录:   %s' % download_dir())
    print(line)
    print('  手机 App 里填上面「手机访问」那个地址即可。')
    print('  若手机连不上：检查是否同一 WiFi、电脑防火墙是否放行 %d 端口。' % PORT)
    print('  关闭窗口即停止服务（Ctrl+C）。')
    print(line)


def main():
    # 切到可写目录并把工作目录传给播放器，避免只读宿主目录下建 musicdl_outputs 失败
    work = runtime_dir()
    os.environ['MUSICDL_WORK_DIR'] = work
    try:
        os.chdir(work)
    except Exception:
        pass
    app = load_webplayer()
    banner()
    try:
        app.run(host='0.0.0.0', port=PORT, threaded=True, debug=False, use_reloader=False)
    except KeyboardInterrupt:
        print('\n已停止。')
    except OSError as err:
        print('\n启动失败: %s' % err)
        print('端口 %d 可能被占用，试试设置环境变量 PORT 换一个端口。' % PORT)
        input('按回车退出...')


if __name__ == '__main__':
    main()
