"""飞书：拿着应用的凭据调开放接口（回话、往一个会话发消息、查名字）。

应用（App）——飞书「企业自建应用」，带着「机器人」能力：用 App ID、App Secret 换一个 tenant_access_token（约两小时
有效），带着它在一条消息下面回一句、往一个会话主动发一句、查一个人的名字。收消息的那条长连接在
app.clients.feishu_ws。收指令、回话、发通知都是这一个机器人。

飞书拒绝时怎么回答（2026-12-19 用编的凭据实际问到的）：换 token 的接口是 HTTP 200，JSON 里的 code 不是 0；
带 token 的开放接口是 HTTP 400，同样带着 code 和 msg。

只用标准库：发一条消息不值得多一个依赖。
"""

from __future__ import annotations

import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, Literal

HOST = "https://open.feishu.cn"
TOKEN_URL = HOST + "/open-apis/auth/v3/tenant_access_token/internal"
MESSAGES_URL = HOST + "/open-apis/im/v1/messages"
# 2026-12-19 在开着系统代理的开发机上量：一次请求 1.5–4 秒，偶尔一次十几秒
TIMEOUT_S = 15.0
_TOKEN_S = 7200.0  # 飞书没说 token 能用多久时按这个算
_TOKEN_SPARE_S = 300.0  # token 离过期还有这么久就换新的
_TOKEN_GONE = (99991661, 99991663)  # 飞书不认这个 token 了（没带上、过期或被换掉）
_SAID = 200  # 飞书的原话最多抄这么长（没权限时那句话里带着好几个网址）

# (地址, 请求体（None：GET）, 另外要带的请求头, 最多等多久) → 回答的原文。可替换（测试）
Post = Callable[[str, bytes | None, dict[str, str], float], bytes]


class FeishuError(Exception):
    """没做成，detail 是写给页面上的人看的原因。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


_tls_lock = threading.Lock()
_tls: dict[str, ssl.SSLContext] = {}  # "https"、"wss" 各一个


def tls_context(use: Literal["https", "wss"] = "https") -> ssl.SSLContext:
    """连飞书用的 TLS 上下文：HTTPS 请求（https）和长连接（wss，app.clients.feishu_ws）各一个，建一次，一直用。

    不留着的话，Python 3.11 的 urllib 每发一个请求、websockets 每连一次都会新建一个，而新建要把 Windows 的证书库
    读一遍：2026-12-19 在开发机上量是 8–19 毫秒，这段时间不放开解释器的锁（GIL），别的线程都跑不了。打地鼠的循环和
    点击线程也在里面：点击中每发一条通知、每重连一次飞书，它们就要停这么久。

    第一次调用时建（就是上面那 8–19 毫秒）：发通知的线程、收指令的线程一开起来就先调一次（Notifier.warm_up、
    feishu_ws.warm_up），不等到点击中；之后只是取出来。哪个线程调都行。两个上下文的设置和原来各自新建的一样：握手时
    发出去的东西没变，证书和主机名照常校验。

    里面的证书是建它那一刻系统里有的：后来才装上的根证书见 tls_failed；后来从系统里删掉的，要到后端重启才不再信。"""
    with _tls_lock:
        context = _tls.get(use)
        if context is None:
            context = ssl.create_default_context()
            if use == "https":  # http.client 给自己建的上下文设的两项；websockets 用的是原样的默认上下文
                context.set_alpn_protocols(["http/1.1"])
                if context.post_handshake_auth is not None:
                    context.post_handshake_auth = True
            _tls[use] = context
        return context


def tls_failed(context: ssl.SSLContext, error: BaseException) -> None:
    """用 context 没连成时调。原因是对方的证书没通过校验的话，这个上下文不再用，下次连接重新读一遍系统的证书库：
    上下文建好以后系统里才装上的根证书，它里面没有。别的原因（连不上、超时）不动它。"""
    reason = getattr(error, "reason", error)  # urllib 把原因包在 URLError.reason 里
    if isinstance(reason, ssl.SSLCertVerificationError):
        with _tls_lock:
            for use in [use for use, kept in _tls.items() if kept is context]:
                del _tls[use]


def _post(url: str, body: bytes | None, headers: dict[str, str], timeout: float) -> bytes:
    """先照系统现在的代理设置发（和浏览器走的路一样）；设了代理而它连不上时，直连再发一次。"""

    def send(proxies: dict[str, str]) -> bytes:
        # 请求每次新建：urllib 走代理时会把请求里的主机改成代理的，同一个请求再拿去「直连」，连的还是代理。
        # opener 也每次新建：urllib 默认的那个只在第一次用时读一回代理设置，之后系统里开关代理它都不知道
        request = urllib.request.Request(url, data=body, method="GET" if body is None else "POST",
                                         headers={"Content-Type": "application/json; charset=utf-8", **headers})
        context = tls_context()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies),
                                             urllib.request.HTTPSHandler(context=context))
        try:
            with opener.open(request, timeout=timeout) as response:
                return response.read()
        except OSError as exc:
            tls_failed(context, exc)
            raise

    proxies = urllib.request.getproxies()
    try:
        return send(proxies)
    except urllib.error.HTTPError:
        raise  # 飞书回答了：不是路不通
    except OSError:
        if not proxies.get(urllib.parse.urlsplit(url).scheme):
            raise  # 这个请求本来就没走代理
    return send({})


def _object(raw: bytes) -> dict[str, Any] | None:
    """回答的原文 → JSON 对象；不是的为 None。"""
    try:
        answer = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def call(url: str, body: dict[str, Any] | None, *, headers: dict[str, str] | None = None,
         timeout: float = TIMEOUT_S, post: Post = _post) -> dict[str, Any]:
    """问飞书的一个接口：body 是要发的 JSON（None：GET），得到回答的 JSON 对象。飞书拒绝时的回答（code 不是 0）
    照样给出，由调的人去看 code；连不上、回答看不懂时抛 FeishuError。地址是不是飞书的由调的人先查。这要等网络
    （最多约两个 timeout），别在不能等的线程里调。"""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    try:
        raw = post(url, data, headers or {}, timeout)
    except urllib.error.HTTPError as exc:
        try:
            answer = _object(exc.read())
        except (OSError, AttributeError):
            answer = None
        if answer is None or "code" not in answer:
            raise FeishuError(f"飞书返回了 HTTP {exc.code}") from exc
        return answer
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise FeishuError(f"连不上飞书（{reason}）：检查这台电脑的网络和代理") from exc
    answer = _object(raw)
    if answer is None:
        raise FeishuError("飞书的回答看不懂")
    return answer


def _tail(code: object, message: str) -> str:
    return f"（飞书的回答：{message[:_SAID] or '没有说明'}，code {code}）"


# -- 应用 --------------------------------------------------------------------------------------


def _denied(code: object, message: str) -> bool:
    """飞书说的是「应用没有这个权限」。"""
    lowered = message.lower()
    return code == 99991672 or "access denied" in lowered or "scope" in lowered


_NO_SCOPE = ("应用没有发消息的权限：到飞书开放平台的应用里「权限管理」开通「以应用的身份发消息」"
             "（im:message:send_as_bot），再发布一个版本")
# 飞书不收一条消息时的 code → 该去改哪里（飞书「发送消息」接口文档里的错误码，2026-12-24 读的）
_UNSENT_HINTS = {
    230002: "机器人不在那个群里了：把它重新拉进群",
    232009: "那个群已经解散了",
    230006: "应用还没有开「机器人」能力：到飞书开放平台的应用里「添加应用能力」加上机器人，再发布一个版本",
    230013: "这个人不在应用的可用范围里：到飞书开放平台的应用里改「可用范围」，再发布一个版本",
    230018: "那个群的设置不让机器人发言（比如只有指定的人能发言）",
    230035: "机器人在那个会话里发不了言：群禁言了，或者对方屏蔽了它",
    230053: "对方在飞书里设了不再接收这个机器人的消息",
    230020: "发得太频繁被限流了（同一个人、同一个群每秒最多 5 条），过一会儿再试",
    230027: "应用缺发消息的权限（往外部群发还要先给机器人开「对外共享」）",
    230034: "飞书不认这个会话的 ID",
}
_TOKEN_BARRED = 21001  # 换 token 时飞书说 Access denied due to platform policy（2026-12-24 实际遇到的）


def _unsent(code: object, message: str, fallback: str) -> str:
    """飞书不收一条消息时回的 msg 是英文的：常见的几种写成该去改哪里，原话附在后面。"""
    if _denied(code, message):
        hint = _NO_SCOPE
    else:
        hint = _UNSENT_HINTS.get(code, fallback) if type(code) is int else fallback
    return hint + _tail(code, message)


class App:
    """一个飞书应用（企业自建应用）：拿着它的 App ID、App Secret 调开放接口。token 留着用到快过期；哪个线程调都行。"""

    def __init__(self, app_id: str, app_secret: str, *, timeout: float = TIMEOUT_S, post: Post = _post,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.app_id = app_id
        self._app_secret = app_secret
        self._timeout, self._post, self._clock = timeout, post, clock
        self._lock = threading.Lock()
        self._token: tuple[str, float] | None = None  # (token, 用到什么时候)

    @property
    def credentials(self) -> tuple[str, str]:
        return self.app_id, self._app_secret

    def token(self) -> str:
        """调接口用的 tenant_access_token；拿不到抛 FeishuError。"""
        with self._lock:
            if self._token is not None and self._clock() < self._token[1]:
                return self._token[0]
            answer = call(TOKEN_URL, {"app_id": self.app_id, "app_secret": self._app_secret},
                          timeout=self._timeout, post=self._post)
            code, token, expire = answer.get("code"), answer.get("tenant_access_token"), answer.get("expire")
            if code not in (0, None):
                message = str(answer.get("msg") or "")
                if code == _TOKEN_BARRED or "access denied" in message.lower():
                    # 凭据写错了得到的是另一种回答（app id not exists 之类）：这一种改凭据没有用
                    raise FeishuError("飞书拒绝给这个应用发调接口用的 token：不是 App ID、App Secret 写错了，是飞书按平台的"
                                      "规定拦下了，要到飞书开放平台看这个应用的状态，或者问飞书的客服" + _tail(code, message))
                raise FeishuError("飞书不认这组 App ID 和 App Secret" + _tail(code, message))
            if not isinstance(token, str) or not token:
                raise FeishuError("飞书的回答看不懂，没有拿到调接口用的 token")
            lasts = float(expire) if isinstance(expire, (int, float)) and not isinstance(expire, bool) else _TOKEN_S
            self._token = (token, self._clock() + max(0.0, lasts - _TOKEN_SPARE_S))
            return token

    def _ask(self, url: str, body: dict[str, Any] | None) -> dict[str, Any]:
        """带着 token 问一个接口。飞书不认这个 token 了，就换一个新的再问一次。"""
        answer: dict[str, Any] = {}
        for _ in range(2):
            token = self.token()
            answer = call(url, body, headers={"Authorization": f"Bearer {token}"}, timeout=self._timeout,
                          post=self._post)
            if answer.get("code") not in _TOKEN_GONE:
                break
            with self._lock:
                if self._token is not None and self._token[0] == token:
                    self._token = None
        return answer

    def reply_text(self, message_id: str, text: str) -> None:
        """在一条消息下面回一句文字（message_id 是那条消息的 ID）。发不出去、飞书不收时抛 FeishuError。应用要有
        「以应用的身份发消息」（im:message:send_as_bot）的权限。"""
        url = f"{HOST}/open-apis/im/v1/messages/{urllib.parse.quote(message_id, safe='')}/reply"
        answer = self._ask(url, {"msg_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False)})
        code, message = answer.get("code"), str(answer.get("msg") or "")
        if code != 0:
            raise FeishuError(_unsent(code, message, "飞书没有收下这句回话"))

    def send_text(self, chat_id: str, text: str) -> None:
        """往一个会话主动发一句文字。chat_id 是那个会话的 ID：和机器人的单聊、机器人所在的群各有一个，收到的消息里
        带着（feishu_ws.BotMessage.chat_id）。发不出去、飞书不收时抛 FeishuError。应用要有「以应用的身份发消息」
        （im:message:send_as_bot）的权限，机器人要还在那个会话里：单聊的那个人在应用的可用范围里，群里还有这个机器人。
        飞书的限制：同一个人、同一个群每秒最多 5 条。"""
        answer = self._ask(MESSAGES_URL + "?receive_id_type=chat_id", {
            "receive_id": chat_id, "msg_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False)})
        code, message = answer.get("code"), str(answer.get("msg") or "")
        if code != 0:
            raise FeishuError(_unsent(code, message, "飞书没有收下这条消息"))

    def user_name(self, open_id: str) -> str:
        """这个人在飞书里的名字（open_id 是他在这个应用下的 ID）；飞书没给名字为空。查不了时抛 FeishuError：应用
        没有「获取用户基本信息」（contact:user.base:readonly）的权限，或者这个人不在应用能看到的通讯录范围里。"""
        url = f"{HOST}/open-apis/contact/v3/users/{urllib.parse.quote(open_id, safe='')}?user_id_type=open_id"
        answer = self._ask(url, None)
        code = answer.get("code")
        if code != 0:
            raise FeishuError("查不到这个人的名字" + _tail(code, str(answer.get("msg") or "")))
        data = answer.get("data")
        user = data.get("user") if isinstance(data, dict) else None
        name = user.get("name") if isinstance(user, dict) else None
        return name.strip() if isinstance(name, str) else ""
