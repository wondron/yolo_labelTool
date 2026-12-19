"""飞书：往群的自定义机器人发消息，和拿着应用的凭据调开放接口（回话、查名字）。

群的自定义机器人——在飞书的群里：设置 → 群机器人 → 添加机器人 → 自定义机器人，得到一个 Webhook 地址
（https://open.feishu.cn/open-apis/bot/v2/hook/…）。机器人的安全设置可以选自定义关键词（消息里要带着它）、
签名校验（请求体里带上时间戳和用密钥算出的签名）、IP 白名单。这里管签名；关键词由写消息的人保证带上。
每个机器人每分钟最多 100 条、每秒最多 5 条，超了会被限流一阵。

应用（App）——飞书「企业自建应用」：用 App ID、App Secret 换一个 tenant_access_token（约两小时有效），带着它
回一条消息、查一个人的名字。收消息的那条长连接在 app.clients.feishu_ws。

飞书拒绝时怎么回答（2026-12-19 用编的凭据实际问到的）：自定义机器人、换 token 的接口是 HTTP 200，JSON 里的 code
不是 0；带 token 的开放接口是 HTTP 400，同样带着 code 和 msg。

只用标准库：发一条消息不值得多一个依赖。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, Literal

HOST = "https://open.feishu.cn"
WEBHOOK_KEYWORD = "来财"
WEBHOOK_PREFIX = HOST + "/open-apis/bot/v2/hook/"
_WEBHOOK = re.compile(re.escape(WEBHOOK_PREFIX) + r"[0-9A-Za-z_-]{8,200}")
TOKEN_URL = HOST + "/open-apis/auth/v3/tenant_access_token/internal"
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


# -- 群的自定义机器人 ----------------------------------------------------------------------------


def webhook_problem(webhook: str) -> str | None:
    """这个地址为什么不是飞书自定义机器人的 Webhook；是的时候为 None。只认飞书自己的地址：这里填什么，后端就往
    哪里发请求。"""
    if _WEBHOOK.fullmatch(webhook):
        return None
    if not webhook.startswith(WEBHOOK_PREFIX):
        return f"飞书机器人的 Webhook 地址要以 {WEBHOOK_PREFIX} 开头：在群的机器人设置里复制整条地址"
    return "飞书机器人的 Webhook 地址不对：hook/ 后面是一串字母、数字和短横线，要整条复制，后面不带别的东西"


def sign(secret: str, timestamp_s: int) -> str:
    """签名校验用的签名：以「时间戳\\n密钥」为密钥，对空的内容算 HMAC-SHA256，再做 Base64。时间戳是秒；飞书只认
    前后一小时以内的。"""
    key = f"{timestamp_s}\n{secret}".encode("utf-8")
    return base64.b64encode(hmac.new(key, b"", hashlib.sha256).digest()).decode("ascii")


# 飞书不收时的 code → 是哪一种毛病（19001 是 2026-12-19 实际问到的，其余来自飞书的文档）
_WEBHOOK_CODES = {19001: "address", 19021: "sign", 19022: "ip", 19024: "keyword", 11232: "fast"}
_WEBHOOK_HINTS = {
    "keyword": f"机器人的安全设置是「自定义关键词」，消息里没有带着它：把关键词设成「{WEBHOOK_KEYWORD}」",
    "sign": "签名校验没对上：机器人开了「签名校验」就把密钥填到页面上；已经填了，检查有没有抄全、电脑的时间准不准",
    "ip": "机器人的安全设置是「IP 白名单」，这台电脑的出口地址不在里面",
    "address": "Webhook 地址不对，或者这个机器人已经被删掉了",
    "fast": "发得太频繁被限流了（每个机器人每分钟最多 100 条），过一会儿再试",
}


def _refusal(code: object, message: str) -> str:
    """飞书不收时回的 msg 是英文的：常见的几种写成该去改哪里，原话附在后面。"""
    kind = _WEBHOOK_CODES.get(code) if isinstance(code, int) else None
    if kind is None:
        lowered = message.lower()
        if "key words" in lowered or "keyword" in lowered:
            kind = "keyword"
        elif "sign" in lowered or "timestamp" in lowered:
            kind = "sign"
        elif "ip not allowed" in lowered or "whitelist" in lowered:
            kind = "ip"
        elif "token" in lowered:
            kind = "address"
        elif "frequen" in lowered or "too many" in lowered or "rate limit" in lowered:
            kind = "fast"
    return _WEBHOOK_HINTS.get(kind or "", "飞书没有收下这条消息") + _tail(code, message)


def send_text(webhook: str, secret: str, text: str, *, timeout: float = TIMEOUT_S, post: Post = _post,
              now: Callable[[], float] = time.time) -> None:
    """把 text 发到这个机器人所在的群。secret：安全设置开了「签名校验」时的密钥，没开就给空的。发不出去、飞书不收
    时抛 FeishuError；这要等网络，别在不能等的线程里调。"""
    problem = webhook_problem(webhook)
    if problem is not None:
        raise FeishuError(problem)
    body: dict[str, Any] = {"msg_type": "text", "content": {"text": text}}
    if secret:
        timestamp = int(now())
        body = {"timestamp": str(timestamp), "sign": sign(secret, timestamp), **body}
    answer = call(webhook, body, timeout=timeout, post=post)
    code = answer.get("code", answer.get("StatusCode"))
    if code is None:
        raise FeishuError("飞书的回答看不懂，消息可能没发出去")
    if code != 0:
        raise FeishuError(_refusal(code, str(answer.get("msg") or answer.get("StatusMessage") or "")))


# -- 应用 --------------------------------------------------------------------------------------


def _denied(code: object, message: str) -> bool:
    """飞书说的是「应用没有这个权限」。"""
    lowered = message.lower()
    return code == 99991672 or "access denied" in lowered or "scope" in lowered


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
                raise FeishuError("飞书不认这组 App ID 和 App Secret" + _tail(code, str(answer.get("msg") or "")))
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
        if code == 0:
            return
        if _denied(code, message):
            hint = ("应用没有发消息的权限：到飞书开放平台的应用里「权限管理」开通「以应用的身份发消息」"
                    "（im:message:send_as_bot），再发布一个版本")
        else:
            hint = "飞书没有收下这句回话"
        raise FeishuError(hint + _tail(code, message))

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
