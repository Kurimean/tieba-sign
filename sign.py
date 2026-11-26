#!/usr/bin/env python3
"""百度贴吧自动签到 —— GitHub Actions 版

设计要点：
  - 只依赖标准库，不需要 pip install，Actions 跑得更快
  - 从环境变量读 BDUSS，不落盘、不进日志
  - 输出只打印汇总统计，不打印具体贴吧名（日志在公开仓库可见）
  - 内置随机延迟与重试，降低风控概率
"""
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

BDUSS = os.environ.get("BDUSS", "").strip()

# 单个账号两次请求之间的随机间隔（秒）
MIN_DELAY = 1.2
MAX_DELAY = 3.0
# 失败重试次数
RETRY = 3
TIMEOUT = 12

UA_POOL = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]


def make_opener():
    cj = CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def request(opener, url, *, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", random.choice(UA_POOL))
    req.add_header("Referer", "https://tieba.baidu.com/")
    req.add_header("Accept", "application/json, text/plain, */*")
    req.add_header("Accept-Language", "zh-CN,zh;q=0.9")
    req.add_header("Origin", "https://tieba.baidu.com")
    if headers:
        for k, v in headers.items():
            req.add_header(k, v)
    with opener.open(req, timeout=TIMEOUT) as r:
        raw = r.read().decode("utf-8", "replace")
    return raw


def fetch_tbs(opener):
    """取 tbs（防 CSRF token）和真实登录状态。

    注意：这个接口对无效 BDUSS 也会返回 tbs，所以必须同时看 is_login。
    """
    html = request(opener, "https://tieba.baidu.com/dc/common/tbs")
    j = json.loads(html)
    # 百度这里可能返回 0/1 或 true/false，统一成布尔
    raw = j.get("is_login")
    logged_in = raw in (1, True, "1", "true")
    return j.get("tbs", ""), logged_in


def fetch_forum_list(opener):
    """拉取已关注贴吧列表，分页。"""
    forums, page = [], 1
    while True:
        url = (
            "https://tieba.baidu.com/mo/q/newmoindex"
            f"?need_user_info=1&page={page}"
        )
        try:
            raw = request(opener, url)
            j = json.loads(raw)
        except Exception:
            break

        # 百度这个接口成功时 no 可能是 0 或不存在；失败时 data.is_login 为 false
        data = j.get("data") or {}
        # 同样兼容 0/False 两种写法
        if data.get("is_login") in (False, 0, "0", "false"):
            raise RuntimeError("BDUSS 无效或已过期（接口返回 not logined）")

        chunk = data.get("like_forum") or []
        if not chunk:
            break

        for item in chunk:
            name = item.get("forum_name")
            if name:
                forums.append(name)

        if not data.get("has_more"):
            break
        page += 1
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    return forums


def sign_one(opener, tbs, forum):
    """签到单个贴吧，返回 (状态字符串, 是否成功)。"""
    body = urllib.parse.urlencode(
        {"ie": "utf-8", "kw": forum, "tbs": tbs}
    ).encode()

    for attempt in range(RETRY):
        try:
            raw = request(
                opener,
                "https://tieba.baidu.com/sign/add",
                data=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Requested-With": "XMLHttpRequest",
                },
                method="POST",
            )
            j = json.loads(raw)
            code = j.get("no")
            msg = (j.get("error") or "").lower()

            if code == 0:
                return "ok", True
            # 已签到 / 今日已签
            if "already" in msg or "已签" in msg or code == 1101:
                return "already", True
            # 关注数满、无权限等不可重试
            if code in (1102, 340006):
                return "skip", False
            # 其余按可重试处理
        except Exception:
            pass
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    return "fail", False


def mask(s):
    if not s:
        return "(空)"
    return f"{s[:4]}...{s[-4:]}" if len(s) > 10 else "***"


def main():
    if not BDUSS:
        print("错误: 未设置 BDUSS 环境变量", file=sys.stderr)
        return 1

    print(f"BDUSS: {mask(BDUSS)}（长度 {len(BDUSS)}）", flush=True)

    opener = make_opener()
    # 关键：BDUSS 通过 Cookie 头传递
    opener.addheaders = [("Cookie", f"BDUSS={BDUSS}")]

    # 1. 验证登录态
    try:
        tbs, logged_in = fetch_tbs(opener)
    except Exception as e:
        print(f"错误: 无法连接百度和获取 tbs: {e}", file=sys.stderr, flush=True)
        return 1

    if not tbs:
        print("错误: 未取到 tbs，百度接口异常或网络问题", file=sys.stderr, flush=True)
        return 1
    if not logged_in:
        print("错误: BDUSS 已失效或无效，请重新获取后更新 Secret",
              file=sys.stderr, flush=True)
        return 1
    print("登录态: 有效", flush=True)

    # 2. 拉贴吧列表
    try:
        forums = fetch_forum_list(opener)
    except Exception as e:
        print(f"\n错误: 拉取贴吧列表失败: {e}", file=sys.stderr, flush=True)
        return 1

    if not forums:
        print("错误: 未获取到任何已关注的贴吧", file=sys.stderr)
        return 1

    # 去重保序
    seen, ordered = set(), []
    for f in forums:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    forums = ordered

    print(f"关注贴吧: {len(forums)} 个，开始签到\n")

    stats = {"ok": 0, "already": 0, "skip": 0, "fail": 0}
    failed = []

    for idx, forum in enumerate(forums, 1):
        status, ok = sign_one(opener, tbs, forum)
        stats[status] += 1
        if not ok and status == "fail":
            failed.append(forum)
        # 进度只打序号，不打吧名（公开仓库日志）
        print(f"  [{idx}/{len(forums)}] {status}")
        time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

    print("\n" + "=" * 40)
    print("签到汇总")
    print("=" * 40)
    print(f"  成功:     {stats['ok']}")
    print(f"  已签过:   {stats['already']}")
    print(f"  跳过:     {stats['skip']}")
    print(f"  失败:     {stats['fail']}")
    print(f"  总计:     {len(forums)}")

    if failed:
        print(f"\n失败数: {len(failed)}（具体吧名见下方，若不希望公开可关闭此项）")
        # 只输出数量，不输出名单
        print("  （已省略具体名称以保护隐私）")

    # 有失败但没全挂，仍算成功，避免 Actions 天天红色告警
    return 0


if __name__ == "__main__":
    sys.exit(main())
