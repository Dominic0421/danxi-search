"""Local login for DanXi Search on Windows. No desktop app state is read."""
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException
import ctypes as ct
from ctypes import wintypes as wt

TARGET = "Codex/danxi-search/session-v1"
HOSTS = {k: "https://" + k + ".fduhole.com/api" for k in ("auth", "forum", "danke")}


class Problem(Exception):
    pass


class Unauthorized(Problem):
    pass


class UnavailablePost(Problem):
    pass


def validated(data):
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), str) and data[k] and data[k].isascii()
        and data[k].isprintable() for k in ("access", "refresh")
    ):
        raise Problem("登录令牌格式异常，请重新登录。")
    return {k: data[k] for k in ("access", "refresh")}


class Credential(ct.Structure):
    _fields_ = [
        ("flags", wt.DWORD), ("kind", wt.DWORD), ("target", wt.LPWSTR),
        ("comment", wt.LPWSTR), ("written", wt.FILETIME), ("size", wt.DWORD),
        ("blob", ct.c_void_p), ("persist", wt.DWORD), ("count", wt.DWORD),
        ("attrs", ct.c_void_p), ("alias", wt.LPWSTR), ("user", wt.LPWSTR),
    ]


adv = ct.WinDLL("advapi32", use_last_error=True)
Pointer = ct.POINTER(Credential)
adv.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(Pointer)]
adv.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
adv.CredWriteW.argtypes = [Pointer, wt.DWORD]
adv.CredFree.argtypes = [ct.c_void_p]
adv.CredFree.restype = None


def vault(action="read", data=None):
    # CRED_TYPE_GENERIC=1; CRED_PERSIST_LOCAL_MACHINE=2. The blob holds UTF-8 bytes.
    if action == "save":
        raw = json.dumps(validated(data), separators=(",", ":")).encode()
        buffer = ct.create_string_buffer(raw)
        item = Credential(kind=1, target=TARGET, user="danxi-search", persist=2,
                          size=len(raw), blob=ct.addressof(buffer))
        if adv.CredWriteW(ct.byref(item), 0):
            return
    elif action == "clear":
        if adv.CredDeleteW(TARGET, 1, 0):
            return
    else:
        ptr = Pointer()
        if adv.CredReadW(TARGET, 1, 0, ct.byref(ptr)):
            try:
                raw = ct.string_at(ptr.contents.blob, ptr.contents.size)
                return validated(json.loads(raw))
            except (ValueError, TypeError):
                raise Problem("本机登录信息异常，请重新登录。") from None
            finally:
                adv.CredFree(ptr)
    code = ct.get_last_error()
    if code == 1168 and action != "save":
        return None
    raise Problem(f"Windows 凭据管理器读写失败（{code}），请检查本机账户设置。")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def opener():
    handlers = [NoRedirect()]
    if DIRECT:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


DIRECT = True


def connectivity():
    from concurrent.futures import ThreadPoolExecutor
    def probe(site):
        req = urllib.request.Request(HOSTS[site].removesuffix("api"), method="HEAD")
        try:
            with opener().open(req, timeout=7) as res:
                return res.status
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code
        except (OSError, HTTPException) as exc:
            return type(getattr(exc, "reason", exc)).__name__
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(zip(HOSTS, pool.map(probe, HOSTS)))


def request(site, path, params=None, token=None, body=None):
    url = HOSTS[site] + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"Accept": "application/json", "User-Agent": "danxi-search/1.0"}
    if token:
        headers["Authorization"] = "Bearer " + token
    method = "GET"
    payload = None
    if site == "auth":
        if path not in ("/login", "/refresh"):
            raise Problem("未知登录操作。")
        method = "POST"
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with opener().open(req, timeout=16) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 401:
            if path == "/login":
                raise Unauthorized("论坛登录失败，请检查论坛邮箱和密码。") from None
            raise Unauthorized("登录已失效，请运行 login 重新登录。") from None
        if error.code == 429:
            raise Problem("请求过于频繁，请稍后再试。") from None
        if (site == "forum" and path.startswith("/holes/") and path[7:].isdigit()
                and error.code in (403, 404, 410)):
            raise UnavailablePost(f"帖子不可用（HTTP {error.code}）。") from None
        raise Problem(f"{site} 返回 HTTP {error.code}，请检查网络、账号权限或服务状态。") from None
    except (urllib.error.URLError, OSError, HTTPException) as error:
        if isinstance(getattr(error, "reason", error), ssl.SSLError):
            raise Problem(f"{site} 的 TLS 连接失败，请检查校园网、VPN 和代理。") from None
        raise Problem(f"无法连接 {site}.fduhole.com，请确认校园网或校园 VPN 可用。") from None
    except ValueError:
        raise Problem(f"{site} 返回的不是有效 JSON，请检查网络和接口状态。") from None


class Client:
    def __init__(self):
        self.tokens = vault()
        if not self.tokens:
            raise Problem("尚未登录，请运行 login，在本机窗口输入旦夕论坛账号。")
        self.refreshed = False

    def get(self, site, path, **params):
        if site not in ("forum", "danke"):
            raise Problem("无法识别的数据来源。")
        try:
            return request(site, path, params, self.tokens["access"])
        except Unauthorized:
            if self.refreshed:
                raise
            self.refreshed = True
        self.tokens = validated(request("auth", "/refresh", token=self.tokens["refresh"]))
        vault("save", self.tokens)
        return request(site, path, params, self.tokens["access"])


def login():
    import tkinter as tk
    from tkinter import ttk
    from threading import Thread
    from queue import Queue, Empty

    root = tk.Tk()
    root.title("旦夕检索 · 登录")
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.pack()
    ttk.Label(panel, text="登录旦夕树洞和蛋壳课评", font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    ttk.Label(panel, text="使用旦夕论坛账号。请勿输入学校 UIS 或邮箱服务的密码。").pack(anchor="w", pady=(8, 16))
    fields = []
    for label, mask in (("论坛邮箱", ""), ("论坛密码", "●")):
        ttk.Label(panel, text=label).pack(anchor="w")
        entry = ttk.Entry(panel, width=46, show=mask, font=("Microsoft YaHei UI", 11))
        entry.pack(fill="x", pady=(4, 12))
        fields.append(entry)
    mail, password = fields
    ttk.Label(panel, text="凭据只发往 https://auth.fduhole.com/api/login\n仅登录令牌存入本机 Windows 凭据管理器。").pack(anchor="w")
    message = tk.StringVar()
    notice = ttk.Label(panel, textvariable=message, wraplength=410, foreground="#a83628")
    notice.pack(anchor="w", pady=10)
    result = Queue()
    ok = False

    def send(email, secret):
        try:
            result.put(validated(request("auth", "/login", body={"email": email, "password": secret})))
        except Problem as error:
            result.put(str(error))
        except Exception:
            result.put("本机登录出现异常，未保存密码。")

    def poll():
        nonlocal ok
        try:
            data = result.get_nowait()
        except Empty:
            root.after(150, poll)
            return
        if isinstance(data, dict):
            try:
                vault("save", data)
            except Problem as error:
                data = str(error)
            else:
                ok = True
                notice.configure(foreground="#006658")
                message.set("已登录。可以关闭这个窗口。")
                root.after(1300, root.destroy)
                return
        message.set(data)
        button.state(["!disabled"])
        password.focus_set()

    def submit(event=None):
        if button.instate(["disabled"]):
            return
        if not mail.get().strip() or not password.get():
            message.set("请输入论坛邮箱和密码。")
            return
        button.state(["disabled"])
        message.set("正在登录…")
        Thread(target=send, args=(mail.get().strip(), password.get()), daemon=True).start()
        password.delete(0, "end")
        root.after(150, poll)

    button = ttk.Button(panel, text="登录", command=submit)
    button.pack(fill="x", ipady=5)
    root.bind("<Return>", submit)
    root.eval("tk::PlaceWindow . center")
    root.attributes("-topmost", True)
    root.after(800, lambda: root.attributes("-topmost", False))
    mail.focus_set()
    root.mainloop()
    if not ok:
        raise Problem("已取消登录。")

