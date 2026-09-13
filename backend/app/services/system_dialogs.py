"""系统原生对话框（tkinter）：供设置页选择备份目录等场景。

后端与浏览器同机运行，弹出的就是用户屏幕上的原生「浏览文件夹」窗口；
对话框阻塞直到用户选择或取消，期间同一时刻只允许一个窗口（加锁防重复弹窗）。
"""
import threading


class DialogBusyError(Exception):
    """已有一个对话框打开，拒绝再次弹出。"""


_dialog_lock = threading.Lock()


def pick_folder(title: str = "选择文件夹") -> str | None:
    """弹出系统目录选择对话框，返回所选路径；用户取消返回 None。

    在独立线程中创建临时 Tk root（uvicorn 接口跑在线程池里），
    置顶显示避免被主窗口挡住，用完即销毁。
    """
    if not _dialog_lock.acquire(blocking=False):
        raise DialogBusyError("已有一个选择窗口打开")
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        try:
            root.withdraw()
            root.attributes("-topmost", True)
            root.update()
            path = filedialog.askdirectory(title=title, parent=root)
        finally:
            root.destroy()
        return path or None
    finally:
        _dialog_lock.release()
