# -*- coding: utf-8 -*-
"""
main.py — 端口监视器 GUI

可视化展示所有端口占用,支持搜索/过滤、排序、强制结束进程、
定位可执行文件、查看进程详情。基于 CustomTkinter + ttk.Treeview。
"""

import csv
import ctypes
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import customtkinter as ctk

import core

APP_NAME = "Port Monitor 端口监视器"
APP_VERSION = "1.0"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


# Treeview 列定义: (列key, 标题, 宽度, 锚点, 是否数字排序)
COLUMNS = [
    ("proto",  "协议",   60,  "center", False),
    ("local",  "本地地址",          180, "w",      False),
    ("port",   "端口",   70,  "center", True),
    ("status", "状态",   110, "center", False),
    ("pid",    "PID",    70,  "center", True),
    ("pname",  "进程名",            150, "w",      False),
    ("remote", "远程地址",          170, "w",      False),
    ("exe",    "可执行文件路径",     360, "w",      False),
]


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME}  v{APP_VERSION}")
        self.geometry("1360x800")
        self.minsize(1000, 600)

        self._all_conns = []        # 最近一次完整数据
        self._row_meta = {}         # iid -> Connection
        self._rendered_rows = []    # 当前界面上(已过滤排序)的 Connection 列表,用于导出
        self._sort_col = "port"
        self._sort_reverse = False
        self._auto_job = None
        self._loading = False
        self._filter_job = None     # 搜索防抖定时器
        self._font_size = 12        # 表格字号,可调

        self._build_topbar()
        self._build_table()
        self._build_statusbar()
        self._apply_font()

        # 启动即加载
        self.after(200, self.refresh)

    # ---------------- UI 构建 ----------------
    def _build_topbar(self):
        bar = ctk.CTkFrame(self, corner_radius=0)
        bar.pack(side="top", fill="x")

        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=10)

        # 搜索字段选择 + 搜索框
        ctk.CTkLabel(inner, text="搜索").pack(side="left", padx=(0, 4))
        self.field_var = tk.StringVar(value="全部字段")
        field_menu = ctk.CTkOptionMenu(
            inner, variable=self.field_var, width=120,
            values=["全部字段", "协议", "本地地址", "端口", "状态",
                    "PID", "进程名", "远程地址", "可执行文件路径"],
            command=lambda _: self._apply_filter())
        field_menu.pack(side="left", padx=(0, 6))

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._debounced_filter())
        search = ctk.CTkEntry(inner, textvariable=self.search_var, width=240,
                              placeholder_text="输入关键字筛选…")
        search.pack(side="left")

        clear = ctk.CTkButton(inner, text="清空", width=56,
                              fg_color="#444c56", hover_color="#586069",
                              command=self._clear_filters)
        clear.pack(side="left", padx=(6, 0))

        # 协议过滤
        self.proto_var = tk.StringVar(value="全部")
        proto = ctk.CTkOptionMenu(inner, values=["全部", "TCP", "UDP"],
                                  variable=self.proto_var, width=90,
                                  command=lambda _: self._apply_filter())
        proto.pack(side="left", padx=(10, 0))

        # 仅监听
        self.listen_var = tk.BooleanVar(value=False)
        listen = ctk.CTkCheckBox(inner, text="仅监听端口", variable=self.listen_var,
                                 command=self._apply_filter, width=20)
        listen.pack(side="left", padx=(12, 0))

        # 字号调节
        ctk.CTkLabel(inner, text="字号").pack(side="left", padx=(16, 4))
        self.font_var = tk.StringVar(value=str(self._font_size))
        font_menu = ctk.CTkOptionMenu(
            inner, values=["9", "10", "11", "12", "13", "14", "16", "18", "20"],
            variable=self.font_var, width=64,
            command=self._on_font_change)
        font_menu.pack(side="left")

        # 右侧按钮组
        self.refresh_btn = ctk.CTkButton(inner, text="刷新", width=70, command=self.refresh)
        self.refresh_btn.pack(side="right")

        self.auto_var = tk.BooleanVar(value=False)
        auto = ctk.CTkCheckBox(inner, text="自动刷新", variable=self.auto_var,
                               command=self._toggle_auto, width=20)
        auto.pack(side="right", padx=(0, 12))

        self.interval_var = tk.StringVar(value="3s")
        interval = ctk.CTkOptionMenu(inner, values=["2s", "3s", "5s", "10s"],
                                     variable=self.interval_var, width=70)
        interval.pack(side="right", padx=(0, 8))

        self.export_btn = ctk.CTkButton(inner, text="导出CSV", width=80,
                                        fg_color="#2e7d32", hover_color="#1b5e20",
                                        command=self._export_csv)
        self.export_btn.pack(side="right", padx=(0, 8))

        self.kill_btn = ctk.CTkButton(inner, text="强制结束", width=90,
                                      fg_color="#b3261e", hover_color="#8c1d18",
                                      command=self._kill_selected)
        self.kill_btn.pack(side="right", padx=(0, 8))

        self.locate_btn = ctk.CTkButton(inner, text="定位文件", width=90,
                                        command=self._locate_selected)
        self.locate_btn.pack(side="right", padx=(0, 8))

        self.detail_btn = ctk.CTkButton(inner, text="详情", width=70,
                                        command=self._show_detail)
        self.detail_btn.pack(side="right", padx=(0, 8))

    def _build_table(self):
        wrap = ctk.CTkFrame(self, corner_radius=8)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        self._style_treeview()

        cols = [c[0] for c in COLUMNS]
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings",
                                 selectmode="browse", style="PM.Treeview")
        for key, title, width, anchor, _num in COLUMNS:
            self.tree.heading(key, text=title,
                              command=lambda k=key: self._sort_by(k))
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "exe"))

        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)

        self.tree.tag_configure("listen", foreground="#4ec9b0")
        self.tree.tag_configure("odd", background="#23272e")
        self.tree.tag_configure("even", background="#1e2228")

        self.tree.bind("<Double-1>", lambda e: self._show_detail())
        self.tree.bind("<Button-3>", self._popup_menu)

        # 右键菜单
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="查看详情", command=self._show_detail)
        self.menu.add_command(label="定位可执行文件", command=self._locate_selected)
        self.menu.add_separator()
        self.menu.add_command(label="强制结束进程", command=self._kill_selected)
        self.menu.add_command(label="复制路径", command=self._copy_path)

    def _build_statusbar(self):
        self.status = ctk.CTkLabel(self, text="就绪", anchor="w")
        self.status.pack(side="bottom", fill="x", padx=16, pady=(0, 8))

    def _style_treeview(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("PM.Treeview",
                        background="#1e2228", fieldbackground="#1e2228",
                        foreground="#e6e6e6", rowheight=28, borderwidth=0)
        style.configure("PM.Treeview.Heading",
                        background="#2b303a", foreground="#cfd3dc",
                        relief="flat", font=("Microsoft YaHei UI", 9, "bold"))
        style.map("PM.Treeview.Heading",
                  background=[("active", "#343b47")])
        style.map("PM.Treeview",
                  background=[("selected", "#2f6fb3")],
                  foreground=[("selected", "#ffffff")])

    # ---------------- 字号 ----------------
    def _on_font_change(self, _value=None):
        try:
            self._font_size = int(self.font_var.get())
        except ValueError:
            self._font_size = 11
        self._apply_font()

    def _apply_font(self):
        size = self._font_size
        style = ttk.Style()
        # 行高随字号自适应,保证文字不被截断
        rowheight = int(size * 2.2) + 6
        style.configure("PM.Treeview",
                        font=("Microsoft YaHei UI", size),
                        rowheight=rowheight)
        style.configure("PM.Treeview.Heading",
                        font=("Microsoft YaHei UI", max(size, 9), "bold"))

    # ---------------- 数据加载 ----------------
    def refresh(self):
        if self._loading:
            return
        self._loading = True
        self.refresh_btn.configure(text="刷新中…", state="disabled")
        self.status.configure(text="正在枚举端口…")
        threading.Thread(target=self._load_worker, daemon=True).start()

    def _load_worker(self):
        try:
            conns = core.list_connections(kind="inet")
        except Exception as e:
            conns = []
            self.after(0, lambda: self.status.configure(text=f"加载失败: {e}"))
        self.after(0, lambda: self._on_loaded(conns))

    def _on_loaded(self, conns):
        self._all_conns = conns
        self._loading = False
        self.refresh_btn.configure(text="刷新", state="normal")
        self._apply_filter()

    # ---------------- 过滤 / 排序 / 渲染 ----------------
    @staticmethod
    def _conn_key(c):
        """连接的稳定标识,用于刷新后复原选中行。"""
        return (c.proto, c.local_display, c.remote_display, c.pid, c.status)

    def _col_text(self, c, key):
        """取某列在界面上显示的文本,供筛选/导出统一使用。"""
        if key == "proto":
            return c.proto or ""
        if key == "local":
            return c.local_display or ""
        if key == "port":
            return "" if c.local_port is None else str(c.local_port)
        if key == "status":
            return c.status or ""
        if key == "pid":
            return "" if c.pid is None else str(c.pid)
        if key == "pname":
            return c.pname or ""
        if key == "remote":
            return c.remote_display or ""
        if key == "exe":
            return c.exe or ""
        return ""

    # 搜索字段下拉显示名 -> 列key (None 表示全部字段)
    _FIELD_MAP = {
        "全部字段": None, "协议": "proto", "本地地址": "local",
        "端口": "port", "状态": "status", "PID": "pid",
        "进程名": "pname", "远程地址": "remote", "可执行文件路径": "exe",
    }

    def _debounced_filter(self):
        """搜索框输入防抖: 停止输入 200ms 后才真正过滤,避免逐字卡顿。"""
        if self._filter_job is not None:
            self.after_cancel(self._filter_job)
        self._filter_job = self.after(200, self._apply_filter)

    def _apply_filter(self):
        self._filter_job = None
        kw = self.search_var.get().strip().lower()
        proto = self.proto_var.get()
        listen_only = self.listen_var.get()
        field_key = self._FIELD_MAP.get(self.field_var.get())

        rows = []
        for c in self._all_conns:
            if proto != "全部" and c.proto != proto:
                continue
            if listen_only and c.status != "LISTEN":
                continue
            if kw:
                if field_key is None:
                    hay = " ".join(str(x) for x in (
                        c.local_port, c.pid, c.pname, c.exe,
                        c.local_ip, c.proto, c.status, c.remote_display) if x)
                else:
                    hay = self._col_text(c, field_key)
                if kw not in hay.lower():
                    continue
            rows.append(c)

        self._render(rows)

    def _sort_by(self, col):
        if self._sort_col == col:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_col = col
            self._sort_reverse = False
        self._apply_filter()

    def _sort_key(self, c):
        col = self._sort_col
        if col == "port":
            return (c.local_port is None, c.local_port or 0)
        if col == "pid":
            return (c.pid is None, c.pid or 0)
        if col == "local":
            return (c.local_ip or "")
        if col == "remote":
            return (c.remote_display or "")
        return (str(getattr_safe(c, col)) or "").lower()

    def _render(self, rows):
        rows = sorted(rows, key=self._sort_key, reverse=self._sort_reverse)
        self._rendered_rows = rows      # 供导出 CSV 使用(当前过滤+排序后的视图)

        # 记录刷新前的选中项(用稳定键)与滚动位置,刷新后尽量复原
        prev_key = None
        sel = self.tree.selection()
        if sel:
            pc = self._row_meta.get(sel[0])
            if pc is not None:
                prev_key = self._conn_key(pc)
        prev_scroll = self.tree.yview()[0]

        self.tree.delete(*self.tree.get_children())
        self._row_meta.clear()

        restore_iid = None
        for i, c in enumerate(rows):
            values = (
                c.proto,
                c.local_display,
                c.local_port if c.local_port is not None else "-",
                c.status,
                c.pid if c.pid is not None else "-",
                c.pname,
                c.remote_display,
                c.exe or "-",
            )
            tags = ["even" if i % 2 == 0 else "odd"]
            if c.status == "LISTEN":
                tags.append("listen")
            iid = self.tree.insert("", "end", values=values, tags=tags)
            self._row_meta[iid] = c
            if prev_key is not None and self._conn_key(c) == prev_key:
                restore_iid = iid

        # 复原选中项与滚动位置
        if restore_iid is not None:
            self.tree.selection_set(restore_iid)
            self.tree.focus(restore_iid)
        if rows:
            self.tree.yview_moveto(prev_scroll)

        # 更新表头排序箭头
        for key, title, *_ in COLUMNS:
            arrow = ""
            if key == self._sort_col:
                arrow = "  ▼" if self._sort_reverse else "  ▲"
            self.tree.heading(key, text=title + arrow)

        listen_n = sum(1 for c in rows if c.status == "LISTEN")
        admin = "管理员" if is_admin() else "普通权限(部分进程不可见/不可结束)"
        self.status.configure(
            text=f"共 {len(rows)} 条连接 · 监听 {listen_n} 个 · 运行身份: {admin}")

    # ---------------- 选中项操作 ----------------
    def _selected_conn(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return self._row_meta.get(sel[0])

    def _kill_selected(self):
        c = self._selected_conn()
        if not c:
            messagebox.showinfo("提示", "请先选中一行")
            return
        if c.pid in (None, 0):
            messagebox.showwarning("无法结束", "该连接属于系统进程,不可结束。")
            return
        if not messagebox.askyesno(
                "确认强制结束",
                f"确定要强制结束以下进程吗?\n\n"
                f"进程: {c.pname}\nPID: {c.pid}\n"
                f"端口: {c.local_port}\n路径: {c.exe or '未知'}\n\n"
                f"该操作会立即终止进程,未保存的数据可能丢失。"):
            return
        ok, msg = core.kill_pid(c.pid, force=True)
        if ok:
            self.status.configure(text=msg)
            self.refresh()
        else:
            messagebox.showerror("结束失败", msg)

    def _locate_selected(self):
        c = self._selected_conn()
        if not c:
            messagebox.showinfo("提示", "请先选中一行")
            return
        ok, msg = core.open_file_location(c.exe)
        if not ok:
            messagebox.showwarning("定位失败", msg + f"\n\n路径: {c.exe or '未知'}")
        else:
            self.status.configure(text=msg)

    def _copy_path(self):
        c = self._selected_conn()
        if not c or not c.exe:
            return
        self.clipboard_clear()
        self.clipboard_append(c.exe)
        self.status.configure(text="路径已复制到剪贴板")

    def _clear_filters(self):
        self.search_var.set("")
        self.field_var.set("全部字段")
        self.proto_var.set("全部")
        self.listen_var.set(False)
        self._apply_filter()
        self.status.configure(text="已清空所有筛选条件")

    def _export_csv(self):
        """导出当前界面显示(已过滤排序)的连接为 CSV。"""
        rows = self._rendered_rows
        if not rows:
            messagebox.showinfo("提示", "当前没有可导出的数据")
            return
        default_name = time.strftime("端口列表_%Y%m%d_%H%M%S.csv")
        path = filedialog.asksaveasfilename(
            title="导出为 CSV",
            defaultextension=".csv",
            initialfile=default_name,
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return

        headers = ["协议", "地址族", "本地地址", "本地端口", "状态", "PID",
                   "进程名", "远程地址", "运行用户", "启动时间",
                   "可执行文件路径", "启动命令行"]
        try:
            # utf-8-sig 带 BOM,Excel 打开中文不乱码
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(headers)
                for c in rows:
                    w.writerow([
                        c.proto,
                        c.family,
                        c.local_display,
                        "" if c.local_port is None else c.local_port,
                        c.status,
                        "" if c.pid is None else c.pid,
                        c.pname,
                        c.remote_display,
                        c.username or "",
                        core.fmt_time(c.create_time),
                        c.exe or "",
                        c.cmdline or "",
                    ])
        except Exception as e:
            messagebox.showerror("导出失败", str(e))
            return

        self.status.configure(text=f"已导出 {len(rows)} 条到: {path}")
        if messagebox.askyesno("导出成功",
                               f"已导出 {len(rows)} 条连接到:\n{path}\n\n是否打开所在文件夹?"):
            try:
                core.open_file_location(path)
            except Exception:
                pass

    def _show_detail(self):
        c = self._selected_conn()
        if not c:
            messagebox.showinfo("提示", "请先选中一行")
            return
        DetailWindow(self, c)

    def _popup_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.selection_set(iid)
            try:
                self.menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.menu.grab_release()

    # ---------------- 自动刷新 ----------------
    def _toggle_auto(self):
        if self.auto_var.get():
            self._schedule_auto()
        elif self._auto_job:
            self.after_cancel(self._auto_job)
            self._auto_job = None

    def _schedule_auto(self):
        secs = int(self.interval_var.get().rstrip("s"))
        self.refresh()
        self._auto_job = self.after(secs * 1000, self._schedule_auto)


def getattr_safe(obj, name):
    try:
        return getattr(obj, name)
    except Exception:
        return ""


class DetailWindow(ctk.CTkToplevel):
    """进程/连接详情弹窗。"""

    def __init__(self, master, conn):
        super().__init__(master)
        self.title(f"详情 — {conn.pname} (PID {conn.pid})")
        self.geometry("640x460")
        self.transient(master)
        self.after(100, self.lift)

        fields = [
            ("协议", conn.proto),
            ("地址族", conn.family),
            ("本地地址", conn.local_display),
            ("远程地址", conn.remote_display),
            ("连接状态", conn.status),
            ("PID", conn.pid),
            ("进程名", conn.pname),
            ("运行用户", conn.username or "-"),
            ("启动时间", core.fmt_time(conn.create_time)),
            ("可执行文件", conn.exe or "未知"),
            ("启动命令行", conn.cmdline or "-"),
        ]

        box = ctk.CTkScrollableFrame(self)
        box.pack(fill="both", expand=True, padx=16, pady=16)

        for label, value in fields:
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", pady=4)
            ctk.CTkLabel(row, text=label, width=90, anchor="nw",
                         font=ctk.CTkFont(weight="bold")).pack(side="left")
            val = ctk.CTkTextbox(row, height=28 if len(str(value)) < 60 else 60,
                                 wrap="word", activate_scrollbars=False)
            val.pack(side="left", fill="x", expand=True)
            val.insert("1.0", str(value))
            val.configure(state="disabled")

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=16, pady=(0, 16))
        ctk.CTkButton(btns, text="定位文件",
                      command=lambda: core.open_file_location(conn.exe)).pack(side="left")
        ctk.CTkButton(btns, text="关闭", command=self.destroy).pack(side="right")


def main():
    app = App()
    if not is_admin():
        app.after(600, lambda: app.status.configure(
            text="提示: 当前为普通权限,部分系统进程的路径不可见且无法结束。建议以管理员身份运行。"))
    app.mainloop()


if __name__ == "__main__":
    main()
