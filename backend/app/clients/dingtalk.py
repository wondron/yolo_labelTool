"""钉钉群的自定义机器人：往它的 Webhook 发一条文字消息。

在钉钉的群里：群设置 → 机器人 → 添加机器人 → 自定义，得到一个 Webhook 地址
（https://oapi.dingtalk.com/robot/send?access_token=…）。机器人的安全设置三选一：自定义关键词（消息里要带着它）、
加签（地址后面带上时间戳和用密钥算出的签名）、IP 地址段。这里管加签；关键词由写消息的人保证带上。
每个机器人每分钟最多 20 条，超了会被限流一阵。

只用标准库：发一条消息不值得多一个依赖。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

WEBHOOK_PREFIX = "https://oapi.dingtalk.com/robot/send?access_token="
_WEBHOOK = re.compile(re.escape(WEBHOOK_PREFIX) + r"[0-9A-Za-z_-]{8,200}")
# 2026-12-18 在开着系统代理的开发机上量：第一次请求约 7 秒才回来，之后 2–3 秒
TIMEOUT_S = 15.0

# (地址, 请求体, 最多等多久) → 回答的原文。可替换（测试）
Post = Callable[[str, bytes, float], bytes]


class DingTalkError(Exception):
    """没发出去，detail 是写给页面上的人看的原因。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def webhook_problem(webhook: str) -> str | None:
    """这个地址为什么不是钉钉自定义机器人的 Webhook；是的时候为 None。只认钉钉自己的地址：这里填什么，后端就往
    哪里发请求。"""
    if _WEBHOOK.fullmatch(webhook):
        return None
    if not webhook.startswith(WEBHOOK_PREFIX):
        return f"钉钉机器人的 Webhook 地址要以 {WEBHOOK_PREFIX} 开头：在群的机器人设置里复制整条地址"
    return "钉钉机器人的 Webhook 地址不对：access_token= 后面是一长串字母和数字，要整条复制，后面不带别的东西"


def signed_url(webhook: str, secret: str, timestamp_ms: int) -> str:
    """加签：地址后面带上毫秒时间戳，和用密钥对「时间戳\\n密钥」算的 HMAC-SHA256（Base64 后再做 URL 编码）。
    钉钉只认前后一小时以内的时间戳。"""
    text = f"{timestamp_ms}\n{secret}"
    digest = hmac.new(secret.encode("utf-8"), text.encode("utf-8"), hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest))
    return f"{webhook}&timestamp={timestamp_ms}&sign={sign}"


def _post(url: str, body: bytes, timeout: float) -> bytes:
    """先照系统的代理设置发（和浏览器走的路一样）；设了代理而它连不上时，直连再发一次。"""
    # Accept：钉钉新的接口（api.dingtalk.com）不写明要 JSON 的话，回的可能是 XML
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8",
                                              "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError:
        raise  # 钉钉回答了：不是路不通
    except OSError:
        if not urllib.request.getproxies():
            raise
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(request, timeout=timeout) as response:
        return response.read()


def _refusal(code: object, message: str) -> str:
    """钉钉不收时回的 errmsg 是英文的：常见的几种写成该去改哪里，原话附在后面。"""
    lowered = message.lower()
    if "keyword" in lowered:
        hint = "机器人的安全设置是「自定义关键词」，消息里没有带着它：把关键词设成「打地鼠」"
    elif "sign" in lowered or "timestamp" in lowered:
        hint = "加签没对上：检查加签密钥（SEC 开头的那一串）有没有抄全，电脑的时间准不准"
    elif "whitelist" in lowered or "ip" in lowered.split():
        hint = "机器人的安全设置是「IP 地址段」，这台电脑的出口地址不在里面"
    elif "token" in lowered:
        hint = "Webhook 地址里的 access_token 不对，或者这个机器人已经被删掉了"
    elif "too fast" in lowered or "frequent" in lowered or "limit" in lowered:
        hint = "发得太频繁被限流了（每个机器人每分钟最多 20 条），过一会儿再试"
    else:
        hint = "钉钉没有收下这条消息"
    return f"{hint}（钉钉的回答：{message or '没有说明'}，errcode {code}）"


def send_text(webhook: str, secret: str, text: str, *, timeout: float = TIMEOUT_S, post: Post = _post,
              now: Callable[[], float] = time.time) -> None:
    """把 text 发到这个机器人所在的群。secret：安全设置选了「加签」时的密钥，没选就给空的。发不出去、钉钉不收
    时抛 DingTalkError；这要等网络（最多约两个 timeout），别在不能等的线程里调。"""
    problem = webhook_problem(webhook)
    if problem is not None:
        raise DingTalkError(problem)
    url = signed_url(webhook, secret, round(now() * 1000)) if secret else webhook
    post_text(url, text, timeout=timeout, post=post)


def post_text(url: str, text: str, *, timeout: float = TIMEOUT_S, post: Post = _post) -> None:
    """往钉钉的一个收消息的地址发一条文字：群机器人的 Webhook（send_text），或一条消息带的回话地址
    （app.clients.dingtalk_stream.reply_text）。地址是不是钉钉的由调的人先查。发不出去、钉钉不收时抛 DingTalkError。"""
    body = json.dumps({"msgtype": "text", "text": {"content": text}}, ensure_ascii=False).encode("utf-8")
    try:
        raw = post(url, body, timeout)
    except urllib.error.HTTPError as exc:
        raise DingTalkError(f"钉钉返回了 HTTP {exc.code}，消息没发出去") from exc
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "reason", None) or exc
        raise DingTalkError(f"连不上钉钉，消息没发出去（{reason}）：检查这台电脑的网络和代理") from exc
    try:
        answer = json.loads(raw.decode("utf-8"))
        code = answer["errcode"]
    except (ValueError, KeyError, TypeError) as exc:
        raise DingTalkError("钉钉的回答看不懂，消息可能没发出去") from exc
    if code != 0:
        raise DingTalkError(_refusal(code, str(answer.get("errmsg") or "")))
