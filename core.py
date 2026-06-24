# -*- coding: utf-8 -*-
"""
core.py — 端口与进程数据层

负责枚举系统上所有网络连接，并将其映射到占用它的进程
(PID / 进程名 / 可执行文件完整路径 / 启动命令行 / 创建时间),
同时提供结束进程、打开文件所在目录等操作。

所有对外接口都不抛异常到上层(尽量在内部消化为 None / 空),
以保证 GUI 刷新循环稳定。
"""

import os
import socket
import subprocess
import time

import psutil


# psutil 的连接类型 -> 人类可读的 (协议, 类型) 文本
_KIND_MAP = {
    (socket.AF_INET, socket.SOCK_STREAM): ("TCP", "IPv4"),
    (socket.AF_INET6, socket.SOCK_STREAM): ("TCP", "IPv6"),
    (socket.AF_INET, socket.SOCK_DGRAM): ("UDP", "IPv4"),
    (socket.AF_INET6, socket.SOCK_DGRAM): ("UDP", "IPv6"),
}


class Connection:
    """单条端口占用记录,字段都是已经格式化好的字符串/数字,方便 GUI 直接展示。"""

    __slots__ = (
        "proto", "family", "local_ip", "local_port",
        "remote_ip", "remote_port", "status",
        "pid", "pname", "exe", "cmdline", "username", "create_time",
    )

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    @property
    def remote_display(self):
        if self.remote_ip:
            return f"{self.remote_ip}:{self.remote_port}"
        return "-"

    @property
    def local_display(self):
        return f"{self.local_ip}:{self.local_port}"


def _addr(a):
    """psutil addr -> (ip, port),空地址返回 ('', None)。"""
    if not a:
        return "", None
    return (a.ip if a.ip else "", a.port)


def list_connections(kind="inet"):
    """
    枚举所有网络连接并附带进程信息。

    返回 Connection 列表。需要管理员权限才能看到全部进程的路径;
    无权限时部分字段会是 None / '拒绝访问',函数不会因此报错。
    """
    try:
        raw = psutil.net_connections(kind=kind)
    except psutil.AccessDenied:
        # 没权限时退化为只读取本进程相关 —— 基本拿不到东西,直接返回空
        return []
    except Exception:
        return []

    # 进程信息按 PID 缓存,避免同一进程多个连接时重复查询
    pcache = {}

    def proc_info(pid):
        if pid is None:
            return {}
        if pid in pcache:
            return pcache[pid]
        info = {"pname": None, "exe": None, "cmdline": None,
                "username": None, "create_time": None}
        try:
            p = psutil.Process(pid)
            with p.oneshot():
                try:
                    info["pname"] = p.name()
                except Exception:
                    pass
                try:
                    info["exe"] = p.exe()
                except (psutil.AccessDenied, psutil.ZombieProcess):
                    info["exe"] = "拒绝访问 (需管理员)"
                except Exception:
                    pass
                try:
                    cl = p.cmdline()
                    info["cmdline"] = " ".join(cl) if cl else None
                except Exception:
                    pass
                try:
                    info["username"] = p.username()
                except Exception:
                    pass
                try:
                    info["create_time"] = p.create_time()
                except Exception:
                    pass
        except psutil.NoSuchProcess:
            pass
        except Exception:
            pass
        pcache[pid] = info
        return info

    result = []
    for c in raw:
        proto, family = _KIND_MAP.get((c.family, c.type), ("?", "?"))
        lip, lport = _addr(c.laddr)
        rip, rport = _addr(c.raddr)
        pi = proc_info(c.pid)
        result.append(Connection(
            proto=proto,
            family=family,
            local_ip=lip,
            local_port=lport,
            remote_ip=rip,
            remote_port=rport,
            status=c.status if c.status and c.status != "NONE" else "-",
            pid=c.pid,
            pname=pi.get("pname") or ("系统/未知" if c.pid in (0, None) else "未知"),
            exe=pi.get("exe"),
            cmdline=pi.get("cmdline"),
            username=pi.get("username"),
            create_time=pi.get("create_time"),
        ))
    return result


def kill_pid(pid, force=True, timeout=3):
    """
    结束指定 PID 的进程。

    force=False 先尝试温和终止(terminate),force=True 直接 kill。
    返回 (ok: bool, msg: str)。
    """
    if pid in (None, 0):
        return False, "系统进程 (PID 0/None) 不可结束"
    try:
        p = psutil.Process(pid)
        name = p.name()
    except psutil.NoSuchProcess:
        return True, "进程已不存在"
    except Exception as e:
        return False, f"无法访问进程: {e}"

    try:
        if force:
            p.kill()
        else:
            p.terminate()
        try:
            p.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            # 温和失败则强杀兜底
            p.kill()
            p.wait(timeout=timeout)
        return True, f"已结束进程 {name} (PID {pid})"
    except psutil.AccessDenied:
        return False, f"权限不足,无法结束 {name} (PID {pid})。请以管理员身份运行。"
    except psutil.NoSuchProcess:
        return True, f"进程 {name} 已结束"
    except Exception as e:
        return False, f"结束失败: {e}"


def open_file_location(exe_path):
    """在资源管理器中定位到可执行文件。返回 (ok, msg)。"""
    if not exe_path or not os.path.isfile(exe_path):
        return False, "无有效文件路径可定位"
    try:
        # /select 让资源管理器选中该文件
        subprocess.Popen(["explorer", "/select,", os.path.normpath(exe_path)])
        return True, "已在资源管理器中定位"
    except Exception as e:
        return False, f"打开失败: {e}"


def fmt_time(ts):
    if not ts:
        return "-"
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    except Exception:
        return "-"
